"""
Tests for transaction-boundary discipline across the reconciliation control
workflow.

Verifies that commit ownership is clean and consistent:

    1. ``_persist_exceptions()`` does NOT commit — caller owns the boundary.
    2. Audit events emitted in all failure paths (L1 ingestion, L2
       normalisation, anomaly halt) are persisted after
       ``run_reconciliation()`` returns — not orphaned.
    3. The success path still commits all data atomically in one shot.
    4. The exception-workflow service functions flush but do not commit —
       ``approve_exception`` / ``reject_exception`` / ``override_exception``
       are all flush-only; the router (or test) owns the final commit.
    5. A simulated commit failure triggers rollback and leaves no partial
       state in the DB.

Pattern enforced across the repo
---------------------------------
- Helper / service functions  →  ``session.flush()`` only
- Outer orchestration (``run_reconciliation``) →  single ``commit()`` /
  ``rollback()`` per exit path
- HTTP request boundary (router) →  ``db.commit()`` after service call
"""

from __future__ import annotations

import os
import tempfile
import uuid
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.database import (
    AuditEventRecord,
    Base,
    ExceptionStatus,
    ReconciliationExceptionRecord,
)
from app.schemas.exceptions import ApproveRequest, RejectRequest, OverrideRequest
from app.services import audit_service as _audit
from app.services import exception_workflow as _wf
from app.services.audit_service import AuditEventType
from app.services.reconciliation_engine import ReconciliationEngine

TEST_DATA_DIR = os.path.join(os.path.dirname(__file__), "test_data")


def _bank(scenario: str) -> str:
    return os.path.join(TEST_DATA_DIR, f"{scenario}_bank.csv")


def _ledger(scenario: str) -> str:
    return os.path.join(TEST_DATA_DIR, f"{scenario}_ledger.csv")


# ---------------------------------------------------------------------------
# Session fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def db_session():
    """Fresh in-memory SQLite session per test."""
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()
    engine.dispose()


# ---------------------------------------------------------------------------
# 1. _persist_exceptions() must NOT commit
# ---------------------------------------------------------------------------

class TestPersistExceptionsIsFlushOnly:
    """
    _persist_exceptions() is a helper that transforms escalations into flushed
    ORM rows.  It must never call commit() — the caller owns the boundary.

    This test demonstrates the invariant by calling rollback() immediately
    after _persist_exceptions() and verifying the data is gone.  If the
    function committed internally, the rollback would be a no-op and the
    rows would still be visible.
    """

    def test_rollback_after_persist_removes_all_rows(self, db_session):
        from app.schemas.transaction import Escalation, EscalationReason

        esc = Escalation(
            transaction_id="txn-rollback-001",
            reason=EscalationReason.UNMATCHED_BANK_TRANSACTION,
            description="should not survive rollback",
            timestamp=datetime.utcnow(),
            priority="normal",
            amount=Decimal("100.00"),
        )
        engine = ReconciliationEngine()
        ids = engine._persist_exceptions(db_session, run_id="run-001", escalations=[esc])

        assert len(ids) == 1, "expected one exception ID returned"

        # The row must be visible WITHIN the current (flushed) transaction.
        row_before = db_session.get(ReconciliationExceptionRecord, ids[0])
        assert row_before is not None, (
            "flushed row must be readable within the same session/transaction"
        )

        # Roll back — if _persist_exceptions() committed, this would be a
        # no-op and the row would survive.  With flush-only it must vanish.
        db_session.rollback()

        row_after = db_session.get(ReconciliationExceptionRecord, ids[0])
        assert row_after is None, (
            "_persist_exceptions() must not commit — data should be rolled "
            "back when the caller calls rollback() before committing"
        )

    def test_rollback_after_persist_also_removes_audit_events(self, db_session):
        """
        create_exception() emits an EXCEPTION_CREATED audit event via flush().
        That event must be rolled back along with the exception row itself.
        """
        from app.schemas.transaction import Escalation, EscalationReason

        run_id = str(uuid.uuid4())
        esc = Escalation(
            transaction_id="txn-audit-rollback",
            reason=EscalationReason.AMOUNT_DISCREPANCY,
            description="audit event rollback test",
            timestamp=datetime.utcnow(),
            priority="normal",
        )
        engine = ReconciliationEngine()
        engine._persist_exceptions(db_session, run_id=run_id, escalations=[esc])

        events_before = _audit.get_events_by_run(db_session, run_id)
        assert len(events_before) >= 1, "audit event must be flushed before rollback"

        db_session.rollback()

        events_after = _audit.get_events_by_run(db_session, run_id)
        assert events_after == [], (
            "audit events flushed by create_exception must be rolled back "
            "when the transaction is discarded"
        )

    def test_commit_by_caller_persists_rows(self, db_session):
        """Flip side: when the caller commits, the row must survive."""
        from app.schemas.transaction import Escalation, EscalationReason

        esc = Escalation(
            transaction_id="txn-caller-commit",
            reason=EscalationReason.UNMATCHED_BANK_TRANSACTION,
            description="committed by caller",
            timestamp=datetime.utcnow(),
            priority="normal",
        )
        engine = ReconciliationEngine()
        ids = engine._persist_exceptions(db_session, run_id="run-002", escalations=[esc])
        db_session.commit()

        row = db_session.get(ReconciliationExceptionRecord, ids[0])
        assert row is not None, "row committed by the caller must be visible"
        assert row.status == ExceptionStatus.OPEN.value


