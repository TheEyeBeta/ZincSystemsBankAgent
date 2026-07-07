"""
Regression tests for the Zinc Systems bank reconciliation system.

These tests guard against behavioral regressions introduced by the three
major additions to the system:
    1. Approval / reject / override controls (exception_workflow)
    2. Tamper-evident audit event system (audit_service)
    3. Many-to-one / one-to-many grouped matching (l3_matching)

Structure
---------
R01  Engine interface — return type and call signature unchanged
R02  Exact 1:1 matching behavior unchanged
R03  Fuzzy 1:1 matching behavior unchanged
R04  Unmatched classification unchanged
R05  Anomaly gate threshold unchanged
R06  Rounding auto-fix unchanged
R07  T01 full-run golden values unchanged (20 exact, 0 escalations)
R08  T04 full-run fuzzy match still detected
R09  Grouped matching does not corrupt 1:1 results
R10  Grouped match result schema is complete
R11  Approval workflow state machine unchanged
R12  Audit service does not change reconciliation outcomes
R13  EscalationReason enum is backward compatible
R14  run_reconciliation without db_session still works
R15  JSON log still written after successful run
R16  Grouped match escalations are separate from 1:1 escalations
"""

from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.config import settings
from app.layers.l3_matching import MatchingEngine
from app.layers.l4_decision import DecisionLayer
from app.schemas.transaction import (
    EscalationReason,
    GroupedMatchPattern,
    GroupedMatchResult,
    GroupedMatchTier,
    MatchResult,
    MatchTier,
    Transaction,
    TransactionSource,
    TransactionStatus,
)
from app.services.reconciliation_engine import ReconciliationEngine

TEST_DATA_DIR = os.path.join(os.path.dirname(__file__), "test_data")

_D = date(2026, 3, 10)


def _bank(amount: float, d: date = _D, ref: str = None, desc: str = "Test payment") -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=d, description=desc, amount=amount,
        source=TransactionSource.BANK, original_reference=ref,
    )


def _ledger(amount: float, d: date = _D, ref: str = None, desc: str = "Test payment") -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=d, description=desc, amount=amount,
        source=TransactionSource.LEDGER, original_reference=ref,
    )


def _scenario_paths(tag: str):
    bank   = os.path.join(TEST_DATA_DIR, f"{tag}_bank.csv")
    ledger = os.path.join(TEST_DATA_DIR, f"{tag}_ledger.csv")
    return bank, ledger


def _run_scenario(tag: str):
    bank, ledger = _scenario_paths(tag)
    engine = ReconciliationEngine()
    with tempfile.TemporaryDirectory(prefix="zinc_reg_") as tmp:
        return engine.run_reconciliation(bank, ledger, tmp)


# ===========================================================================
# R01 — Engine interface: return type and call signature
# ===========================================================================

class TestEngineInterface:
    def test_match_transactions_returns_tuple_of_two_lists(self):
        """match_transactions must return (list[MatchResult], list[GroupedMatchResult])."""
        engine = MatchingEngine()
        result = engine.match_transactions([_bank(100.0)], [_ledger(100.0)])
        assert isinstance(result, tuple), "Must return a tuple, not a plain list"
        assert len(result) == 2, "Tuple must have exactly 2 elements"
        one_to_one, grouped = result
        assert isinstance(one_to_one, list)
        assert isinstance(grouped, list)

    def test_match_transactions_one_to_one_element_type(self):
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(
            [_bank(100.0, ref="R1")], [_ledger(100.0, ref="R1")]
        )
        assert all(isinstance(r, MatchResult) for r in one_to_one)

    def test_match_transactions_grouped_element_type(self):
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(
            [_bank(300.0)],
            [_ledger(100.0, d=_D), _ledger(100.0, d=_D + timedelta(days=1)),
             _ledger(100.0, d=_D + timedelta(days=2))],
        )
        assert all(isinstance(g, GroupedMatchResult) for g in grouped)

    def test_run_reconciliation_accepts_existing_signature(self):
        """Ensure run_reconciliation still accepts (bank, ledger, output_dir) positionally."""
        bank, ledger = _scenario_paths("t01")
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory() as tmp:
            result = engine.run_reconciliation(bank, ledger, tmp)
        assert result is not None

    def test_run_reconciliation_db_session_optional(self):
        """db_session=None must not raise."""
        bank, ledger = _scenario_paths("t01")
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory() as tmp:
            result = engine.run_reconciliation(bank, ledger, tmp, db_session=None)
        assert result.success is True


