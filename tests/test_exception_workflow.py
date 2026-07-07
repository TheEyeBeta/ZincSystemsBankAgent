"""
Tests for the bank-reconciliation exception approval / rejection / override workflow.

Covers all 10 mandatory test cases plus a regression guard for legacy
reconciliation behaviour.

All tests use an in-memory SQLite database so no external DB is needed.
"""

from __future__ import annotations

import os
import tempfile
import uuid
from datetime import datetime, timezone, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.database import (
    ActionType, ApprovalActionRecord, Base, ExceptionStatus,
    ReconciliationExceptionRecord,
)
from app.schemas.exceptions import ApproveRequest, OverrideRequest, RejectRequest
from app.services import exception_workflow as wf
from app.services.reconciliation_engine import ReconciliationEngine

TEST_DATA_DIR = os.path.join(os.path.dirname(__file__), "test_data")


# ---------------------------------------------------------------------------
# SQLite session fixture
# ---------------------------------------------------------------------------

@pytest.fixture()
def db_session():
    """
    Provide a fresh in-memory SQLite session for each test.

    Tables are created before the test and the session is closed after.
    """
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_exception(session, *, run_id="run-001", transaction_id="txn-001",
                    reason="UNMATCHED_BANK_TRANSACTION",
                    description="Test exception", severity="normal", amount=100.0):
    exc = wf.create_exception(
        session,
        run_id=run_id,
        transaction_id=transaction_id,
        exception_reason=reason,
        description=description,
        severity=severity,
        amount=amount,
    )
    session.commit()
    return exc


def _bank(scenario: str) -> str:
    return os.path.join(TEST_DATA_DIR, f"{scenario}_bank.csv")


def _ledger(scenario: str) -> str:
    return os.path.join(TEST_DATA_DIR, f"{scenario}_ledger.csv")


# ---------------------------------------------------------------------------
# 1. Exception queue entry creation from reconciliation outcomes
# ---------------------------------------------------------------------------

class TestExceptionCreationFromReconciliation:
    def test_escalations_create_exception_rows(self, db_session):
        """
        Running the engine against a scenario that produces escalations should
        create persisted exception rows when a db_session is supplied.
        """
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t02"), _ledger("t02"), tmp, db_session=db_session
            )
        # t02 has ≥5 unmatched bank transactions → ≥5 escalations → ≥5 exceptions
        assert result.success is True
        assert len(result.exception_ids) >= 5

        # Verify the rows are actually in the DB
        for exc_id in result.exception_ids:
            row = db_session.query(__import__("app.models.database", fromlist=["ReconciliationExceptionRecord"]).ReconciliationExceptionRecord).get(exc_id)
            assert row is not None
            assert row.status == ExceptionStatus.OPEN.value
            assert row.run_id == result.run.run_id

    def test_no_exceptions_when_no_escalations(self, db_session):
        """
        A clean run with no escalations should produce zero exception rows.
        """
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t01"), _ledger("t01"), tmp, db_session=db_session
            )
        assert result.success is True
        assert result.exception_ids == []

    def test_run_without_session_still_works(self):
        """
        Passing no db_session must not break existing reconciliation behaviour.
        """
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(_bank("t01"), _ledger("t01"), tmp)
        assert result.success is True
        assert result.exception_ids == []


# ---------------------------------------------------------------------------
# 1b. Exception persistence on failure paths
# ---------------------------------------------------------------------------

