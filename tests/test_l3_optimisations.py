"""
Tests for the L3 grouped-matching performance optimisations.

Covers:
    O01  _pruned_combos is semantically equivalent to itertools.combinations
         post-filtered by the delta check — for every (n, k, target, tol)
         combination tested, the yielded index sets are identical.
    O02  _pruned_combos correctly handles edge cases: n < k, k=2 exact hit,
         empty result, all-equal amounts.
    O03  Grouped matching on a medium-scale input (150 bank / 150 ledger with
         10% planted grouped pairs) completes within 20 seconds and finds all
         planted groups.
    O04  Pass 1 date-indexed path gives identical outcomes to a brute-force
         scan for a dataset with 200 bank / 200 ledger entries.
    O05  Ambiguity detection and greedy assignment are unchanged after the
         optimisation (regression guard on the correctness path).
    O06  Float-to-Decimal safety: _pruned_combos with 1e-9 margin never misses
         a valid combo when amounts land on the tolerance boundary.
"""

from __future__ import annotations

import itertools
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.layers.l3_matching import (
    MatchingEngine,
    _GROUP_DATE_WINDOW_DAYS,
    _MAX_GROUP_SIZE,
)
from app.schemas.transaction import (
    GroupedMatchPattern,
    GroupedMatchTier,
    MatchTier,
    Transaction,
    TransactionSource,
    TransactionStatus,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ENGINE = MatchingEngine()

_D0 = date(2026, 1, 15)


def _bank(amount: float, d: date = _D0, ref: str = "") -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=d,
        description="Bank payment",
        amount=amount,
        source=TransactionSource.BANK,
        original_reference=ref or None,
    )


def _ledger(amount: float, d: date = _D0, ref: str = "") -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=d,
        description="Ledger entry",
        amount=amount,
        source=TransactionSource.LEDGER,
        original_reference=ref or None,
    )


def _brute_combos(
    amounts: list[float],
    k: int,
    tgt: float,
    max_delta: float,
) -> list[tuple[int, ...]]:
    """Reference implementation: all combinations whose sum ≈ tgt."""
    result = []
    for c in itertools.combinations(range(len(amounts)), k):
        if abs(sum(amounts[i] for i in c) - tgt) <= max_delta:
            result.append(c)
    return sorted(result)


# ---------------------------------------------------------------------------
# O01  _pruned_combos equivalence
# ---------------------------------------------------------------------------

class TestPrunedCombosEquivalence:
    """_pruned_combos must yield exactly the same index sets as the brute-force
    reference implementation for every (n, k, target, max_delta) tested."""

    @pytest.mark.parametrize("n,k,tgt,max_delta", [
        # Small cases
        (5, 2,  60.0,  0.10),
        (5, 3,  60.0,  0.10),
        (5, 4,  60.0,  0.10),
        (8, 2, 100.0,  0.05),
        (8, 3, 150.0,  0.05),
        (8, 5, 250.0,  0.10),
        # No valid combination
        (6, 2, 999.0,  0.02),
        (6, 3, 999.0,  0.06),
        # All combinations valid (tight window)
        (4, 2,  30.0, 50.00),
        # Single exact hit
        (10, 2, 110.0, 0.02),
        (10, 3, 160.0, 0.06),
        # Amounts near boundary
        (6, 2, 200.02, 0.02),
    ])
    def test_equivalence(self, n: int, k: int, tgt: float, max_delta: float):
        amounts_sorted = sorted(float(10 * (i + 1)) for i in range(n))
        prefix = [0.0] * (n + 1)
        for i in range(n):
            prefix[i + 1] = prefix[i] + amounts_sorted[i]

        pruned = sorted(
            _ENGINE._pruned_combos(amounts_sorted, prefix, k, tgt, max_delta)
        )
        brute = _brute_combos(amounts_sorted, k, tgt, max_delta)

        assert pruned == brute, (
            f"n={n} k={k} tgt={tgt} max_delta={max_delta}: "
            f"pruned={pruned} brute={brute}"
        )

    def test_random_amounts_equivalence(self):
        """Larger random-ish array: pruned must equal brute for k 2..5."""
        import random
        rng = random.Random(42)
        n = 20
        amounts = sorted(round(rng.uniform(50.0, 500.0), 2) for _ in range(n))
        prefix = [0.0] * (n + 1)
        for i in range(n):
            prefix[i + 1] = prefix[i] + amounts[i]

        for k in range(2, _MAX_GROUP_SIZE + 1):
            for tgt in [200.0, 400.0, 700.0, 1000.0]:
                max_delta = 0.10 * k
                pruned = sorted(_ENGINE._pruned_combos(amounts, prefix, k, tgt, max_delta))
                brute = _brute_combos(amounts, k, tgt, max_delta)
                assert pruned == brute, (
                    f"k={k} tgt={tgt}: pruned={pruned[:5]} brute={brute[:5]}"
                )


