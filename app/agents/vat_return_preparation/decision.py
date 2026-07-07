from __future__ import annotations

from collections import Counter

from app.agents.vat_return_preparation.models import (
    FindingSeverity,
    VatControl,
    VatFinding,
    VatTransaction,
)


class VatDecisionLayer:
    def decide(
        self,
        control: VatControl,
        transactions: list[VatTransaction],
        findings: list[VatFinding],
    ) -> list[VatFinding]:
        decision_findings = list(findings)
        txn_ids = [txn.transaction_id for txn in transactions]
        counts = Counter(txn_ids)

        missing_expected = [txn_id for txn_id in control.expected_transaction_ids if txn_id not in counts]
        unexpected_extra = [
            txn_id for txn_id in counts if control.expected_transaction_ids and txn_id not in control.expected_transaction_ids
        ]

        if control.expected_transaction_count is not None and len(transactions) != control.expected_transaction_count:
            decision_findings.append(
                VatFinding(
                    code="MISSING_TRANSACTION",
                    severity=FindingSeverity.HIGH,
                    message=(
                        f"Expected {control.expected_transaction_count} transactions but found {len(transactions)}."
                    ),
                    auto_fixable=False,
                    suggested_action="Investigate missing source rows before finalising the return.",
                    details={
                        "expected_count": control.expected_transaction_count,
                        "actual_count": len(transactions),
                    },
                )
            )

        if missing_expected:
            decision_findings.append(
                VatFinding(
                    code="MISSING_TRANSACTION",
                    severity=FindingSeverity.HIGH,
                    message="One or more expected transactions are missing from the source file.",
                    auto_fixable=False,
                    suggested_action="Recover the missing transactions before finalising the return.",
                    details={"missing_transaction_ids": missing_expected},
                )
            )

        if unexpected_extra:
            decision_findings.append(
                VatFinding(
                    code="UNEXPECTED_TRANSACTION",
                    severity=FindingSeverity.WARNING,
                    message="Unexpected transactions were present in the source file.",
                    auto_fixable=False,
                    suggested_action="Verify whether the extra transaction(s) belong in this VAT period.",
                    details={"unexpected_transaction_ids": unexpected_extra},
                )
            )

        return decision_findings