class TestFailurePathExceptionPersistence:
    def test_ingestion_failure_persists_exception_row(self, db_session):
        """
        When ingestion fails and a db_session is supplied, exactly one
        INGESTION_FAILURE exception row must be written to the DB.
        """
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t07"), _ledger("t07"), tmp, db_session=db_session
            )

        assert result.success is False
        assert result.run.status == "FAILED"
        assert len(result.exception_ids) == 1

        row = db_session.get(ReconciliationExceptionRecord, result.exception_ids[0])
        assert row is not None
        assert row.status == ExceptionStatus.OPEN.value
        assert row.exception_reason == "INGESTION_FAILURE"
        assert row.run_id == result.run.run_id

    def test_ingestion_failure_without_session_no_exception_rows(self):
        """
        Ingestion failure without a db_session must not crash and must
        leave exception_ids empty (no DB writes attempted).
        """
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(_bank("t07"), _ledger("t07"), tmp)

        assert result.success is False
        assert result.exception_ids == []

    def test_normalisation_failure_persists_exception_row(self, db_session, monkeypatch):
        """
        When normalisation raises NormalisationError and a db_session is
        supplied, exactly one NORMALISATION_FAILURE exception row must be
        written to the DB.
        """
        from app.layers.l2_normalisation import NormalisationError

        def _raise(*_args, **_kwargs):
            raise NormalisationError("injected normalisation error")

        monkeypatch.setattr(
            "app.layers.l2_normalisation.NormalisationLayer.normalise_bank_transactions",
            _raise,
        )

        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t01"), _ledger("t01"), tmp, db_session=db_session
            )

        assert result.success is False
        assert result.run.status == "FAILED"
        assert len(result.exception_ids) == 1

        row = db_session.get(ReconciliationExceptionRecord, result.exception_ids[0])
        assert row is not None
        assert row.status == ExceptionStatus.OPEN.value
        assert row.exception_reason == "NORMALISATION_FAILURE"
        assert row.run_id == result.run.run_id

    def test_normalisation_failure_without_session_no_exception_rows(self, monkeypatch):
        """
        Normalisation failure without a db_session must not crash and must
        leave exception_ids empty.
        """
        from app.layers.l2_normalisation import NormalisationError

        def _raise(*_args, **_kwargs):
            raise NormalisationError("injected normalisation error")

        monkeypatch.setattr(
            "app.layers.l2_normalisation.NormalisationLayer.normalise_bank_transactions",
            _raise,
        )

        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(_bank("t01"), _ledger("t01"), tmp)

        assert result.success is False
        assert result.exception_ids == []


# ---------------------------------------------------------------------------
# 2. Approve success
# ---------------------------------------------------------------------------

class TestApproveException:
    def test_approve_sets_status_approved(self, db_session):
        exc = _make_exception(db_session)
        req = ApproveRequest(
            actor_id="user-1",
            actor_display_name="Alice",
            actor_role="accountant",
            reason="Verified manually against source docs.",
        )
        action = wf.approve_exception(db_session, exc.id, req)
        db_session.commit()

        db_session.refresh(exc)
        assert exc.status == ExceptionStatus.APPROVED.value
        assert exc.closed_at is not None

    def test_approve_returns_action_record(self, db_session):
        exc = _make_exception(db_session)
        req = ApproveRequest(
            actor_id="user-1",
            actor_display_name="Alice",
            actor_role="accountant",
            reason="All good.",
        )
        from app.models.database import ActionType
        action = wf.approve_exception(db_session, exc.id, req)
        db_session.commit()

        assert action.action_type == ActionType.APPROVE.value
        assert action.actor_id == "user-1"
        assert action.exception_id == exc.id


# ---------------------------------------------------------------------------
# 3. Reject success
# ---------------------------------------------------------------------------

class TestRejectException:
    def test_reject_sets_status_rejected(self, db_session):
        exc = _make_exception(db_session)
        req = RejectRequest(
            actor_id="user-2",
            actor_display_name="Bob",
            actor_role="manager",
            reason="Transaction not recognised — investigate further.",
        )
        wf.reject_exception(db_session, exc.id, req)
        db_session.commit()

        db_session.refresh(exc)
        assert exc.status == ExceptionStatus.REJECTED.value
        assert exc.closed_at is not None


# ---------------------------------------------------------------------------
# 4. Override success with reason
# ---------------------------------------------------------------------------

