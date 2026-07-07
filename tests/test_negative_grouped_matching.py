"""
Tests for negative-amount (refund / reversal / credit) grouped matching.

Covers:
    N01  Symmetric negative 1:N (one bank credit = sum of many ledger credits)
         produces a GroupedMatchResult with GROUPED_EXACT tier and signed totals.
    N02  Symmetric negative N:1 (many bank credits = one ledger reversal)
         produces a GroupedMatchResult with GROUPED_EXACT tier and signed totals.
    N03  Symmetric negative 1:N with a fuzzy delta produces GROUPED_FUZZY tier.
    N04  Negative bank transaction with NO matching ledger group falls through
         to MatchTier.NONE and is escalated with
         EscalationReason.NEGATIVE_AMOUNT_REQUIRES_REVIEW — NOT
         UNMATCHED_BANK_TRANSACTION.
    N05  Mixed-sign case (negative bank anchor, positive ledger candidates) does
         NOT produce a grouped match.
    N06  Positive bank transaction with positive ledger candidates still works
         normally (regression guard).
    N07  Zero-amount bank transactions are still excluded from grouped matching
         and produce NO escalation at all (existing behaviour preserved).
    N08  Ambiguity detection applies identically to negative grouped patterns
         — two valid negative groupings for the same bank transaction escalate
         as GROUPED_AMBIGUOUS and are never silently committed.
    N09  Negative grouped result carries correctly signed bank_total /
         ledger_total / amount_delta in the GroupedMatchResult schema.
    N10  The rationale string on a negative grouped result explicitly mentions
         "refund/reversal", giving the auditor immediate context.
    N11  Positive NONE escalations still use UNMATCHED_BANK_TRANSACTION
         (confirms L4 branching does not regress positive unmatched behaviour).
    N12  Negative exact 1:1 match (bank −300 / ledger −300 same date) continues
         to be resolved by the existing Tier-1 exact pass — the negative
         grouped pass must not double-claim it.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.layers.l3_matching import MatchingEngine, _GROUP_DATE_WINDOW_DAYS
from app.layers.l4_decision import DecisionLayer
from app.schemas.transaction import (
    EscalationReason,
    GroupedMatchTier,
    MatchTier,
    Transaction,
    TransactionSource,
    TransactionStatus,
)

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

_ENGINE = MatchingEngine()
_DECISION = DecisionLayer()
_D0 = date(2026, 3, 1)


def _bank(amount: float, d: date = _D0, ref: str = "") -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=d,
        description="Bank payment",
        amount=Decimal(str(amount)),
        source=TransactionSource.BANK,
        original_reference=ref or None,
    )


def _ledger(amount: float, d: date = _D0, ref: str = "") -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=d,
        description="Ledger entry",
        amount=Decimal(str(amount)),
        source=TransactionSource.LEDGER,
        original_reference=ref or None,
    )


# ---------------------------------------------------------------------------
# N01  Symmetric negative 1:N — exact
# ---------------------------------------------------------------------------

class TestNegative1NExact:
    """Bank credit of −600 is covered by three ledger credit entries (−100, −200, −300)."""

    def _build(self):
        b = _bank(-600.00, _D0)
        l1 = _ledger(-100.00, _D0)
        l2 = _ledger(-200.00, _D0 + timedelta(days=1))
        l3 = _ledger(-300.00, _D0 + timedelta(days=2))
        return [b], [l1, l2, l3]

    def test_grouped_result_is_produced(self):
        bank, ledger = self._build()
        _, grouped = _ENGINE.match_transactions(bank, ledger)
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 1, f"Expected 1 committed group, got {len(committed)}"

    def test_tier_is_grouped_exact(self):
        bank, ledger = self._build()
        _, grouped = _ENGINE.match_transactions(bank, ledger)
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert committed[0].tier == GroupedMatchTier.GROUPED_EXACT

    def test_bank_transaction_not_in_unmatched(self):
        """The bank credit must be consumed by the grouped pass, not left in NONE."""
        bank, ledger = self._build()
        one_to_one, _ = _ENGINE.match_transactions(bank, ledger)
        none_bank_ids = {
            r.bank_transaction.transaction_id
            for r in one_to_one
            if r.tier == MatchTier.NONE
        }
        assert bank[0].transaction_id not in none_bank_ids


# ---------------------------------------------------------------------------
# N02  Symmetric negative N:1 — exact
# ---------------------------------------------------------------------------

class TestNegativeN1Exact:
    """Two bank credits (−150, −250) match a single ledger reversal of −400."""

    def _build(self):
        b1 = _bank(-150.00, _D0)
        b2 = _bank(-250.00, _D0 + timedelta(days=1))
        l = _ledger(-400.00, _D0)
        return [b1, b2], [l]

    def test_grouped_result_is_produced(self):
        bank, ledger = self._build()
        _, grouped = _ENGINE.match_transactions(bank, ledger)
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 1

    def test_tier_is_grouped_exact(self):
        bank, ledger = self._build()
        _, grouped = _ENGINE.match_transactions(bank, ledger)
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert committed[0].tier == GroupedMatchTier.GROUPED_EXACT

    def test_both_bank_transactions_consumed(self):
        bank, ledger = self._build()
        one_to_one, _ = _ENGINE.match_transactions(bank, ledger)
        none_ids = {
            r.bank_transaction.transaction_id
            for r in one_to_one
            if r.tier == MatchTier.NONE
        }
        assert bank[0].transaction_id not in none_ids
        assert bank[1].transaction_id not in none_ids


# ---------------------------------------------------------------------------
# N03  Symmetric negative 1:N — fuzzy delta
# ---------------------------------------------------------------------------

class TestNegative1NFuzzy:
    """Bank credit of −600 vs ledger credits summing to −600.03 (beyond exact
    rounding_tolerance 0.02, within 2× scaled tolerance 0.04 for k=2)."""

    def _build(self):
        b = _bank(-600.00, _D0)
        # Two ledger entries summing to −600.03: delta = 0.03
        l1 = _ledger(-300.00, _D0)
        l2 = _ledger(-300.03, _D0 + timedelta(days=1))
        return [b], [l1, l2]

    def test_tier_is_grouped_fuzzy(self):
        bank, ledger = self._build()
        _, grouped = _ENGINE.match_transactions(bank, ledger)
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 1
        assert committed[0].tier == GroupedMatchTier.GROUPED_FUZZY


# ---------------------------------------------------------------------------
# N04  Unmatched negative → NEGATIVE_AMOUNT_REQUIRES_REVIEW
# ---------------------------------------------------------------------------

class TestNegativeUnmatchedEscalation:
    """A negative bank transaction with no matching ledger group must be
    escalated with NEGATIVE_AMOUNT_REQUIRES_REVIEW, not the generic
    UNMATCHED_BANK_TRANSACTION."""

    def test_escalation_reason_is_specific(self):
        bank = [_bank(-500.00, _D0)]
        ledger = [_ledger(200.00, _D0)]  # positive — no sign-consistent group possible

        one_to_one, grouped = _ENGINE.match_transactions(bank, ledger)
        decision = DecisionLayer()
        # Use total_bank_count=10 so the single unmatched transaction stays below
        # the 50% anomaly gate threshold (1/10 = 10%).
        auto_fixes, escalations = decision.process_match_results(
            one_to_one, bank, ledger, total_bank_count=10
        )
        reasons = {e.reason for e in escalations}
        assert EscalationReason.NEGATIVE_AMOUNT_REQUIRES_REVIEW in reasons, (
            f"Expected NEGATIVE_AMOUNT_REQUIRES_REVIEW; got: {reasons}"
        )
        assert EscalationReason.UNMATCHED_BANK_TRANSACTION not in reasons

    def test_escalation_priority_is_high(self):
        """Negative unmatched transactions escalate at 'high' priority."""
        bank = [_bank(-500.00, _D0)]
        ledger = []

        one_to_one, grouped = _ENGINE.match_transactions(bank, ledger)
        decision = DecisionLayer()
        _, escalations = decision.process_match_results(
            one_to_one, bank, ledger, total_bank_count=10
        )
        neg_esc = [
            e for e in escalations
            if e.reason == EscalationReason.NEGATIVE_AMOUNT_REQUIRES_REVIEW
        ]
        assert len(neg_esc) == 1
        assert neg_esc[0].priority == "high"

    def test_description_mentions_refund_or_reversal(self):
        bank = [_bank(-250.00, _D0)]
        ledger = []

        one_to_one, _ = _ENGINE.match_transactions(bank, ledger)
        decision = DecisionLayer()
        _, escalations = decision.process_match_results(
            one_to_one, bank, ledger, total_bank_count=10
        )
        neg_esc = [
            e for e in escalations
            if e.reason == EscalationReason.NEGATIVE_AMOUNT_REQUIRES_REVIEW
        ]
        desc = neg_esc[0].description.lower()
        assert "refund" in desc or "reversal" in desc or "credit" in desc


# ---------------------------------------------------------------------------
# N05  Mixed-sign case must NOT produce a grouped match
# ---------------------------------------------------------------------------

class TestMixedSignNotGrouped:
    """A negative bank entry must NOT be matched against positive ledger entries.
    Mixed-sign grouping is explicitly out of scope and must not occur silently."""

    def test_negative_bank_positive_ledger_no_group(self):
        b = _bank(-600.00, _D0)
        # Positive ledger entries that sum to 600 — must NOT be grouped
        l1 = _ledger(300.00, _D0)
        l2 = _ledger(300.00, _D0 + timedelta(days=1))

        _, grouped = _ENGINE.match_transactions([b], [l1, l2])
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert committed == [], (
            "Mixed-sign grouping (negative bank + positive ledger) must never be committed."
        )

    def test_positive_bank_negative_ledger_no_group(self):
        b = _bank(600.00, _D0)
        l1 = _ledger(-300.00, _D0)
        l2 = _ledger(-300.00, _D0 + timedelta(days=1))

        _, grouped = _ENGINE.match_transactions([b], [l1, l2])
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert committed == [], (
            "Mixed-sign grouping (positive bank + negative ledger) must never be committed."
        )


# ---------------------------------------------------------------------------
# N06  Positive grouped matching still works (regression guard)
# ---------------------------------------------------------------------------

class TestPositiveGroupedRegressionGuard:
    """Existing positive 1:N and N:1 patterns must be unaffected."""

    def test_positive_1n_still_works(self):
        b = _bank(600.00, _D0)
        l1 = _ledger(100.00, _D0)
        l2 = _ledger(200.00, _D0 + timedelta(days=1))
        l3 = _ledger(300.00, _D0 + timedelta(days=2))

        _, grouped = _ENGINE.match_transactions([b], [l1, l2, l3])
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 1
        assert committed[0].tier == GroupedMatchTier.GROUPED_EXACT

    def test_positive_n1_still_works(self):
        b1 = _bank(150.00, _D0)
        b2 = _bank(250.00, _D0 + timedelta(days=1))
        l = _ledger(400.00, _D0)

        _, grouped = _ENGINE.match_transactions([b1, b2], [l])
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 1
        assert committed[0].tier == GroupedMatchTier.GROUPED_EXACT


# ---------------------------------------------------------------------------
# N07  Zero-amount transactions excluded without escalation
# ---------------------------------------------------------------------------

class TestZeroAmountExclusion:
    """Zero-amount bank transactions must not enter grouped matching and must
    generate no escalation (consistent with existing L4 behaviour)."""

    def test_zero_bank_not_escalated(self):
        bank = [_bank(0.00, _D0)]
        ledger = []

        one_to_one, grouped = _ENGINE.match_transactions(bank, ledger)
        decision = DecisionLayer()
        # total_bank_count=10 keeps 1 unmatched at 10%, below the anomaly gate.
        _, escalations = decision.process_match_results(
            one_to_one, bank, ledger, total_bank_count=10
        )
        # Zero-amount transactions must not trigger any escalation.
        assert escalations == []

    def test_zero_bank_not_in_grouped(self):
        bank = [_bank(0.00, _D0)]
        ledger = [_ledger(0.00, _D0), _ledger(0.00, _D0 + timedelta(days=1))]
        _, grouped = _ENGINE.match_transactions(bank, ledger)
        assert grouped == []


# ---------------------------------------------------------------------------
# N08  Ambiguity applies to negative grouped patterns
# ---------------------------------------------------------------------------

class TestNegativeGroupedAmbiguity:
    """When two valid negative groupings exist for the same bank credit, both
    must be flagged GROUPED_AMBIGUOUS and no group committed."""

    def test_ambiguous_negative_groups_not_committed(self):
        # Bank credit of −600 can be formed by:
        #   combo A: l1(−300) + l2(−300)
        #   combo B: l3(−400) + l4(−200)
        b = _bank(-600.00, _D0)
        l1 = _ledger(-300.00, _D0)
        l2 = _ledger(-300.00, _D0 + timedelta(days=1))
        l3 = _ledger(-400.00, _D0)
        l4 = _ledger(-200.00, _D0 + timedelta(days=1))

        _, grouped = _ENGINE.match_transactions([b], [l1, l2, l3, l4])
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        ambiguous = [g for g in grouped if g.tier == GroupedMatchTier.GROUPED_AMBIGUOUS]

        assert committed == [], "Ambiguous negative group must never be silently committed."
        assert len(ambiguous) >= 1, "Ambiguous negative group must produce GROUPED_AMBIGUOUS result."


# ---------------------------------------------------------------------------
# N09  GroupedMatchResult carries correctly signed totals
# ---------------------------------------------------------------------------

class TestNegativeGroupedResultSignedTotals:
    """bank_total and ledger_total in the result must carry the original
    negative sign, not the absolute value used internally for matching."""

    def test_bank_total_is_negative(self):
        b = _bank(-600.00, _D0)
        l1 = _ledger(-250.00, _D0)
        l2 = _ledger(-350.00, _D0 + timedelta(days=1))

        _, grouped = _ENGINE.match_transactions([b], [l1, l2])
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 1
        assert committed[0].bank_total < 0, (
            f"bank_total must be negative; got {committed[0].bank_total}"
        )
        assert committed[0].ledger_total < 0, (
            f"ledger_total must be negative; got {committed[0].ledger_total}"
        )

    def test_amount_delta_is_non_negative(self):
        b = _bank(-600.00, _D0)
        l1 = _ledger(-250.00, _D0)
        l2 = _ledger(-350.00, _D0 + timedelta(days=1))

        _, grouped = _ENGINE.match_transactions([b], [l1, l2])
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert committed[0].amount_delta >= 0, "amount_delta must always be ≥ 0."


# ---------------------------------------------------------------------------
# N10  Rationale string explicitly mentions refund/reversal
# ---------------------------------------------------------------------------

class TestNegativeGroupedRationale:
    """The grouping_rationale on a committed negative group must contain the
    word 'refund' or 'reversal' so the audit trail is self-explanatory."""

    def test_rationale_mentions_refund_or_reversal(self):
        b = _bank(-600.00, _D0)
        l1 = _ledger(-200.00, _D0)
        l2 = _ledger(-400.00, _D0 + timedelta(days=1))

        _, grouped = _ENGINE.match_transactions([b], [l1, l2])
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 1
        rationale_lower = committed[0].grouping_rationale.lower()
        assert "refund" in rationale_lower or "reversal" in rationale_lower, (
            f"Rationale must mention refund/reversal: {committed[0].grouping_rationale}"
        )


# ---------------------------------------------------------------------------
# N11  Positive NONE still produces UNMATCHED_BANK_TRANSACTION
# ---------------------------------------------------------------------------

class TestPositiveUnmatchedRegressionGuard:
    """Positive unmatched bank transactions must still escalate with the
    existing UNMATCHED_BANK_TRANSACTION reason — the L4 branch must not
    accidentally reroute them."""

    def test_positive_none_reason_unchanged(self):
        bank = [_bank(500.00, _D0)]
        ledger = []

        one_to_one, _ = _ENGINE.match_transactions(bank, ledger)
        decision = DecisionLayer()
        _, escalations = decision.process_match_results(
            one_to_one, bank, ledger, total_bank_count=10
        )
        reasons = {e.reason for e in escalations}
        assert EscalationReason.UNMATCHED_BANK_TRANSACTION in reasons
        assert EscalationReason.NEGATIVE_AMOUNT_REQUIRES_REVIEW not in reasons


# ---------------------------------------------------------------------------
# N12  Negative exact 1:1 is NOT double-claimed by the grouped pass
# ---------------------------------------------------------------------------

class TestNegativeExact1to1NotDoubleConsumed:
    """If a bank credit of −300 has an exact ledger entry of −300 on the same
    date, Tier-1 exact matching must consume it.  The negative grouped pass
    must never claim it a second time or produce a spurious grouped result."""

    def test_exact_negative_pair_resolved_by_tier1(self):
        b = _bank(-300.00, _D0, ref="REF-NEG-001")
        l = _ledger(-300.00, _D0, ref="REF-NEG-001")

        one_to_one, grouped = _ENGINE.match_transactions([b], [l])

        exact_matches = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        committed_grouped = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]

        assert len(exact_matches) == 1, "Exact negative pair must produce a Tier-1 exact match."
        assert committed_grouped == [], "Tier-1 matched transactions must not appear in grouped results."

    def test_no_double_claim_in_grouped_pass(self):
        """A bank credit matched by Tier-1 exact matching must not be claimed
        again by the negative grouped pass.  We use an explicit reference so
        that the exact match is triggered despite mismatching descriptions."""
        ref = "REF-NEG-DOUBLE-CHECK"
        b = _bank(-300.00, _D0, ref=ref)
        l_exact = _ledger(-300.00, _D0, ref=ref)
        # A spare negative ledger entry that *could* form a group if b were
        # still available in the grouped pass — but it must not be.
        l_extra = _ledger(-150.00, _D0 + timedelta(days=1))

        one_to_one, grouped = _ENGINE.match_transactions([b], [l_exact, l_extra])

        claimed_ledger_ids = {
            r.ledger_transaction.transaction_id
            for r in one_to_one
            if r.ledger_transaction is not None
        }
        # l_exact must be consumed by Tier-1 exact matching.
        assert l_exact.transaction_id in claimed_ledger_ids, (
            "Exact negative 1:1 pair should be matched at Tier-1."
        )

        # The grouped pass must not claim l_exact a second time.
        for g in grouped:
            for lt in g.ledger_transactions:
                assert lt.transaction_id != l_exact.transaction_id, (
                    "A Tier-1 matched ledger entry must not appear in any grouped result."
                )