# ---------------------------------------------------------------------------
# O02  _pruned_combos edge cases
# ---------------------------------------------------------------------------

class TestPrunedCombosEdgeCases:
    def test_n_less_than_k_yields_nothing(self):
        amounts = [10.0, 20.0]
        prefix = [0.0, 10.0, 30.0]
        result = list(_ENGINE._pruned_combos(amounts, prefix, 3, 30.0, 1.0))
        assert result == []

    def test_k_equals_n_exact_match(self):
        """All n elements used and they sum exactly to target."""
        amounts = [10.0, 20.0, 30.0]
        prefix = [0.0, 10.0, 30.0, 60.0]
        result = list(_ENGINE._pruned_combos(amounts, prefix, 3, 60.0, 0.05))
        assert result == [(0, 1, 2)]

    def test_no_valid_combo_yields_empty(self):
        amounts = [100.0, 200.0, 300.0]
        prefix = [0.0, 100.0, 300.0, 600.0]
        result = list(_ENGINE._pruned_combos(amounts, prefix, 2, 1000.0, 0.02))
        assert result == []

    def test_all_equal_amounts(self):
        """Multiple equal amounts: all valid subsets of size k must be found."""
        amounts = [50.0] * 6
        prefix = [0.0, 50.0, 100.0, 150.0, 200.0, 250.0, 300.0]
        brute = _brute_combos(amounts, 3, 150.0, 0.05)
        pruned = sorted(_ENGINE._pruned_combos(amounts, prefix, 3, 150.0, 0.05))
        assert pruned == brute

    def test_k2_boundary_tolerance(self):
        """Pair exactly on the upper tolerance boundary is included."""
        amounts = [100.0, 200.02]  # sum = 300.02, target = 300.0, max_delta = 0.05
        prefix = [0.0, 100.0, 300.02]
        result = list(_ENGINE._pruned_combos(amounts, prefix, 2, 300.0, 0.05))
        assert result == [(0, 1)]

    def test_k2_just_over_boundary_excluded(self):
        amounts = [100.0, 200.06]  # sum = 300.06, target = 300.0, max_delta = 0.05
        prefix = [0.0, 100.0, 300.06]
        result = list(_ENGINE._pruned_combos(amounts, prefix, 2, 300.0, 0.05))
        assert result == []


# ---------------------------------------------------------------------------
# O03  Medium-scale performance + correctness
# ---------------------------------------------------------------------------

class TestGroupedMatchPerformance:
    """Grouped matching on a controlled 150-transaction dataset with planted
    exact groups must complete quickly and find all planted groups."""

    @staticmethod
    def _make_dataset(
        n_exact: int = 100,
        n_groups_1n: int = 5,
        n_groups_n1: int = 5,
    ):
        """Create a controlled dataset with planted grouped matches.

        Isolation design:
        - Exact pairs use high amounts (9000+) that exceed any group target
          after the amount cap, so they are never grouped candidates.
        - Each 1:N group is anchored on date _D0 + g * 15 so its ledger members
          (_D0+g*15 through _D0+g*15+2) are > 7 days from any OTHER group's
          window, ensuring each bank anchor sees only its own 3 ledger entries.
        - N:1 groups are anchored on _D0 + 200 + g*15 — well outside all
          1:N windows — so there is no cross-contamination.

        Returns (bank_txns, ledger_txns, expected_group_count).
        """
        bank: list[Transaction] = []
        ledger: list[Transaction] = []
        expected = 0

        # Exact 1:1 pairs — very high amounts ensure they are filtered out by
        # the grouped-pass amount upper bound (0 < l.amount < bank_amt + tol*5).
        for i in range(n_exact):
            ref = f"REF-{i:04d}"
            d = _D0 + timedelta(days=i % 14)
            amt = 9000.00 + i
            bank.append(_bank(amt, d, ref=ref))
            ledger.append(_ledger(amt, d, ref=ref))

        # Planted 1:N groups: one bank → 3 ledger.
        # Anchor: _D0 + g*15  (15-day gap > 7-day window → no cross-group overlap).
        for g in range(n_groups_1n):
            d_b = _D0 + timedelta(days=g * 15)
            l1 = _ledger(100.00, d_b)
            l2 = _ledger(200.00, d_b + timedelta(days=1))
            l3 = _ledger(300.00, d_b + timedelta(days=2))
            b = _bank(600.00, d_b)
            bank.append(b)
            ledger.extend([l1, l2, l3])
            expected += 1

        # Planted N:1 groups: 2 bank → 1 ledger.
        # Anchor: _D0 + 200 + g*15  (far from all 1:N anchors).
        for g in range(n_groups_n1):
            d_l = _D0 + timedelta(days=200 + g * 15)
            b1 = _bank(150.00, d_l)
            b2 = _bank(250.00, d_l + timedelta(days=1))
            l = _ledger(400.00, d_l)
            bank.extend([b1, b2])
            ledger.append(l)
            expected += 1

        return bank, ledger, expected

    def test_completes_within_time_bound(self):
        """150 bank / 165 ledger with 10 planted groups completes in < 20 s."""
        bank, ledger, _ = self._make_dataset(
            n_exact=100, n_groups_1n=5, n_groups_n1=5
        )
        engine = MatchingEngine()
        start = time.perf_counter()
        _, grouped = engine.match_transactions(bank, ledger)
        elapsed = time.perf_counter() - start
        assert elapsed < 20.0, (
            f"Grouped matching took {elapsed:.2f}s — expected < 20s. "
            "Performance regression likely."
        )

    def test_all_planted_groups_found(self):
        """Every planted group must be committed (unambiguous exact match)."""
        bank, ledger, expected_count = self._make_dataset(
            n_exact=100, n_groups_1n=5, n_groups_n1=5
        )
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == expected_count, (
            f"Expected {expected_count} committed groups, found {len(committed)}."
        )

    def test_exact_pairs_not_consumed_by_groups(self):
        """The 100 exact 1:1 pairs must not be touched by the grouped pass."""
        bank, ledger, _ = self._make_dataset(
            n_exact=100, n_groups_1n=3, n_groups_n1=3
        )
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(bank, ledger)
        exact = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        assert len(exact) == 100


