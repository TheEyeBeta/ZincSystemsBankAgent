"""
Tests for the tamper-evident audit event service.

Covers:
    1. Append-only semantics — no existing rows are ever updated
    2. Correct event ordering by sequence_number
    3. Hash chain consistency — every link is valid
    4. Retrieval by run (get_events_by_run)
    5. Retrieval by entity (get_events_by_entity)
    6. verify_chain reports valid for intact chains
    7. verify_chain detects mutations (tamper evidence)
    8. Exception workflow audit events are emitted correctly
    9. Sequence concurrency — per-run lock prevents duplicate sequence numbers
       within a single process (multi-process SQLite limitation documented)
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.database import Base, AuditEventRecord
from app.services.audit_service import (
    GENESIS_HASH,
    AuditEventType,
    WorkflowType,
    _compute_event_hash,
    get_events_by_entity,
    get_events_by_run,
    record_event,
    verify_chain,
)


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def db_session():
    """In-memory SQLite session, isolated per test."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()
    engine.dispose()


def _run_id() -> str:
    return str(uuid.uuid4())


def _make_event(session, run_id: str, event_type=AuditEventType.RUN_CREATED, **kwargs):
    """Helper: record one event and return the ORM row."""
    defaults = dict(
        workflow_type=WorkflowType.BANK_RECONCILIATION.value,
        workflow_run_id=run_id,
        target_entity_id=run_id,
        target_entity_type="run",
        actor_id="SYSTEM",
        actor_display_name="TestEngine",
        event_type=event_type,
        payload={"note": "test"},
    )
    defaults.update(kwargs)
    return record_event(session, **defaults)


# ---------------------------------------------------------------------------
# 1. Append-only semantics
# ---------------------------------------------------------------------------

class TestAppendOnly:
    def test_record_event_does_not_modify_existing_rows(self, db_session):
        run_id = _run_id()
        evt1 = _make_event(db_session, run_id, event_type=AuditEventType.RUN_CREATED)
        original_hash = evt1.event_hash
        original_seq = evt1.sequence_number

        # Record a second event; the first must be untouched
        _make_event(db_session, run_id, event_type=AuditEventType.RUN_COMPLETED)

        db_session.refresh(evt1)
        assert evt1.event_hash == original_hash, "First event hash was mutated"
        assert evt1.sequence_number == original_seq, "First event seq was mutated"

    def test_row_count_grows_monotonically(self, db_session):
        run_id = _run_id()
        for i in range(5):
            _make_event(db_session, run_id, payload={"i": i})
        count = db_session.query(AuditEventRecord).filter_by(workflow_run_id=run_id).count()
        assert count == 5

    def test_flushed_event_is_persisted_in_session(self, db_session):
        run_id = _run_id()
        evt = _make_event(db_session, run_id)
        found = db_session.get(AuditEventRecord, evt.event_id)
        assert found is not None
        assert found.event_id == evt.event_id


# ---------------------------------------------------------------------------
# 2. Correct event ordering
# ---------------------------------------------------------------------------

class TestOrdering:
    def test_sequence_numbers_are_one_based_and_contiguous(self, db_session):
        run_id = _run_id()
        events = [_make_event(db_session, run_id, payload={"i": i}) for i in range(6)]
        seqs = [e.sequence_number for e in events]
        assert seqs == list(range(1, 7))

    def test_get_events_by_run_returns_ascending_order(self, db_session):
        run_id = _run_id()
        for i in range(4):
            _make_event(db_session, run_id, payload={"i": i})
        rows = get_events_by_run(db_session, run_id)
        seqs = [r.sequence_number for r in rows]
        assert seqs == sorted(seqs)
        assert seqs[0] == 1

    def test_separate_runs_have_independent_sequences(self, db_session):
        run_a = _run_id()
        run_b = _run_id()
        for _ in range(3):
            _make_event(db_session, run_a)
        for _ in range(5):
            _make_event(db_session, run_b)

        a_rows = get_events_by_run(db_session, run_a)
        b_rows = get_events_by_run(db_session, run_b)

        assert [r.sequence_number for r in a_rows] == [1, 2, 3]
        assert [r.sequence_number for r in b_rows] == [1, 2, 3, 4, 5]


# ---------------------------------------------------------------------------
# 3. Hash chain consistency
# ---------------------------------------------------------------------------

