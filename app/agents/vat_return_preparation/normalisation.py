from __future__ import annotations

from app.agents.vat_return_preparation.models import (
    FindingSeverity,
    VatControl,
    VatFinding,
    VatNormalizedBundle,
    VatTransaction,
    quantize_amount,
)


class VatNormalisationLayer:
    def normalise(self, bundle: VatNormalizedBundle) -> tuple[VatControl, list[VatTransaction], list[VatFinding]]:
        findings: list[VatFinding] = []
        transactions = list(bundle.transactions)
        control = bundle.control

        seen_ids: set[str] = set()
        seen_business_keys: set[tuple[str, str, str, str]] = set()
        duplicate_ids: list[str] = []

        for txn in transactions:
            business_key = (
                txn.date.isoformat(),
                txn.description.strip().lower(),
                str(txn.net_amount),
                txn.vat_category.value,
            )
            if txn.transaction_id in seen_ids:
                duplicate_ids.append(txn.transaction_id)
            else:
                seen_ids.add(txn.transaction_id)

            if business_key in seen_business_keys:
                duplicate_ids.append(txn.transaction_id)
            else:
                seen_business_keys.add(business_key)

            expected_gross = quantize_amount(txn.net_amount + txn.vat_amount)
            difference = abs(expected_gross - txn.gross_amount)
            if difference != 0:
                findings.append(
                    VatFinding(
                        code="ROUNDING_DISCREPANCY",
                        severity=FindingSeverity.WARNING if difference <= control.tolerance else FindingSeverity.HIGH,
                        message=(
                            f"Transaction {txn.transaction_id} gross amount does not match net plus VAT within tolerance."
                        ),
                        transaction_id=txn.transaction_id,
                        auto_fixable=False,
                        suggested_action=(
                            f"Review {txn.transaction_id} and confirm whether gross amount should be {expected_gross}."
                        ),
                        details={
                            "expected_gross": str(expected_gross),
                            "recorded_gross": str(txn.gross_amount),
                            "difference": str(difference),
                        },
                    )
                )

        if duplicate_ids:
            findings.append(
                VatFinding(
                    code="DUPLICATE_TRANSACTION",
                    severity=FindingSeverity.HIGH,
                    message="Duplicate transactions were detected in the source file.",
                    auto_fixable=False,
                    suggested_action="Remove duplicate entries before preparing the final VAT return.",
                    details={"duplicate_transaction_ids": sorted(set(duplicate_ids))},
                )
            )

        return control, transactions, findings