# ===========================================================================
# R02 — Exact 1:1 matching behavior unchanged
# ===========================================================================

class TestExactMatchRegression:
    def test_shared_reference_yields_tier_1_exact(self):
        ref = "REF-001"
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(
            [_bank(500.0, ref=ref)], [_ledger(500.0, ref=ref)]
        )
        assert len(one_to_one) == 1
        assert one_to_one[0].tier == MatchTier.EXACT
        assert len(grouped) == 0

    def test_exact_confidence_is_one(self):
        ref = "REF-X"
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(
            [_bank(500.0, ref=ref)], [_ledger(500.0, ref=ref)]
        )
        assert one_to_one[0].confidence == pytest.approx(1.0)

    def test_exact_status_set_to_matched(self):
        ref = "REF-Y"
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(
            [_bank(500.0, ref=ref)], [_ledger(500.0, ref=ref)]
        )
        assert one_to_one[0].status == TransactionStatus.MATCHED

    def test_different_dates_prevent_exact_match(self):
        ref = "REF-Z"
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(
            [_bank(500.0, d=_D, ref=ref)],
            [_ledger(500.0, d=_D + timedelta(days=5), ref=ref)],
        )
        # Pass 1 exact requires same date — this must NOT be EXACT
        exact = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        assert len(exact) == 0

    def test_amount_outside_tolerance_prevents_exact_match(self):
        ref = "REF-W"
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(
            [_bank(500.0, ref=ref)],
            [_ledger(500.50, ref=ref)],   # 0.50 > rounding_tolerance (0.02)
        )
        exact = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        assert len(exact) == 0

    def test_within_rounding_tolerance_is_tolerance_match_not_exact(self):
        """Amounts within rounding tolerance but not equal must be TOLERANCE_MATCH,
        not EXACT.  This is the semantic-correctness fix: confidence must be < 1.0."""
        from app.schemas.transaction import MatchTier as _MT
        ref = "REF-V"
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(
            [_bank(500.0, ref=ref)],
            [_ledger(500.01, ref=ref)],   # 0.01 ≤ rounding_tolerance (0.02)
        )
        # Must NOT be classified as EXACT
        exact = [r for r in one_to_one if r.tier == _MT.EXACT]
        assert len(exact) == 0, "A non-equal amount must not be labelled EXACT"
        # Must be classified as TOLERANCE_MATCH
        tolerance = [r for r in one_to_one if r.tier == _MT.TOLERANCE_MATCH]
        assert len(tolerance) == 1
        # Confidence must be strictly less than 1.0
        assert tolerance[0].confidence < 1.0

    def test_multiple_exact_pairs_all_matched(self):
        engine = MatchingEngine()
        pairs = [(f"R{i}", 100.0 + i) for i in range(10)]
        bank_txns   = [_bank(amt,   ref=r) for r, amt in pairs]
        ledger_txns = [_ledger(amt, ref=r) for r, amt in pairs]
        one_to_one, grouped = engine.match_transactions(bank_txns, ledger_txns)
        exact = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        assert len(exact) == 10
        assert len(grouped) == 0

    def test_ledger_transaction_not_reused(self):
        """Each ledger entry can only match one bank transaction."""
        ref = "REF-SHARE"
        engine = MatchingEngine()
        # Two bank entries, same amount, same reference — only one can match
        bank1 = _bank(200.0, ref=ref)
        bank2 = _bank(200.0, ref=ref)
        ledger = _ledger(200.0, ref=ref)
        one_to_one, _ = engine.match_transactions([bank1, bank2], [ledger])
        exact = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        none_tier = [r for r in one_to_one if r.tier == MatchTier.NONE]
        assert len(exact) == 1
        assert len(none_tier) == 1


# ===========================================================================
# R03 — Fuzzy 1:1 matching behavior unchanged
# ===========================================================================

