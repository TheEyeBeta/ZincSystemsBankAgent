from __future__ import annotations

from app.agents.invoice_capture.models import (
    InvoiceDecision,
    InvoiceDecisionResult,
    InvoiceIssueType,
    NormalizedInvoice,
)


class InvoiceDecisionLayer:
    """Convert matching findings into a platform decision."""

    FATAL_ESCALATION_TYPES = {
        InvoiceIssueType.UNKNOWN_SUPPLIER,
        InvoiceIssueType.DUPLICATE_SUSPICION,
        InvoiceIssueType.MISSING_FIELDS,
        InvoiceIssueType.VAT_AMBIGUITY,
        InvoiceIssueType.PO_MISMATCH,
    }

    def decide(self, records: list[NormalizedInvoice]) -> list[InvoiceDecisionResult]:
        decisions: list[InvoiceDecisionResult] = []

        for record in records:
            issue_types = {issue.issue_type for issue in record.issues}
            if InvoiceIssueType.WRONG_DOCUMENT in issue_types:
                decision = InvoiceDecision.REJECT
            elif issue_types & self.FATAL_ESCALATION_TYPES:
                decision = InvoiceDecision.ESCALATE
            elif record.corrections:
                decision = InvoiceDecision.DRAFT
            else:
                decision = InvoiceDecision.AUTO_POST

            decisions.append(
                InvoiceDecisionResult(
                    document_id=record.document_id,
                    supplier_name=record.supplier_name,
                    invoice_number=record.invoice_number,
                    decision=decision,
                    issues=list(record.issues),
                    corrections=list(record.corrections),
                    confidence=record.confidence,
                    page_count=record.page_count,
                    integration_mode=record.integration_mode,
                )
            )

        return decisions
