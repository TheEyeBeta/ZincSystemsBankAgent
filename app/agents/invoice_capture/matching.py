from __future__ import annotations

from app.agents.invoice_capture.models import (
    InvoiceIssue,
    InvoiceIssueType,
    NormalizedInvoice,
)
from app.agents.invoice_capture.normalisation import KNOWN_SUPPLIERS, detect_duplicate_groups


class InvoiceMatchingLayer:
    """Apply deterministic checks for suppliers, duplicates, and PO references."""

    def match(self, records: list[NormalizedInvoice]) -> int:
        auto_fix_count = 0
        duplicate_groups = detect_duplicate_groups(records)
        for group in duplicate_groups.values():
            for record in group:
                record.duplicate_group_size = len(group)
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.DUPLICATE_SUSPICION,
                        description="Duplicate invoice suspicion detected in the input batch.",
                    )
                )

        for record in records:
            if not record.supplier_name:
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.MISSING_FIELDS,
                        description="Supplier name is missing.",
                        field_name="supplier_name",
                    )
                )

            if not record.invoice_number:
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.MISSING_FIELDS,
                        description="Invoice number is missing.",
                        field_name="invoice_number",
                    )
                )

            if record.supplier_name and record.supplier_name not in KNOWN_SUPPLIERS:
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.UNKNOWN_SUPPLIER,
                        description=f"Supplier '{record.supplier_name}' is not in the known supplier list.",
                        field_name="supplier_name",
                    )
                )

            if record.expected_po_number and record.po_number != record.expected_po_number:
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.PO_MISMATCH,
                        description=(
                            f"Purchase order '{record.po_number or ''}' does not match "
                            f"expected '{record.expected_po_number}'."
                        ),
                        field_name="po_number",
                    )
                )

            if record.document_type != "invoice":
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.WRONG_DOCUMENT,
                        description=f"Document type '{record.document_type}' is not an invoice.",
                        field_name="document_type",
                    )
                )

            if record.page_count > 1:
                record.corrections.append("Multi-page invoice accepted.")
                auto_fix_count += 1

        return auto_fix_count
