"""
Tamper-evident audit event service.

Provides append-only persistence of audit events with a per-run SHA-256
hash chain.  Designed for bank reconciliation first; reusable by invoice,
VAT, and payroll workflows via the ``workflow_type`` field.

Hash chain design
-----------------
Within a single workflow_run_id, events are linked by their hashes:

    event_hash = SHA-256(
        "<event_id>|<workflow_type>|<workflow_run_id>|<target_entity_id>"
        "|<target_entity_type>|<actor_id>|<event_type>|<timestamp_iso>"
        "|<canonical_payload_json>|<previous_hash>"
    )

The first event in a run sets previous_hash = GENESIS_HASH (64 zeros).
Subsequent events set previous_hash = the previous event's event_hash.

This means:
- Any insertion of a row in the middle of a chain breaks verification.
- Any mutation of a row's fields breaks its own hash and every hash after it.
- Silent appends to a chain that already has a later event are detectable
  (the inserted row would have the wrong sequence_number / previous_hash).

Sequence number race hazard and mitigations
-------------------------------------------
Without protection, two concurrent callers on different sessions can both
read the same MAX(sequence_number) value for a run and independently
compute the same next sequence number.  The second commit would then
violate the UniqueConstraint("workflow_run_id", "sequence_number") defined
on AuditEventRecord.

Mitigation applied (strongest available for this stack):

  1. Per-run threading.Lock (_run_append_locks / _run_locks_mutex)
     Wraps the entire read → compute → flush window inside record_event().
     Within a single OS process this makes sequence allocation atomic,
     regardless of how many concurrent threads or FastAPI workers call
     record_event() simultaneously.

  2. Existing DB-level UniqueConstraint "uq_audit_run_seq"
     Retained as the hard guard.  If the lock is somehow bypassed (e.g.
     a future bug), the DB will raise IntegrityError rather than silently
     persisting a duplicate sequence.

KNOWN LIMITATION — multi-process deployments:
  Two separate OS processes sharing the same SQLite file (e.g. a
  multi-worker Gunicorn deployment, two Railway replicas pointing at the
  same file) cannot be protected by an in-process lock.  SQLite will raise
  an IntegrityError on the later commit.  The session will be in a
  rolled-back state and the caller must retry at the request level.

  For a production PostgreSQL deployment the correct fix is to replace the
  per-run threading.Lock with a SELECT … FOR UPDATE on the latest event
  row before reading the sequence, executed within the same DB transaction
  as the insert.  This gives the DB-level serialisation that SQLite cannot
  provide across process boundaries.

Other limitations
-----------------
- Hash chain is per-run, not global.  A deleted run leaves no gap in a
  global chain.  A global chain is feasible but adds significant write
  serialisation overhead for a multi-agent system.
- Payload is stored as a JSON string; floating-point amounts use Python's
  default repr which is deterministic across CPython versions for the same
  value but may differ across languages.
"""

from __future__ import annotations

import decimal as _decimal
import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.models.database import AuditEventRecord


# ---------------------------------------------------------------------------
# Per-run write serialisation (single-process guard)
# ---------------------------------------------------------------------------
# See module docstring for full rationale.
#
# _run_append_locks maps workflow_run_id → threading.Lock.
# _run_locks_mutex protects the dict itself from concurrent creation races.
#
# The Lock for a run is created on first use and kept for the process
# lifetime.  Memory cost is negligible (one Lock object per distinct run_id
# seen since the process started).

_run_append_locks: Dict[str, threading.Lock] = {}
_run_locks_mutex: threading.Lock = threading.Lock()


def _get_run_lock(run_id: str) -> threading.Lock:
    """Return the per-run Lock, creating it on first access (thread-safe)."""
    with _run_locks_mutex:
        if run_id not in _run_append_locks:
            _run_append_locks[run_id] = threading.Lock()
        return _run_append_locks[run_id]


# Sentinel used as previous_hash for the first event in a run chain.
GENESIS_HASH: str = "0" * 64


# ---------------------------------------------------------------------------
# Event type vocabulary
# ---------------------------------------------------------------------------

class AuditEventType(str, Enum):
    # Reconciliation run lifecycle
    RUN_CREATED = "RUN_CREATED"
    RUN_COMPLETED = "RUN_COMPLETED"
    RUN_FAILED = "RUN_FAILED"
    RUN_HALTED = "RUN_HALTED"

    # Matching outcomes
    MATCH_CREATED = "MATCH_CREATED"
    FUZZY_MATCH_CREATED = "FUZZY_MATCH_CREATED"
    NO_MATCH_DETECTED = "NO_MATCH_DETECTED"

    # Auto-fix
    AUTO_FIX_APPLIED = "AUTO_FIX_APPLIED"

    # Escalations / mismatches
    ESCALATION_CREATED = "ESCALATION_CREATED"
    ANOMALY_DETECTED = "ANOMALY_DETECTED"

    # Exception workflow
    EXCEPTION_CREATED = "EXCEPTION_CREATED"
    EXCEPTION_APPROVED = "EXCEPTION_APPROVED"
    EXCEPTION_REJECTED = "EXCEPTION_REJECTED"
    EXCEPTION_OVERRIDDEN = "EXCEPTION_OVERRIDDEN"