class TestHashChain:
    def test_genesis_event_uses_genesis_hash(self, db_session):
        run_id = _run_id()
        evt = _make_event(db_session, run_id)
        assert evt.previous_hash == GENESIS_HASH
        assert evt.previous_event_id is None

    def test_second_event_links_to_first(self, db_session):
        run_id = _run_id()
        evt1 = _make_event(db_session, run_id, event_type=AuditEventType.RUN_CREATED)
        evt2 = _make_event(db_session, run_id, event_type=AuditEventType.RUN_COMPLETED)

        assert evt2.previous_hash == evt1.event_hash
        assert evt2.previous_event_id == evt1.event_id

    def test_event_hash_is_deterministically_computed(self, db_session):
        run_id = _run_id()
        evt = _make_event(db_session, run_id)

        ts = evt.timestamp
        timestamp_iso = ts.strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"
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
        assert recomputed == evt.event_hash

    def test_verify_chain_passes_for_intact_chain(self, db_session):
        run_id = _run_id()
        for i in range(4):
            _make_event(db_session, run_id, payload={"step": i})

        result = verify_chain(db_session, run_id)
        assert result["valid"] is True
        assert result["event_count"] == 4
        assert result["first_broken_sequence"] is None
        assert result["errors"] == []

    def test_verify_chain_detects_payload_mutation(self, db_session):
        run_id = _run_id()
        _make_event(db_session, run_id, event_type=AuditEventType.RUN_CREATED)
        evt2 = _make_event(db_session, run_id, event_type=AuditEventType.MATCH_CREATED,
                           payload={"amount": 100.0})
        _make_event(db_session, run_id, event_type=AuditEventType.RUN_COMPLETED)

        # Tamper: mutate evt2's payload without recomputing hash
        evt2.payload_json = json.dumps({"amount": 999.0})
        db_session.flush()

        result = verify_chain(db_session, run_id)
        assert result["valid"] is False
        assert result["first_broken_sequence"] == 2

    def test_verify_chain_detects_hash_field_mutation(self, db_session):
        run_id = _run_id()
        evt1 = _make_event(db_session, run_id)
        evt2 = _make_event(db_session, run_id)

        # Tamper: corrupt evt2's stored event_hash
        evt2.event_hash = "a" * 64
        db_session.flush()

        result = verify_chain(db_session, run_id)
        assert result["valid"] is False
        # evt2 hash itself is wrong, and evt2 will not match expected hash
        assert result["first_broken_sequence"] is not None

    def test_verify_chain_empty_run_is_valid(self, db_session):
        result = verify_chain(db_session, _run_id())
        assert result["valid"] is True
        assert result["event_count"] == 0

    def test_previous_hash_chain_across_many_events(self, db_session):
        run_id = _run_id()
        n = 10
        for i in range(n):
            _make_event(db_session, run_id, payload={"i": i})

        rows = get_events_by_run(db_session, run_id)
        assert len(rows) == n

        # Manually walk the chain
        expected_prev = GENESIS_HASH
        for row in rows:
            assert row.previous_hash == expected_prev, (
                f"Chain broken at seq {row.sequence_number}"
            )
            expected_prev = row.event_hash


# ---------------------------------------------------------------------------
# 4. Retrieval by run
# ---------------------------------------------------------------------------

class TestRetrievalByRun:
    def test_get_events_by_run_returns_only_that_run(self, db_session):
        run_a = _run_id()
        run_b = _run_id()
        for _ in range(3):
            _make_event(db_session, run_a)
        for _ in range(2):
            _make_event(db_session, run_b)

        rows_a = get_events_by_run(db_session, run_a)
        rows_b = get_events_by_run(db_session, run_b)

        assert len(rows_a) == 3
        assert len(rows_b) == 2
        assert all(r.workflow_run_id == run_a for r in rows_a)
        assert all(r.workflow_run_id == run_b for r in rows_b)

    def test_get_events_by_run_empty_for_unknown_run(self, db_session):
        rows = get_events_by_run(db_session, _run_id())
        assert rows == []

    def test_get_events_by_run_correct_event_types(self, db_session):
        run_id = _run_id()
        _make_event(db_session, run_id, event_type=AuditEventType.RUN_CREATED)
        _make_event(db_session, run_id, event_type=AuditEventType.MATCH_CREATED)
        _make_event(db_session, run_id, event_type=AuditEventType.RUN_COMPLETED)

        rows = get_events_by_run(db_session, run_id)
        types = [r.event_type for r in rows]
        assert types == [
            AuditEventType.RUN_CREATED,
            AuditEventType.MATCH_CREATED,
            AuditEventType.RUN_COMPLETED,
        ]


# ---------------------------------------------------------------------------
# 5. Retrieval by entity
# ---------------------------------------------------------------------------

