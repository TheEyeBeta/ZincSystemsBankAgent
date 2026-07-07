"""
Layer 4 - Decision & Patch Layer

The most critical layer in the reconciliation pipeline. Defines exactly what
the agent can and cannot do autonomously. All actions are either auto-fixed
(sandbox/dev only) or escalated to a human operator.

Permitted Auto-Fixes (Sandbox/Dev Only):
    1. Rounding discrepancies < +/-0.02 on matched transactions
    2. Date formatting inconsistencies (log only; actual fix in L2)
    3. Duplicate ledger entries where bank shows only one

Escalation Triggers (Always Human):
    1. Any unmatched bank transaction above EUR 0.00
    2. Amount discrepancy beyond rounding tolerance on matched pairs
    3. Suspicious transactions (duplicate amount same day, round > EUR 500)
    4. Any issue type not in the permitted auto-fix list
    5. Any failure at ingestion or normalisation layer

Anomaly Detection:
    - If >50% of transactions are unmatched, halt and escalate (wrong file)
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import Optional

from app.schemas.transaction import (
    GroupedMatchResult,
    GroupedMatchTier,
    Transaction,
    TransactionStatus,
    MatchTier,
    MatchResult,
    AutoFix,
    AutoFixType,
    Escalation,
    EscalationReason,
)

# Tiers that represent a confirmed match: suspicious-transaction check is
# skipped for these because both systems have agreed on the transaction.
_CONFIRMED_MATCH_TIERS = frozenset({MatchTier.EXACT, MatchTier.TOLERANCE_MATCH})
from app.config import settings

logger = logging.getLogger(__name__)


class AnomalyDetectedError(Exception):
    """Raised when the anomaly gate triggers (>50% unmatched)."""
    pass


class DecisionLayer:
    """Decides which reconciliation issues can be auto-fixed and which
    require human escalation."""

    def __init__(self) -> None:
        self.auto_fixes: list[AutoFix] = []
        self.escalations: list[Escalation] = []

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def process_match_results(
        self,
        match_results: list[MatchResult],
        bank_transactions: list[Transaction],
        ledger_transactions: list[Transaction],
        total_bank_count: int = 0,
    ) -> tuple[list[AutoFix], list[Escalation]]:
        """Walk every match result and decide: auto-fix, escalate, or accept.

        Returns:
            A tuple of (auto_fixes, escalations) produced during this run.
        """
        self.auto_fixes = []
        self.escalations = []

        # ---- Anomaly gate ------------------------------------------------
        if self._check_anomaly(match_results, total_bank_count):
            logger.critical(
                "Anomaly detected: >%.0f%% of transactions are unmatched. "
                "Halting run and escalating.",
                settings.anomaly_unmatched_percentage * 100,
            )
            self.escalations.append(
                self._escalate(
                    transaction_id="RUN_LEVEL",
                    reason=EscalationReason.ANOMALY_DETECTED,
                    description=(
                        f"More than {settings.anomaly_unmatched_percentage * 100:.0f}% "
                        "of transactions are unmatched. This usually indicates the "
                        "wrong file was uploaded. The entire run has been halted."
                    ),
                    priority="critical",
                )
            )
            raise AnomalyDetectedError(
                f"More than {settings.anomaly_unmatched_percentage * 100:.0f}% "
                "of transactions are unmatched. Run halted."
            )

        # ---- Collect all transactions for suspicious-check context -------
        all_transactions = bank_transactions + ledger_transactions

        # ---- Detect duplicate ledger entries -----------------------------
        duplicates = self._find_ledger_duplicates(ledger_transactions, bank_transactions)
        if duplicates:
            self.auto_fixes.extend(self._handle_duplicates(duplicates))

        # ---- Process each match result -----------------------------------
        for result in match_results:
            try:
                self._process_single_result(result, all_transactions)
            except Exception:
                logger.exception(
                    "Unexpected error processing match result for bank "
                    "transaction %s. Escalating.",
                    result.bank_transaction.transaction_id,
                )
                self.escalations.append(
                    self._escalate(
                        transaction_id=result.bank_transaction.transaction_id,
                        reason=EscalationReason.UNKNOWN_ISSUE_TYPE,
                        description=(
                            "An unexpected error occurred while processing this "
                            "transaction. Manual review is required."
                        ),
                        amount=result.bank_transaction.amount,
                        priority="high",
                    )
                )

        logger.info(
            "Decision layer complete: %d auto-fix(es), %d escalation(s).",
            len(self.auto_fixes),
            len(self.escalations),
        )
        return self.auto_fixes, self.escalations

    # ------------------------------------------------------------------
    # Per-result decision logic
    # ------------------------------------------------------------------

    def _process_single_result(
        self,
        result: MatchResult,
        all_transactions: list[Transaction],
    ) -> None:
        """Route a single MatchResult to the correct handler."""

        bank_txn = result.bank_transaction

        # --- Suspicious check (only for unmatched or fuzzy-matched) --------
        # Confirmed matches (EXACT or TOLERANCE_MATCH) are not flagged as
        # suspicious because both systems have agreed on the transaction.
        if result.tier not in _CONFIRMED_MATCH_TIERS:
            if self._check_suspicious(bank_txn, all_transactions):
                self.escalations.append(
                    self._escalate(
                        transaction_id=bank_txn.transaction_id,
                        reason=EscalationReason.SUSPICIOUS_TRANSACTION,
                        description=self._suspicious_description(bank_txn, all_transactions),
                        amount=bank_txn.amount,
                        priority="high",
                    )
                )

        # --- No match -----------------------------------------------------
        if result.tier == MatchTier.NONE:
            if bank_txn.amount < 0:
                # Negative amount (refund/reversal/credit) with no matching
                # ledger entry — escalate with a domain-specific reason so
                # reviewers understand the financial context immediately.
                # Symmetric-sign grouped matching was attempted in L3; if the
                # transaction reached NONE it means no sign-consistent group
                # could be formed within the date/tolerance bounds, or it
                # requires manual sign reconciliation.
                self.escalations.append(
                    self._escalate(
                        transaction_id=bank_txn.transaction_id,
                        reason=EscalationReason.NEGATIVE_AMOUNT_REQUIRES_REVIEW,
                        description=(
                            f"Bank transaction '{bank_txn.description}' on "
                            f"{bank_txn.date} for {bank_txn.amount:.2f} is a "
                            "negative amount (probable refund, reversal, or credit) "
                            "with no matching ledger entry. Symmetric-sign grouped "
                            "matching was attempted but no valid group could be "
                            "formed. Manual review required to confirm the reversal "
                            "is correctly reflected in the ledger."
                        ),
                        amount=bank_txn.amount,
                        priority="high",
                    )
                )
            elif bank_txn.amount != Decimal(0):
                self.escalations.append(
                    self._escalate(
                        transaction_id=bank_txn.transaction_id,
                        reason=EscalationReason.UNMATCHED_BANK_TRANSACTION,
                        description=(
                            f"Bank transaction '{bank_txn.description}' on "
                            f"{bank_txn.date} for {bank_txn.amount:.2f} has no "
                            "matching ledger entry."
                        ),
                        amount=bank_txn.amount,
                    )
                )
            return

        # --- Matched (exact or fuzzy) -------------------------------------
        ledger_txn = result.ledger_transaction
        if ledger_txn is None:
            # Defensive: a match tier was assigned but no ledger transaction
            # was attached. Escalate as unknown.
            self.escalations.append(
                self._escalate(
                    transaction_id=bank_txn.transaction_id,
                    reason=EscalationReason.UNKNOWN_ISSUE_TYPE,
                    description=(
                        "Match tier is set but no ledger transaction is "
                        "attached. Manual review required."
                    ),
                    amount=bank_txn.amount,
                    priority="high",
                )
            )
            return

        amount_diff = abs(bank_txn.amount - ledger_txn.amount)

        if amount_diff == Decimal(0):
            # Perfect amount match - nothing to do.
            return

        if self._can_auto_fix_rounding(result):
            self.auto_fixes.append(self._apply_rounding_fix(result))
        else:
            # Discrepancy beyond tolerance - escalate.
            self.escalations.append(
                self._escalate(
                    transaction_id=bank_txn.transaction_id,
                    reason=EscalationReason.AMOUNT_DISCREPANCY,
                    description=(
                        f"Matched transaction pair has an amount discrepancy of "
                        f"{amount_diff:.2f}. Bank: {bank_txn.amount:.2f}, "
                        f"Ledger: {ledger_txn.amount:.2f}."
                    ),
                    amount=amount_diff,
                )
            )

    # ------------------------------------------------------------------
    # Anomaly detection
    # ------------------------------------------------------------------

    def _check_anomaly(
        self,
        match_results: list[MatchResult],
        total_bank_count: int = 0,
    ) -> bool:
        """Return True if more than the configured percentage of transactions
        are unmatched, indicating a probable wrong-file scenario.

        ``total_bank_count`` should be the count of ALL bank transactions
        (including those consumed by grouped matches) so that grouped matches
        do not artificially inflate the unmatched ratio.  When 0 (default),
        falls back to ``len(match_results)`` for backward compatibility.
        """
        if not match_results:
            return False

        denominator = total_bank_count if total_bank_count > 0 else len(match_results)
        unmatched_count = sum(
            1 for r in match_results if r.tier == MatchTier.NONE
        )
        unmatched_ratio = unmatched_count / denominator
        return unmatched_ratio > settings.anomaly_unmatched_percentage

    # ------------------------------------------------------------------
    # Rounding auto-fix
    # ------------------------------------------------------------------

    def _can_auto_fix_rounding(self, result: MatchResult) -> bool:
        """Return True if the discrepancy is within rounding tolerance and
        the environment permits auto-fixes."""
        if result.ledger_transaction is None:
            return False
        if result.tier == MatchTier.NONE:
            return False

        # Only allow in non-production environments.
        if settings.environment.value == "production":
            return False

        amount_diff = abs(
            result.bank_transaction.amount - result.ledger_transaction.amount
        )
        return amount_diff < settings.rounding_tolerance

    def _apply_rounding_fix(self, result: MatchResult) -> AutoFix:
        """Create an AutoFix record that corrects a rounding discrepancy by
        adjusting the ledger value to match the bank value."""
        assert result.ledger_transaction is not None  # guarded by caller

        original = result.ledger_transaction.amount
        corrected = result.bank_transaction.amount

        logger.info(
            "Auto-fixing rounding: txn %s, ledger %.2f -> bank %.2f (diff %.4f).",
            result.bank_transaction.transaction_id,
            original,
            corrected,
            abs(original - corrected),
        )

        # Apply the correction in-place so downstream layers see the fix.
        result.ledger_transaction.amount = corrected
        result.status = TransactionStatus.MATCHED

        return AutoFix(
            fix_type=AutoFixType.ROUNDING_CORRECTION,
            transaction_id=result.bank_transaction.transaction_id,
            description=(
                f"Adjusted ledger amount from {original:.2f} to {corrected:.2f} "
                f"to resolve rounding discrepancy of {abs(original - corrected):.4f}."
            ),
            original_value=f"{original:.2f}",
            corrected_value=f"{corrected:.2f}",
            timestamp=datetime.utcnow(),
        )

    # ------------------------------------------------------------------
    # Suspicious transaction detection
    # ------------------------------------------------------------------

    def _check_suspicious(
        self,
        transaction: Transaction,
        all_transactions: list[Transaction],
    ) -> bool:
        """Check for duplicate amounts on the same day or round numbers
        above the configured threshold.

        Only truly round amounts (multiples of 100) are flagged, and only
        when the absolute value exceeds the threshold."""
        # Round-number check: must be a multiple of 100 and above threshold
        abs_amount = abs(transaction.amount)
        if (
            abs_amount > settings.suspicious_round_amount_threshold
            and abs_amount == int(abs_amount)
            and int(abs_amount) % 100 == 0
        ):
            return True

        # Same-day duplicate amount check (same source only, excluding itself)
        same_day_same_amount = [
            t
            for t in all_transactions
            if (
                t.transaction_id != transaction.transaction_id
                and t.source == transaction.source
                and t.date == transaction.date
                and t.amount == transaction.amount
            )
        ]
        if same_day_same_amount:
            return True

        return False

    def _suspicious_description(
        self,
        transaction: Transaction,
        all_transactions: list[Transaction],
    ) -> str:
        """Build a human-readable description of why a transaction is
        considered suspicious."""
        reasons: list[str] = []

        abs_amount = abs(transaction.amount)
        if (
            abs_amount > settings.suspicious_round_amount_threshold
            and abs_amount == int(abs_amount)
            and int(abs_amount) % 100 == 0
        ):
            reasons.append(
                f"Round amount of {transaction.amount:.2f} exceeds "
                f"{settings.suspicious_round_amount_threshold:.2f} threshold."
            )

        same_day_same_amount = [
            t
            for t in all_transactions
            if (
                t.transaction_id != transaction.transaction_id
                and t.source == transaction.source
                and t.date == transaction.date
                and t.amount == transaction.amount
            )
        ]
        if same_day_same_amount:
            reasons.append(
                f"Duplicate amount ({transaction.amount:.2f}) found on "
                f"{transaction.date} across {len(same_day_same_amount) + 1} "
                "transactions."
            )

        return " ".join(reasons) if reasons else "Flagged as suspicious."

    # ------------------------------------------------------------------
    # Grouped match processing
    # ------------------------------------------------------------------

    def process_grouped_results(
        self,
        grouped_results: list[GroupedMatchResult],
    ) -> list[Escalation]:
        """Generate escalations for every grouped match.

        All grouped matches require human review.  The priority reflects the
        confidence and ambiguity of the grouping:

        - GROUPED_EXACT  → normal priority (highest confidence, clear rationale)
        - GROUPED_FUZZY  → normal priority (still needs review)
        - GROUPED_AMBIGUOUS → high priority (multiple valid explanations)

        Returns the list of escalations generated (they are NOT appended to
        self.escalations here; the caller merges them).
        """
        escalations: list[Escalation] = []

        for grp in grouped_results:
            if grp.tier == GroupedMatchTier.GROUPED_AMBIGUOUS:
                priority = "high"
                prefix = "AMBIGUOUS grouped settlement"
            elif grp.tier == GroupedMatchTier.GROUPED_FUZZY:
                priority = "normal"
                prefix = "Fuzzy grouped settlement"
            else:
                priority = "normal"
                prefix = "Grouped settlement"

            bank_ids_str = ", ".join(
                b.transaction_id for b in grp.bank_transactions
            )
            ledger_ids_str = ", ".join(
                l.transaction_id for l in grp.ledger_transactions
            )
            description = (
                f"{prefix} requires review. "
                f"Pattern: {grp.pattern.value}. "
                f"Bank total: {grp.bank_total:.2f} "
                f"({len(grp.bank_transactions)} transaction(s): {bank_ids_str}). "
                f"Ledger total: {grp.ledger_total:.2f} "
                f"({len(grp.ledger_transactions)} transaction(s): {ledger_ids_str}). "
                f"Amount delta: {grp.amount_delta:.4f}. "
                f"Date span: {grp.date_range_days} day(s). "
                f"Rationale: {grp.grouping_rationale}"
            )
            esc = self._escalate(
                transaction_id=grp.group_id,
                reason=EscalationReason.GROUPED_MATCH_REVIEW,
                description=description,
                amount=grp.bank_total,
                priority=priority,
            )
            escalations.append(esc)

        logger.info(
            "Grouped decision layer: %d escalation(s) raised for grouped matches.",
            len(escalations),
        )
        return escalations

    # ------------------------------------------------------------------
    # Escalation helper
    # ------------------------------------------------------------------

    def _escalate(
        self,
        transaction_id: str,
        reason: EscalationReason,
        description: str,
        amount: Optional[Decimal] = None,
        priority: str = "normal",
    ) -> Escalation:
        """Create and log an Escalation record."""
        escalation = Escalation(
            transaction_id=transaction_id,
            reason=reason,
            description=description,
            amount=amount,
            timestamp=datetime.utcnow(),
            priority=priority,
        )
        logger.warning(
            "Escalation [%s] txn=%s: %s",
            reason.value,
            transaction_id,
            description,
        )
        return escalation

    # ------------------------------------------------------------------
    # Duplicate detection and handling
    # ------------------------------------------------------------------

    def _find_ledger_duplicates(
        self,
        ledger_transactions: list[Transaction],
        bank_transactions: list[Transaction],
    ) -> list[tuple[Transaction, Transaction]]:
        """Identify ledger entries that appear to be duplicates of each other
        where the bank shows only a single corresponding transaction.

        Returns a list of (original, duplicate) pairs. The first occurrence
        is considered the original."""
        seen: dict[tuple, Transaction] = {}
        duplicates: list[tuple[Transaction, Transaction]] = []

        for txn in ledger_transactions:
            key = (txn.date, txn.amount, txn.description)
            if key in seen:
                # Verify that the bank side only has one matching entry.
                bank_matches = [
                    b
                    for b in bank_transactions
                    if b.date == txn.date and b.amount == txn.amount
                ]
                if len(bank_matches) <= 1:
                    duplicates.append((seen[key], txn))
            else:
                seen[key] = txn

        return duplicates

    def _handle_duplicates(
        self,
        duplicates: list[tuple[Transaction, Transaction]],
    ) -> list[AutoFix]:
        """Generate AutoFix records for duplicate ledger entries.

        Only permitted in non-production environments."""
        fixes: list[AutoFix] = []

        if settings.environment.value == "production":
            for original, duplicate in duplicates:
                self.escalations.append(
                    self._escalate(
                        transaction_id=duplicate.transaction_id,
                        reason=EscalationReason.UNKNOWN_ISSUE_TYPE,
                        description=(
                            f"Duplicate ledger entry detected (matches "
                            f"'{original.transaction_id}'). Auto-fix is not "
                            "permitted in production."
                        ),
                        amount=duplicate.amount,
                    )
                )
            return fixes

        for original, duplicate in duplicates:
            logger.info(
                "Auto-fixing duplicate: removing ledger txn %s (duplicate of %s).",
                duplicate.transaction_id,
                original.transaction_id,
            )
            duplicate.status = TransactionStatus.DISCREPANCY
            fixes.append(
                AutoFix(
                    fix_type=AutoFixType.DUPLICATE_REMOVAL,
                    transaction_id=duplicate.transaction_id,
                    description=(
                        f"Removed duplicate ledger entry '{duplicate.description}' "
                        f"on {duplicate.date} for {duplicate.amount:.2f}. "
                        f"Original entry: {original.transaction_id}."
                    ),
                    original_value=f"{duplicate.transaction_id}",
                    corrected_value="REMOVED",
                    timestamp=datetime.utcnow(),
                )
            )

        return fixes