class TestOverrideException:
    def test_override_sets_status_overridden(self, db_session):
        exc = _make_exception(db_session)
        req = OverrideRequest(
            actor_id="user-3",
            actor_display_name="Carol",
            actor_role="senior_accountant",
            reason="Manual match confirmed — timing difference due to bank holiday.",
            payload={"manual_match_id": "ledger-txn-42", "notes": "Confirmed with client"},
        )
        action = wf.override_exception(db_session, exc.id, req)
        db_session.commit()

        db_session.refresh(exc)
        assert exc.status == ExceptionStatus.OVERRIDDEN.value
        assert exc.closed_at is not None
        import json
        payload = json.loads(action.payload_json)
        assert payload["manual_match_id"] == "ledger-txn-42"


# ---------------------------------------------------------------------------
# 5. Override failure when reason missing
# ---------------------------------------------------------------------------

class TestOverrideRequiresReason:
    def test_override_raises_when_reason_blank(self, db_session):
        exc = _make_exception(db_session)
        with pytest.raises(ValueError, match="reason"):
            req = OverrideRequest(
                actor_id="user-3",
                actor_display_name="Carol",
                actor_role="senior_accountant",
                reason="   ",   # whitespace only
            )
            wf.override_exception(db_session, exc.id, req)

    def test_override_schema_validation_rejects_empty_reason(self):
        from pydantic import ValidationError
        with pytest.raises((ValueError, ValidationError)):
            OverrideRequest(
                actor_id="u",
                actor_display_name="U",
                actor_role="r",
                reason="",
            )


# ---------------------------------------------------------------------------
# 6. Missing actor metadata rejected
# ---------------------------------------------------------------------------

class TestActorMetadataValidation:
    @pytest.mark.parametrize("field,value", [
        ("actor_id", ""),
        ("actor_display_name", "   "),
        ("actor_role", ""),
    ])
    def test_blank_actor_field_rejected(self, db_session, field, value):
        exc = _make_exception(db_session)
        kwargs = dict(actor_id="u1", actor_display_name="User", actor_role="role", reason="OK")
        kwargs[field] = value
        req = ApproveRequest(**kwargs)
        with pytest.raises(ValueError, match="Actor metadata"):
            wf.approve_exception(db_session, exc.id, req)


# ---------------------------------------------------------------------------
# 7. Invalid exception ID rejected
# ---------------------------------------------------------------------------

class TestInvalidExceptionId:
    def test_approve_unknown_id_raises_key_error(self, db_session):
        req = ApproveRequest(
            actor_id="u1", actor_display_name="U", actor_role="r", reason="OK"
        )
        with pytest.raises(KeyError):
            wf.approve_exception(db_session, "does-not-exist", req)

    def test_get_exception_unknown_id_raises_key_error(self, db_session):
        with pytest.raises(KeyError):
            wf.get_exception(db_session, "does-not-exist")

    def test_history_unknown_id_raises_key_error(self, db_session):
        with pytest.raises(KeyError):
            wf.get_exception_history(db_session, "does-not-exist")


# ---------------------------------------------------------------------------
# 8. Invalid state transition rejected
# ---------------------------------------------------------------------------

class TestInvalidStateTransition:
    def test_cannot_approve_already_approved_exception(self, db_session):
        exc = _make_exception(db_session)
        req = ApproveRequest(
            actor_id="u1", actor_display_name="U", actor_role="r", reason="First approval"
        )
        wf.approve_exception(db_session, exc.id, req)
        db_session.commit()

        # Second approval on an already-APPROVED exception must fail
        with pytest.raises(ValueError, match="Cannot transition"):
            wf.approve_exception(db_session, exc.id, req)

    def test_cannot_reject_overridden_exception(self, db_session):
        exc = _make_exception(db_session)
        req_override = OverrideRequest(
            actor_id="u1", actor_display_name="U", actor_role="r",
            reason="Override reason"
        )
        wf.override_exception(db_session, exc.id, req_override)
        db_session.commit()

        req_reject = RejectRequest(
            actor_id="u1", actor_display_name="U", actor_role="r", reason="Try to reject"
        )
        with pytest.raises(ValueError, match="Cannot transition"):
            wf.reject_exception(db_session, exc.id, req_reject)

    def test_cannot_approve_rejected_exception(self, db_session):
        exc = _make_exception(db_session)
        req_reject = RejectRequest(
            actor_id="u1", actor_display_name="U", actor_role="r", reason="Reject"
        )
        wf.reject_exception(db_session, exc.id, req_reject)
        db_session.commit()

        req_approve = ApproveRequest(
            actor_id="u2", actor_display_name="V", actor_role="r", reason="Approve anyway"
        )
        with pytest.raises(ValueError, match="Cannot transition"):
            wf.approve_exception(db_session, exc.id, req_approve)