# ---------------------------------------------------------------------------
# 2. Failure-path audit events are committed (no orphaned flushes)
# ---------------------------------------------------------------------------

class TestFailurePathAuditEventsAreCommitted:
    """
    Before the fix: _persist_exceptions() committed mid-function.  Audit
    events emitted AFTER that commit were flushed into a new implicit
    transaction that was never finalized — they were lost when the session
    closed.

    After the fix: run_reconciliation() owns a single commit per exit path,
    so every audit event (RUN_FAILED, EXCEPTION_CREATED, ESCALATION_CREATED)
    is committed atomically with the exception row.
    """

    def test_ingestion_failure_commits_run_failed_event(self, db_session):
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t07"), _ledger("t07"), tmp, db_session=db_session
            )

        assert result.run.status == "FAILED"
        events = _audit.get_events_by_run(db_session, result.run.run_id)
        event_types = [e.event_type for e in events]
        assert AuditEventType.RUN_FAILED.value in event_types, (
            "RUN_FAILED audit event must be committed in the ingestion failure path"
        )

    def test_ingestion_failure_commits_escalation_created_event(self, db_session):
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t07"), _ledger("t07"), tmp, db_session=db_session
            )

        assert result.run.status == "FAILED"
        events = _audit.get_events_by_run(db_session, result.run.run_id)
        event_types = [e.event_type for e in events]
        assert AuditEventType.ESCALATION_CREATED.value in event_types, (
            "ESCALATION_CREATED audit event must be committed in the ingestion "
            "failure path — previously it was flushed but never committed"
        )

    def test_ingestion_failure_exception_row_persisted(self, db_session):
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t07"), _ledger("t07"), tmp, db_session=db_session
            )

        assert len(result.exception_ids) == 1
        row = db_session.get(ReconciliationExceptionRecord, result.exception_ids[0])
        assert row is not None
        assert row.exception_reason == "INGESTION_FAILURE"

    def test_normalisation_failure_commits_run_failed_event(self, db_session, monkeypatch):
        from app.layers.l2_normalisation import NormalisationError

        monkeypatch.setattr(
            "app.layers.l2_normalisation.NormalisationLayer.normalise_bank_transactions",
            lambda *_a, **_k: (_ for _ in ()).throw(
                NormalisationError("injected normalisation error")
            ),
        )

        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t01"), _ledger("t01"), tmp, db_session=db_session
            )

        assert result.run.status == "FAILED"
        events = _audit.get_events_by_run(db_session, result.run.run_id)
        event_types = [e.event_type for e in events]
        assert AuditEventType.RUN_FAILED.value in event_types, (
            "RUN_FAILED audit event must be committed in the normalisation failure path"
        )

    def test_normalisation_failure_commits_escalation_created_event(
        self, db_session, monkeypatch
    ):
        from app.layers.l2_normalisation import NormalisationError

        monkeypatch.setattr(
            "app.layers.l2_normalisation.NormalisationLayer.normalise_bank_transactions",
            lambda *_a, **_k: (_ for _ in ()).throw(
                NormalisationError("injected normalisation error")
            ),
        )

        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t01"), _ledger("t01"), tmp, db_session=db_session
            )

        assert result.run.status == "FAILED"
        events = _audit.get_events_by_run(db_session, result.run.run_id)
        event_types = [e.event_type for e in events]
        assert AuditEventType.ESCALATION_CREATED.value in event_types, (
            "ESCALATION_CREATED must be committed in the normalisation failure path"
        )


