"""
API request/response contracts for the bank-reconciliation exception
approval / rejection / override workflow.

These schemas intentionally mirror the structure of
ReconciliationExceptionRecord and ApprovalActionRecord in
app/models/database.py but are independent Pydantic models so that
the HTTP layer is not coupled to the ORM layer.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel, field_serializer, model_validator


# ---------------------------------------------------------------------------
# Shared actor block — required on every action
# ---------------------------------------------------------------------------

class ActorBlock(BaseModel):
    actor_id: str
    actor_display_name: str
    actor_role: str


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------

class ApproveRequest(ActorBlock):
    reason: str


class RejectRequest(ActorBlock):
    reason: str


class OverrideRequest(ActorBlock):
    reason: str
    payload: Optional[dict[str, Any]] = None

    @model_validator(mode="after")
    def reason_required(self) -> "OverrideRequest":
        if not self.reason or not self.reason.strip():
            raise ValueError("Override actions require a non-empty reason.")
        return self


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------

class ActionHistoryEntry(BaseModel):
    id: str
    exception_id: str
    run_id: str
    action_type: str
    actor_id: str
    actor_display_name: str
    actor_role: str
    reason: str
    payload_json: Optional[str]
    created_at: datetime

    model_config = {"from_attributes": True}


class ExceptionSummary(BaseModel):
    id: str
    run_id: str
    transaction_id: str
    exception_reason: str
    severity: str
    # Decimal to match the Numeric ORM column; no silent float coercion.
    amount: Optional[Decimal]
    status: str
    created_at: datetime
    updated_at: datetime
    closed_at: Optional[datetime]

    @field_serializer("amount")
    def _serialize_amount(self, v: Optional[Decimal]) -> Optional[float]:
        return float(v) if v is not None else None

    model_config = {"from_attributes": True}


class ExceptionDetail(ExceptionSummary):
    description: str
    history: list[ActionHistoryEntry] = []

    model_config = {"from_attributes": True}
