"""
Bank-reconciliation exception workflow service.

Handles all state transitions for ReconciliationException records and
persists every human action as an immutable ApprovalActionRecord row.

Design constraints
------------------
- No enterprise workflow framework.  State machine is explicit and
  bank-reconciliation-specific.
- Every action call inserts a new ApprovalActionRecord; records are
  never updated.
- Invalid state transitions are rejected with a ValueError.
- Missing reason or actor metadata is rejected before hitting the DB.
- Session management is left to the caller so that the service is
  testable without a real database.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.database import (
    ActionType,
    ApprovalActionRecord,
    ExceptionStatus,
    ReconciliationExceptionRecord,
)
from app.schemas.exceptions import (
    ActionHistoryEntry,
    ApproveRequest,
    ExceptionDetail,
    ExceptionSummary,
    OverrideRequest,
    RejectRequest,
)
from app.services import audit_service as _audit
from app.services.audit_service import AuditEventType, WorkflowType

_WORKFLOW = WorkflowType.BANK_RECONCILIATION.value

# ---------------------------------------------------------------------------
# Valid state transitions
# ---------------------------------------------------------------------------

_ALLOWED_TRANSITIONS: dict[ExceptionStatus, set[ExceptionStatus]] = {
    ExceptionStatus.OPEN: {
        ExceptionStatus.IN_REVIEW,
        ExceptionStatus.APPROVED,
        ExceptionStatus.REJECTED,
        ExceptionStatus.OVERRIDDEN,
    },
    ExceptionStatus.IN_REVIEW: {
        ExceptionStatus.APPROVED,
        ExceptionStatus.REJECTED,
        ExceptionStatus.OVERRIDDEN,
    },
    # Terminal states — no transitions allowed
    ExceptionStatus.APPROVED: set(),
    ExceptionStatus.REJECTED: set(),
    ExceptionStatus.OVERRIDDEN: set(),
}

_ACTION_TO_TARGET_STATUS: dict[ActionType, ExceptionStatus] = {
    ActionType.APPROVE: ExceptionStatus.APPROVED,
    ActionType.REJECT: ExceptionStatus.REJECTED,
    ActionType.OVERRIDE: ExceptionStatus.OVERRIDDEN,
}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _get_exception_or_404(session: Session, exception_id: str) -> ReconciliationExceptionRecord:
    exc = session.get(ReconciliationExceptionRecord, exception_id)
    if exc is None:
        raise KeyError(f"Exception '{exception_id}' not found.")
    return exc


def _validate_actor(actor_id: str, actor_display_name: str, actor_role: str) -> None:
    missing = [
        field
        for field, val in (
            ("actor_id", actor_id),
            ("actor_display_name", actor_display_name),
            ("actor_role", actor_role),
        )
        if not val or not val.strip()
    ]
    if missing:
        raise ValueError(f"Actor metadata missing required fields: {missing}")


def _validate_reason(reason: str, action_label: str) -> None:
    if not reason or not reason.strip():
        raise ValueError(f"{action_label} action requires a non-empty reason.")


def _apply_action(
    session: Session,
    exception_id: str,
    action_type: ActionType,
    actor_id: str,
    actor_display_name: str,
    actor_role: str,
    reason: str,
    payload_json: Optional[str] = None,
) -> ApprovalActionRecord:
    exc = _get_exception_or_404(session, exception_id)

    current_status = ExceptionStatus(exc.status)
    target_status = _ACTION_TO_TARGET_STATUS[action_type]

    if target_status not in _ALLOWED_TRANSITIONS.get(current_status, set()):
        raise ValueError(
            f"Cannot transition exception from '{current_status.value}' "
            f"to '{target_status.value}' via {action_type.value}."
        )

    now = _now()
    action = ApprovalActionRecord(
        id=str(uuid.uuid4()),
        exception_id=exception_id,
        run_id=exc.run_id,
        action_type=action_type.value,
        actor_id=actor_id.strip(),
        actor_display_name=actor_display_name.strip(),
        actor_role=actor_role.strip(),
        reason=reason.strip(),
        payload_json=payload_json,
        created_at=now,
    )
    session.add(action)

    exc.status = target_status.value
    exc.updated_at = now
    if target_status in (
        ExceptionStatus.APPROVED,
        ExceptionStatus.REJECTED,
        ExceptionStatus.OVERRIDDEN,
    ):
        exc.closed_at = now

    session.flush()

    _action_event_map = {
        ActionType.APPROVE: AuditEventType.EXCEPTION_APPROVED,
        ActionType.REJECT: AuditEventType.EXCEPTION_REJECTED,
        ActionType.OVERRIDE: AuditEventType.EXCEPTION_OVERRIDDEN,
    }
    _audit.record_event(
        session,
        workflow_type=_WORKFLOW,
        workflow_run_id=exc.run_id,
        target_entity_id=exception_id,
        target_entity_type="action",
        actor_id=actor_id.strip(),
        actor_display_name=actor_display_name.strip(),
        event_type=_action_event_map[action_type],
        payload={
            "action_id": action.id,
            "action_type": action_type.value,
            "actor_role": actor_role.strip(),
            "reason": reason.strip(),
            "new_status": target_status.value,
        },
    )

    return action


# ---------------------------------------------------------------------------
# Public service API
# ---------------------------------------------------------------------------

def create_exception(
    session: Session,
    *,
    run_id: str,
    transaction_id: str,
    exception_reason: str,
    description: str,
    severity: str = "normal",
    amount: Optional[float] = None,
) -> ReconciliationExceptionRecord:
    """
    Persist a new exception queue entry from a reconciliation escalation.

    Called by ReconciliationEngine after L4 produces escalations that
    require human review.  Each call creates a fresh row; old exception
    rows from previous runs are never touched.
    """
    now = _now()
    exc = ReconciliationExceptionRecord(
        id=str(uuid.uuid4()),
        run_id=run_id,
        transaction_id=transaction_id,
        exception_reason=exception_reason,
        description=description,
        severity=severity,
        amount=amount,
        status=ExceptionStatus.OPEN.value,
        created_at=now,
        updated_at=now,
        closed_at=None,
    )
    session.add(exc)
    session.flush()

    _audit.record_event(
        session,
        workflow_type=_WORKFLOW,
        workflow_run_id=run_id,
        target_entity_id=exc.id,
        target_entity_type="exception",
        actor_id="SYSTEM",
        actor_display_name="ReconciliationEngine",
        event_type=AuditEventType.EXCEPTION_CREATED,
        payload={
            "exception_id": exc.id,
            "transaction_id": transaction_id,
            "exception_reason": exception_reason,
            "severity": severity,
            "amount": amount,
        },
    )

    return exc


def approve_exception(
    session: Session,
    exception_id: str,
    request: ApproveRequest,
) -> ApprovalActionRecord:
    _validate_actor(request.actor_id, request.actor_display_name, request.actor_role)
    _validate_reason(request.reason, "Approve")
    return _apply_action(
        session,
        exception_id=exception_id,
        action_type=ActionType.APPROVE,
        actor_id=request.actor_id,
        actor_display_name=request.actor_display_name,
        actor_role=request.actor_role,
        reason=request.reason,
    )


def reject_exception(
    session: Session,
    exception_id: str,
    request: RejectRequest,
) -> ApprovalActionRecord:
    _validate_actor(request.actor_id, request.actor_display_name, request.actor_role)
    _validate_reason(request.reason, "Reject")
    return _apply_action(
        session,
        exception_id=exception_id,
        action_type=ActionType.REJECT,
        actor_id=request.actor_id,
        actor_display_name=request.actor_display_name,
        actor_role=request.actor_role,
        reason=request.reason,
    )


def override_exception(
    session: Session,
    exception_id: str,
    request: OverrideRequest,
) -> ApprovalActionRecord:
    _validate_actor(request.actor_id, request.actor_display_name, request.actor_role)
    _validate_reason(request.reason, "Override")
    payload_str: Optional[str] = None
    if request.payload is not None:
        payload_str = json.dumps(request.payload)
    return _apply_action(
        session,
        exception_id=exception_id,
        action_type=ActionType.OVERRIDE,
        actor_id=request.actor_id,
        actor_display_name=request.actor_display_name,
        actor_role=request.actor_role,
        reason=request.reason,
        payload_json=payload_str,
    )


def list_exceptions(
    session: Session,
    *,
    run_id: Optional[str] = None,
    status: Optional[str] = None,
) -> list[ExceptionSummary]:
    query = session.query(ReconciliationExceptionRecord)
    if run_id:
        query = query.filter(ReconciliationExceptionRecord.run_id == run_id)
    if status:
        query = query.filter(ReconciliationExceptionRecord.status == status.upper())
    rows = query.order_by(ReconciliationExceptionRecord.created_at.desc()).all()
    return [ExceptionSummary.model_validate(r) for r in rows]


def get_exception(
    session: Session,
    exception_id: str,
) -> ExceptionDetail:
    exc = _get_exception_or_404(session, exception_id)
    history = get_exception_history(session, exception_id)
    detail = ExceptionDetail.model_validate(exc)
    detail.history = history
    return detail


def get_exception_history(
    session: Session,
    exception_id: str,
) -> list[ActionHistoryEntry]:
    _get_exception_or_404(session, exception_id)
    rows = (
        session.query(ApprovalActionRecord)
        .filter(ApprovalActionRecord.exception_id == exception_id)
        .order_by(ApprovalActionRecord.created_at.asc())
        .all()
    )
    return [ActionHistoryEntry.model_validate(r) for r in rows]