# ---------------------------------------------------------------------------
# 9. History retrieval
# ---------------------------------------------------------------------------

class TestHistoryRetrieval:
    def test_single_action_in_history(self, db_session):
        exc = _make_exception(db_session)
        req = ApproveRequest(
            actor_id="u1", actor_display_name="Alice", actor_role="accountant",
            reason="Checked."
        )
        wf.approve_exception(db_session, exc.id, req)
        db_session.commit()

        history = wf.get_exception_history(db_session, exc.id)
        assert len(history) == 1
        assert history[0].actor_id == "u1"
        assert history[0].action_type == "APPROVE"

    def test_history_entries_isolated_per_exception(self, db_session):
        """History entries for one exception must not appear in another's history."""
        exc = _make_exception(db_session)
        exc2 = _make_exception(db_session, transaction_id="txn-002")
        req2_exc = _make_exception(db_session, transaction_id="txn-003")

        wf.approve_exception(
            db_session, exc.id,
            ApproveRequest(actor_id="u1", actor_display_name="Alice", actor_role="r", reason="Step 1"),
        )
        wf.reject_exception(
            db_session, req2_exc.id,
            RejectRequest(actor_id="u2", actor_display_name="Bob", actor_role="r", reason="Step 2"),
        )
        db_session.commit()

        h1 = wf.get_exception_history(db_session, exc.id)
        h2 = wf.get_exception_history(db_session, req2_exc.id)
        assert len(h1) == 1
        assert len(h2) == 1
        assert h1[0].exception_id == exc.id
        assert h2[0].exception_id == req2_exc.id

    def test_history_ordered_chronologically(self, db_session):
        """
        History rows must be returned in ascending created_at order.

        Two ApprovalActionRecord rows are inserted directly with known
        timestamps so we can assert ordering without fighting the state
        machine (which correctly prevents two terminal actions on the
        same exception via the public API).
        """
        exc = _make_exception(db_session)

        now = datetime.now(timezone.utc)
        earlier = now - timedelta(seconds=5)

        action_first = ApprovalActionRecord(
            id=str(uuid.uuid4()),
            exception_id=exc.id,
            run_id=exc.run_id,
            action_type=ActionType.APPROVE.value,
            actor_id="u1",
            actor_display_name="Alice",
            actor_role="accountant",
            reason="First action",
            payload_json=None,
            created_at=earlier,
        )
        action_second = ApprovalActionRecord(
            id=str(uuid.uuid4()),
            exception_id=exc.id,
            run_id=exc.run_id,
            action_type=ActionType.REJECT.value,
            actor_id="u2",
            actor_display_name="Bob",
            actor_role="manager",
            reason="Second action",
            payload_json=None,
            created_at=now,
        )
        # Insert second row before first to confirm ordering is by timestamp, not insertion order
        db_session.add(action_second)
        db_session.add(action_first)
        db_session.commit()

        # Mark exception as approved so get_exception_history doesn't trip over status
        exc.status = ExceptionStatus.APPROVED.value
        db_session.commit()

        history = wf.get_exception_history(db_session, exc.id)
        assert len(history) == 2
        assert history[0].created_at <= history[1].created_at, (
            "History must be ordered by created_at ascending"
        )
        assert history[0].reason == "First action"
        assert history[1].reason == "Second action"

    def test_list_exceptions_filtered_by_run(self, db_session):
        _make_exception(db_session, run_id="run-A", transaction_id="txn-A1")
        _make_exception(db_session, run_id="run-A", transaction_id="txn-A2")
        _make_exception(db_session, run_id="run-B", transaction_id="txn-B1")
        db_session.commit()

        run_a_list = wf.list_exceptions(db_session, run_id="run-A")
        run_b_list = wf.list_exceptions(db_session, run_id="run-B")
        assert len(run_a_list) == 2
        assert len(run_b_list) == 1

    def test_list_exceptions_filtered_by_status(self, db_session):
        exc1 = _make_exception(db_session, transaction_id="txn-1")
        exc2 = _make_exception(db_session, transaction_id="txn-2")

        req = ApproveRequest(
            actor_id="u1", actor_display_name="U", actor_role="r", reason="OK"
        )
        wf.approve_exception(db_session, exc1.id, req)
        db_session.commit()

        open_list = wf.list_exceptions(db_session, status="OPEN")
        approved_list = wf.list_exceptions(db_session, status="APPROVED")
        assert any(e.id == exc2.id for e in open_list)
        assert any(e.id == exc1.id for e in approved_list)

    def test_get_exception_detail_includes_history(self, db_session):
        exc = _make_exception(db_session)
        req = ApproveRequest(
            actor_id="u1", actor_display_name="Alice", actor_role="r", reason="Good"
        )
        wf.approve_exception(db_session, exc.id, req)
        db_session.commit()

        detail = wf.get_exception(db_session, exc.id)
        assert detail.id == exc.id
        assert len(detail.history) == 1
        assert detail.description == "Test exception"


