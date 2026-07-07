"""
Layer 5 - Output Layer

Generates the reconciliation report (CSV) and an immutable audit log for
every action taken during a reconciliation run.

Outputs:
    1. Reconciliation Report (CSV):
       - Summary, matched transactions, flagged discrepancies, escalated
         items, and a balance summary.
    2. Audit Log (CSV):
       - Immutable record of every action, timestamp, matched pair,
         auto-fix, and escalation. Never modifiable by the client.
"""

from __future__ import annotations

import csv
import logging
import os
from datetime import datetime
from typing import Optional

from app.schemas.transaction import (
    GroupedMatchResult,
    Transaction,
    MatchResult,
    AutoFix,
    Escalation,
    ReconciliationRun,
    AuditLogEntry,
    TransactionStatus,
)

logger = logging.getLogger(__name__)


class OutputLayer:
    """Produces reconciliation reports and maintains an immutable audit log."""

    def __init__(self) -> None:
        self.audit_log: list[AuditLogEntry] = []

    # ------------------------------------------------------------------
    # Audit logging
    # ------------------------------------------------------------------

    def log_action(
        self,
        run_id: str,
        action: str,
        details: str,
        transaction_id: Optional[str] = None,
    ) -> None:
        """Append an immutable entry to the in-memory audit log."""
        entry = AuditLogEntry(
            run_id=run_id,
            timestamp=datetime.utcnow(),
            action=action,
            details=details,
            transaction_id=transaction_id,
        )
        self.audit_log.append(entry)
        logger.debug("Audit [%s] %s: %s", run_id, action, details)

    # ------------------------------------------------------------------
    # Reconciliation report (CSV)
    # ------------------------------------------------------------------

    def generate_reconciliation_report(
        self,
        run: ReconciliationRun,
        match_results: list[MatchResult],
        auto_fixes: list[AutoFix],
        escalations: list[Escalation],
        output_path: str,
        exception_ids: Optional[list[str]] = None,
        grouped_results: Optional[list[GroupedMatchResult]] = None,
    ) -> str:
        """Generate a CSV reconciliation report and return the file path.

        Sections:
            1. Summary
            2. Matched Transactions
            3. Flagged Discrepancies (auto-fixed)
            4. Escalated Items
            5. Balance Summary
        """
        self.log_action(
            run_id=run.run_id,
            action="GENERATE_REPORT",
            details=f"Generating reconciliation report at {output_path}.",
        )

        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)

        matched_results = [
            r
            for r in match_results
            if r.status in (TransactionStatus.MATCHED, TransactionStatus.FUZZY_MATCH)
        ]
        unmatched_results = [
            r for r in match_results if r.status == TransactionStatus.UNMATCHED
        ]
        discrepancy_results = [
            r for r in match_results if r.status == TransactionStatus.DISCREPANCY
        ]

        bank_total = sum(r.bank_transaction.amount for r in match_results)
        ledger_total = sum(
            r.ledger_transaction.amount
            for r in match_results
            if r.ledger_transaction is not None
        )

        try:
            with open(output_path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)

                # --- Section 1: Summary ----------------------------------
                writer.writerow(["RECONCILIATION REPORT"])
                writer.writerow(["Run ID", run.run_id])
                writer.writerow(["Started", run.started_at.isoformat()])
                writer.writerow([
                    "Completed",
                    run.completed_at.isoformat() if run.completed_at else "In Progress",
                ])
                writer.writerow(["Status", run.status])
                writer.writerow([])
                writer.writerow(["SUMMARY"])
                writer.writerow(["Total Bank Transactions", run.total_bank_transactions])
                writer.writerow(["Total Ledger Transactions", run.total_ledger_transactions])
                writer.writerow(["Matched", len(matched_results)])
                writer.writerow(["Unmatched", len(unmatched_results)])
                writer.writerow(["Discrepancies", len(discrepancy_results)])
                writer.writerow(["Auto-Fixes Applied", len(auto_fixes)])
                writer.writerow(["Escalations Raised", len(escalations)])
                writer.writerow([])

                # --- Section 2: Matched Transactions ----------------------
                writer.writerow(["MATCHED TRANSACTIONS"])
                writer.writerow([
                    "Bank Txn ID",
                    "Bank Date",
                    "Bank Description",
                    "Bank Amount",
                    "Ledger Txn ID",
                    "Ledger Date",
                    "Ledger Description",
                    "Ledger Amount",
                    "Match Tier",
                    "Confidence",
                ])
                for result in matched_results:
                    ledger = result.ledger_transaction
                    writer.writerow([
                        result.bank_transaction.transaction_id,
                        result.bank_transaction.date.isoformat(),
                        result.bank_transaction.description,
                        f"{result.bank_transaction.amount:.2f}",
                        ledger.transaction_id if ledger else "",
                        ledger.date.isoformat() if ledger else "",
                        ledger.description if ledger else "",
                        f"{ledger.amount:.2f}" if ledger else "",
                        result.tier.value,
                        f"{result.confidence:.2f}",
                    ])
                writer.writerow([])

                # --- Section 2b: Grouped Matches (requires review) --------
                active_grouped = grouped_results or []
                writer.writerow(["GROUPED MATCHES (REQUIRES HUMAN REVIEW)"])
                writer.writerow([
                    "Group ID",
                    "Pattern",
                    "Tier",
                    "Confidence",
                    "Bank Total",
                    "Ledger Total",
                    "Amount Delta",
                    "Date Span Days",
                    "Bank Transaction IDs",
                    "Ledger Transaction IDs",
                    "Grouping Rationale",
                ])
                for grp in active_grouped:
                    writer.writerow([
                        grp.group_id,
                        grp.pattern.value,
                        grp.tier.value,
                        f"{grp.confidence:.4f}",
                        f"{grp.bank_total:.2f}",
                        f"{grp.ledger_total:.2f}",
                        f"{grp.amount_delta:.4f}",
                        grp.date_range_days,
                        "; ".join(b.transaction_id for b in grp.bank_transactions),
                        "; ".join(l.transaction_id for l in grp.ledger_transactions),
                        grp.grouping_rationale,
                    ])
                writer.writerow([])

                # --- Section 3: Flagged Discrepancies (Auto-Fixes) --------
                writer.writerow(["FLAGGED DISCREPANCIES (AUTO-FIXED)"])
                writer.writerow([
                    "Fix Type",
                    "Transaction ID",
                    "Description",
                    "Original Value",
                    "Corrected Value",
                    "Timestamp",
                ])
                for fix in auto_fixes:
                    writer.writerow([
                        fix.fix_type.value,
                        fix.transaction_id,
                        fix.description,
                        fix.original_value,
                        fix.corrected_value,
                        fix.timestamp.isoformat(),
                    ])
                writer.writerow([])

                # --- Section 4: Escalated Items ---------------------------
                writer.writerow(["ESCALATED ITEMS"])
                writer.writerow([
                    "Transaction ID",
                    "Reason",
                    "Description",
                    "Amount",
                    "Priority",
                    "Timestamp",
                ])
                for esc in escalations:
                    writer.writerow([
                        esc.transaction_id,
                        esc.reason.value,
                        esc.description,
                        f"{esc.amount:.2f}" if esc.amount is not None else "",
                        esc.priority,
                        esc.timestamp.isoformat(),
                    ])
                writer.writerow([])

                # --- Section 5: Balance Summary ---------------------------
                writer.writerow(["BALANCE SUMMARY"])
                writer.writerow(["Total Bank Amount", f"{bank_total:.2f}"])
                writer.writerow(["Total Ledger Amount", f"{ledger_total:.2f}"])
                difference = bank_total - ledger_total
                writer.writerow(["Difference", f"{difference:.2f}"])
                if abs(difference) > 0.01 and unmatched_results:
                    unmatched_sum = sum(
                        r.bank_transaction.amount for r in unmatched_results
                    )
                    writer.writerow([
                        "Note",
                        f"The difference of {difference:.2f} corresponds to "
                        f"{len(unmatched_results)} unmatched bank transaction(s) "
                        f"totalling {unmatched_sum:.2f}."
                    ])

                # --- Section 6: Exception Queue (optional) ----------------
                if exception_ids:
                    writer.writerow([])
                    writer.writerow(["EXCEPTION QUEUE"])
                    writer.writerow(["Exception Count", len(exception_ids)])
                    writer.writerow(["Exception IDs"])
                    for exc_id in exception_ids:
                        writer.writerow([exc_id])

            self.log_action(
                run_id=run.run_id,
                action="REPORT_GENERATED",
                details=f"Reconciliation report saved to {output_path}.",
            )
            logger.info("Reconciliation report written to %s.", output_path)

        except OSError:
            logger.exception("Failed to write reconciliation report to %s.", output_path)
            self.log_action(
                run_id=run.run_id,
                action="REPORT_FAILED",
                details=f"Could not write report to {output_path}.",
            )
            raise

        return output_path

    # ------------------------------------------------------------------
    # Audit log report (CSV)
    # ------------------------------------------------------------------

    def generate_audit_log_report(self, run_id: str, output_path: str) -> str:
        """Write the audit log entries for a given run to a CSV file.

        The audit log is immutable; this method only *exports* it.
        Returns the path to the generated file.
        """
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)

        run_entries = [e for e in self.audit_log if e.run_id == run_id]

        try:
            with open(output_path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow([
                    "Timestamp",
                    "Run ID",
                    "Action",
                    "Transaction ID",
                    "Details",
                ])
                for entry in run_entries:
                    writer.writerow([
                        entry.timestamp.isoformat(),
                        entry.run_id,
                        entry.action,
                        entry.transaction_id or "",
                        entry.details,
                    ])

            logger.info(
                "Audit log (%d entries) written to %s.",
                len(run_entries),
                output_path,
            )

        except OSError:
            logger.exception("Failed to write audit log to %s.", output_path)
            raise

        return output_path

    # ------------------------------------------------------------------
    # Client notification
    # ------------------------------------------------------------------

    def format_client_notification(self, escalations: list[Escalation]) -> str:
        """Generate a plain-language client notification.

        Design principles:
            - Plain language, no technical jargon
            - Specific: which transaction is affected and why
            - Actionable: what the client needs to do
            - Non-alarming: informational tone unless fraud flag
        """
        if not escalations:
            return (
                "Your bank reconciliation is complete. All transactions matched "
                "your records. No action is needed."
            )

        # Check for critical issues first (anomaly / ingestion failure)
        critical = [
            e for e in escalations
            if e.priority == "critical" or e.reason.value in (
                "INGESTION_FAILURE", "ANOMALY_DETECTED", "NORMALISATION_FAILURE"
            )
        ]
        if critical:
            return (
                "We were unable to complete your bank reconciliation for this period. "
                "This is usually because the uploaded file was empty, in an unexpected "
                "format, or does not match the expected period. "
                "Please check the file and upload it again. "
                "If the problem persists, contact your account manager for assistance."
            )

        # Separate fraud-flagged (suspicious) from routine escalations.
        suspicious = [
            e for e in escalations
            if e.reason.value == "SUSPICIOUS_TRANSACTION"
        ]
        routine = [
            e for e in escalations
            if e.reason.value != "SUSPICIOUS_TRANSACTION"
        ]

        parts: list[str] = []

        # --- Routine escalations ------------------------------------------
        if routine:
            count = len(routine)
            noun = "transaction" if count == 1 else "transactions"
            parts.append(
                f"We found {count} {noun} in your bank statement that "
                f"{'does' if count == 1 else 'do'} not match your records. "
                "This is normal and usually means a payment was recorded "
                "slightly differently."
            )

            parts.append("")
            parts.append("Here are the details:")
            for idx, esc in enumerate(routine, start=1):
                amount_str = f" ({esc.amount:.2f})" if esc.amount is not None else ""
                parts.append(f"  {idx}. {esc.description}{amount_str}")

            parts.append("")
            estimated_minutes = max(1, count)
            parts.append(
                f"Please log in to review and confirm "
                f"{'it' if count == 1 else 'them'}. "
                f"This will take about {estimated_minutes} "
                f"{'minute' if estimated_minutes == 1 else 'minutes'}."
            )

        # --- Suspicious escalations ---------------------------------------
        if suspicious:
            if parts:
                parts.append("")
                parts.append("---")
                parts.append("")

            count = len(suspicious)
            noun = "transaction" if count == 1 else "transactions"
            parts.append(
                f"Additionally, {count} {noun} "
                f"{'has' if count == 1 else 'have'} been flagged for "
                "your review because the pattern is unusual."
            )

            parts.append("")
            for idx, esc in enumerate(suspicious, start=1):
                amount_str = f" ({esc.amount:.2f})" if esc.amount is not None else ""
                parts.append(f"  {idx}. {esc.description}{amount_str}")

            parts.append("")
            parts.append(
                "If you recognise these transactions, no action is needed. "
                "If anything looks unfamiliar, please contact your account "
                "manager so we can investigate promptly."
            )

        return "\n".join(parts)