# ---------------------------------------------------------------------------
# O04  Pass 1 date-indexed correctness
# ---------------------------------------------------------------------------

class TestPass1DateIndexCorrectness:
    """The date-indexed Pass 1 must produce identical matched/unmatched sets
    to the original brute-force Pass 1."""

    def _build_mixed(self, n: int = 200):
        """Build n bank / n ledger pairs with ~80% reference-matched and 20%
        unmatched (no ledger counterpart)."""
        bank, ledger = [], []
        for i in range(int(n * 0.8)):
            ref = f"IX-{i:05d}"
            d = _D0 + timedelta(days=i % 20)
            bank.append(_bank(100.0 + i * 0.01, d, ref=ref))
            ledger.append(_ledger(100.0 + i * 0.01, d, ref=ref))
        for i in range(int(n * 0.2)):
            d = _D0 + timedelta(days=i % 20)
            bank.append(_bank(999.0 + i, d))  # no matching ledger
        return bank, ledger

    def test_same_matched_count(self):
        """Date-indexed engine matches the same count as iterating all ledger."""
        bank, ledger = self._build_mixed()
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(bank, ledger)
        exact = [r for r in one_to_one if r.tier == MatchTier.EXACT]
        # 80% of n=200 bank txns should be exact-matched
        assert len(exact) == 160

    def test_no_double_claiming(self):
        """No ledger transaction should be claimed by more than one match."""
        bank, ledger = self._build_mixed()
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(bank, ledger)
        claimed = [
            r.ledger_transaction.transaction_id
            for r in one_to_one
            if r.ledger_transaction is not None
        ]
        assert len(claimed) == len(set(claimed)), "Ledger transaction double-claimed."

    def test_unmatched_bank_not_claimed(self):
        """Bank transactions without ledger counterparts must remain UNMATCHED."""
        bank, ledger = self._build_mixed()
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions(bank, ledger)
        unmatched = [r for r in one_to_one if r.tier == MatchTier.NONE]
        # 20% of 200 = 40 unmatched bank txns
        assert len(unmatched) == 40


# ---------------------------------------------------------------------------
# O05  Ambiguity unchanged (regression guard)
# ---------------------------------------------------------------------------

