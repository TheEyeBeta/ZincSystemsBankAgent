"""
Tests for many-to-one and one-to-many grouped settlement matching.

Covers:
    1.  One bank transaction → many ledger entries (1:N)
    2.  Many bank transactions → one ledger entry  (N:1)
    3.  Grouped exact amount match (delta ≤ rounding_tolerance)
    4.  Grouped fuzzy amount match (delta ≤ rounding_tolerance × group_size)
    5.  Ambiguous group → escalated, not silently committed
    6.  No valid group → transactions remain unmatched
    7.  Existing exact 1:1 and fuzzy 1:1 behavior unchanged
    8.  Anomaly gate accounts for grouped-matched transactions
    9.  L4 escalations are generated for every committed grouped match
    10. GROUPED_AMBIGUOUS is never silently committed
    11. Group size limit (> MAX_GROUP_SIZE members on one side = no group)
    12. Date window limit (candidate outside GROUP_DATE_WINDOW_DAYS = excluded)
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.config import settings
from app.layers.l3_matching import MatchingEngine, _GROUP_DATE_WINDOW_DAYS, _MAX_GROUP_SIZE
from app.layers.l4_decision import DecisionLayer
from app.schemas.transaction import (
    EscalationReason,
    GroupedMatchTier,
    GroupedMatchPattern,
    MatchTier,
    Transaction,
    TransactionSource,
    TransactionStatus,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_TOL = settings.rounding_tolerance  # 0.02


def _bank(amount: float, date_: date, desc: str = "Bank payment", ref: str = None) -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=date_,
        description=desc,
        amount=amount,
        source=TransactionSource.BANK,
        original_reference=ref,
    )


def _ledger(amount: float, date_: date, desc: str = "Ledger entry", ref: str = None) -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=date_,
        description=desc,
        amount=amount,
        source=TransactionSource.LEDGER,
        original_reference=ref,
    )


_D0 = date(2026, 3, 10)   # anchor date
_D1 = _D0 + timedelta(days=1)
_D2 = _D0 + timedelta(days=2)
_D3 = _D0 + timedelta(days=3)


# ---------------------------------------------------------------------------
# 1. One bank → many ledger  (1:N ONE_BANK_MANY_LEDGER)
# ---------------------------------------------------------------------------

class TestOneBankManyLedger:
    def test_exact_sum_produces_grouped_result(self):
        """Bank pays £3 600 in one hit; ledger has three £1 200 invoices."""
        bank = [_bank(3600.00, _D0, "Settlement payment")]
        ledger = [
            _ledger(1200.00, _D0, "Invoice A"),
            _ledger(1200.00, _D1, "Invoice B"),
            _ledger(1200.00, _D2, "Invoice C"),
        ]
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)

        assert len(grouped) == 1, "Expected exactly one grouped result"
        grp = grouped[0]
        assert grp.pattern == GroupedMatchPattern.ONE_TO_MANY
        assert grp.tier == GroupedMatchTier.GROUPED_EXACT
        assert grp.bank_total == Decimal("3600.00")
        assert grp.ledger_total == Decimal("3600.00")
        assert grp.amount_delta == Decimal("0")
        assert len(grp.bank_transactions) == 1
        assert len(grp.ledger_transactions) == 3
        assert grp.requires_review is True

    def test_bank_transaction_not_in_one_to_one_results(self):
        """The bank transaction consumed by a group must not appear in 1:1 NONE results."""
        bank = [_bank(3600.00, _D0)]
        ledger = [_ledger(1200.00, _D0), _ledger(1200.00, _D1), _ledger(1200.00, _D2)]
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)

        unmatched = [r for r in one_to_one if r.tier == MatchTier.NONE]
        assert len(unmatched) == 0, "The grouped bank txn must not appear as UNMATCHED"

    def test_grouped_status_set_on_participating_transactions(self):
        bank = [_bank(2400.00, _D0)]
        ledger = [_ledger(1200.00, _D0), _ledger(1200.00, _D1)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        grp = grouped[0]
        for b in grp.bank_transactions:
            assert b.status == TransactionStatus.MATCHED
        for l in grp.ledger_transactions:
            assert l.status == TransactionStatus.MATCHED

    def test_two_ledger_group(self):
        bank = [_bank(500.00, _D0)]
        ledger = [_ledger(300.00, _D0), _ledger(200.00, _D1)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert grouped[0].tier == GroupedMatchTier.GROUPED_EXACT

    def test_rationale_mentions_pattern(self):
        bank = [_bank(600.00, _D0)]
        ledger = [_ledger(400.00, _D0), _ledger(200.00, _D1)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert "1:N" in grouped[0].grouping_rationale

    def test_confidence_is_one_for_exact_sum(self):
        bank = [_bank(600.00, _D0)]
        ledger = [_ledger(400.00, _D0), _ledger(200.00, _D0)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert grouped[0].confidence == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 2. Many bank → one ledger  (N:1 MANY_BANK_ONE_LEDGER)
# ---------------------------------------------------------------------------

class TestManyBankOneLedger:
    def test_three_partial_payments_match_one_ledger(self):
        """Three instalments of £1 200 match a single ledger entry of £3 600."""
        bank = [
            _bank(1200.00, _D0, "Instalment 1"),
            _bank(1200.00, _D1, "Instalment 2"),
            _bank(1200.00, _D2, "Instalment 3"),
        ]
        ledger = [_ledger(3600.00, _D0, "Total invoice")]
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)

        assert len(grouped) == 1
        grp = grouped[0]
        assert grp.pattern == GroupedMatchPattern.MANY_TO_ONE
        assert grp.tier == GroupedMatchTier.GROUPED_EXACT
        assert grp.bank_total == Decimal("3600.00")
        assert grp.ledger_total == Decimal("3600.00")
        assert len(grp.bank_transactions) == 3
        assert len(grp.ledger_transactions) == 1

    def test_bank_transactions_not_in_unmatched(self):
        bank = [_bank(1200.00, _D0), _bank(1200.00, _D1), _bank(1200.00, _D2)]
        ledger = [_ledger(3600.00, _D0)]
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)
        unmatched = [r for r in one_to_one if r.tier == MatchTier.NONE]
        assert len(unmatched) == 0

    def test_rationale_mentions_pattern(self):
        bank = [_bank(500.00, _D0), _bank(500.00, _D1)]
        ledger = [_ledger(1000.00, _D0)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert "N:1" in grouped[0].grouping_rationale

    def test_two_bank_group(self):
        bank = [_bank(250.00, _D0), _bank(250.00, _D1)]
        ledger = [_ledger(500.00, _D0)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert grouped[0].tier == GroupedMatchTier.GROUPED_EXACT


# ---------------------------------------------------------------------------
# 3. Grouped exact — amounts sum within rounding_tolerance
# ---------------------------------------------------------------------------

class TestGroupedExactTolerance:
    def test_tiny_delta_within_tolerance_is_grouped_exact(self):
        """Delta of 0.01 < rounding_tolerance (0.02) → GROUPED_EXACT."""
        bank = [_bank(600.01, _D0)]
        ledger = [_ledger(300.00, _D0), _ledger(300.00, _D1)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert grouped[0].tier == GroupedMatchTier.GROUPED_EXACT
        assert grouped[0].amount_delta == Decimal("0.01")

    def test_delta_exactly_at_tolerance_boundary(self):
        """Delta = rounding_tolerance (0.02) → GROUPED_EXACT."""
        bank = [_bank(600.02, _D0)]
        ledger = [_ledger(300.00, _D0), _ledger(300.00, _D1)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert grouped[0].tier == GroupedMatchTier.GROUPED_EXACT


# ---------------------------------------------------------------------------
# 4. Grouped fuzzy — amounts sum within rounding_tolerance × group_size
# ---------------------------------------------------------------------------

class TestGroupedFuzzy:
    def test_delta_exceeds_exact_but_within_fuzzy_is_grouped_fuzzy(self):
        """Delta = 0.05 > rounding_tolerance (0.02) but ≤ 0.02*3=0.06 → GROUPED_FUZZY."""
        bank = [_bank(600.05, _D0)]
        ledger = [_ledger(200.00, _D0), _ledger(200.00, _D1), _ledger(200.00, _D2)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert grouped[0].tier == GroupedMatchTier.GROUPED_FUZZY

    def test_grouped_fuzzy_confidence_is_less_than_one(self):
        """Fuzzy grouped matches must have confidence < 1.0."""
        bank = [_bank(600.05, _D0)]
        ledger = [_ledger(200.00, _D0), _ledger(200.00, _D1), _ledger(200.00, _D2)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        assert grouped[0].confidence < 1.0

    def test_delta_exceeds_fuzzy_tolerance_produces_no_group(self):
        """Delta of 1.00 >> rounding_tolerance × 2 → no grouped match."""
        bank = [_bank(601.00, _D0)]  # 1.00 delta vs two 300s
        ledger = [_ledger(300.00, _D0), _ledger(300.00, _D1)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 0, "Large delta must not produce a grouped match"


# ---------------------------------------------------------------------------
# 5. Ambiguous group → escalated, not committed
# ---------------------------------------------------------------------------

class TestAmbiguousGroupEscalation:
    def test_ambiguous_group_produces_ambiguous_tier(self):
        """Two different ledger pairs both sum to the bank amount → AMBIGUOUS."""
        bank = [_bank(600.00, _D0)]
        # Two combinations both sum to 600: [300+300] and [400+200]
        ledger = [
            _ledger(300.00, _D0, "Option A-1"),
            _ledger(300.00, _D1, "Option A-2"),
            _ledger(400.00, _D0, "Option B-1"),
            _ledger(200.00, _D1, "Option B-2"),
        ]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)

        ambiguous = [g for g in grouped if g.tier == GroupedMatchTier.GROUPED_AMBIGUOUS]
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]

        assert len(ambiguous) >= 1, "At least one AMBIGUOUS result must be emitted"
        assert len(committed) == 0, "No group must be silently committed when ambiguous"

    def test_ambiguous_group_has_zero_confidence(self):
        bank = [_bank(600.00, _D0)]
        ledger = [
            _ledger(300.00, _D0), _ledger(300.00, _D1),
            _ledger(400.00, _D0), _ledger(200.00, _D1),
        ]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        for grp in grouped:
            if grp.tier == GroupedMatchTier.GROUPED_AMBIGUOUS:
                assert grp.confidence == pytest.approx(0.0)

    def test_ambiguous_transactions_remain_in_unmatched_pool(self):
        """Transactions in ambiguous groups must NOT be removed from the unmatched bank list."""
        bank = [_bank(600.00, _D0)]
        ledger = [
            _ledger(300.00, _D0), _ledger(300.00, _D1),
            _ledger(400.00, _D0), _ledger(200.00, _D1),
        ]
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)

        # The bank transaction must appear as UNMATCHED in 1:1 results
        # (since no group was committed)
        unmatched_ids = {r.bank_transaction.transaction_id
                         for r in one_to_one if r.tier == MatchTier.NONE}
        assert bank[0].transaction_id in unmatched_ids

    def test_l4_escalates_ambiguous_group_with_high_priority(self):
        bank = [_bank(600.00, _D0)]
        ledger = [
            _ledger(300.00, _D0), _ledger(300.00, _D1),
            _ledger(400.00, _D0), _ledger(200.00, _D1),
        ]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)

        dl = DecisionLayer()
        escalations = dl.process_grouped_results(grouped)

        high_prio = [e for e in escalations if e.priority == "high"]
        assert len(high_prio) >= 1
        reasons = {e.reason for e in escalations}
        assert EscalationReason.GROUPED_MATCH_REVIEW in reasons


# ---------------------------------------------------------------------------
# 6. No valid group → transactions remain unmatched
# ---------------------------------------------------------------------------

class TestNoValidGroup:
    def test_amounts_that_dont_sum_remain_unmatched(self):
        """Bank 500 vs ledger 300+150=450 → delta 50 >> tolerance → no group."""
        bank = [_bank(500.00, _D0)]
        ledger = [_ledger(300.00, _D0), _ledger(150.00, _D1)]
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 0
        unmatched = [r for r in one_to_one if r.tier == MatchTier.NONE]
        assert any(r.bank_transaction.transaction_id == bank[0].transaction_id
                   for r in unmatched)

    def test_single_candidate_not_a_group(self):
        """Only one ledger candidate within date window → not a group (min size=2)."""
        bank = [_bank(300.00, _D0)]
        ledger = [_ledger(300.00, _D0)]   # exact 1:1 if descriptions match; irrelevant otherwise
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 0

    def test_no_candidates_within_date_window(self):
        """All ledger entries are outside the date window → no grouped match."""
        bank = [_bank(600.00, _D0)]
        far_date = _D0 + timedelta(days=_GROUP_DATE_WINDOW_DAYS + 5)
        ledger = [_ledger(300.00, far_date), _ledger(300.00, far_date + timedelta(days=1))]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 0


# ---------------------------------------------------------------------------
# 7. Existing 1:1 exact and fuzzy behavior unchanged
# ---------------------------------------------------------------------------

class TestExistingBehaviorUnchanged:
    def test_exact_one_to_one_still_works(self):
        ref = "INV-001"
        bank = [_bank(500.00, _D0, ref=ref)]
        ledger = [_ledger(500.00, _D0, ref=ref)]
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 0
        assert len(one_to_one) == 1
        assert one_to_one[0].tier == MatchTier.EXACT

    def test_fuzzy_one_to_one_still_works(self):
        bank = [_bank(500.00, _D0, "Supplier payment")]
        ledger = [_ledger(500.00, _D1, "Supplier payment")]   # date tolerance
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 0
        fuzzy = [r for r in one_to_one if r.tier == MatchTier.FUZZY]
        assert len(fuzzy) == 1

    def test_exact_match_takes_priority_over_grouped(self):
        """If a transaction can be matched exactly 1:1, it must not be
        consumed by a grouped match."""
        ref = "REF-999"
        bank_exact = _bank(1200.00, _D0, ref=ref)
        bank_grouped_helper = _bank(1200.00, _D1)
        ledger_exact = _ledger(1200.00, _D0, ref=ref)
        ledger_for_group = _ledger(2400.00, _D0)  # could form a group with the two bank txns

        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(
            [bank_exact, bank_grouped_helper],
            [ledger_exact, ledger_for_group],
        )

        # bank_exact must be exactly matched to ledger_exact
        exact_results = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        assert any(
            r.bank_transaction.transaction_id == bank_exact.transaction_id
            for r in exact_results
        )

    def test_unmatched_transaction_escalated_as_before(self):
        bank = [_bank(999.00, _D0)]
        ledger = []   # nothing on ledger side
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 0
        assert one_to_one[0].tier == MatchTier.NONE

    def test_empty_bank_returns_empty(self):
        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions([], [_ledger(100.00, _D0)])
        assert one_to_one == []
        assert grouped == []

    def test_mixed_scenario_exact_and_grouped(self):
        """Some transactions match exactly; others form a grouped settlement."""
        ref = "REF-X"
        bank_exact = _bank(100.00, _D0, ref=ref)
        bank_g1 = _bank(300.00, _D0)
        bank_g2 = _bank(300.00, _D1)
        ledger_exact = _ledger(100.00, _D0, ref=ref)
        ledger_group = _ledger(600.00, _D0)

        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(
            [bank_exact, bank_g1, bank_g2],
            [ledger_exact, ledger_group],
        )

        exact_1_1 = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        assert len(exact_1_1) == 1
        assert exact_1_1[0].bank_transaction.transaction_id == bank_exact.transaction_id

        assert len(grouped) == 1
        assert grouped[0].pattern == GroupedMatchPattern.MANY_TO_ONE


# ---------------------------------------------------------------------------
# 8. Anomaly gate correctly accounts for grouped matches
# ---------------------------------------------------------------------------

class TestAnomalyGateWithGroupedMatches:
    def test_grouped_matched_txns_dont_inflate_unmatched_ratio(self):
        """With grouped matching consuming most bank transactions, the
        anomaly gate should NOT fire even if match_results has few entries."""
        # 4 bank transactions: 2 form a group (→ grouped), 2 are unmatched
        # Without grouped accounting: 2 unmatched / 2 in match_results = 100% → anomaly
        # With grouped accounting:    2 unmatched / 4 total = 50% → no anomaly
        bank = [
            _bank(500.00, _D0, "Grp part 1"),
            _bank(500.00, _D1, "Grp part 2"),
            _bank(999.00, _D0, "Unmatched A"),
            _bank(998.00, _D0, "Unmatched B"),
        ]
        ledger = [_ledger(1000.00, _D0, "Ledger one")]

        engine = MatchingEngine()
        one_to_one, grouped = engine.match_transactions(bank, ledger)

        dl = DecisionLayer()
        # Should NOT raise AnomalyDetectedError
        auto_fixes, escalations = dl.process_match_results(
            one_to_one, bank, ledger,
            total_bank_count=len(bank),
        )
        # Unmatched escalations should be 2 (for the two truly unmatched txns)
        unmatched_esc = [
            e for e in escalations
            if e.reason == EscalationReason.UNMATCHED_BANK_TRANSACTION
        ]
        assert len(unmatched_esc) == 2


# ---------------------------------------------------------------------------
# 9. L4 escalations for every committed grouped match
# ---------------------------------------------------------------------------

class TestL4GroupedEscalations:
    def test_every_committed_group_generates_one_escalation(self):
        bank = [_bank(600.00, _D0), _bank(400.00, _D0)]
        ledger = [
            _ledger(300.00, _D0), _ledger(300.00, _D1),  # 1:N for bank[0]
            _ledger(200.00, _D0), _ledger(200.00, _D1),  # 1:N for bank[1]
        ]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)

        dl = DecisionLayer()
        escalations = dl.process_grouped_results(grouped)

        grouped_esc = [
            e for e in escalations
            if e.reason == EscalationReason.GROUPED_MATCH_REVIEW
        ]
        assert len(grouped_esc) == len(grouped)

    def test_grouped_escalation_description_contains_ids(self):
        bank = [_bank(600.00, _D0)]
        ledger = [_ledger(300.00, _D0), _ledger(300.00, _D1)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)

        dl = DecisionLayer()
        escalations = dl.process_grouped_results(grouped)
        assert len(escalations) == 1
        desc = escalations[0].description
        # All participating transaction IDs appear in the escalation description
        for b in grouped[0].bank_transactions:
            assert b.transaction_id in desc
        for l in grouped[0].ledger_transactions:
            assert l.transaction_id in desc

    def test_exact_grouped_has_normal_priority(self):
        bank = [_bank(600.00, _D0)]
        ledger = [_ledger(300.00, _D0), _ledger(300.00, _D1)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        dl = DecisionLayer()
        escalations = dl.process_grouped_results(grouped)
        assert escalations[0].priority == "normal"


# ---------------------------------------------------------------------------
# 10. Group size and date window safeguards
# ---------------------------------------------------------------------------

class TestSafeguards:
    def test_group_size_above_max_is_not_formed(self):
        """More than MAX_GROUP_SIZE ledger entries should not produce a group
        for a single bank transaction."""
        group_size = _MAX_GROUP_SIZE + 2  # e.g. 7 entries
        per_entry = 100.00
        bank_amount = per_entry * group_size
        bank = [_bank(bank_amount, _D0)]
        ledger = [_ledger(per_entry, _D0 + timedelta(days=i)) for i in range(group_size)]

        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)

        # No group should be formed because:
        # - groups of size ≤ MAX_GROUP_SIZE won't sum to bank_amount
        # - (6 × 100 = 600 ≠ 700 for MAX_GROUP_SIZE=5; 7×100=700)
        # The only combo that sums correctly is all 7, which exceeds the limit.
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 0, (
            f"No committed group expected when {group_size} items exceed MAX_GROUP_SIZE={_MAX_GROUP_SIZE}"
        )

    def test_candidate_outside_date_window_excluded(self):
        """A ledger entry beyond GROUP_DATE_WINDOW_DAYS must not participate."""
        bank = [_bank(600.00, _D0)]
        # One candidate inside window, one outside
        inside = _ledger(300.00, _D0)
        outside = _ledger(300.00, _D0 + timedelta(days=_GROUP_DATE_WINDOW_DAYS + 2))

        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, [inside, outside])

        # The only valid sum is inside+outside = 600, but outside is excluded
        # → no group can be formed
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 0

    def test_zero_amount_bank_skipped(self):
        """Zero-amount bank transactions are skipped for grouped matching."""
        bank = [_bank(0.00, _D0)]
        ledger = [_ledger(0.00, _D0), _ledger(0.00, _D0)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 0

    def test_transactions_not_double_claimed_across_groups(self):
        """A ledger transaction committed to one group must not appear in another."""
        # bank_a and bank_b each exactly split ledger_X, but only one group wins.
        ledger_X = _ledger(600.00, _D0)
        bank_a = _bank(300.00, _D0)
        bank_b = _bank(300.00, _D1)
        bank_c = _bank(300.00, _D2)  # third payment — bank_b + bank_c also = 600

        engine = MatchingEngine()
        _, grouped = engine.match_transactions(
            [bank_a, bank_b, bank_c],
            [ledger_X],
        )

        # Multiple combos sum to 600: (a,b), (a,c), (b,c) → ambiguous
        # OR only unambiguous ones committed, no double-claiming
        claimed_ledger_ids: list[str] = []
        for grp in grouped:
            if grp.tier != GroupedMatchTier.GROUPED_AMBIGUOUS:
                for l in grp.ledger_transactions:
                    claimed_ledger_ids.append(l.transaction_id)

        # Each ledger ID appears at most once across committed groups
        assert len(claimed_ledger_ids) == len(set(claimed_ledger_ids))

    def test_requires_review_always_true(self):
        """ALL grouped matches must have requires_review=True."""
        bank = [_bank(400.00, _D0)]
        ledger = [_ledger(200.00, _D0), _ledger(200.00, _D1)]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        for grp in grouped:
            assert grp.requires_review is True