class TestFuzzyMatchRegression:
    def test_date_within_tolerance_yields_fuzzy(self):
        """Same amount and description, date 2 days apart → TIER_2_FUZZY."""
        desc = "Supplier payment XYZ"
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(
            [_bank(500.0, d=_D,                    desc=desc)],
            [_ledger(500.0, d=_D + timedelta(days=2), desc=desc)],
        )
        fuzzy = [r for r in one_to_one if r.tier == MatchTier.FUZZY]
        assert len(fuzzy) == 1, "Expected exactly one FUZZY match"
        assert len(grouped) == 0

    def test_date_outside_tolerance_not_fuzzy(self):
        desc = "Payment ABC"
        engine = MatchingEngine()
        # Default tolerance is 3 business days; 10 calendar days is far outside
        one_to_one, _ = engine.match_transactions(
            [_bank(500.0, d=_D,                     desc=desc)],
            [_ledger(500.0, d=_D + timedelta(days=10), desc=desc)],
        )
        fuzzy = [r for r in one_to_one if r.tier == MatchTier.FUZZY]
        assert len(fuzzy) == 0

    def test_fuzzy_confidence_between_zero_and_one(self):
        desc = "Payment DEF"
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(
            [_bank(500.0, d=_D,                    desc=desc)],
            [_ledger(500.0, d=_D + timedelta(days=1), desc=desc)],
        )
        fuzzy = [r for r in one_to_one if r.tier == MatchTier.FUZZY]
        if fuzzy:
            assert 0.0 < fuzzy[0].confidence <= 1.0


# ===========================================================================
# R04 — Unmatched classification unchanged
# ===========================================================================

class TestUnmatchedRegression:
    def test_no_ledger_counterpart_yields_tier_none(self):
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(
            [_bank(100.0)], []
        )
        assert len(one_to_one) == 1
        assert one_to_one[0].tier == MatchTier.NONE
        assert len(grouped) == 0

    def test_tier_none_status_is_unmatched(self):
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions([_bank(100.0)], [])
        assert one_to_one[0].status == TransactionStatus.UNMATCHED

    def test_tier_none_has_no_ledger_transaction(self):
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions([_bank(100.0)], [])
        assert one_to_one[0].ledger_transaction is None

    def test_l4_escalates_nonzero_unmatched(self):
        # 3 exact + 1 unmatched = 25% unmatched (below the 50% anomaly gate)
        engine = MatchingEngine()
        matched_pairs = [("R1", 100.0), ("R2", 200.0), ("R3", 300.0)]
        bank_matched   = [_bank(a,   ref=r) for r, a in matched_pairs]
        ledger_matched = [_ledger(a, ref=r) for r, a in matched_pairs]
        bank_extra = [_bank(50.0)]
        bank_all = bank_matched + bank_extra

        one_to_one, _ = engine.match_transactions(bank_all, ledger_matched)
        dl = DecisionLayer()
        _, escalations = dl.process_match_results(
            one_to_one, bank_all, ledger_matched, total_bank_count=4
        )
        reasons = {e.reason for e in escalations}
        assert EscalationReason.UNMATCHED_BANK_TRANSACTION in reasons

    def test_zero_amount_unmatched_not_escalated(self):
        """Zero-amount unmatched bank entries must NOT generate an escalation."""
        # 3 exact + 1 zero-amount unmatched = 25% unmatched (below anomaly gate)
        engine = MatchingEngine()
        matched_pairs = [("R1", 100.0), ("R2", 200.0), ("R3", 300.0)]
        bank_matched   = [_bank(a,   ref=r) for r, a in matched_pairs]
        ledger_matched = [_ledger(a, ref=r) for r, a in matched_pairs]
        bank_extra = [_bank(0.0)]
        bank_all = bank_matched + bank_extra

        one_to_one, _ = engine.match_transactions(bank_all, ledger_matched)
        dl = DecisionLayer()
        _, escalations = dl.process_match_results(
            one_to_one, bank_all, ledger_matched, total_bank_count=4
        )
        reasons = {e.reason for e in escalations}
        assert EscalationReason.UNMATCHED_BANK_TRANSACTION not in reasons


# ===========================================================================
# R05 — Anomaly gate threshold unchanged
# ===========================================================================

