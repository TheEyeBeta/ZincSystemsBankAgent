"""
Layer 3 - Matching Engine

Compares every BANK transaction against every LEDGER transaction using a
five-tier matching hierarchy:

    Tier 1  (Exact):           Same date, same amount, same reference (or high
                                description similarity if no references).
    Tier 2B (Grouped Exact):   Sum of bank group = sum of ledger group within
                                rounding_tolerance.  Requires deterministic,
                                bounded search (≤ MAX_GROUP_SIZE members per
                                side, date span ≤ GROUP_DATE_WINDOW_DAYS).
    Tier 2C (Grouped Fuzzy):   Sum within rounding_tolerance × group_size.
                                Requires review.
    Tier 3  (Fuzzy):           Same amount, date within tolerance, description
                                similarity above threshold.
    Tier 4  (Ambiguous Group): Multiple valid grouped groupings exist.
                                Always escalated for human resolution.
    Tier 5  (None):            No corresponding transaction found.

Design rules:
    - Each transaction can only be claimed by one match.
    - Grouped matching runs only on transactions that survived Tier 1.
    - Fuzzy 1:1 matching runs only on transactions that survived Tier 2B/2C.
    - Grouped search is bounded: MAX_GROUP_SIZE=5, MAX_CANDIDATES_PER_TARGET=20.
    - Ambiguous groups are never silently accepted.
    - The engine does NOT interpret why discrepancies exist — that is left
      to human review.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

import numpy as np

from rapidfuzz import fuzz

from app.config import settings
from app.schemas.transaction import (
    GroupedMatchPattern,
    GroupedMatchResult,
    GroupedMatchTier,
    MatchResult,
    MatchTier,
    Transaction,
    TransactionSource,
    TransactionStatus,
)
from app.services.llm_matcher import semantic_similarity

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Grouped-match tuning constants
# ---------------------------------------------------------------------------

# Calendar-day window used to collect candidates for grouped matching.
# Deliberately wider than fuzzy_match_date_tolerance_days (default 3 business
# days) because consolidated settlements often span a full week.
_GROUP_DATE_WINDOW_DAYS: int = 7

# Maximum number of transactions on one side of a grouped match.
# Keeps itertools.combinations bounded.  C(20, 5) = 15 504 per target —
# fast in CPython even for large files.
_MAX_GROUP_SIZE: int = 5

# After date + amount pre-filtering, cap the candidate pool to avoid
# combinatorial blow-up on pathological inputs.
_MAX_CANDIDATES_PER_TARGET: int = 20

_EXACT_DESCRIPTION_SIMILARITY_THRESHOLD = 0.95


class MatchingEngine:
    """Five-tier matching engine for bank reconciliation."""

    # --------------------------------------------------------------------- #
    # Public API
    # --------------------------------------------------------------------- #

    def match_transactions(
        self,
        bank_transactions: List[Transaction],
        ledger_transactions: List[Transaction],
    ) -> Tuple[List[MatchResult], List[GroupedMatchResult]]:
        """Match all bank transactions against ledger transactions.

        Returns
        -------
        tuple[list[MatchResult], list[GroupedMatchResult]]
            - ``MatchResult`` for every bank transaction that was matched
              one-to-one OR that remained unmatched after all grouped passes.
            - ``GroupedMatchResult`` for every grouped settlement detected.

        Matching order
        --------------
        1. Exact 1:1 (Tier 1)
        2. Grouped exact  — amounts sum exactly (Tier 2B)
        3. Grouped fuzzy  — amounts sum within scaled tolerance (Tier 2C)
        4. Fuzzy 1:1 (Tier 3)
        5. Unmatched (Tier 5 / NONE)
        """
        if not bank_transactions:
            logger.info("No bank transactions to match.")
            return [], []

        one_to_one_results: List[MatchResult] = []

        # Build a date-keyed index over all ledger transactions once.
        # Exact matching requires the same date, so we only need to inspect
        # the same-date bucket — O(n / date_spread) instead of O(n) per bank txn.
        _led_by_date: Dict[date, List[Transaction]] = defaultdict(list)
        for _lt in ledger_transactions:
            _led_by_date[_lt.date].append(_lt)

        # Track committed ledger IDs with a set (O(1) discard) so we never
        # rebuild the full list after every match.  One final O(n) rebuild
        # at the end replaces the original O(n × matches) list comprehensions.
        _claimed_led: set = set()

        # ---- Pass 1: Exact 1:1 matches ---- #
        unmatched_after_exact: List[Transaction] = []

        for bank_txn in bank_transactions:
            # Exact match requires equal dates — pass only same-date candidates.
            same_day = [
                lt for lt in _led_by_date[bank_txn.date]
                if lt.transaction_id not in _claimed_led
            ]
            result = self._try_exact_match(bank_txn, same_day)
            if result is not None:
                _claimed_led.add(result.ledger_transaction.transaction_id)
                one_to_one_results.append(result)
            else:
                unmatched_after_exact.append(bank_txn)

        # Single rebuild after the full exact pass — O(n) once instead of O(n)
        # per match.
        available_ledger: List[Transaction] = [
            lt for lt in ledger_transactions
            if lt.transaction_id not in _claimed_led
        ]

        # ---- Pass 2: Grouped matching (exact then fuzzy) ---- #
        grouped_results, unmatched_after_grouped, available_ledger = (
            self._find_grouped_matches(unmatched_after_exact, available_ledger)
        )

        # ---- Pass 3: Fuzzy 1:1 on survivors of grouped pass ---- #
        _fuzzy_claimed: set[str] = set()
        _ledger_by_date: dict = defaultdict(list)
        for _lt in available_ledger:
            _ledger_by_date[_lt.date].append(_lt)

        still_unmatched: List[Transaction] = []
        fuzzy_results: List[MatchResult] = []

        for bank_txn in unmatched_after_grouped:
            _window = settings.fuzzy_match_date_tolerance_days + 2
            _candidates = []
            for _offset in range(-_window, _window + 1):
                _candidates.extend(
                    _ledger_by_date.get(bank_txn.date + timedelta(days=_offset), [])
                )
            eligible = [lt for lt in _candidates
                        if lt.transaction_id not in _fuzzy_claimed]
            result = self._try_fuzzy_match(bank_txn, iter(eligible))
            if result is not None:
                _fuzzy_claimed.add(result.ledger_transaction.transaction_id)
                fuzzy_results.append(result)
            else:
                still_unmatched.append(bank_txn)

        one_to_one_results.extend(fuzzy_results)
        available_ledger = [lt for lt in available_ledger
                            if lt.transaction_id not in _fuzzy_claimed]

        # ---- Pass 4: Record remaining as Tier NONE ---- #
        for bank_txn in still_unmatched:
            one_to_one_results.append(
                MatchResult(
                    bank_transaction=bank_txn,
                    ledger_transaction=None,
                    tier=MatchTier.NONE,
                    confidence=0.0,
                    status=TransactionStatus.UNMATCHED,
                )
            )

        matched_count = sum(1 for r in one_to_one_results if r.tier == MatchTier.EXACT)
        tolerance_count = sum(1 for r in one_to_one_results if r.tier == MatchTier.TOLERANCE_MATCH)
        fuzzy_count = sum(1 for r in one_to_one_results if r.tier == MatchTier.FUZZY)
        unmatched_count = sum(1 for r in one_to_one_results if r.tier == MatchTier.NONE)
        grouped_exact = sum(1 for g in grouped_results if g.tier == GroupedMatchTier.GROUPED_EXACT)
        grouped_fuzzy = sum(1 for g in grouped_results if g.tier == GroupedMatchTier.GROUPED_FUZZY)
        grouped_ambiguous = sum(1 for g in grouped_results if g.tier == GroupedMatchTier.GROUPED_AMBIGUOUS)
        logger.info(
            "Matching complete: %d exact-1:1, %d tolerance-1:1, %d grouped-exact, "
            "%d grouped-fuzzy, %d grouped-ambiguous, %d fuzzy-1:1, %d unmatched "
            "out of %d bank transactions.",
            matched_count,
            tolerance_count,
            grouped_exact,
            grouped_fuzzy,
            grouped_ambiguous,
            fuzzy_count,
            unmatched_count,
            len(bank_transactions),
        )

        return one_to_one_results, grouped_results

    # --------------------------------------------------------------------- #
    # Grouped matching — Pass 2
    # --------------------------------------------------------------------- #

    def _find_grouped_matches(
        self,
        unmatched_bank: List[Transaction],
        available_ledger: List[Transaction],
    ) -> Tuple[List[GroupedMatchResult], List[Transaction], List[Transaction]]:
        """Search for many-to-one and one-to-many settlement patterns.

        Strategy
        --------
        1. Collect ALL candidate groups (both patterns) within date window.
        2. Pre-filter: each group must have a sum delta within the scaled
           rounding tolerance.
        3. Detect ambiguity: any transaction that appears in 2+ candidate
           groups is flagged; all groups containing it become AMBIGUOUS.
        4. Sort unambiguous groups by quality: tier (exact first), delta,
           group size, date span.
        5. Greedily assign unambiguous groups (first-claimed wins).
        6. Emit GROUPED_AMBIGUOUS results for the residual ambiguous groups
           (each distinct set of ambiguous transactions generates one entry).

        Safeguards
        ----------
        - MAX_GROUP_SIZE=5 per side bounds C(n, k) for k≤5.
        - MAX_CANDIDATES_PER_TARGET=20 caps the candidate pool after date/amount
          pre-filtering, giving a hard upper bound of C(20,5)=15 504 combinations
          per target transaction.
        - Zero-amount bank transactions are skipped for grouped matching.
        - Groups where the amount delta exceeds the scaled tolerance are rejected.
        - Ambiguous groups are NEVER silently committed.

        Negative-amount handling (refunds / reversals / credits)
        ---------------------------------------------------------
        A second pair of search loops runs after the positive passes.  They
        handle the symmetric-sign case: a negative bank anchor covered by
        multiple negative ledger entries (1:N refund), or multiple negative
        bank credits matching a single negative ledger entry (N:1 reversal).
        The search is identical to the positive passes but operates on absolute
        values; sign consistency (all components must be negative) is enforced
        by the candidate filter.  Mixed-sign groups (positive anchor / negative
        candidates or vice versa) are not attempted — such patterns are complex
        enough to require human judgement and will fall through to the
        NEGATIVE_AMOUNT_REQUIRES_REVIEW escalation path in L4.

        Returns
        -------
        tuple[list[GroupedMatchResult], list[Transaction], list[Transaction]]
            Grouped results, remaining unmatched bank txns, remaining ledger pool.
        """
        if not unmatched_bank or not available_ledger:
            return [], list(unmatched_bank), list(available_ledger)

        # Convert tolerance to Decimal so arithmetic with transaction amounts
        # (also Decimal) does not raise TypeError.  Decimal(str(float)) is the
        # safe conversion path that preserves the decimal representation.
        tol = Decimal(str(settings.rounding_tolerance))
        bank_by_id = {b.transaction_id: b for b in unmatched_bank}
        ledger_by_id = {l.transaction_id: l for l in available_ledger}

        # ------------------------------------------------------------------ #
        # Internal data class (plain tuple-like) for candidate groups
        # ------------------------------------------------------------------ #
        # Each entry: (pattern, bank_ids, ledger_ids, tier, delta, confidence,
        #              date_range_days, rationale)
        CandidateGroup = tuple  # used as a named structure below

        candidate_groups: List[dict] = []

        # Build date-keyed indexes so candidate collection is O(window × bucket)
        # rather than O(n_pool) per anchor transaction.
        _ledger_by_date: Dict[date, List[Transaction]] = defaultdict(list)
        for _l in available_ledger:
            _ledger_by_date[_l.date].append(_l)

        _bank_by_date: Dict[date, List[Transaction]] = defaultdict(list)
        for _b in unmatched_bank:
            _bank_by_date[_b.date].append(_b)

        # ------ 1:N — one bank, many ledger (positive amounts) ----------- #
        for bank_txn in unmatched_bank:
            if bank_txn.amount <= 0:
                # Zero excluded entirely; negative amounts are handled in the
                # refund/reversal pass below.
                continue

            # Collect candidates via date index — O(window × bucket_size) instead
            # of O(n_available_ledger).
            _upper_l = bank_txn.amount + tol * _MAX_GROUP_SIZE
            date_ok: List[Transaction] = []
            for _off in range(-_GROUP_DATE_WINDOW_DAYS, _GROUP_DATE_WINDOW_DAYS + 1):
                for _l in _ledger_by_date[bank_txn.date + timedelta(days=_off)]:
                    if 0 < _l.amount < _upper_l:
                        date_ok.append(_l)
            if len(date_ok) < 2:
                continue

            # Cap candidate pool — keep the largest-amount candidates first.
            if len(date_ok) > _MAX_CANDIDATES_PER_TARGET:
                date_ok = sorted(date_ok, key=lambda l: l.amount, reverse=True)[
                    :_MAX_CANDIDATES_PER_TARGET
                ]

            # Sort ascending for the pruning generator and build prefix sums.
            # Float copies are used for fast branch pruning; Decimal copies are
            # used for the final delta confirmation (correct financial arithmetic).
            date_ok_s = sorted(date_ok, key=lambda l: l.amount)
            l_dec = [l.amount for l in date_ok_s]   # Decimal — for delta check
            l_flt = [float(a) for a in l_dec]       # float  — for fast pruning
            n_l = len(l_flt)
            l_pfx = [0.0] * (n_l + 1)
            for _i in range(n_l):
                l_pfx[_i + 1] = l_pfx[_i] + l_flt[_i]

            tgt_f = float(bank_txn.amount)

            for k in range(2, min(_MAX_GROUP_SIZE + 1, n_l + 1)):
                max_tol = tol * k
                max_tol_f = float(max_tol) + 1e-9  # tiny safety margin for float rounding
                for combo_idx in self._pruned_combos(l_flt, l_pfx, k, tgt_f, max_tol_f):
                    # Precise Decimal delta — only evaluated for pruning survivors
                    ledger_sum: Decimal = sum(l_dec[i] for i in combo_idx)
                    delta = abs(bank_txn.amount - ledger_sum)
                    if delta > max_tol:
                        continue  # float admitted a false positive (extremely rare)
                    combo = [date_ok_s[i] for i in combo_idx]
                    tier = (
                        GroupedMatchTier.GROUPED_EXACT
                        if delta <= tol
                        else GroupedMatchTier.GROUPED_FUZZY
                    )
                    confidence = self._grouped_confidence(delta, tol, k)
                    all_dates = [bank_txn.date] + [l.date for l in combo]
                    date_range = (max(all_dates) - min(all_dates)).days
                    rationale = (
                        f"1:N consolidated settlement: bank payment of "
                        f"{bank_txn.amount:.2f} on {bank_txn.date} covers "
                        f"{k} ledger entries totalling {ledger_sum:.2f} "
                        f"(delta={delta:.4f}). "
                        f"Ledger dates span {date_range} calendar days."
                    )
                    candidate_groups.append(
                        {
                            "pattern": GroupedMatchPattern.ONE_TO_MANY,
                            "bank_ids": frozenset({bank_txn.transaction_id}),
                            "ledger_ids": frozenset(
                                {l.transaction_id for l in combo}
                            ),
                            "bank_txns": [bank_txn],
                            "ledger_txns": combo,
                            "tier": tier,
                            "delta": delta,
                            "confidence": confidence,
                            "date_range_days": date_range,
                            "bank_total": bank_txn.amount,
                            "ledger_total": ledger_sum,
                            "rationale": rationale,
                        }
                    )

        # ------ N:1 — many bank, one ledger (positive amounts) ----------- #
        for ledger_txn in available_ledger:
            if ledger_txn.amount <= 0:
                # Zero excluded entirely; negative amounts are handled in the
                # refund/reversal pass below.
                continue

            # Collect candidates via date index.
            _upper_b = ledger_txn.amount + tol * _MAX_GROUP_SIZE
            date_ok_b: List[Transaction] = []
            for _off in range(-_GROUP_DATE_WINDOW_DAYS, _GROUP_DATE_WINDOW_DAYS + 1):
                for _b in _bank_by_date[ledger_txn.date + timedelta(days=_off)]:
                    if 0 < _b.amount < _upper_b:
                        date_ok_b.append(_b)
            if len(date_ok_b) < 2:
                continue

            if len(date_ok_b) > _MAX_CANDIDATES_PER_TARGET:
                date_ok_b = sorted(date_ok_b, key=lambda b: b.amount, reverse=True)[
                    :_MAX_CANDIDATES_PER_TARGET
                ]

            # Sort ascending, build float prefix sums for pruning.
            date_ok_b_s = sorted(date_ok_b, key=lambda b: b.amount)
            b_dec = [b.amount for b in date_ok_b_s]
            b_flt = [float(a) for a in b_dec]
            n_b = len(b_flt)
            b_pfx = [0.0] * (n_b + 1)
            for _i in range(n_b):
                b_pfx[_i + 1] = b_pfx[_i] + b_flt[_i]

            tgt_b_f = float(ledger_txn.amount)

            for k in range(2, min(_MAX_GROUP_SIZE + 1, n_b + 1)):
                max_tol = tol * k
                max_tol_f = float(max_tol) + 1e-9
                for combo_idx in self._pruned_combos(b_flt, b_pfx, k, tgt_b_f, max_tol_f):
                    bank_sum: Decimal = sum(b_dec[i] for i in combo_idx)
                    delta = abs(ledger_txn.amount - bank_sum)
                    if delta > max_tol:
                        continue
                    combo = [date_ok_b_s[i] for i in combo_idx]
                    tier = (
                        GroupedMatchTier.GROUPED_EXACT
                        if delta <= tol
                        else GroupedMatchTier.GROUPED_FUZZY
                    )
                    confidence = self._grouped_confidence(delta, tol, k)
                    all_dates = [ledger_txn.date] + [b.date for b in combo]
                    date_range = (max(all_dates) - min(all_dates)).days
                    rationale = (
                        f"N:1 partial payments: {k} bank transactions totalling "
                        f"{bank_sum:.2f} over {date_range} calendar days match "
                        f"ledger entry of {ledger_txn.amount:.2f} on "
                        f"{ledger_txn.date} (delta={delta:.4f})."
                    )
                    candidate_groups.append(
                        {
                            "pattern": GroupedMatchPattern.MANY_TO_ONE,
                            "bank_ids": frozenset(
                                {b.transaction_id for b in combo}
                            ),
                            "ledger_ids": frozenset({ledger_txn.transaction_id}),
                            "bank_txns": combo,
                            "ledger_txns": [ledger_txn],
                            "tier": tier,
                            "delta": delta,
                            "confidence": confidence,
                            "date_range_days": date_range,
                            "bank_total": bank_sum,
                            "ledger_total": ledger_txn.amount,
                            "rationale": rationale,
                        }
                    )

        # ------ 1:N — refund/reversal: one negative bank, many negative ledger #
        # All amounts must share the same (negative) sign.  Absolute values are
        # used for the combination search; the GroupedMatchResult carries the
        # original signed amounts so the audit trail remains accurate.
        for bank_txn in unmatched_bank:
            if bank_txn.amount >= 0:
                continue  # positive case handled above

            bank_abs = abs(bank_txn.amount)
            _upper_neg_l = bank_abs + tol * _MAX_GROUP_SIZE

            # Only collect ledger entries that are also negative.
            date_ok_neg: List[Transaction] = []
            for _off in range(-_GROUP_DATE_WINDOW_DAYS, _GROUP_DATE_WINDOW_DAYS + 1):
                for _l in _ledger_by_date[bank_txn.date + timedelta(days=_off)]:
                    if _l.amount < 0 and abs(_l.amount) < _upper_neg_l:
                        date_ok_neg.append(_l)
            if len(date_ok_neg) < 2:
                continue

            if len(date_ok_neg) > _MAX_CANDIDATES_PER_TARGET:
                date_ok_neg = sorted(
                    date_ok_neg, key=lambda l: abs(l.amount), reverse=True
                )[:_MAX_CANDIDATES_PER_TARGET]

            date_ok_neg_s = sorted(date_ok_neg, key=lambda l: abs(l.amount))
            l_abs_dec = [abs(l.amount) for l in date_ok_neg_s]
            l_abs_flt = [float(a) for a in l_abs_dec]
            n_neg_l = len(l_abs_flt)
            l_neg_pfx = [0.0] * (n_neg_l + 1)
            for _i in range(n_neg_l):
                l_neg_pfx[_i + 1] = l_neg_pfx[_i] + l_abs_flt[_i]

            tgt_neg_f = float(bank_abs)

            for k in range(2, min(_MAX_GROUP_SIZE + 1, n_neg_l + 1)):
                max_tol = tol * k
                max_tol_f = float(max_tol) + 1e-9
                for combo_idx in self._pruned_combos(
                    l_abs_flt, l_neg_pfx, k, tgt_neg_f, max_tol_f
                ):
                    ledger_sum_abs: Decimal = sum(l_abs_dec[i] for i in combo_idx)
                    delta = abs(bank_abs - ledger_sum_abs)
                    if delta > max_tol:
                        continue
                    combo = [date_ok_neg_s[i] for i in combo_idx]
                    ledger_signed_total = sum(l.amount for l in combo)
                    tier = (
                        GroupedMatchTier.GROUPED_EXACT
                        if delta <= tol
                        else GroupedMatchTier.GROUPED_FUZZY
                    )
                    confidence = self._grouped_confidence(delta, tol, k)
                    all_dates = [bank_txn.date] + [l.date for l in combo]
                    date_range = (max(all_dates) - min(all_dates)).days
                    rationale = (
                        f"1:N refund/reversal: bank credit of "
                        f"{bank_txn.amount:.2f} on {bank_txn.date} corresponds "
                        f"to {k} ledger credit entries totalling "
                        f"{ledger_signed_total:.2f} (abs delta={delta:.4f}). "
                        f"All amounts are negative (refund/credit direction). "
                        f"Ledger dates span {date_range} calendar days."
                    )
                    candidate_groups.append(
                        {
                            "pattern": GroupedMatchPattern.ONE_TO_MANY,
                            "bank_ids": frozenset({bank_txn.transaction_id}),
                            "ledger_ids": frozenset(
                                {l.transaction_id for l in combo}
                            ),
                            "bank_txns": [bank_txn],
                            "ledger_txns": combo,
                            "tier": tier,
                            "delta": delta,
                            "confidence": confidence,
                            "date_range_days": date_range,
                            "bank_total": bank_txn.amount,       # signed (negative)
                            "ledger_total": ledger_signed_total, # signed (negative)
                            "rationale": rationale,
                        }
                    )

        # ------ N:1 — refund/reversal: many negative bank, one negative ledger #
        for ledger_txn in available_ledger:
            if ledger_txn.amount >= 0:
                continue  # positive case handled above

            ledger_abs = abs(ledger_txn.amount)
            _upper_neg_b = ledger_abs + tol * _MAX_GROUP_SIZE

            date_ok_neg_b: List[Transaction] = []
            for _off in range(-_GROUP_DATE_WINDOW_DAYS, _GROUP_DATE_WINDOW_DAYS + 1):
                for _b in _bank_by_date[ledger_txn.date + timedelta(days=_off)]:
                    if _b.amount < 0 and abs(_b.amount) < _upper_neg_b:
                        date_ok_neg_b.append(_b)
            if len(date_ok_neg_b) < 2:
                continue

            if len(date_ok_neg_b) > _MAX_CANDIDATES_PER_TARGET:
                date_ok_neg_b = sorted(
                    date_ok_neg_b, key=lambda b: abs(b.amount), reverse=True
                )[:_MAX_CANDIDATES_PER_TARGET]

            date_ok_neg_b_s = sorted(date_ok_neg_b, key=lambda b: abs(b.amount))
            b_abs_dec = [abs(b.amount) for b in date_ok_neg_b_s]
            b_abs_flt = [float(a) for a in b_abs_dec]
            n_neg_b = len(b_abs_flt)
            b_neg_pfx = [0.0] * (n_neg_b + 1)
            for _i in range(n_neg_b):
                b_neg_pfx[_i + 1] = b_neg_pfx[_i] + b_abs_flt[_i]

            tgt_neg_b_f = float(ledger_abs)

            for k in range(2, min(_MAX_GROUP_SIZE + 1, n_neg_b + 1)):
                max_tol = tol * k
                max_tol_f = float(max_tol) + 1e-9
                for combo_idx in self._pruned_combos(
                    b_abs_flt, b_neg_pfx, k, tgt_neg_b_f, max_tol_f
                ):
                    bank_sum_abs: Decimal = sum(b_abs_dec[i] for i in combo_idx)
                    delta = abs(ledger_abs - bank_sum_abs)
                    if delta > max_tol:
                        continue
                    combo = [date_ok_neg_b_s[i] for i in combo_idx]
                    bank_signed_total = sum(b.amount for b in combo)
                    tier = (
                        GroupedMatchTier.GROUPED_EXACT
                        if delta <= tol
                        else GroupedMatchTier.GROUPED_FUZZY
                    )
                    confidence = self._grouped_confidence(delta, tol, k)
                    all_dates = [ledger_txn.date] + [b.date for b in combo]
                    date_range = (max(all_dates) - min(all_dates)).days
                    rationale = (
                        f"N:1 refund/reversal: {k} bank credits totalling "
                        f"{bank_signed_total:.2f} over {date_range} calendar days "
                        f"match ledger reversal of {ledger_txn.amount:.2f} on "
                        f"{ledger_txn.date} (abs delta={delta:.4f}). "
                        f"All amounts are negative (refund/reversal direction)."
                    )
                    candidate_groups.append(
                        {
                            "pattern": GroupedMatchPattern.MANY_TO_ONE,
                            "bank_ids": frozenset(
                                {b.transaction_id for b in combo}
                            ),
                            "ledger_ids": frozenset({ledger_txn.transaction_id}),
                            "bank_txns": combo,
                            "ledger_txns": [ledger_txn],
                            "tier": tier,
                            "delta": delta,
                            "confidence": confidence,
                            "date_range_days": date_range,
                            "bank_total": bank_signed_total,  # signed (negative)
                            "ledger_total": ledger_txn.amount,  # signed (negative)
                            "rationale": rationale,
                        }
                    )

        if not candidate_groups:
            return [], list(unmatched_bank), list(available_ledger)

        # ------------------------------------------------------------------ #
        # Ambiguity detection
        # ------------------------------------------------------------------ #
        # Build map: transaction_id → list of candidate group indices
        bank_membership: Dict[str, List[int]] = defaultdict(list)
        ledger_membership: Dict[str, List[int]] = defaultdict(list)

        for idx, grp in enumerate(candidate_groups):
            for tid in grp["bank_ids"]:
                bank_membership[tid].append(idx)
            for tid in grp["ledger_ids"]:
                ledger_membership[tid].append(idx)

        ambiguous_indices: set = set()
        for tid, indices in bank_membership.items():
            if len(indices) > 1:
                ambiguous_indices.update(indices)
        for tid, indices in ledger_membership.items():
            if len(indices) > 1:
                ambiguous_indices.update(indices)

        unambiguous = [
            (idx, grp)
            for idx, grp in enumerate(candidate_groups)
            if idx not in ambiguous_indices
        ]
        ambiguous = [
            (idx, grp)
            for idx, grp in enumerate(candidate_groups)
            if idx in ambiguous_indices
        ]

        # ------------------------------------------------------------------ #
        # Greedy assignment of unambiguous groups
        # ------------------------------------------------------------------ #
        # Sort: GROUPED_EXACT first, then smallest delta, then smallest group.
        unambiguous.sort(
            key=lambda t: (
                0 if t[1]["tier"] == GroupedMatchTier.GROUPED_EXACT else 1,
                t[1]["delta"],
                len(t[1]["bank_ids"]) + len(t[1]["ledger_ids"]),
                t[1]["date_range_days"],
            )
        )

        claimed_bank: set = set()
        claimed_ledger: set = set()
        committed_results: List[GroupedMatchResult] = []

        for _, grp in unambiguous:
            if grp["bank_ids"] & claimed_bank or grp["ledger_ids"] & claimed_ledger:
                continue  # a member already committed to another group — skip

            claimed_bank |= grp["bank_ids"]
            claimed_ledger |= grp["ledger_ids"]

            for b in grp["bank_txns"]:
                b.status = TransactionStatus.MATCHED
            for l in grp["ledger_txns"]:
                l.status = TransactionStatus.MATCHED

            committed_results.append(
                GroupedMatchResult(
                    pattern=grp["pattern"],
                    bank_transactions=grp["bank_txns"],
                    ledger_transactions=grp["ledger_txns"],
                    tier=grp["tier"],
                    confidence=grp["confidence"],
                    bank_total=grp["bank_total"],
                    ledger_total=grp["ledger_total"],
                    amount_delta=grp["delta"],
                    date_range_days=grp["date_range_days"],
                    grouping_rationale=grp["rationale"],
                    requires_review=True,
                    alternative_group_count=0,
                )
            )

        # ------------------------------------------------------------------ #
        # Ambiguous group reporting
        # ------------------------------------------------------------------ #
        # Deduplicate: collect the distinct sets of bank+ledger transaction IDs
        # involved in ambiguous groups so we don't emit duplicate escalations.
        reported_ambiguous_sets: set = set()
        ambiguous_results: List[GroupedMatchResult] = []

        for _, grp in ambiguous:
            # Skip if all members were already committed by an unambiguous group
            if grp["bank_ids"] <= claimed_bank and grp["ledger_ids"] <= claimed_ledger:
                continue

            fingerprint = (grp["bank_ids"], grp["ledger_ids"])
            if fingerprint in reported_ambiguous_sets:
                continue
            reported_ambiguous_sets.add(fingerprint)

            # Count how many candidate groups share ANY member with this group
            overlap_count = sum(
                1
                for _, other in ambiguous
                if other is not grp
                and (grp["bank_ids"] & other["bank_ids"] or grp["ledger_ids"] & other["ledger_ids"])
            )
            alt_rationale = (
                f"AMBIGUOUS: {grp['rationale']} "
                f"{overlap_count + 1} valid groupings exist for the same transactions. "
                "Manual review required to select the correct grouping."
            )
            ambiguous_results.append(
                GroupedMatchResult(
                    pattern=grp["pattern"],
                    bank_transactions=grp["bank_txns"],
                    ledger_transactions=grp["ledger_txns"],
                    tier=GroupedMatchTier.GROUPED_AMBIGUOUS,
                    confidence=0.0,
                    bank_total=grp["bank_total"],
                    ledger_total=grp["ledger_total"],
                    amount_delta=grp["delta"],
                    date_range_days=grp["date_range_days"],
                    grouping_rationale=alt_rationale,
                    requires_review=True,
                    alternative_group_count=overlap_count,
                )
            )

        all_grouped = committed_results + ambiguous_results

        # ------------------------------------------------------------------ #
        # Compute remaining pools
        # ------------------------------------------------------------------ #
        remaining_bank = [
            b for b in unmatched_bank if b.transaction_id not in claimed_bank
        ]
        remaining_ledger = [
            l for l in available_ledger if l.transaction_id not in claimed_ledger
        ]

        logger.info(
            "Grouped matching: %d committed groups (%d bank, %d ledger consumed), "
            "%d ambiguous group(s) reported.",
            len(committed_results),
            len(claimed_bank),
            len(claimed_ledger),
            len(ambiguous_results),
        )

        return all_grouped, remaining_bank, remaining_ledger

    # --------------------------------------------------------------------- #
    # Grouped match helpers
    # --------------------------------------------------------------------- #

    @staticmethod
    def _pruned_combos(
        sorted_amounts: List[float],
        prefix: List[float],
        k: int,
        tgt: float,
        max_delta: float,
    ) -> Iterator[Tuple[int, ...]]:
        """Yield index tuples (i0 < i1 < … < ik-1) from *sorted_amounts*
        whose sum lies within *max_delta* of *tgt*.

        Uses prefix-sum bounds for branch-and-bound pruning.  At each
        recursion level with current running sum *s* and the next element
        chosen at index *i*:

            min_final = s + sorted_amounts[i] + prefix[i+remaining] - prefix[i+1]
                      = s + (current element) + (smallest remaining-1 elements)
            max_final = s + sorted_amounts[i] + prefix[n] - prefix[n-remaining+1]
                      = s + (current element) + (largest remaining-1 elements)

        Pruning rules:
        - ``min_final > tgt + max_delta`` → **break** (sorted: all later i are
          also too large).
        - ``max_final < tgt - max_delta`` → **continue** (current i too small;
          try the next, larger element).

        The generator is semantically equivalent to::

            (c for c in itertools.combinations(range(n), k)
             if abs(sum(sorted_amounts[i] for i in c) - tgt) <= max_delta)

        but avoids evaluating subtrees that cannot produce a valid combination.

        *sorted_amounts* and *prefix* use ``float`` for speed; the caller is
        responsible for confirming delta with ``Decimal`` arithmetic on any
        yielded combo.  A small safety margin (1e-9) on *max_delta* at the
        call site ensures no valid combo is missed due to binary float rounding.
        """
        n = len(sorted_amounts)
        if n < k:
            return
        lo = tgt - max_delta
        hi = tgt + max_delta
        chosen: List[int] = []

        def _rec(start: int, depth: int, running: float) -> Iterator[Tuple[int, ...]]:
            remaining = k - depth
            if remaining == 0:
                if lo <= running <= hi:
                    yield tuple(chosen)
                return
            for i in range(start, n - remaining + 1):
                new_run = running + sorted_amounts[i]
                if remaining > 1:
                    # Tightest lower bound: current + (remaining-1) immediately
                    # following elements (smallest available, since sorted).
                    min_fin = new_run + prefix[i + remaining] - prefix[i + 1]
                    # Loosest upper bound: current + (remaining-1) largest
                    # elements still reachable.
                    max_fin = new_run + prefix[n] - prefix[n - remaining + 1]
                else:
                    min_fin = max_fin = new_run
                if min_fin > hi:
                    break   # sorted → all subsequent i also exceed hi
                if max_fin < lo:
                    continue  # even with the largest remaining, sum falls short
                chosen.append(i)
                yield from _rec(i + 1, depth + 1, new_run)
                chosen.pop()

        yield from _rec(0, 0, 0.0)

    @staticmethod
    def _grouped_confidence(delta: Decimal, tol: Decimal, group_size: int) -> float:
        """Compute confidence for a grouped match.

        1.0 for a perfect sum match; proportionally lower as delta grows
        toward the maximum tolerance for this group size.

        Both delta and tol are Decimal (from _find_grouped_matches); the
        return value is float since confidence is a ratio, not a money value.
        """
        max_tol = tol * group_size
        if max_tol <= 0:
            return 1.0
        return float(max(Decimal(0), Decimal(1) - delta / max_tol))

    # --------------------------------------------------------------------- #
    # Tier 1 - Exact Match
    # --------------------------------------------------------------------- #

    def _try_exact_match(
        self,
        bank_txn: Transaction,
        ledger_txns: list[Transaction],
    ) -> Optional[MatchResult]:
        """Attempt a Tier-1 / Tier-1B match for *bank_txn*.

        Criteria (applied in order):
        - Same date and amount within rounding tolerance.
        - If both transactions carry a reference, the references must be equal.
        - If either side lacks a reference, description similarity must
          exceed 95%.

        Tier assignment based on amount equality:
        - amount_diff == 0.0  → EXACT (Tier 1),  confidence = 1.0
        - amount_diff > 0.0   → TOLERANCE_MATCH (Tier 1B),
                                 confidence = 1.0 − (amount_diff / tolerance) × 0.10
                                 (always in the range (0.90, 1.0) exclusive)
        """
        for ledger_txn in ledger_txns:
            if bank_txn.date != ledger_txn.date:
                continue
            amount_diff = abs(bank_txn.amount - ledger_txn.amount)
            if amount_diff > settings.rounding_tolerance:
                continue

            # Reference comparison (when both are present).
            both_have_ref = bool(bank_txn.original_reference) and bool(
                ledger_txn.original_reference
            )
            if both_have_ref:
                if bank_txn.original_reference == ledger_txn.original_reference:
                    return self._build_match_result(
                        bank_txn,
                        ledger_txn,
                        tier=self._amount_tier(amount_diff),
                        confidence=self._amount_confidence(amount_diff),
                        status=TransactionStatus.MATCHED,
                    )
                # References differ — not a match for this pair.
                continue

            # No shared reference — fall back to description similarity.
            similarity = self._calculate_description_similarity(
                bank_txn.description, ledger_txn.description
            )
            if similarity > _EXACT_DESCRIPTION_SIMILARITY_THRESHOLD:
                return self._build_match_result(
                    bank_txn,
                    ledger_txn,
                    tier=self._amount_tier(amount_diff),
                    confidence=self._amount_confidence(amount_diff),
                    status=TransactionStatus.MATCHED,
                )

        return None

    @staticmethod
    def _amount_tier(amount_diff: Decimal) -> "MatchTier":
        """Return EXACT when amounts are identical, TOLERANCE_MATCH otherwise."""
        return MatchTier.EXACT if amount_diff == Decimal(0) else MatchTier.TOLERANCE_MATCH

    @staticmethod
    def _amount_confidence(amount_diff: Decimal) -> float:
        """Compute confidence for a Tier-1 / Tier-1B match.

        True exact (amount_diff == 0) → 1.0.
        Within tolerance (amount_diff > 0) → linear scale in (0.90, 1.0):
            confidence = 1.0 − (amount_diff / rounding_tolerance) × 0.10
        The maximum deduction is 0.10 at the tolerance boundary, so the
        minimum confidence for a tolerance match is 0.90.

        amount_diff is Decimal; we convert tolerance to Decimal to avoid
        Decimal/float arithmetic (which raises TypeError).
        """
        if amount_diff == Decimal(0):
            return 1.0
        tol = Decimal(str(settings.rounding_tolerance))
        if tol <= 0:
            return 1.0
        # Compute in Decimal, return as float (confidence is a ratio, not money).
        return float(Decimal("1.0") - (amount_diff / tol) * Decimal("0.10"))

    # --------------------------------------------------------------------- #
    # Tier 2 - Fuzzy Match
    # --------------------------------------------------------------------- #

    def _try_fuzzy_match(
        self,
        bank_txn: Transaction,
        ledger_txns: Iterable[Transaction],
    ) -> Optional[MatchResult]:
        """Attempt a Tier-2 fuzzy match for *bank_txn*.

        Criteria:
        - Same amount (within rounding tolerance).
        - Date within ``settings.fuzzy_match_date_tolerance_days`` business days.
        - Description similarity >= ``settings.fuzzy_match_description_threshold``.

        Falls back to LLM semantic matching when thefuzz similarity is below
        the threshold but the amount and date match. This handles cases like
        "Revenue VAT payment" vs "Revenue Commissioners" where the text is
        different but the meaning is the same.

        When multiple ledger candidates satisfy the criteria the one with the
        highest description similarity is selected.
        """
        tolerance_days: int = settings.fuzzy_match_date_tolerance_days
        description_threshold: float = settings.fuzzy_match_description_threshold

        best_candidate: Optional[Transaction] = None
        best_similarity: float = 0.0

        # Candidates that pass date+amount but fail description threshold
        # (eligible for LLM fallback)
        llm_candidates: list[Transaction] = []

        if not hasattr(bank_txn, '_norm_desc'):
            bank_txn._norm_desc = MatchingEngine._normalise_description(
                bank_txn.description)

        for ledger_txn in ledger_txns:
            # Allow rounding tolerance on amount (same as exact match)
            if abs(bank_txn.amount - ledger_txn.amount) > settings.rounding_tolerance:
                continue

            if not self._is_within_date_tolerance(
                bank_txn.date, ledger_txn.date, tolerance_days
            ):
                continue

            if not hasattr(ledger_txn, '_norm_desc'):
                ledger_txn._norm_desc = MatchingEngine._normalise_description(
                    ledger_txn.description)
            cutoff = int(description_threshold * 100)
            raw_score = fuzz.token_sort_ratio(
                bank_txn.description, ledger_txn.description,
                score_cutoff=cutoff) / 100.0
            if raw_score >= description_threshold:
                similarity = raw_score
            else:
                norm_score = fuzz.token_sort_ratio(
                    bank_txn._norm_desc, ledger_txn._norm_desc,
                    score_cutoff=cutoff) / 100.0
                similarity = max(raw_score, norm_score)
            if similarity >= description_threshold and similarity > best_similarity:
                best_candidate = ledger_txn
                best_similarity = similarity
            elif similarity < description_threshold:
                llm_candidates.append(ledger_txn)
                if len(llm_candidates) >= 3:
                    break

        if best_candidate is not None:
            return self._build_match_result(
                bank_txn,
                best_candidate,
                tier=MatchTier.FUZZY,
                confidence=best_similarity,
                status=TransactionStatus.FUZZY_MATCH,
            )

        # LLM fallback: try semantic matching for candidates that had
        # matching amount+date but low text similarity
        if llm_candidates:
            best_llm_candidate: Optional[Transaction] = None
            best_llm_score: float = 0.0

            for ledger_txn in llm_candidates:
                llm_score = semantic_similarity(
                    bank_txn.description, ledger_txn.description
                )
                if llm_score is not None and llm_score >= 0.80 and llm_score > best_llm_score:
                    best_llm_candidate = ledger_txn
                    best_llm_score = llm_score

            if best_llm_candidate is not None:
                logger.info(
                    "LLM fuzzy match: '%s' <-> '%s' (score=%.2f)",
                    bank_txn.description,
                    best_llm_candidate.description,
                    best_llm_score,
                )
                return self._build_match_result(
                    bank_txn,
                    best_llm_candidate,
                    tier=MatchTier.FUZZY,
                    confidence=best_llm_score,
                    status=TransactionStatus.FUZZY_MATCH,
                )

        return None

    # --------------------------------------------------------------------- #
    # Helpers
    # --------------------------------------------------------------------- #

    # Common bank statement prefixes that should be stripped before comparison
    _DESCRIPTION_PREFIXES = [
        "supplier payment - ",
        "customer receipt - ",
        "direct debit - ",
        "bank transfer - ",
        "standing order - ",
        "card payment - ",
        "pos terminal - ",
    ]

    @classmethod
    def _normalise_description(cls, desc: str) -> str:
        """Strip common bank statement prefixes for better matching."""
        lower = desc.strip().lower()
        for prefix in cls._DESCRIPTION_PREFIXES:
            if lower.startswith(prefix):
                return desc[len(prefix):].strip()
        return desc.strip()

    @classmethod
    def _calculate_description_similarity(cls, desc1: str, desc2: str) -> float:
        """Return a similarity score between 0.0 and 1.0 for two descriptions.

        Compares both raw and prefix-stripped versions, returning the higher
        score. Uses ``thefuzz.fuzz.token_sort_ratio`` which is resilient to
        word-order differences and minor typos.
        """
        if not desc1 or not desc2:
            return 0.0

        # Score on raw descriptions
        raw_score = fuzz.token_sort_ratio(desc1, desc2) / 100.0

        # Score on normalised (prefix-stripped) descriptions
        norm1 = cls._normalise_description(desc1)
        norm2 = cls._normalise_description(desc2)
        norm_score = fuzz.token_sort_ratio(norm1, norm2) / 100.0

        return max(raw_score, norm_score)

    @staticmethod
    def _is_within_date_tolerance(
        date1: date, date2: date, tolerance_days: int
    ) -> bool:
        """Check whether *date1* and *date2* are within *tolerance_days*
        business days of each other.

        Only Monday-Friday are counted; weekends are skipped.
        """
        if date1 == date2:
            return True

        earlier = min(date1, date2)
        later = max(date1, date2)

        # np.busday_count(a, b) counts business days in [a, b).
        # Shifting both bounds by +1 day gives the half-open interval
        # (earlier, later], which is exclusive of start and inclusive of end —
        # matching the original semantics exactly.
        business_days = int(np.busday_count(
            np.datetime64(earlier + timedelta(days=1), "D"),
            np.datetime64(later + timedelta(days=1), "D"),
        ))
        return business_days <= tolerance_days

    @staticmethod
    def _build_match_result(
        bank_txn: Transaction,
        ledger_txn: Transaction,
        *,
        tier: MatchTier,
        confidence: float,
        status: TransactionStatus,
    ) -> MatchResult:
        """Construct a ``MatchResult`` and update the status on both
        transactions."""
        bank_txn.status = status
        ledger_txn.status = status
        return MatchResult(
            bank_transaction=bank_txn,
            ledger_transaction=ledger_txn,
            tier=tier,
            confidence=confidence,
            status=status,
        )