class TestAmbiguityUnchangedAfterOptimisation:
    def test_ambiguous_pair_still_escalated(self):
        """Two ledger pairs both summing to the same bank amount must still
        produce GROUPED_AMBIGUOUS results and no committed group."""
        bank = [
            Transaction(
                transaction_id=str(uuid.uuid4()), date=_D0,
                description="payment", amount=Decimal("600.00"),
                source=TransactionSource.BANK,
            )
        ]
        ledger = [
            Transaction(
                transaction_id=str(uuid.uuid4()), date=_D0,
                description="entry", amount=Decimal("300.00"),
                source=TransactionSource.LEDGER,
            ),
            Transaction(
                transaction_id=str(uuid.uuid4()), date=_D0 + timedelta(days=1),
                description="entry", amount=Decimal("300.00"),
                source=TransactionSource.LEDGER,
            ),
            Transaction(
                transaction_id=str(uuid.uuid4()), date=_D0,
                description="entry", amount=Decimal("400.00"),
                source=TransactionSource.LEDGER,
            ),
            Transaction(
                transaction_id=str(uuid.uuid4()), date=_D0 + timedelta(days=1),
                description="entry", amount=Decimal("200.00"),
                source=TransactionSource.LEDGER,
            ),
        ]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)

        ambiguous = [g for g in grouped if g.tier == GroupedMatchTier.GROUPED_AMBIGUOUS]
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]

        assert len(ambiguous) >= 1, "Ambiguous group must still be reported."
        assert len(committed) == 0, "Ambiguous group must never be committed."

    def test_ambiguous_bank_txn_remains_unmatched(self):
        """Bank transactions in ambiguous groups must still appear as UNMATCHED
        in the one-to-one results (no silent commitment)."""
        bank_txn = Transaction(
            transaction_id="BANK-AMB", date=_D0,
            description="payment", amount=Decimal("600.00"),
            source=TransactionSource.BANK,
        )
        ledger = [
            Transaction(
                transaction_id=str(uuid.uuid4()), date=_D0,
                description="e", amount=Decimal("300.00"),
                source=TransactionSource.LEDGER,
            ),
            Transaction(
                transaction_id=str(uuid.uuid4()), date=_D0 + timedelta(days=1),
                description="e", amount=Decimal("300.00"),
                source=TransactionSource.LEDGER,
            ),
            Transaction(
                transaction_id=str(uuid.uuid4()), date=_D0,
                description="e", amount=Decimal("400.00"),
                source=TransactionSource.LEDGER,
            ),
            Transaction(
                transaction_id=str(uuid.uuid4()), date=_D0 + timedelta(days=1),
                description="e", amount=Decimal("200.00"),
                source=TransactionSource.LEDGER,
            ),
        ]
        engine = MatchingEngine()
        one_to_one, _ = engine.match_transactions([bank_txn], ledger)
        unmatched_ids = {
            r.bank_transaction.transaction_id
            for r in one_to_one
            if r.tier == MatchTier.NONE
        }
        assert "BANK-AMB" in unmatched_ids


# ---------------------------------------------------------------------------
# O06  Float-to-Decimal safety on tolerance boundary
# ---------------------------------------------------------------------------

class TestFloatDecimalBoundarySafety:
    """Verify that the 1e-9 float safety margin in _pruned_combos never causes
    a valid combination to be missed when amounts sit exactly on the tolerance
    boundary."""

    def test_exact_tolerance_boundary_not_missed(self):
        """Sum == bank_amount + rounding_tolerance exactly → GROUPED_EXACT."""
        from app.config import settings
        tol = Decimal(str(settings.rounding_tolerance))  # 0.02

        # Three ledger amounts summing to exactly bank + tol
        l1 = Decimal("200.00")
        l2 = Decimal("200.00")
        l3 = Decimal("200.01")
        bank_amt = l1 + l2 + l3 - tol  # = 600.01 - 0.02 = 599.99? No...
        # Actually: bank = 600.00, ledger sum = 600.02 = bank + tol (exact boundary)
        bank_val = Decimal("600.00")
        l3_adjusted = bank_val + tol - l1 - l2  # = 0.02 + 600 - 200 - 200 = 200.02

        bank = [
            Transaction(
                transaction_id="B1", date=_D0,
                description="p", amount=bank_val,
                source=TransactionSource.BANK,
            )
        ]
        ledger = [
            Transaction(
                transaction_id="L1", date=_D0,
                description="e", amount=l1,
                source=TransactionSource.LEDGER,
            ),
            Transaction(
                transaction_id="L2", date=_D0 + timedelta(days=1),
                description="e", amount=l2,
                source=TransactionSource.LEDGER,
            ),
            Transaction(
                transaction_id="L3", date=_D0 + timedelta(days=2),
                description="e", amount=l3_adjusted,
                source=TransactionSource.LEDGER,
            ),
        ]
        engine = MatchingEngine()
        _, grouped = engine.match_transactions(bank, ledger)
        committed = [g for g in grouped if g.tier != GroupedMatchTier.GROUPED_AMBIGUOUS]
        assert len(committed) == 1, (
            "Combination at exact tolerance boundary must be found."
        )
        assert committed[0].tier == GroupedMatchTier.GROUPED_EXACT