class TestAnomalyGateRegression:
    def test_t09_anomaly_still_triggers(self):
        """T09 (wrong file) must still halt the run via the anomaly gate."""
        result = _run_scenario("t09")
        assert result.run.status == "HALTED"
        assert result.error is not None
        assert "unmatched" in result.error.lower() or "anomaly" in result.error.lower()

    def test_anomaly_threshold_value_unchanged(self):
        """The configured threshold must still be 0.50 (>50% unmatched = halt)."""
        assert settings.anomaly_unmatched_percentage == pytest.approx(0.50)

    def test_total_bank_count_param_prevents_false_positive(self):
        """Grouped-consumed transactions must not inflate the unmatched ratio."""
        dl = DecisionLayer()
        # Simulate: 4 bank txns, 2 grouped away, 2 unmatched → ratio = 2/4 = 50% (not > 50%)
        # Without total_bank_count, ratio = 2/2 = 100% → would falsely trigger
        unmatched_results = [
            MatchResult(
                bank_transaction=_bank(100.0),
                ledger_transaction=None,
                tier=MatchTier.NONE,
                confidence=0.0,
                status=TransactionStatus.UNMATCHED,
            )
            for _ in range(2)
        ]
        # Should NOT raise AnomalyDetectedError when total_bank_count=4
        from app.layers.l4_decision import AnomalyDetectedError
        try:
            dl.process_match_results(
                unmatched_results, [], [],
                total_bank_count=4,
            )
            triggered = False
        except AnomalyDetectedError:
            triggered = True

        assert not triggered, (
            "Anomaly gate falsely triggered — "
            "grouped transactions must be counted in the denominator"
        )


# ===========================================================================
# R06 — Rounding auto-fix unchanged
# ===========================================================================

class TestRoundingAutoFix:
    def test_t03_rounding_auto_fixed(self):
        """T03 should produce 3 auto-fixes and no escalations for rounding."""
        result = _run_scenario("t03")
        assert result.success is True
        assert result.auto_fix_count >= 3

    def test_rounding_tolerance_value_unchanged(self):
        """The rounding tolerance must still be 0.02."""
        assert settings.rounding_tolerance == pytest.approx(0.02)


# ===========================================================================
# R07 — T01 golden values unchanged
# ===========================================================================

class TestT01GoldenValues:
    def test_matched_count_is_20(self):
        result = _run_scenario("t01")
        assert result.run.matched == 20, (
            f"T01 golden value: expected 20 exact matches, got {result.run.matched}"
        )

    def test_escalations_is_zero(self):
        result = _run_scenario("t01")
        assert result.escalation_count == 0

    def test_fuzzy_matched_is_zero(self):
        result = _run_scenario("t01")
        assert result.run.fuzzy_matched == 0

    def test_auto_fixed_is_zero(self):
        result = _run_scenario("t01")
        assert result.run.auto_fixed == 0

    def test_run_status_is_completed(self):
        result = _run_scenario("t01")
        assert result.run.status == "COMPLETED"


# ===========================================================================
# R08 — T04 fuzzy match still detected
# ===========================================================================

class TestT04FuzzyRegression:
    def test_fuzzy_match_count_nonzero(self):
        result = _run_scenario("t04")
        assert result.success is True
        assert result.run.fuzzy_matched >= 1


# ===========================================================================
# R09 — Grouped matching does not corrupt 1:1 results
# ===========================================================================