# ---------------------------------------------------------------------------
# 3. Success path commits everything atomically
# ---------------------------------------------------------------------------

class TestSuccessPathCommit:
    """
    A successful run must commit all exception rows, EXCEPTION_CREATED events,
    ESCALATION_CREATED events, and the RUN_COMPLETED event in one transaction.
    """

    def test_success_path_persists_exception_rows(self, db_session):
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t02"), _ledger("t02"), tmp, db_session=db_session
            )

        assert result.success is True
        assert len(result.exception_ids) >= 1

        for exc_id in result.exception_ids:
            row = db_session.get(ReconciliationExceptionRecord, exc_id)
            assert row is not None, f"exception {exc_id} must be committed"
            assert row.status == ExceptionStatus.OPEN.value

    def test_success_path_persists_run_completed_event(self, db_session):
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t01"), _ledger("t01"), tmp, db_session=db_session
            )

        assert result.success is True
        events = _audit.get_events_by_run(db_session, result.run.run_id)
        event_types = [e.event_type for e in events]
        assert AuditEventType.RUN_COMPLETED.value in event_types, (
            "RUN_COMPLETED audit event must be committed on the success path"
        )

    def test_success_path_persists_run_created_event(self, db_session):
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t01"), _ledger("t01"), tmp, db_session=db_session
            )

        events = _audit.get_events_by_run(db_session, result.run.run_id)
        event_types = [e.event_type for e in events]
        assert AuditEventType.RUN_CREATED.value in event_types, (
            "RUN_CREATED audit event (emitted before any work) must also be committed"
        )

    def test_clean_run_has_no_exception_rows(self, db_session):
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            result = engine.run_reconciliation(
                _bank("t01"), _ledger("t01"), tmp, db_session=db_session
            )
        assert result.success is True
        assert result.exception_ids == []


# ---------------------------------------------------------------------------
# 4. Exception-workflow service functions flush but do not commit
# ---------------------------------------------------------------------------