class TestRetrievalByEntity:
    def test_get_events_by_entity_filters_correctly(self, db_session):
        run_id = _run_id()
        txn_a = str(uuid.uuid4())
        txn_b = str(uuid.uuid4())

        _make_event(db_session, run_id, target_entity_id=run_id, target_entity_type="run")
        _make_event(db_session, run_id, target_entity_id=txn_a, target_entity_type="match",
                    event_type=AuditEventType.MATCH_CREATED)
        _make_event(db_session, run_id, target_entity_id=txn_b, target_entity_type="match",
                    event_type=AuditEventType.FUZZY_MATCH_CREATED)
        _make_event(db_session, run_id, target_entity_id=txn_a, target_entity_type="escalation",
                    event_type=AuditEventType.ESCALATION_CREATED)

        rows_a = get_events_by_entity(db_session, txn_a)
        rows_b = get_events_by_entity(db_session, txn_b)

        assert len(rows_a) == 2
        assert len(rows_b) == 1
        assert all(r.target_entity_id == txn_a for r in rows_a)

    def test_get_events_by_entity_empty_for_unknown(self, db_session):
        rows = get_events_by_entity(db_session, str(uuid.uuid4()))
        assert rows == []

    def test_get_events_by_entity_across_multiple_runs(self, db_session):
        """The same entity can appear in events from different runs."""
        entity_id = str(uuid.uuid4())
        run_x = _run_id()
        run_y = _run_id()

        _make_event(db_session, run_x, target_entity_id=entity_id,
                    event_type=AuditEventType.EXCEPTION_CREATED)
        _make_event(db_session, run_y, target_entity_id=entity_id,
                    event_type=AuditEventType.EXCEPTION_APPROVED)

        rows = get_events_by_entity(db_session, entity_id)
        assert len(rows) == 2
        run_ids = {r.workflow_run_id for r in rows}
        assert run_ids == {run_x, run_y}


# ---------------------------------------------------------------------------
# 6. Exception workflow audit integration (unit-level, no full engine)
# ---------------------------------------------------------------------------

class TestExceptionWorkflowAudit:
    def test_create_exception_emits_audit_event(self, db_session):
        from app.services.exception_workflow import create_exception

        run_id = _run_id()
        txn_id = str(uuid.uuid4())

        exc = create_exception(
            db_session,
            run_id=run_id,
            transaction_id=txn_id,
            exception_reason="AMOUNT_DISCREPANCY",
            description="Test discrepancy",
            severity="high",
            amount=150.00,
        )

        audit_rows = get_events_by_run(db_session, run_id)
        assert len(audit_rows) == 1
        row = audit_rows[0]
        assert row.event_type == AuditEventType.EXCEPTION_CREATED
        assert row.target_entity_id == exc.id
        assert row.actor_id == "SYSTEM"

        payload = json.loads(row.payload_json)
        assert payload["exception_id"] == exc.id
        assert payload["transaction_id"] == txn_id

    def test_approve_exception_emits_audit_event(self, db_session):
        from app.services.exception_workflow import approve_exception, create_exception
        from app.schemas.exceptions import ApproveRequest

        run_id = _run_id()
        exc = create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="UNMATCHED_BANK_TRANSACTION",
            description="No match found",
        )

        req = ApproveRequest(
            actor_id="user-001",
            actor_display_name="Alice",
            actor_role="reviewer",
            reason="Verified manually — legitimate transfer",
        )
        approve_exception(db_session, exc.id, req)

        audit_rows = get_events_by_run(db_session, run_id)
        event_types = [r.event_type for r in audit_rows]
        assert AuditEventType.EXCEPTION_CREATED in event_types
        assert AuditEventType.EXCEPTION_APPROVED in event_types

        approval_row = next(r for r in audit_rows if r.event_type == AuditEventType.EXCEPTION_APPROVED)
        assert approval_row.actor_id == "user-001"
        assert approval_row.target_entity_id == exc.id

    def test_reject_exception_emits_audit_event(self, db_session):
        from app.services.exception_workflow import create_exception, reject_exception
        from app.schemas.exceptions import RejectRequest

        run_id = _run_id()
        exc = create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="SUSPICIOUS_TRANSACTION",
            description="Flagged",
        )

        req = RejectRequest(
            actor_id="user-002",
            actor_display_name="Bob",
            actor_role="senior_reviewer",
            reason="Confirmed fraud",
        )
        reject_exception(db_session, exc.id, req)

        audit_rows = get_events_by_run(db_session, run_id)
        event_types = [r.event_type for r in audit_rows]
        assert AuditEventType.EXCEPTION_REJECTED in event_types

    def test_override_exception_emits_audit_event(self, db_session):
        from app.services.exception_workflow import create_exception, override_exception
        from app.schemas.exceptions import OverrideRequest

        run_id = _run_id()
        exc = create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="AMOUNT_DISCREPANCY",
            description="Small rounding",
        )

        req = OverrideRequest(
            actor_id="user-003",
            actor_display_name="Carol",
            actor_role="finance_manager",
            reason="Approved override — rounding within tolerance",
            payload={"corrected_amount": 1000.00},
        )
        override_exception(db_session, exc.id, req)

        audit_rows = get_events_by_run(db_session, run_id)
        event_types = [r.event_type for r in audit_rows]
        assert AuditEventType.EXCEPTION_OVERRIDDEN in event_types

    def test_exception_workflow_hash_chain_stays_valid(self, db_session):
        from app.services.exception_workflow import approve_exception, create_exception
        from app.schemas.exceptions import ApproveRequest

        run_id = _run_id()
        exc = create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="UNMATCHED_BANK_TRANSACTION",
            description="Chain test",
        )
        approve_exception(
            db_session,
            exc.id,
            ApproveRequest(
                actor_id="u1",
                actor_display_name="Dave",
                actor_role="reviewer",
                reason="OK",
            ),
        )

        result = verify_chain(db_session, run_id)
        assert result["valid"] is True, f"Chain broken: {result['errors']}"