class WorkflowType(str, Enum):
    BANK_RECONCILIATION = "bank_reconciliation"
    INVOICE_CAPTURE = "invoice_capture"
    VAT_RETURN = "vat_return"
    PAYROLL = "payroll"


# ---------------------------------------------------------------------------
# Canonical serialisation & hashing
# ---------------------------------------------------------------------------

def _canonical_payload(payload: Dict[str, Any]) -> str:
    """Return a deterministic JSON string for a payload dict.

    Decimal values (which arise when ORM Numeric columns are read back and
    placed in a payload) are serialised as floats so the JSON output remains
    a number, not a quoted string, preserving backward compatibility with
    audit events that were written when amounts were stored as Float.
    """
    def _default(obj: Any) -> Any:
        if isinstance(obj, _decimal.Decimal):
            return float(obj)
        raise TypeError(f"Object of type {type(obj)!r} is not JSON serializable")

    return json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
        default=_default,
    )


def _compute_event_hash(
    event_id: str,
    workflow_type: str,
    workflow_run_id: str,
    target_entity_id: str,
    target_entity_type: str,
    actor_id: str,
    event_type: str,
    timestamp_iso: str,
    canonical_payload_json: str,
    previous_hash: str,
) -> str:
    """Return a 64-hex SHA-256 digest over the canonical event fields."""
    parts = [
        event_id,
        workflow_type,
        workflow_run_id,
        target_entity_id,
        target_entity_type,
        actor_id,
        event_type,
        timestamp_iso,
        canonical_payload_json,
        previous_hash,
    ]
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # store naive UTC


def _last_event_for_run(
    session: Session, workflow_run_id: str
) -> Optional[AuditEventRecord]:
    """Return the most recent event for a run (by sequence_number), or None."""
    return (
        session.query(AuditEventRecord)
        .filter(AuditEventRecord.workflow_run_id == workflow_run_id)
        .order_by(AuditEventRecord.sequence_number.desc())
        .first()
    )


# ---------------------------------------------------------------------------
# Public write API
# ---------------------------------------------------------------------------

def record_event(
    session: Session,
    *,
    workflow_type: str,
    workflow_run_id: str,
    target_entity_id: str,
    target_entity_type: str,
    actor_id: str,
    actor_display_name: str,
    event_type: str,
    payload: Optional[Dict[str, Any]] = None,
    timestamp: Optional[datetime] = None,
) -> AuditEventRecord:
    """
    Append a new tamper-evident audit event for the given run.

    This is the only function that writes to the ``audit_events`` table.
    It NEVER updates an existing row.

    The caller is responsible for committing the session.  Flushing is done
    inside this function so that the returned record has a stable state, but
    the transaction is not committed — this lets the caller group the audit
    event with related business writes in the same DB transaction.

    Parameters
    ----------
    session:
        SQLAlchemy session (caller-owned lifecycle).
    workflow_type:
        One of the WorkflowType enum values or a plain string.
    workflow_run_id:
        Unique ID for the enclosing workflow run.
    target_entity_id:
        ID of the entity this event describes (run_id, transaction_id,
        exception_id, …).
    target_entity_type:
        Human-readable entity kind: "run" | "match" | "escalation" |
        "exception" | "action" | "auto_fix".
    actor_id:
        User UUID or the constant "SYSTEM" for automated events.
    actor_display_name:
        Human-readable actor name ("ReconciliationEngine", user display name).
    event_type:
        One of the AuditEventType enum values or a plain string.
    payload:
        Dict of event-specific fields serialised into the row.  Keep it
        small; avoid large blobs.
    timestamp:
        UTC datetime; defaults to now.

    Returns
    -------
    AuditEventRecord
        The newly created (flushed but not committed) ORM row.
    """
    if payload is None:
        payload = {}

    ts = timestamp if timestamp is not None else _utcnow()
    timestamp_iso = ts.strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"

    canonical_json = _canonical_payload(payload)

    # Acquire the per-run lock before reading the last event.
    #
    # This serialises the read → compute → flush window for every caller
    # inside this process, preventing two threads from independently reading
    # the same MAX(sequence_number) and computing an identical next value.
    #
    # The lock is released after session.flush() so that the new row is
    # already visible to any subsequent _last_event_for_run() call within
    # the same session, even before the outer transaction is committed.
    #
    # See module docstring for the multi-process limitation acknowledgement.
    run_lock = _get_run_lock(workflow_run_id)
    with run_lock:
        # Determine chain position
        last = _last_event_for_run(session, workflow_run_id)
        if last is None:
            prev_hash = GENESIS_HASH
            prev_event_id = None
            seq = 1
        else:
            prev_hash = last.event_hash
            prev_event_id = last.event_id
            seq = last.sequence_number + 1

        event_id = str(uuid.uuid4())

        event_hash = _compute_event_hash(
            event_id=event_id,
            workflow_type=workflow_type,
            workflow_run_id=workflow_run_id,
            target_entity_id=target_entity_id,
            target_entity_type=target_entity_type,
            actor_id=actor_id,
            event_type=event_type,
            timestamp_iso=timestamp_iso,
            canonical_payload_json=canonical_json,
            previous_hash=prev_hash,
        )

        row = AuditEventRecord(
            event_id=event_id,
            workflow_type=workflow_type,
            workflow_run_id=workflow_run_id,
            sequence_number=seq,
            target_entity_id=target_entity_id,
            target_entity_type=target_entity_type,
            actor_id=actor_id,
            actor_display_name=actor_display_name,
            event_type=event_type,
            timestamp=ts,
            payload_json=canonical_json,
            previous_event_id=prev_event_id,
            previous_hash=prev_hash,
            event_hash=event_hash,
        )
        session.add(row)
        session.flush()

    return row