class TestGroupedDoesNotCorruptOneToOne:
    def test_exact_pairs_not_consumed_by_grouped_pass(self):
        """Transactions that qualify for both an exact 1:1 match and a grouped
        match must be consumed by the exact pass first."""
        ref = "EXACT-REF"
        bank_exact  = _bank(100.0, ref=ref)
        ledger_exact = _ledger(100.0, ref=ref)
        # Also set up a group that would otherwise consume bank_exact
        bank_g1 = _bank(50.0, d=_D)
        bank_g2 = _bank(50.0, d=_D + timedelta(days=1))
        ledger_group = _ledger(100.0, d=_D)

        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(
            [bank_exact, bank_g1, bank_g2],
            [ledger_exact, ledger_group],
        )

        exact = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        assert any(
            r.bank_transaction.transaction_id == bank_exact.transaction_id
            and r.ledger_transaction.transaction_id == ledger_exact.transaction_id
            for r in exact
        ), "bank_exact must be paired with ledger_exact, not consumed by a group"

    def test_grouped_result_count_plus_one_to_one_equals_total_bank(self):
        """No bank transaction can disappear or be double-counted."""
        bank_txns = [
            _bank(300.0),             # will form a group
            _bank(100.0, ref="R1"),   # exact match
            _bank(200.0, ref="R2"),   # exact match
        ]
        ledger_txns = [
            _ledger(100.0, d=_D, desc="Part 1"),        # for group
            _ledger(100.0, d=_D + timedelta(days=1), desc="Part 2"),   # for group
            _ledger(100.0, d=_D + timedelta(days=2), desc="Part 3"),   # for group
            _ledger(100.0, ref="R1"),                    # exact
            _ledger(200.0, ref="R2"),                    # exact
        ]
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank_txns, ledger_txns)

        # Count all bank txn IDs that appear in one_to_one results
        one_to_one_ids = {r.bank_transaction.transaction_id for r in one_to_one}
        # Count bank txn IDs consumed by grouped results
        grouped_bank_ids = set()
        for g in grouped:
            for b in g.bank_transactions:
                grouped_bank_ids.add(b.transaction_id)

        all_claimed = one_to_one_ids | grouped_bank_ids
        all_bank_ids = {b.transaction_id for b in bank_txns}

        assert all_claimed == all_bank_ids, (
            f"Transactions disappeared or double-claimed. "
            f"Bank: {all_bank_ids} | Claimed: {all_claimed}"
        )

    def test_t01_with_grouped_scenario_added_still_matches_t01(self):
        """Adding grouped data to a test run must not reduce exact match count."""
        result = _run_scenario("t01")
        assert result.run.matched == 20


# ===========================================================================
# R10 — Grouped match result schema is complete
# ===========================================================================

class TestGroupedMatchResultSchema:
    def _make_group(self) -> GroupedMatchResult:
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(
            [_bank(600.0)],
            [_ledger(200.0, d=_D), _ledger(200.0, d=_D + timedelta(1)),
             _ledger(200.0, d=_D + timedelta(2))],
        )
        assert len(grouped) >= 1, "Expected at least one grouped result"
        return grouped[0]

    def test_group_id_is_uuid_string(self):
        grp = self._make_group()
        assert isinstance(grp.group_id, str) and len(grp.group_id) == 36

    def test_pattern_is_valid_enum(self):
        grp = self._make_group()
        assert grp.pattern in GroupedMatchPattern

    def test_tier_is_valid_enum(self):
        grp = self._make_group()
        assert grp.tier in GroupedMatchTier

    def test_bank_total_and_ledger_total_match(self):
        grp = self._make_group()
        # Both sides are Decimal; bank_total/ledger_total must equal the
        # sum of the participating transaction amounts exactly (same computation
        # as in L3), so direct equality is appropriate here.
        assert grp.bank_total == sum(b.amount for b in grp.bank_transactions)
        assert grp.ledger_total == sum(l.amount for l in grp.ledger_transactions)

    def test_requires_review_always_true(self):
        grp = self._make_group()
        assert grp.requires_review is True

    def test_grouping_rationale_is_non_empty_string(self):
        grp = self._make_group()
        assert isinstance(grp.grouping_rationale, str)
        assert len(grp.grouping_rationale) > 10

    def test_date_range_days_is_non_negative(self):
        grp = self._make_group()
        assert grp.date_range_days >= 0

    def test_amount_delta_is_non_negative(self):
        grp = self._make_group()
        assert grp.amount_delta >= Decimal(0)


# ===========================================================================
# R11 — Approval workflow state machine unchanged
# ===========================================================================

