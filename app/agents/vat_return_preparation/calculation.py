from __future__ import annotations

from app.agents.vat_return_preparation.models import (
    FindingSeverity,
    VatCategory,
    VatControl,
    VatDraftReturn,
    VatFinding,
    VatTransaction,
    quantize_amount,
)


class VatCalculationLayer:
    def calculate(
        self,
        control: VatControl,
        transactions: list[VatTransaction],
    ) -> tuple[VatDraftReturn, list[VatFinding]]:
        findings: list[VatFinding] = []
        draft = VatDraftReturn()

        for txn in transactions:
            draft.total_net = quantize_amount(draft.total_net + txn.net_amount)
            draft.total_vat = quantize_amount(draft.total_vat + txn.vat_amount)
            draft.total_gross = quantize_amount(draft.total_gross + txn.gross_amount)

            if txn.vat_category == VatCategory.STANDARD:
                draft.standard_net = quantize_amount(draft.standard_net + txn.net_amount)
                draft.standard_vat = quantize_amount(draft.standard_vat + txn.vat_amount)
            elif txn.vat_category == VatCategory.ZERO:
                draft.zero_net = quantize_amount(draft.zero_net + txn.net_amount)
                draft.zero_vat = quantize_amount(draft.zero_vat + txn.vat_amount)
            elif txn.vat_category == VatCategory.EXEMPT:
                draft.exempt_net = quantize_amount(draft.exempt_net + txn.net_amount)
                draft.exempt_vat = quantize_amount(draft.exempt_vat + txn.vat_amount)

        draft.adjusted_total_vat = draft.total_vat
        draft.adjusted_total_gross = draft.total_gross

        if control.filing_due_date and control.prepared_on:
            days_late = (control.prepared_on - control.filing_due_date).days
            if days_late > 0:
                findings.append(
                    VatFinding(
                        code="LATE_FILING_RISK",
                        severity=FindingSeverity.HIGH,
                        message=f"The return was prepared {days_late} day(s) after the filing due date.",
                        auto_fixable=False,
                        suggested_action="Escalate to a human reviewer before submission.",
                        details={
                            "filing_due_date": control.filing_due_date.isoformat(),
                            "prepared_on": control.prepared_on.isoformat(),
                            "days_late": days_late,
                        },
                    )
                )
            elif -5 <= days_late <= 0:
                findings.append(
                    VatFinding(
                        code="DUE_SOON",
                        severity=FindingSeverity.WARNING,
                        message="The filing deadline is close.",
                        auto_fixable=False,
                        suggested_action="Prioritise review to avoid a late filing.",
                        details={
                            "filing_due_date": control.filing_due_date.isoformat(),
                            "prepared_on": control.prepared_on.isoformat(),
                            "days_until_due": abs(days_late),
                        },
                    )
                )

        return draft, findings