# ---------------------------------------------------------------------------
# Public read API
# ---------------------------------------------------------------------------

def get_events_by_run(
    session: Session,
    workflow_run_id: str,
) -> List[AuditEventRecord]:
    """Return all audit events for a run, ordered by sequence_number ascending."""
    return (
        session.query(AuditEventRecord)
        .filter(AuditEventRecord.workflow_run_id == workflow_run_id)
        .order_by(AuditEventRecord.sequence_number.asc())
        .all()
    )


def get_events_by_entity(
    session: Session,
    target_entity_id: str,
) -> List[AuditEventRecord]:
    """
    Return all audit events that reference a specific entity (transaction,
    exception, run, …), ordered by timestamp then sequence_number ascending.
    """
    return (
        session.query(AuditEventRecord)
        .filter(AuditEventRecord.target_entity_id == target_entity_id)
        .order_by(
            AuditEventRecord.timestamp.asc(),
            AuditEventRecord.sequence_number.asc(),
        )
        .all()
    )


# ---------------------------------------------------------------------------
# Chain verification (for tests and admin tooling)
# ---------------------------------------------------------------------------

def verify_chain(
    session: Session,
    workflow_run_id: str,
) -> Dict[str, Any]:
    """
    Verify the hash chain for a single run.

    Returns a dict with:
        valid (bool): True if every link in the chain is intact.
        event_count (int): Total events checked.
        first_broken_sequence (int | None): Sequence number of the first
            event whose hash does not match recomputation, or None.
        errors (list[str]): Human-readable error descriptions.
    """
    events = get_events_by_run(session, workflow_run_id)
    errors: List[str] = []
    first_broken: Optional[int] = None
    expected_prev_hash = GENESIS_HASH
    expected_seq = 1

    for evt in events:
        # Check sequence continuity
        if evt.sequence_number != expected_seq:
            msg = (
                f"Sequence gap: expected {expected_seq}, "
                f"got {evt.sequence_number} (event_id={evt.event_id})"
            )
            errors.append(msg)
            if first_broken is None:
                first_broken = evt.sequence_number

        # Check previous_hash linkage
        if evt.previous_hash != expected_prev_hash:
            msg = (
                f"Chain break at seq {evt.sequence_number}: "
                f"previous_hash mismatch (event_id={evt.event_id})"
            )
            errors.append(msg)
            if first_broken is None:
                first_broken = evt.sequence_number

        # Recompute event_hash
        ts_stored = evt.timestamp
        timestamp_iso = ts_stored.strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"
        recomputed = _compute_event_hash(
            event_id=evt.event_id,
            workflow_type=evt.workflow_type,
            workflow_run_id=evt.workflow_run_id,
            target_entity_id=evt.target_entity_id,
            target_entity_type=evt.target_entity_type,
            actor_id=evt.actor_id,
            event_type=evt.event_type,
            timestamp_iso=timestamp_iso,
            canonical_payload_json=evt.payload_json,
            previous_hash=evt.previous_hash,
        )
        if recomputed != evt.event_hash:
            msg = (
                f"Hash mismatch at seq {evt.sequence_number}: "
                f"stored={evt.event_hash[:16]}… "
                f"recomputed={recomputed[:16]}… (event_id={evt.event_id})"
            )
            errors.append(msg)
            if first_broken is None:
                first_broken = evt.sequence_number

        expected_prev_hash = evt.event_hash
        expected_seq += 1

    return {
        "valid": len(errors) == 0,
        "event_count": len(events),
        "first_broken_sequence": first_broken,
        "errors": errors,
    }