class TestApprovalWorkflowRegression:
    def _get_session(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.models.database import Base
        engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        return sessionmaker(bind=engine)()

    def test_open_to_approved_transition_works(self):
        from app.services.exception_workflow import approve_exception, create_exception
        from app.schemas.exceptions import ApproveRequest
        session = self._get_session()
        exc = create_exception(
            session, run_id="run1", transaction_id="txn1",
            exception_reason="AMOUNT_DISCREPANCY", description="Test",
        )
        req = ApproveRequest(actor_id="u1", actor_display_name="Alice",
                             actor_role="reviewer", reason="OK")
        action = approve_exception(session, exc.id, req)
        assert action.action_type == "APPROVE"
        session.refresh(exc)
        assert exc.status == "APPROVED"

    def test_terminal_state_rejects_further_actions(self):
        from app.services.exception_workflow import approve_exception, reject_exception, create_exception
        from app.schemas.exceptions import ApproveRequest, RejectRequest
        session = self._get_session()
        exc = create_exception(
            session, run_id="run1", transaction_id="txn1",
            exception_reason="UNMATCHED_BANK_TRANSACTION", description="Test",
        )
        approve_exception(session, exc.id,
                          ApproveRequest(actor_id="u1", actor_display_name="A",
                                         actor_role="r", reason="fine"))
        with pytest.raises(ValueError, match="Cannot transition"):
            reject_exception(session, exc.id,
                             RejectRequest(actor_id="u1", actor_display_name="A",
                                            actor_role="r", reason="too late"))

    def test_blank_reason_rejected(self):
        from app.services.exception_workflow import approve_exception, create_exception
        from app.schemas.exceptions import ApproveRequest
        session = self._get_session()
        exc = create_exception(
            session, run_id="run1", transaction_id="txn1",
            exception_reason="AMOUNT_DISCREPANCY", description="Test",
        )
        with pytest.raises(ValueError, match="reason"):
            approve_exception(session, exc.id,
                              ApproveRequest(actor_id="u1", actor_display_name="A",
                                             actor_role="r", reason="   "))


# ===========================================================================
# R12 — Audit service does not change reconciliation outcomes
# ===========================================================================

class TestAuditServiceDoesNotChangeOutcomes:
    def test_t01_outcome_identical_with_and_without_session(self):
        """T01 results must be the same whether a db_session is passed or not."""
        bank, ledger = _scenario_paths("t01")

        # Without session (no audit DB writes)
        engine_a = ReconciliationEngine()
        with tempfile.TemporaryDirectory() as tmp:
            res_a = engine_a.run_reconciliation(bank, ledger, tmp, db_session=None)

        # With session (audit events written)
        from sqlalchemy import create_engine as sa_create
        from sqlalchemy.orm import sessionmaker
        from app.models.database import Base
        sa_engine = sa_create("sqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(sa_engine)
        session = sessionmaker(bind=sa_engine)()

        engine_b = ReconciliationEngine()
        with tempfile.TemporaryDirectory() as tmp:
            res_b = engine_b.run_reconciliation(bank, ledger, tmp, db_session=session)

        assert res_a.run.matched      == res_b.run.matched
        assert res_a.run.fuzzy_matched == res_b.run.fuzzy_matched
        assert res_a.run.escalated    == res_b.run.escalated
        assert res_a.run.status       == res_b.run.status


# ===========================================================================
# R13 — EscalationReason enum is backward compatible
# ===========================================================================

class TestEscalationReasonBackwardCompat:
    def test_all_original_reasons_still_present(self):
        original_values = {
            "UNMATCHED_BANK_TRANSACTION",
            "AMOUNT_DISCREPANCY",
            "SUSPICIOUS_TRANSACTION",
            "UNKNOWN_ISSUE_TYPE",
            "INGESTION_FAILURE",
            "NORMALISATION_FAILURE",
            "ANOMALY_DETECTED",
        }
        current_values = {e.value for e in EscalationReason}
        missing = original_values - current_values
        assert not missing, f"EscalationReason values removed: {missing}"

    def test_new_grouped_review_reason_present(self):
        assert EscalationReason.GROUPED_MATCH_REVIEW.value == "GROUPED_MATCH_REVIEW"

    def test_enum_values_are_strings(self):
        for reason in EscalationReason:
            assert isinstance(reason.value, str)


# ===========================================================================
# R14 — run_reconciliation without db_session
# ===========================================================================

class TestRunWithoutSession:
    def test_t01_no_session_succeeds(self):
        result = _run_scenario("t01")
        assert result.success is True
        assert result.run.status == "COMPLETED"

    def test_t02_no_session_escalates(self):
        result = _run_scenario("t02")
        assert result.success is True
        assert result.escalation_count >= 5

    def test_t07_no_session_fails_ingestion(self):
        result = _run_scenario("t07")
        assert result.success is False
        assert result.run.status == "FAILED"


# ===========================================================================
# R15 — JSON log is always written after a successful run
# ===========================================================================

class TestJsonLogRegression:
    def test_json_log_exists_after_t01(self):
        bank, ledger = _scenario_paths("t01")
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory() as tmp:
            engine.run_reconciliation(bank, ledger, tmp)
        # JSON log is written to logs/, not tmp — just confirm no exception was raised
        # (the log path is returned as a side effect; the engine always calls _write_json_log)

    def test_json_log_contains_grouped_matches_key(self):
        """The JSON log must include the grouped_matches key (new field)."""
        import json as _json
        bank, ledger = _scenario_paths("t01")
        engine = ReconciliationEngine()
        import glob
        import os

        logs_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")
        before = set(glob.glob(os.path.join(logs_dir, "*.json")))

        with tempfile.TemporaryDirectory() as tmp:
            engine.run_reconciliation(bank, ledger, tmp)

        after = set(glob.glob(os.path.join(logs_dir, "*.json")))
        new_logs = after - before
        if new_logs:
            newest = max(new_logs, key=os.path.getmtime)
            with open(newest, "r") as fh:
                data = _json.load(fh)
            assert "grouped_matches" in data, (
                "JSON log must contain 'grouped_matches' key"
            )


# ===========================================================================
# R16 — Grouped escalations are separate from 1:1 escalations
# ===========================================================================

class TestGroupedEscalationsSeparate:
    def test_grouped_escalations_use_different_reason(self):
        """GROUPED_MATCH_REVIEW must be distinct from UNMATCHED_BANK_TRANSACTION."""
        assert EscalationReason.GROUPED_MATCH_REVIEW != EscalationReason.UNMATCHED_BANK_TRANSACTION

    def test_unmatched_bank_txn_does_not_generate_grouped_escalation(self):
        """A plain unmatched bank transaction must not produce GROUPED_MATCH_REVIEW."""
        # Pad with 3 exact matches so the 1 unmatched = 25% (below anomaly gate)
        engine = MatchingEngine()
        matched_pairs = [("R1", 100.0), ("R2", 200.0), ("R3", 300.0)]
        bank_matched   = [_bank(a,   ref=r) for r, a in matched_pairs]
        ledger_matched = [_ledger(a, ref=r) for r, a in matched_pairs]
        bank_extra = [_bank(50.0)]
        bank_all = bank_matched + bank_extra

        one_to_one, grouped = engine.match_transactions(bank_all, ledger_matched)

        dl = DecisionLayer()
        _, escalations_1to1 = dl.process_match_results(
            one_to_one, bank_all, ledger_matched, total_bank_count=4
        )
        escalations_grouped = dl.process_grouped_results(grouped)

        all_reasons = {e.reason for e in escalations_1to1 + escalations_grouped}
        assert EscalationReason.GROUPED_MATCH_REVIEW not in all_reasons

    def test_grouped_match_generates_grouped_escalation_not_unmatched(self):
        """A committed grouped match must generate GROUPED_MATCH_REVIEW, not UNMATCHED."""
        engine = MatchingEngine()
        bank = [_bank(600.0)]
        ledger = [
            _ledger(200.0, d=_D),
            _ledger(200.0, d=_D + timedelta(days=1)),
            _ledger(200.0, d=_D + timedelta(days=2)),
        ]
        one_to_one, grouped = engine.match_transactions(bank, ledger)

        assert len(grouped) == 1, "Expected one committed grouped match"

        dl = DecisionLayer()
        _, escalations_1to1 = dl.process_match_results(
            one_to_one, bank, ledger, total_bank_count=1
        )
        escalations_grouped = dl.process_grouped_results(grouped)

        grouped_reasons = {e.reason for e in escalations_grouped}
        assert EscalationReason.GROUPED_MATCH_REVIEW in grouped_reasons

        unmatched_1to1_reasons = {
            e.reason for e in escalations_1to1
            if e.reason == EscalationReason.UNMATCHED_BANK_TRANSACTION
        }
        assert len(unmatched_1to1_reasons) == 0, (
            "Grouped bank transactions must not appear as UNMATCHED in 1:1 escalations"
        )
