"""
API response schemas for tamper-evident audit event retrieval.

These schemas are intentionally independent of the ORM layer so that the HTTP
surface is not coupled to internal database models.  Every field maps 1-to-1 to
AuditEventRecord columns in database.py; raw ORM objects are never returned
directly.

Schema inventory
----------------
AuditEventEntry          — single audit event, safe for external serialisation
AuditEventListResponse   — list of events with lightweight metadata envelope
ChainVerificationResponse — result of a per-run hash-chain integrity check
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class AuditEventEntry(BaseModel):
    """
    Single tamper-evident audit event.

    All hash fields (previous_hash, event_hash) are returned as 64-hex strings
    so that callers can independently recompute and verify chain integrity.
    """

    event_id: str
    workflow_type: str
    workflow_run_id: str
    sequence_number: int
    target_entity_type: str
    target_entity_id: str
    actor_id: str
    actor_display_name: str
    event_type: str
    timestamp: datetime
    payload_json: str
    previous_event_id: Optional[str]
    previous_hash: str
    event_hash: str

    model_config = {"from_attributes": True}


class AuditEventListResponse(BaseModel):
    """
    Envelope returned by event-list endpoints.

    Exactly one of run_id / entity_id will be populated depending on which
    retrieval axis was used.
    """

    run_id: Optional[str] = None
    entity_id: Optional[str] = None
    event_count: int
    events: List[AuditEventEntry]


class ChainVerificationResponse(BaseModel):
    """
    Result of a SHA-256 hash-chain integrity verification for a single run.

    is_valid is True when every event's stored event_hash matches the value
    recomputed from its canonical fields, every previous_hash link is correct,
    and sequence numbers are contiguous starting at 1.

    When is_valid is False, first_broken_sequence points to the lowest
    sequence_number where a discrepancy was detected, and errors contains
    human-readable descriptions of each problem found.
    """

    run_id: str
    is_valid: bool
    event_count: int
    first_broken_sequence: Optional[int]
    errors: List[str]