class TestExceptionWorkflowFlushOnly:
    """
    approve_exception(), reject_exception(), and override_exception() all
    call session.flush() internally (via _apply_action()).  They must NOT
    commit.  The HTTP router (or test code) owns the final commit.

    These tests verify the flush-only contract by:
    a) Confirming the change is visible within the session BEFORE commit
       (flush semantics)
    b) Confirming a rollback() BEFORE commit discards the change
    """

    def _make_exception(self, db_session):
        exc = _wf.create_exception(
            db_session,
            run_id=str(uuid.uuid4()),
            transaction_id=str(uuid.uuid4()),
            exception_reason="AMOUNT_DISCREPANCY",
            description="test exception",
            severity="normal",
            amount=Decimal("50.00"),
        )
        db_session.commit()
        return exc

    def test_approve_change_visible_before_commit(self, db_session):
        exc = self._make_exception(db_session)
        req = ApproveRequest(
            actor_id="u1",
            actor_display_name="Alice",
            actor_role="accountant",
            reason="Verified.",
        )
        _wf.approve_exception(db_session, exc.id, req)

        # Change must be visible in the same session (flushed) without commit.
        db_session.refresh(exc)
        assert exc.status == ExceptionStatus.APPROVED.value, (
            "flush must make the status change visible within the same session"
        )

    def test_approve_rollback_discards_change(self, db_session):
        exc = self._make_exception(db_session)
        req = ApproveRequest(
            actor_id="u2",
            actor_display_name="Bob",
            actor_role="accountant",
            reason="Test rollback.",
        )
        _wf.approve_exception(db_session, exc.id, req)

        # Before the router commits, discard the entire transaction.
        db_session.rollback()

        # After rollback the status must revert to OPEN.
        db_session.refresh(exc)
        assert exc.status == ExceptionStatus.OPEN.value, (
            "rollback before commit must discard the approve_exception flush"
        )

    def test_reject_rollback_discards_change(self, db_session):
        exc = self._make_exception(db_session)
        req = RejectRequest(
            actor_id="u3",
            actor_display_name="Carol",
            actor_role="manager",
            reason="Not authorised.",
        )
        _wf.reject_exception(db_session, exc.id, req)
        db_session.rollback()

        db_session.refresh(exc)
        assert exc.status == ExceptionStatus.OPEN.value, (
            "rollback before commit must discard the reject_exception flush"
        )

    def test_override_rollback_discards_change(self, db_session):
        exc = self._make_exception(db_session)
        req = OverrideRequest(
            actor_id="u4",
            actor_display_name="Dave",
            actor_role="senior_manager",
            reason="Emergency override approved.",
        )
        _wf.override_exception(db_session, exc.id, req)
        db_session.rollback()

        db_session.refresh(exc)
        assert exc.status == ExceptionStatus.OPEN.value, (
            "rollback before commit must discard the override_exception flush"
        )

    def test_create_exception_rollback_removes_row(self, db_session):
        """
        create_exception() flushes — not commits.  Rollback before commit
        must fully discard the new exception row and its audit event.
        """
        run_id = str(uuid.uuid4())
        exc = _wf.create_exception(
            db_session,
            run_id=run_id,
            transaction_id=str(uuid.uuid4()),
            exception_reason="INGESTION_FAILURE",
            description="test",
            amount=None,
        )
        exc_id = exc.id

        # Row visible in-session (flushed)
        assert db_session.get(ReconciliationExceptionRecord, exc_id) is not None

        db_session.rollback()

        # Row gone after rollback
        assert db_session.get(ReconciliationExceptionRecord, exc_id) is None, (
            "create_exception() must not commit — row must not survive rollback"
        )


# ---------------------------------------------------------------------------
# 5. Commit failure triggers rollback — no partial state
# ---------------------------------------------------------------------------

class TestCommitFailureRollsBack:
    """
    If the final commit in run_reconciliation() fails (e.g. DB constraint),
    run_reconciliation() must call rollback() and re-raise.  The session
    must be left in a clean state with no partial writes visible.
    """

    def test_commit_failure_re_raises_exception(self, db_session, monkeypatch):
        commit_calls = []
        rollback_calls = []
        original_commit = db_session.commit
        original_rollback = db_session.rollback

        def _failing_commit():
            commit_calls.append(True)
            raise RuntimeError("simulated DB commit failure")

        def _tracking_rollback():
            rollback_calls.append(True)
            original_rollback()

        monkeypatch.setattr(db_session, "commit", _failing_commit)
        monkeypatch.setattr(db_session, "rollback", _tracking_rollback)

        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            with pytest.raises(RuntimeError, match="simulated DB commit failure"):
                engine.run_reconciliation(
                    _bank("t01"), _ledger("t01"), tmp, db_session=db_session
                )

        assert len(commit_calls) == 1, "commit must be attempted exactly once"
        assert len(rollback_calls) == 1, "rollback must be called on commit failure"

    def test_commit_failure_leaves_no_exception_rows(self, db_session, monkeypatch):
        """
        After a commit failure on the success path, no exception rows must be
        visible in the DB.
        """
        original_rollback = db_session.rollback

        def _failing_commit():
            raise RuntimeError("simulated DB commit failure")

        def _real_rollback():
            original_rollback()

        monkeypatch.setattr(db_session, "commit", _failing_commit)
        monkeypatch.setattr(db_session, "rollback", _real_rollback)

        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory(prefix="zinc_test_") as tmp:
            with pytest.raises(RuntimeError):
                engine.run_reconciliation(
                    _bank("t02"), _ledger("t02"), tmp, db_session=db_session
                )

        # After rollback the session is clean; no exception rows should exist.
        rows = (
            db_session.query(ReconciliationExceptionRecord).all()
        )
        assert rows == [], (
            "no exception rows must survive a failed commit — rollback must "
            "have undone all flushed writes"
        )
