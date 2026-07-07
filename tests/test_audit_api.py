"""
Tests for the audit event API endpoints exposed through the bank reconciliation router.

Endpoint surface under test
----------------------------
GET /api/agents/bank-reconciliation/runs/{run_id}/events
GET /api/agents/bank-reconciliation/exceptions/{exception_id}/events
GET /api/agents/bank-reconciliation/runs/{run_id}/events/verify

All tests use an in-memory SQLite database injected via FastAPI dependency
override so no external DB or file system is required.

Coverage
--------
1. run events endpoint returns persisted events after events are seeded
2. exception events endpoint returns events after exception creation/action
3. verify endpoint returns is_valid=true for a clean chain
4. verify endpoint behaviour for a run with no events (unknown run_id)
5. response schemas are stable and fully JSON-serialisable
6. existing bank-reconciliation routes are not broken by the new endpoints
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.models.database import Base
from app.agents.bank_reconciliation.router import get_db
from app.services import audit_service as _audit
from app.services.audit_service import AuditEventType, WorkflowType
from app.services import exception_workflow as _wf
from app.schemas.exceptions import ApproveRequest, RejectRequest, OverrideRequest


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def db_session():
    """
    Fresh in-memory SQLite session, isolated per test.

    StaticPool is mandatory here: the default SingletonThreadPool gives each
    OS thread its own connection (and therefore its own empty in-memory DB).
    FastAPI's TestClient runs route handlers in a worker thread, so without
    StaticPool the handler would see a different, empty database.
    StaticPool forces all engine.connect() calls — from any thread — to reuse
    the same underlying DBAPI connection, so tables and data seeded in the
    test thread are visible inside the HTTP handler thread.
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture
def client(db_session):
    """
    TestClient with the get_db dependency overridden to use the per-test
    in-memory session.  Dependency override is cleared after each test.
    """
    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _new_run_id() -> str:
    return str(uuid.uuid4())


def _seed_run_events(db_session, run_id: str, count: int = 3) -> None:
    """Append `count` audit events for the given run and commit."""
    event_types = [
        AuditEventType.RUN_CREATED,
        AuditEventType.MATCH_CREATED,
        AuditEventType.FUZZY_MATCH_CREATED,
        AuditEventType.ESCALATION_CREATED,
        AuditEventType.RUN_COMPLETED,
    ]
    for i in range(count):
        _audit.record_event(
            db_session,
            workflow_type=WorkflowType.BANK_RECONCILIATION.value,
            workflow_run_id=run_id,
            target_entity_id=run_id,
            target_entity_type="run",
            actor_id="SYSTEM",
            actor_display_name="TestEngine",
            event_type=event_types[i % len(event_types)].value,
            payload={"step": i},
        )
    db_session.commit()


# ---------------------------------------------------------------------------
# 1. GET /runs/{run_id}/events
# ---------------------------------------------------------------------------