# ---------------------------------------------------------------------------
# 10. Legacy reconciliation behavior regression guard
# ---------------------------------------------------------------------------

class TestLegacyReconciliationBehaviorIntact:
    """
    Verifies that the existing one-to-one reconciliation tests are not
    broken by the exception workflow additions.
    """

    def test_t01_perfect_match_unchanged(self):
        """t01 clean run: no escalations, no exception_ids, success."""
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(_bank("t01"), _ledger("t01"), tmp)
        assert result.success is True
        assert result.run.status == "COMPLETED"
        assert result.run.matched == 20
        assert result.run.escalated == 0
        assert result.run.auto_fixed == 0
        assert result.exception_ids == []

    def test_t02_unmatched_escalations_unchanged(self):
        """t02: escalations still fired even without db_session."""
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(_bank("t02"), _ledger("t02"), tmp)
        assert result.success is True
        assert result.escalation_count >= 5
        assert result.exception_ids == []  # no session → no persisted exceptions

    def test_t07_ingestion_failure_unchanged(self):
        """t07: ingestion failure still reported correctly."""
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(_bank("t07"), _ledger("t07"), tmp)
        assert result.success is False
        assert result.run.status == "FAILED"

    def test_t09_anomaly_halt_unchanged(self):
        """t09: anomaly detection still halts the run."""
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(_bank("t09"), _ledger("t09"), tmp)
        assert result.success is False
        assert result.run.status == "HALTED"

    def test_run_result_shape_not_broken(self):
        """The shape of the run result dict (as used by agent.serialize_result) is unchanged."""
        from app.agents.bank_reconciliation.agent import BankReconciliationAgent
        a = BankReconciliationAgent()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = a.run_from_paths(_bank("t01"), _ledger("t01"), tmp)
        payload = a.serialize_result(result)

        required_keys = {"agent_id", "run_id", "status", "started_at", "summary", "success"}
        assert required_keys.issubset(payload.keys())
        summary = payload["summary"]
        assert "matched" in summary
        assert "escalated" in summary
        assert "auto_fixed" in summary
        # exception_ids key must NOT be present when there are no exceptions
        assert "exception_ids" not in payload