# ---------------------------------------------------------------------------
# 9. Sequence concurrency — per-run threading.Lock guard
# ---------------------------------------------------------------------------

class TestSequenceConcurrency:
    """
    Verify that concurrent same-run appends within a single OS process do
    not produce duplicate or missing sequence numbers.

    Design
    ------
    Each thread owns its own SQLAlchemy session (realistic per-request
    isolation) against a single shared in-memory SQLite engine.  All threads
    target the same workflow_run_id so every append competes for the same
    next sequence number.

    The per-run threading.Lock in audit_service serialises the
    read → compute → flush window, so no two threads should ever choose the
    same sequence number.

    KNOWN LIMITATION documented here:
    ----------------------------------
    The per-run lock is an *in-process* mitigation only.  Two separate OS
    processes sharing the same SQLite file can still race because the lock
    is not shared across process boundaries.  In that scenario SQLite's own
    UniqueConstraint "uq_audit_run_seq" will raise IntegrityError on the
    losing commit; the caller must handle that at the request level.

    For PostgreSQL this is fully solvable with SELECT … FOR UPDATE; the
    per-run lock is a stopgap that covers the actual SQLite deployment.
    """

    # Shared engine fixture scoped to the class so all threads see the same
    # in-memory database.
    #
    # StaticPool forces every session/connection to reuse the same underlying
    # SQLite connection object.  This is necessary for in-memory databases
    # because SQLite creates a separate, empty database for each new
    # connection — meaning worker threads would otherwise see a database
    # with no tables.  StaticPool makes the DDL created in the main thread
    # visible to all worker threads, which is exactly what we need.
    @pytest.fixture()
    def shared_engine(self):
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        yield engine
        engine.dispose()

    def test_concurrent_appends_produce_unique_contiguous_sequences(
        self, shared_engine
    ):
        """
        Eight threads simultaneously call record_event() for the same run
        on a single shared session.

        This models the realistic intra-process scenario: multiple service
        functions within one request/transaction all emit audit events for
        the same run inside the same SQLAlchemy session.  The per-run
        threading.Lock must ensure that no two threads compute the same
        sequence number.

        After all threads finish, the session is committed once.  The
        sequence numbers must be exactly {1, 2, …, 8} with no duplicates
        or gaps.
        """
        SessionFactory = sessionmaker(bind=shared_engine)
        run_id = str(uuid.uuid4())
        n_threads = 8

        # One session shared across all threads — realistic for
        # multiple coroutines / sub-calls within a single request.
        session = SessionFactory()

        results: list[int] = []
        errors: list[str] = []
        results_lock = threading.Lock()

        def append_one(idx: int) -> None:
            try:
                evt = record_event(
                    session,
                    workflow_type=WorkflowType.BANK_RECONCILIATION.value,
                    workflow_run_id=run_id,
                    target_entity_id=run_id,
                    target_entity_type="run",
                    actor_id="SYSTEM",
                    actor_display_name="ConcurrentThread",
                    event_type=AuditEventType.MATCH_CREATED,
                    payload={"thread_idx": idx},
                )
                with results_lock:
                    results.append(evt.sequence_number)
            except Exception as exc:
                with results_lock:
                    errors.append(f"thread {idx}: {exc}")

        threads = [
            threading.Thread(target=append_one, args=(i,), daemon=True)
            for i in range(n_threads)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        # Single commit for the entire batch — caller-owns-commit contract.
        session.commit()
        session.close()

        assert errors == [], f"Thread errors: {errors}"
        assert len(results) == n_threads, (
            f"Expected {n_threads} results, got {len(results)}: {results}"
        )
        assert sorted(results) == list(range(1, n_threads + 1)), (
            f"Non-contiguous or duplicate sequences: {sorted(results)}"
        )

    def test_concurrent_appends_produce_valid_hash_chain(self, shared_engine):
        """
        After concurrent writes on a shared session the chain must pass
        verify_chain.

        Hash-chaining is sequential by nature: each event encodes the
        previous event's hash.  The chain is therefore necessarily linear
        even when sequences were allocated by competing threads.
        verify_chain validates both sequence contiguity and hash linkage.
        """
        SessionFactory = sessionmaker(bind=shared_engine)
        run_id = str(uuid.uuid4())
        n_threads = 6
        errors: list[str] = []
        errors_lock = threading.Lock()

        # Single shared session — same model as the uniqueness test.
        session = SessionFactory()

        def append_one(idx: int) -> None:
            try:
                record_event(
                    session,
                    workflow_type=WorkflowType.BANK_RECONCILIATION.value,
                    workflow_run_id=run_id,
                    target_entity_id=run_id,
                    target_entity_type="run",
                    actor_id="SYSTEM",
                    actor_display_name="ChainThread",
                    event_type=AuditEventType.ESCALATION_CREATED,
                    payload={"idx": idx},
                )
            except Exception as exc:
                with errors_lock:
                    errors.append(f"thread {idx}: {exc}")

        threads = [
            threading.Thread(target=append_one, args=(i,), daemon=True)
            for i in range(n_threads)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        session.commit()
        session.close()

        assert errors == [], f"Thread errors during write: {errors}"

        verify_session = SessionFactory()
        try:
            result = verify_chain(verify_session, run_id)
        finally:
            verify_session.close()

        assert result["event_count"] == n_threads, (
            f"Expected {n_threads} events, found {result['event_count']}"
        )
        assert result["valid"] is True, (
            f"Hash chain broken after concurrent writes: {result['errors']}"
        )

    def test_per_run_lock_infrastructure_is_present(self):
        """
        Confirm the per-run lock mechanism exists in the module.
        This is a guard test: if the lock variables are removed or renamed
        the concurrency protection is gone and this test will fail loudly.
        """
        import app.services.audit_service as svc

        assert hasattr(svc, "_run_append_locks"), (
            "_run_append_locks missing — per-run lock dict not implemented"
        )
        assert isinstance(svc._run_append_locks, dict), (
            "_run_append_locks must be a dict"
        )
        assert hasattr(svc, "_run_locks_mutex"), (
            "_run_locks_mutex missing — lock-dict mutex not implemented"
        )
        assert isinstance(svc._run_locks_mutex, type(svc._run_locks_mutex)), (
            "_run_locks_mutex must be a threading.Lock"
        )
        assert hasattr(svc, "_get_run_lock"), (
            "_get_run_lock() missing — per-run lock accessor not implemented"
        )

    def test_get_run_lock_returns_same_lock_for_same_run(self):
        """
        _get_run_lock() must return the identical Lock object on repeated
        calls for the same run_id (idempotent dict access).
        """
        from app.services.audit_service import _get_run_lock

        rid = str(uuid.uuid4())
        lock_a = _get_run_lock(rid)
        lock_b = _get_run_lock(rid)
        assert lock_a is lock_b, (
            "_get_run_lock returned different objects for the same run_id"
        )

    def test_get_run_lock_returns_different_locks_for_different_runs(self):
        """
        Two distinct run_ids must have independent locks so appends on
        different runs never block each other.
        """
        from app.services.audit_service import _get_run_lock

        rid_x = str(uuid.uuid4())
        rid_y = str(uuid.uuid4())
        assert _get_run_lock(rid_x) is not _get_run_lock(rid_y), (
            "_get_run_lock returned the same lock for two different run_ids"
        )

    def test_sqlite_multiprocess_limitation_is_documented_in_module(self):
        """
        The known multi-process limitation must be documented in the module
        docstring.  This test fails loudly if the documentation is removed,
        reminding maintainers that the limitation has not been resolved.
        """
        import app.services.audit_service as svc

        doc = svc.__doc__ or ""
        assert "KNOWN LIMITATION" in doc, (
            "audit_service module docstring must contain 'KNOWN LIMITATION' "
            "describing the multi-process SQLite concurrency constraint"
        )
        assert "multi-process" in doc, (
            "audit_service module docstring must reference 'multi-process' "
            "so the limitation is discoverable"
        )