class TestRunEventsEndpoint:
    def test_returns_persisted_events_for_known_run(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=4)

        resp = client.get(f"/api/agents/bank-reconciliation/runs/{run_id}/events")

        assert resp.status_code == 200
        data = resp.json()
        assert data["run_id"] == run_id
        assert data["event_count"] == 4
        assert len(data["events"]) == 4

    def test_returns_empty_list_for_unknown_run(self, client):
        run_id = _new_run_id()
        resp = client.get(f"/api/agents/bank-reconciliation/runs/{run_id}/events")

        assert resp.status_code == 200
        data = resp.json()
        assert data["run_id"] == run_id
        assert data["event_count"] == 0
        assert data["events"] == []

    def test_events_ordered_by_sequence_number_ascending(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=6)

        resp = client.get(f"/api/agents/bank-reconciliation/runs/{run_id}/events")
        events = resp.json()["events"]

        seqs = [e["sequence_number"] for e in events]
        assert seqs == sorted(seqs), "Events are not in ascending sequence order"
        assert seqs[0] == 1, "First event must have sequence_number 1"

    def test_event_entry_exposes_all_required_fields(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=1)

        resp = client.get(f"/api/agents/bank-reconciliation/runs/{run_id}/events")
        event = resp.json()["events"][0]

        required_fields = {
            "event_id",
            "workflow_type",
            "workflow_run_id",
            "sequence_number",
            "target_entity_type",
            "target_entity_id",
            "actor_id",
            "actor_display_name",
            "event_type",
            "timestamp",
            "payload_json",
            "previous_event_id",
            "previous_hash",
            "event_hash",
        }
        missing = required_fields - event.keys()
        assert not missing, f"Event entry missing fields: {missing}"

    def test_genesis_event_has_null_previous_event_id(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=3)

        resp = client.get(f"/api/agents/bank-reconciliation/runs/{run_id}/events")
        first_event = resp.json()["events"][0]

        assert first_event["previous_event_id"] is None

    def test_subsequent_events_link_previous_event_id(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=3)

        resp = client.get(f"/api/agents/bank-reconciliation/runs/{run_id}/events")
        events = resp.json()["events"]

        assert events[1]["previous_event_id"] == events[0]["event_id"]
        assert events[2]["previous_event_id"] == events[1]["event_id"]

    def test_run_events_isolated_to_that_run(self, client, db_session):
        run_a = _new_run_id()
        run_b = _new_run_id()
        _seed_run_events(db_session, run_a, count=3)
        _seed_run_events(db_session, run_b, count=5)

        resp_a = client.get(f"/api/agents/bank-reconciliation/runs/{run_a}/events")
        resp_b = client.get(f"/api/agents/bank-reconciliation/runs/{run_b}/events")

        assert resp_a.json()["event_count"] == 3
        assert resp_b.json()["event_count"] == 5


# ---------------------------------------------------------------------------
# 2. GET /exceptions/{exception_id}/events
# ---------------------------------------------------------------------------

class TestExceptionEventsEndpoint:
    def test_returns_created_event_after_exception_creation(self, client, db_session):
        run_id = _new_run_id()
        exc = _wf.create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="AMOUNT_DISCREPANCY",
            description="Test discrepancy",
            amount=100.0,
        )
        db_session.commit()

        resp = client.get(
            f"/api/agents/bank-reconciliation/exceptions/{exc.id}/events"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["entity_id"] == exc.id
        assert data["event_count"] >= 1
        event_types = [e["event_type"] for e in data["events"]]
        assert "EXCEPTION_CREATED" in event_types

    def test_returns_approve_event_after_approve_action(self, client, db_session):
        run_id = _new_run_id()
        exc = _wf.create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="UNMATCHED_BANK_TRANSACTION",
            description="No match found",
        )
        _wf.approve_exception(
            db_session,
            exc.id,
            ApproveRequest(
                actor_id="user-001",
                actor_display_name="Alice",
                actor_role="reviewer",
                reason="Verified manually",
            ),
        )
        db_session.commit()

        resp = client.get(
            f"/api/agents/bank-reconciliation/exceptions/{exc.id}/events"
        )

        event_types = [e["event_type"] for e in resp.json()["events"]]
        assert "EXCEPTION_APPROVED" in event_types

    def test_returns_reject_event_after_reject_action(self, client, db_session):
        run_id = _new_run_id()
        exc = _wf.create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="SUSPICIOUS_TRANSACTION",
            description="Flagged for fraud",
        )
        _wf.reject_exception(
            db_session,
            exc.id,
            RejectRequest(
                actor_id="user-002",
                actor_display_name="Bob",
                actor_role="senior_reviewer",
                reason="Confirmed fraud",
            ),
        )
        db_session.commit()

        resp = client.get(
            f"/api/agents/bank-reconciliation/exceptions/{exc.id}/events"
        )

        event_types = [e["event_type"] for e in resp.json()["events"]]
        assert "EXCEPTION_REJECTED" in event_types

    def test_returns_override_event_after_override_action(self, client, db_session):
        run_id = _new_run_id()
        exc = _wf.create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="AMOUNT_DISCREPANCY",
            description="Rounding difference",
        )
        _wf.override_exception(
            db_session,
            exc.id,
            OverrideRequest(
                actor_id="user-003",
                actor_display_name="Carol",
                actor_role="finance_manager",
                reason="Approved — rounding within tolerance",
                payload={"corrected_amount": 1000.00},
            ),
        )
        db_session.commit()

        resp = client.get(
            f"/api/agents/bank-reconciliation/exceptions/{exc.id}/events"
        )

        event_types = [e["event_type"] for e in resp.json()["events"]]
        assert "EXCEPTION_OVERRIDDEN" in event_types

    def test_returns_empty_list_for_unknown_entity(self, client):
        unknown_id = str(uuid.uuid4())
        resp = client.get(
            f"/api/agents/bank-reconciliation/exceptions/{unknown_id}/events"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["entity_id"] == unknown_id
        assert data["event_count"] == 0
        assert data["events"] == []

    def test_entity_events_scoped_to_that_entity(self, client, db_session):
        run_id = _new_run_id()
        exc_a = _wf.create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="AMOUNT_DISCREPANCY",
            description="Exception A",
        )
        exc_b = _wf.create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="UNMATCHED_BANK_TRANSACTION",
            description="Exception B",
        )
        db_session.commit()

        resp_a = client.get(
            f"/api/agents/bank-reconciliation/exceptions/{exc_a.id}/events"
        )
        resp_b = client.get(
            f"/api/agents/bank-reconciliation/exceptions/{exc_b.id}/events"
        )

        # Each endpoint returns only its own entity's events
        for e in resp_a.json()["events"]:
            assert e["target_entity_id"] == exc_a.id
        for e in resp_b.json()["events"]:
            assert e["target_entity_id"] == exc_b.id


