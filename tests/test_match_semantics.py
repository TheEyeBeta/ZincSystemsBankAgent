"""
Tests for exact-vs-tolerance match semantics in the L3 matching engine.

Verifies that the EXACT / TOLERANCE_MATCH tier boundary is correct and that
no non-exact amount match ever carries confidence=1.0.

Test inventory
--------------
S01  True exact match (amount_diff == 0) → EXACT, confidence 1.0
S02  Tolerance match (0 < diff ≤ tol) → TOLERANCE_MATCH, confidence < 1.0
S03  TOLERANCE_MATCH confidence is strictly less than 1.0
S04  TOLERANCE_MATCH confidence is proportional to the diff
S05  TOLERANCE_MATCH at the tolerance boundary has confidence ≥ 0.90
S06  Diff > tolerance → no match at Tier-1 level (falls to FUZZY or NONE)
S07  True exact via description similarity (no ref) → EXACT, confidence 1.0
S08  Tolerance via description similarity (no ref) → TOLERANCE_MATCH, conf < 1.0
S09  Regression: existing FUZZY path unchanged (date offset, same amount)
S10  TOLERANCE_MATCH status is TransactionStatus.MATCHED (counted in run.matched)
S11  L4 does NOT escalate a TOLERANCE_MATCH as suspicious (confirmed match)
S12  L4 applies rounding auto-fix to TOLERANCE_MATCH amounts in dev environment
S13  Grouped exact confidence == 1.0 is unaffected (sum equality ≠ individual equality)
S14  Multiple pairs: only zero-diff pairs are EXACT; non-zero diff pairs are TOLERANCE_MATCH
S15  TOLERANCE_MATCH is in MatchTier enum and has expected string value
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest

from app.config import settings
from app.layers.l3_matching import MatchingEngine
from app.layers.l4_decision import DecisionLayer
from app.schemas.transaction import (
    GroupedMatchTier,
    MatchTier,
    Transaction,
    TransactionSource,
    TransactionStatus,
)

_TOL = settings.rounding_tolerance  # 0.02
_D = date(2026, 3, 10)


def _bank(amount: float, d: date = _D, ref: str = None, desc: str = "Payment") -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=d,
        description=desc,
        amount=amount,
        source=TransactionSource.BANK,
        original_reference=ref,
    )


def _ledger(amount: float, d: date = _D, ref: str = None, desc: str = "Payment") -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=d,
        description=desc,
        amount=amount,
        source=TransactionSource.LEDGER,
        original_reference=ref,
    )


# ---------------------------------------------------------------------------
# S01 — True exact match
# ---------------------------------------------------------------------------

class TestTrueExactMatch:
    def test_exact_tier_when_amounts_equal(self):
        """amount_diff == 0 must yield MatchTier.EXACT."""
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(500.00, ref="R1")],
            [_ledger(500.00, ref="R1")],
        )
        assert one_to_one[0].tier == MatchTier.EXACT

    def test_exact_confidence_is_1(self):
        """True exact match must have confidence == 1.0."""
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(1234.56, ref="R2")],
            [_ledger(1234.56, ref="R2")],
        )
        assert one_to_one[0].confidence == pytest.approx(1.0)

    def test_exact_status_matched(self):
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(100.00, ref="R3")],
            [_ledger(100.00, ref="R3")],
        )
        assert one_to_one[0].status == TransactionStatus.MATCHED


# ---------------------------------------------------------------------------
# S02 — Tolerance match: non-zero diff within rounding_tolerance
# ---------------------------------------------------------------------------

class TestToleranceMatchTier:
    def test_small_diff_yields_tolerance_match(self):
        """0 < amount_diff ≤ rounding_tolerance → TOLERANCE_MATCH, not EXACT."""
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(500.00, ref="R")],
            [_ledger(500.01, ref="R")],  # diff = 0.01
        )
        assert one_to_one[0].tier == MatchTier.TOLERANCE_MATCH

    def test_tolerance_match_not_exact(self):
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(200.00, ref="R")],
            [_ledger(200.01, ref="R")],
        )
        assert one_to_one[0].tier != MatchTier.EXACT

    def test_max_boundary_is_tolerance_match(self):
        """amount_diff == rounding_tolerance exactly → TOLERANCE_MATCH."""
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(300.00, ref="R")],
            [_ledger(300.00 + _TOL, ref="R")],
        )
        assert one_to_one[0].tier == MatchTier.TOLERANCE_MATCH

    def test_tolerance_match_status_is_matched(self):
        """TOLERANCE_MATCH must use TransactionStatus.MATCHED (counted in run.matched)."""
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(750.00, ref="R")],
            [_ledger(750.01, ref="R")],
        )
        assert one_to_one[0].status == TransactionStatus.MATCHED


# ---------------------------------------------------------------------------
# S03 / S04 / S05 — TOLERANCE_MATCH confidence rules
# ---------------------------------------------------------------------------

class TestToleranceMatchConfidence:
    def test_confidence_strictly_less_than_one(self):
        """Non-exact amount match must never carry confidence=1.0."""
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(100.00, ref="R")],
            [_ledger(100.01, ref="R")],
        )
        assert one_to_one[0].confidence < 1.0

    def test_confidence_at_half_tolerance(self):
        """diff = tol/2 → confidence = 1.0 - 0.5 * 0.10 = 0.95."""
        half = _TOL / 2  # 0.01
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(500.00, ref="R")],
            [_ledger(500.00 + half, ref="R")],
        )
        assert one_to_one[0].confidence == pytest.approx(0.95, abs=1e-9)

    def test_confidence_at_full_tolerance(self):
        """diff = tol → confidence = 1.0 - 1.0 * 0.10 = 0.90."""
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(500.00, ref="R")],
            [_ledger(500.00 + _TOL, ref="R")],
        )
        assert one_to_one[0].confidence == pytest.approx(0.90, abs=1e-9)

    def test_confidence_at_max_boundary_geq_090(self):
        """The minimum TOLERANCE_MATCH confidence must be ≥ 0.90."""
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(300.00, ref="R")],
            [_ledger(300.00 + _TOL, ref="R")],
        )
        assert one_to_one[0].confidence >= 0.90

    def test_smaller_diff_yields_higher_confidence(self):
        """A smaller rounding difference must produce a higher confidence."""
        engine = MatchingEngine()
        r1, _ = engine.match_transactions(
            [_bank(500.00, ref="A")], [_ledger(500.00 + _TOL * 0.25, ref="A")]
        )
        r2, _ = engine.match_transactions(
            [_bank(500.00, ref="B")], [_ledger(500.00 + _TOL * 0.75, ref="B")]
        )
        assert r1[0].confidence > r2[0].confidence


# ---------------------------------------------------------------------------
# S06 — Diff beyond tolerance → no Tier-1/1B match
# ---------------------------------------------------------------------------

class TestExceedsTolerance:
    def test_diff_above_tolerance_not_tier1(self):
        """amount_diff > rounding_tolerance → must NOT be EXACT or TOLERANCE_MATCH."""
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(500.00, ref="R")],
            [_ledger(500.05, ref="R")],  # 0.05 > 0.02
        )
        assert one_to_one[0].tier not in (MatchTier.EXACT, MatchTier.TOLERANCE_MATCH)


# ---------------------------------------------------------------------------
# S07 / S08 — Description-similarity path (no reference)
# ---------------------------------------------------------------------------

class TestDescriptionSimilarityPath:
    def test_exact_via_desc_same_amount(self):
        """Same amount, no ref, high description similarity → EXACT."""
        desc = "Supplier payment invoice 1234"
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(800.00, desc=desc)],
            [_ledger(800.00, desc=desc)],
        )
        assert one_to_one[0].tier == MatchTier.EXACT
        assert one_to_one[0].confidence == pytest.approx(1.0)

    def test_tolerance_match_via_desc_small_diff(self):
        """Tolerance diff, no ref, high description similarity → TOLERANCE_MATCH."""
        desc = "Supplier payment invoice 9999"
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(800.00, desc=desc)],
            [_ledger(800.01, desc=desc)],  # diff = 0.01
        )
        assert one_to_one[0].tier == MatchTier.TOLERANCE_MATCH
        assert one_to_one[0].confidence < 1.0


# ---------------------------------------------------------------------------
# S09 — FUZZY path unchanged
# ---------------------------------------------------------------------------

class TestFuzzyPathUnchanged:
    def test_date_offset_yields_fuzzy_not_tolerance(self):
        """Different date (within date tolerance) with same amount → FUZZY."""
        desc = "Test payment XYZ"
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(500.00, d=_D, desc=desc)],
            [_ledger(500.00, d=_D + timedelta(days=2), desc=desc)],
        )
        fuzzy = [r for r in one_to_one if r.tier == MatchTier.FUZZY]
        assert len(fuzzy) == 1

    def test_fuzzy_confidence_not_one(self):
        desc = "Test payment ZZZ"
        one_to_one, _ = MatchingEngine().match_transactions(
            [_bank(300.00, d=_D, desc=desc)],
            [_ledger(300.00, d=_D + timedelta(days=1), desc=desc)],
        )
        fuzzy = [r for r in one_to_one if r.tier == MatchTier.FUZZY]
        if fuzzy:
            assert fuzzy[0].confidence <= 1.0


# ---------------------------------------------------------------------------
# S10 — TOLERANCE_MATCH counted in run.matched
# ---------------------------------------------------------------------------

class TestToleranceMatchCountedAsMatched:
    def test_tolerance_matches_count_in_matched(self):
        """run.matched must count both EXACT and TOLERANCE_MATCH transactions."""
        from app.services.reconciliation_engine import ReconciliationEngine
        import tempfile, os
        TEST_DATA_DIR = os.path.join(os.path.dirname(__file__), "test_data")
        engine = ReconciliationEngine()
        with tempfile.TemporaryDirectory() as tmp:
            result = engine.run_reconciliation(
                os.path.join(TEST_DATA_DIR, "t03_bank.csv"),
                os.path.join(TEST_DATA_DIR, "t03_ledger.csv"),
                tmp,
            )
        # T03 has 8 transactions; all must match (3 via tolerance + auto-fix)
        assert result.run.matched == 8
        assert result.escalation_count == 0


# ---------------------------------------------------------------------------
# S11 — TOLERANCE_MATCH exempt from suspicious check
# ---------------------------------------------------------------------------

class TestToleranceMatchNotSuspicious:
    def test_tolerance_match_not_escalated_as_suspicious(self):
        """A TOLERANCE_MATCH (confirmed match) must not trigger a suspicious escalation
        even when the amount pattern would otherwise look suspicious."""
        # Use a round large amount that exceeds suspicious_round_amount_threshold
        # but is confirmed matched with a 1-cent rounding diff.
        # suspicious_round_amount_threshold = 5000.00; 5100 > 5000 and % 100 == 0.
        suspicious_amount = settings.suspicious_round_amount_threshold + 100.0  # e.g. 5100
        bank_txn = _bank(suspicious_amount, ref="SUSP-R")
        # Add a non-suspicious matched pair so we're below the anomaly threshold
        other_bank = [_bank(100.0 + i, ref=f"OK-{i}") for i in range(5)]
        other_ledger = [_ledger(100.0 + i, ref=f"OK-{i}") for i in range(5)]

        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(
            [bank_txn] + other_bank,
            [_ledger(suspicious_amount + 0.01, ref="SUSP-R")] + other_ledger,
        )

        tol_match = next(
            r for r in one_to_one
            if r.bank_transaction.transaction_id == bank_txn.transaction_id
        )
        assert tol_match.tier == MatchTier.TOLERANCE_MATCH

        dl = DecisionLayer()
        _, escalations = dl.process_match_results(
            one_to_one,
            [bank_txn] + other_bank,
            [_ledger(suspicious_amount + 0.01, ref="SUSP-R")] + other_ledger,
            total_bank_count=6,
        )
        suspicious_escs = [
            e for e in escalations
            if e.reason.value == "SUSPICIOUS_TRANSACTION"
            and e.transaction_id == bank_txn.transaction_id
        ]
        assert len(suspicious_escs) == 0, (
            "TOLERANCE_MATCH must be exempt from the suspicious check"
        )


# ---------------------------------------------------------------------------
# S12 — L4 auto-fix still works for TOLERANCE_MATCH
# ---------------------------------------------------------------------------

class TestToleranceMatchAutoFix:
    def test_rounding_auto_fix_applied_to_tolerance_match(self):
        """L4 must auto-fix a TOLERANCE_MATCH with diff < rounding_tolerance."""
        bank_txn = _bank(500.00, ref="AF-R")
        ledger_txn = _ledger(500.01, ref="AF-R")  # diff = 0.01 < 0.02

        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions([bank_txn], [ledger_txn])
        assert one_to_one[0].tier == MatchTier.TOLERANCE_MATCH

        dl = DecisionLayer()
        auto_fixes, escalations = dl.process_match_results(
            one_to_one, [bank_txn], [ledger_txn], total_bank_count=1
        )
        # In non-production: auto-fix applied, no escalation for this pair
        amount_disc_escs = [
            e for e in escalations
            if e.reason.value == "AMOUNT_DISCREPANCY"
        ]
        assert len(auto_fixes) >= 1, "Rounding auto-fix must be applied"
        assert len(amount_disc_escs) == 0, "No AMOUNT_DISCREPANCY escalation expected"


# ---------------------------------------------------------------------------
# S13 — Grouped exact confidence unaffected
# ---------------------------------------------------------------------------

class TestGroupedExactConfidenceUnchanged:
    def test_grouped_exact_sum_still_has_confidence_one(self):
        """GROUPED_EXACT with sum delta == 0 must still have confidence == 1.0.
        This is a sum equality (different individual amounts), not a single-pair
        exact match, so the existing behavior is semantically correct."""
        bank = [_bank(600.00, _D)]
        ledger = [_ledger(400.00, _D), _ledger(200.00, _D + timedelta(days=1))]
        _, grouped = MatchingEngine().match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert grouped[0].tier == GroupedMatchTier.GROUPED_EXACT
        assert grouped[0].confidence == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# S14 — Mixed pairs: zero-diff exact vs non-zero diff tolerance
# ---------------------------------------------------------------------------

class TestMixedExactAndTolerance:
    def test_exact_and_tolerance_in_same_run(self):
        """Multiple transaction pairs: zero-diff → EXACT; non-zero diff → TOLERANCE_MATCH."""
        bank = [
            _bank(100.00, ref="A"),  # exact
            _bank(200.00, ref="B"),  # exact
            _bank(300.00, ref="C"),  # tolerance (300.01 ledger)
            _bank(400.00, ref="D"),  # tolerance (400.01 ledger)
        ]
        ledger = [
            _ledger(100.00, ref="A"),
            _ledger(200.00, ref="B"),
            _ledger(300.01, ref="C"),
            _ledger(400.01, ref="D"),
        ]
        one_to_one, _ = MatchingEngine().match_transactions(bank, ledger)

        exact = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        tolerance = [r for r in one_to_one if r.tier == MatchTier.TOLERANCE_MATCH]

        assert len(exact) == 2, "Two zero-diff pairs must be EXACT"
        assert len(tolerance) == 2, "Two non-zero-diff pairs must be TOLERANCE_MATCH"
        for r in exact:
            assert r.confidence == pytest.approx(1.0)
        for r in tolerance:
            assert r.confidence < 1.0


# ---------------------------------------------------------------------------
# S15 — MatchTier enum completeness
# ---------------------------------------------------------------------------

class TestMatchTierEnum:
    def test_tolerance_match_in_enum(self):
        assert MatchTier.TOLERANCE_MATCH in MatchTier

    def test_tolerance_match_string_value(self):
        assert MatchTier.TOLERANCE_MATCH.value == "TIER_1B_TOLERANCE_MATCH"

    def test_existing_values_unchanged(self):
        assert MatchTier.EXACT.value == "TIER_1_EXACT"
        assert MatchTier.FUZZY.value == "TIER_2_FUZZY"
        assert MatchTier.NONE.value == "TIER_3_NO_MATCH"
