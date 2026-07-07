from __future__ import annotations

import re
from datetime import date, datetime

from app.agents.invoice_capture.models import (
    InvoiceDocumentInput,
    InvoiceIssue,
    InvoiceIssueType,
    NormalizedInvoice,
    VatCategory,
)

KNOWN_SUPPLIERS = {
    "Acme Office Supplies",
    "Northbridge Stationery",
    "Liffey Print Services",
    "Bennett Logistics",
}

SUPPLIER_ALIASES = {
    "acme office": "Acme Office Supplies",
    "acme office supply": "Acme Office Supplies",
    "northbridge offices": "Northbridge Stationery",
    "liffey print": "Liffey Print Services",
    "bennett log": "Bennett Logistics",
}


class InvoiceNormalisationLayer:
    """Apply deterministic cleanup and validation to invoice documents."""

    def normalise(self, documents: list[InvoiceDocumentInput]) -> tuple[list[NormalizedInvoice], int]:
        normalized: list[NormalizedInvoice] = []
        auto_fix_count = 0

        for document in documents:
            invoice_date, date_fix = self._parse_date(document.invoice_date)
            due_date, due_fix = self._parse_date(document.due_date)
            raw_text = self._clean_text(document.raw_text)
            supplier_name, supplier_fix = self._canonical_supplier_name(
                document.supplier_name, document.supplier_alias
            )
            invoice_number = self._clean_identifier(document.invoice_number)
            vat_category = self._parse_vat_category(document.vat_category)

            record = NormalizedInvoice(
                source_file=document.source_file,
                document_id=document.document_id,
                supplier_name=supplier_name,
                invoice_number=invoice_number,
                invoice_date=invoice_date,
                po_number=self._clean_identifier(document.po_number),
                expected_po_number=self._clean_identifier(document.expected_po_number),
                net_amount=float(document.net_amount or 0.0),
                vat_amount=float(document.vat_amount or 0.0),
                gross_amount=float(document.gross_amount or 0.0),
                vat_category=vat_category,
                vat_rate=document.vat_rate,
                document_type=document.document_type.strip().lower() or "invoice",
                page_count=max(1, int(document.page_count or 1)),
                raw_text=raw_text,
                integration_mode=document.integration_mode.strip().lower() or "success",
                supplier_alias=document.supplier_alias.strip() if document.supplier_alias else None,
                due_date=due_date,
                confidence=1.0,
            )

            if raw_text != (document.raw_text or ""):
                record.corrections.append("Formatting fix: OCR text cleaned.")
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.FORMATTING_FIX,
                        description="OCR text was normalised to remove extraneous spacing.",
                    )
                )
                auto_fix_count += 1
                record.confidence -= 0.05

            if date_fix:
                record.corrections.append("Formatting fix: invoice date normalised.")
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.FORMATTING_FIX,
                        description="Invoice date was normalised to ISO 8601.",
                        field_name="invoice_date",
                    )
                )
                auto_fix_count += 1
                record.confidence -= 0.05

            if due_fix:
                record.corrections.append("Formatting fix: due date normalised.")
                auto_fix_count += 1
                record.confidence -= 0.03

            if supplier_fix:
                record.corrections.append("Supplier alias mapping applied.")
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.SUPPLIER_ALIAS_MAPPING,
                        description="Supplier alias was mapped to its canonical name.",
                        field_name="supplier_name",
                    )
                )
                auto_fix_count += 1
                record.confidence -= 0.05

            if invoice_number and invoice_number != document.invoice_number:
                record.corrections.append("OCR correction: invoice number normalised.")
                record.issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.OCR_CORRECTION,
                        description="Common OCR characters in the invoice number were corrected.",
                        field_name="invoice_number",
                    )
                )
                auto_fix_count += 1
                record.confidence -= 0.08

            record.issues.extend(self._vat_validation_issues(record))
            record.confidence = max(0.0, min(1.0, record.confidence))
            normalized.append(record)

        return normalized, auto_fix_count

    def _canonical_supplier_name(self, name: str, alias: str | None) -> tuple[str, bool]:
        key = self._normalise_key(alias or name)
        if key in SUPPLIER_ALIASES:
            return SUPPLIER_ALIASES[key], True
        if name in KNOWN_SUPPLIERS:
            return name, False
        return name.strip(), False

    def _clean_text(self, value: str) -> str:
        return re.sub(r"\s+", " ", value or "").strip()

    def _clean_identifier(self, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = re.sub(r"\s+", "", value or "").upper()
        cleaned = re.sub(r"(?<=\d)O(?=\d)", "0", cleaned)
        cleaned = re.sub(r"(?<=\d)I(?=\d)", "1", cleaned)
        return cleaned or None

    def _parse_date(self, value: str | None) -> tuple[date | None, bool]:
        if not value:
            return None, False

        text = value.strip()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d"):
            try:
                parsed = datetime.strptime(text, fmt).date()
                return parsed, fmt != "%Y-%m-%d"
            except ValueError:
                continue

        return None, False

    def _parse_vat_category(self, value: str | None) -> VatCategory | None:
        if not value:
            return None
        try:
            return VatCategory(value.strip().lower())
        except ValueError:
            return None

    def _vat_validation_issues(self, record: NormalizedInvoice) -> list[InvoiceIssue]:
        issues: list[InvoiceIssue] = []
        vat_category = record.vat_category
        net = round(record.net_amount, 2)
        vat = round(record.vat_amount, 2)
        gross = round(record.gross_amount, 2)
        expected_vat = round(gross - net, 2)

        if vat_category is None:
            issues.append(
                InvoiceIssue(
                    issue_type=InvoiceIssueType.VAT_AMBIGUITY,
                    description="VAT category is missing or unsupported.",
                    field_name="vat_category",
                )
            )
            return issues

        if vat_category == VatCategory.STANDARD:
            if record.vat_rate not in {0.2, 20, 0.20} or abs(vat - expected_vat) > 0.02:
                issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.VAT_AMBIGUITY,
                        description="Standard VAT values do not reconcile.",
                        field_name="vat_amount",
                    )
                )
            return issues

        if vat_category == VatCategory.ZERO:
            if abs(vat) > 0.02 or abs(gross - net) > 0.02 or (record.vat_rate not in {0, 0.0, None}):
                issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.VAT_AMBIGUITY,
                        description="Zero-rated VAT values do not reconcile.",
                        field_name="vat_amount",
                    )
                )
            return issues

        if vat_category == VatCategory.EXEMPT:
            if abs(vat) > 0.02 or abs(gross - net) > 0.02:
                issues.append(
                    InvoiceIssue(
                        issue_type=InvoiceIssueType.VAT_AMBIGUITY,
                        description="Exempt VAT values do not reconcile.",
                        field_name="vat_amount",
                    )
                )
            return issues

        issues.append(
            InvoiceIssue(
                issue_type=InvoiceIssueType.VAT_AMBIGUITY,
                description="Unsupported VAT category.",
                field_name="vat_category",
            )
        )
        return issues

    def _normalise_key(self, value: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def detect_duplicate_groups(records: list[NormalizedInvoice]) -> dict[str, list[NormalizedInvoice]]:
    groups: dict[str, list[NormalizedInvoice]] = {}
    for record in records:
        key = " | ".join(
            [
                record.supplier_name.lower().strip(),
                (record.invoice_number or "").upper().strip(),
                f"{record.gross_amount:.2f}",
            ]
        )
        groups.setdefault(key, []).append(record)
    return {key: items for key, items in groups.items() if len(items) > 1}