# ---------------------------------------------------------------------------
# 3. GET /runs/{run_id}/events/verify
# ---------------------------------------------------------------------------

class TestVerifyEndpoint:
    def test_returns_valid_for_clean_chain(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=5)

        resp = client.get(
            f"/api/agents/bank-reconciliation/runs/{run_id}/events/verify"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["run_id"] == run_id
        assert data["is_valid"] is True
        assert data["event_count"] == 5
        assert data["first_broken_sequence"] is None
        assert data["errors"] == []

    def test_returns_valid_for_run_with_no_events(self, client):
        """An unknown run_id has zero events — verify must still return is_valid=True."""
        run_id = _new_run_id()

        resp = client.get(
            f"/api/agents/bank-reconciliation/runs/{run_id}/events/verify"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["run_id"] == run_id
        assert data["is_valid"] is True
        assert data["event_count"] == 0
        assert data["first_broken_sequence"] is None
        assert data["errors"] == []

    def test_response_contains_run_id_matching_path_param(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=2)

        resp = client.get(
            f"/api/agents/bank-reconciliation/runs/{run_id}/events/verify"
        )

        assert resp.json()["run_id"] == run_id

    def test_verify_chain_valid_after_exception_workflow_events(
        self, client, db_session
    ):
        """Hash chain must stay valid through create → approve lifecycle."""
        run_id = _new_run_id()
        exc = _wf.create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="AMOUNT_DISCREPANCY",
            description="Chain integrity test",
        )
        _wf.approve_exception(
            db_session,
            exc.id,
            ApproveRequest(
                actor_id="u1",
                actor_display_name="Dave",
                actor_role="reviewer",
                reason="OK",
            ),
        )
        db_session.commit()

        resp = client.get(
            f"/api/agents/bank-reconciliation/runs/{run_id}/events/verify"
        )

        data = resp.json()
        assert data["is_valid"] is True, f"Chain broken: {data['errors']}"
        assert data["event_count"] == 2

    def test_verify_detects_tampered_event_payload(self, client, db_session):
        """
        When an event's payload_json is mutated directly in the DB (bypassing
        the service layer), verify must return is_valid=False.
        """
        from app.models.database import AuditEventRecord

        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=3)

        # Tamper: mutate seq-2 payload without recomputing hash
        row = (
            db_session.query(AuditEventRecord)
            .filter_by(workflow_run_id=run_id, sequence_number=2)
            .one()
        )
        row.payload_json = json.dumps({"tampered": True})
        db_session.commit()

        resp = client.get(
            f"/api/agents/bank-reconciliation/runs/{run_id}/events/verify"
        )

        data = resp.json()
        assert data["is_valid"] is False
        assert data["first_broken_sequence"] == 2
        assert len(data["errors"]) > 0


