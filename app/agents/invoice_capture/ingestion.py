from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass
from typing import Any

from app.agents.invoice_capture.errors import IngestionError
from app.agents.invoice_capture.models import InvoiceDocumentInput


@dataclass(slots=True)
class RawInvoiceBatch:
    source_file: str
    documents: list[dict[str, Any]]


@dataclass(slots=True)
class RawPurchaseLedger:
    source_file: str
    entries: list[dict[str, Any]]


class InvoiceIngestionLayer:
    """Load invoice capture fixtures from JSON or CSV."""

    def ingest(self, file_path: str) -> RawInvoiceBatch:
        if not os.path.exists(file_path):
            raise IngestionError(f"File not found: {file_path}")

        if os.path.getsize(file_path) == 0:
            raise IngestionError(f"Input file is empty: {file_path}")

        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".json":
            return self._ingest_json(file_path)
        if ext == ".csv":
            return self._ingest_csv(file_path)

        raise IngestionError(f"Unsupported input format: {ext or '<none>'}")

    def ingest_purchase_ledger(self, file_path: str) -> RawPurchaseLedger:
        if not os.path.exists(file_path):
            raise IngestionError(f"File not found: {file_path}")

        if os.path.getsize(file_path) == 0:
            raise IngestionError(f"Input file is empty: {file_path}")

        ext = os.path.splitext(file_path)[1].lower()
        if ext != ".csv":
            raise IngestionError(f"Unsupported purchase ledger format: {ext or '<none>'}")

        with open(file_path, "r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            entries = [dict(row) for row in reader]

        if not entries:
            raise IngestionError("No purchase ledger entries were found in the CSV input.")

        return RawPurchaseLedger(source_file=file_path, entries=entries)

    def _ingest_json(self, file_path: str) -> RawInvoiceBatch:
        try:
            with open(file_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except json.JSONDecodeError as exc:
            raise IngestionError(f"Invalid JSON input: {exc}") from exc

        if isinstance(payload, dict):
            documents = payload.get("documents", [payload])
        elif isinstance(payload, list):
            documents = payload
        else:
            raise IngestionError("JSON input must be an object or list of documents.")

        if not documents:
            raise IngestionError("No invoice documents were found in the input file.")

        return RawInvoiceBatch(source_file=file_path, documents=list(documents))

    def _ingest_csv(self, file_path: str) -> RawInvoiceBatch:
        with open(file_path, "r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            documents = [dict(row) for row in reader]

        if not documents:
            raise IngestionError("No invoice documents were found in the CSV input.")

        return RawInvoiceBatch(source_file=file_path, documents=documents)


def build_document_inputs(batch: RawInvoiceBatch) -> list[InvoiceDocumentInput]:
    documents: list[InvoiceDocumentInput] = []
    stem = os.path.splitext(os.path.basename(batch.source_file))[0]

    for index, raw in enumerate(batch.documents, start=1):
        documents.append(
            InvoiceDocumentInput(
                source_file=batch.source_file,
                document_id=str(raw.get("document_id") or f"{stem}-{index:03d}"),
                supplier_name=str(raw.get("supplier_name") or raw.get("supplier") or "").strip(),
                invoice_number=_as_optional_str(raw.get("invoice_number")),
                invoice_date=_as_optional_str(raw.get("invoice_date")),
                po_number=_as_optional_str(raw.get("po_number")),
                expected_po_number=_as_optional_str(raw.get("expected_po_number")),
                net_amount=_as_optional_float(raw.get("net_amount")),
                vat_amount=_as_optional_float(raw.get("vat_amount")),
                gross_amount=_as_optional_float(raw.get("gross_amount")),
                vat_category=_as_optional_str(raw.get("vat_category")),
                vat_rate=_as_optional_float(raw.get("vat_rate")),
                document_type=str(raw.get("document_type") or "invoice").strip().lower(),
                page_count=_as_int(raw.get("page_count"), default=1),
                raw_text=str(raw.get("raw_text") or ""),
                integration_mode=str(raw.get("integration_mode") or "success").strip().lower(),
                supplier_alias=_as_optional_str(raw.get("supplier_alias")),
                due_date=_as_optional_str(raw.get("due_date")),
            )
        )

    return documents


def _as_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError as exc:
        raise IngestionError(f"Could not parse amount '{value}'.") from exc


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(str(value))
    except ValueError as exc:
        raise IngestionError(f"Could not parse integer '{value}'.") from exc