# ---------------------------------------------------------------------------
# 4. Schema stability — JSON serialisation round-trips
# ---------------------------------------------------------------------------

class TestSchemaStability:
    def test_audit_event_list_response_round_trips(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=3)

        resp = client.get(f"/api/agents/bank-reconciliation/runs/{run_id}/events")
        assert resp.status_code == 200

        raw = resp.json()
        re_encoded = json.dumps(raw)
        re_decoded = json.loads(re_encoded)

        assert re_decoded["event_count"] == 3
        assert len(re_decoded["events"]) == 3

    def test_chain_verification_response_round_trips(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=2)

        resp = client.get(
            f"/api/agents/bank-reconciliation/runs/{run_id}/events/verify"
        )
        assert resp.status_code == 200

        raw = resp.json()
        re_encoded = json.dumps(raw)
        re_decoded = json.loads(re_encoded)

        assert re_decoded["is_valid"] is True
        assert re_decoded["event_count"] == 2
        assert re_decoded["first_broken_sequence"] is None

    def test_exception_events_response_round_trips(self, client, db_session):
        run_id = _new_run_id()
        exc = _wf.create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="AMOUNT_DISCREPANCY",
            description="Schema stability test",
        )
        db_session.commit()

        resp = client.get(
            f"/api/agents/bank-reconciliation/exceptions/{exc.id}/events"
        )
        assert resp.status_code == 200

        raw = resp.json()
        re_encoded = json.dumps(raw)
        re_decoded = json.loads(re_encoded)

        assert re_decoded["entity_id"] == exc.id
        assert re_decoded["event_count"] >= 1

    def test_event_hash_fields_are_64_hex_strings(self, client, db_session):
        run_id = _new_run_id()
        _seed_run_events(db_session, run_id, count=2)

        resp = client.get(f"/api/agents/bank-reconciliation/runs/{run_id}/events")
        for event in resp.json()["events"]:
            assert len(event["event_hash"]) == 64
            assert len(event["previous_hash"]) == 64


# ---------------------------------------------------------------------------
# 5. Existing routes remain unbroken
# ---------------------------------------------------------------------------

class TestExistingRoutesUnbroken:
    def test_bank_reconciliation_overview(self, client):
        resp = client.get("/api/agents/bank-reconciliation")
        assert resp.status_code == 200
        data = resp.json()
        assert "agent" in data
        assert data["ready"] is True

    def test_bank_reconciliation_status(self, client):
        resp = client.get("/api/agents/bank-reconciliation/status")
        assert resp.status_code == 200
        assert resp.json()["ready"] is True

    def test_list_exceptions_endpoint(self, client):
        resp = client.get("/api/agents/bank-reconciliation/exceptions")
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    def test_get_unknown_exception_returns_404(self, client):
        resp = client.get(
            f"/api/agents/bank-reconciliation/exceptions/{uuid.uuid4()}"
        )
        assert resp.status_code == 404

    def test_agents_registry(self, client):
        resp = client.get("/api/agents")
        assert resp.status_code == 200
        assert "agents" in resp.json()

    def test_api_status(self, client):
        resp = client.get("/api/status")
        assert resp.status_code == 200
        assert resp.json()["status"] == "operational"

    def test_health_endpoint(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "healthy"
