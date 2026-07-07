from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from decimal import InvalidOperation
from pathlib import Path

from app.agents.vat_return_preparation.models import (
    RecordType,
    VatCategory,
    VatControl,
    VatNormalizedBundle,
    VatTransaction,
    quantize_amount,
)


class VatIngestionError(RuntimeError):
    pass


@dataclass(slots=True)
class VatLedgerBundle:
    source_name: str
    entries: list[dict[str, str]]


def _parse_date(value: str | None) -> date | None:
    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise VatIngestionError(f"Unsupported date format: {value}")


def _parse_decimal(value: str | None, default: Decimal | None = None) -> Decimal:
    if value is None or not str(value).strip():
        if default is not None:
            return default
        raise VatIngestionError("Missing required numeric value")
    text = str(value).strip().replace(",", "")
    if text.endswith("%"):
        text = text[:-1]
        return quantize_amount(Decimal(text) / Decimal("100"))
    try:
        return quantize_amount(Decimal(text))
    except (InvalidOperation, ValueError) as exc:
        raise VatIngestionError(f"Unsupported numeric format: {value}") from exc


def _normalise_category(value: str | None, vat_rate: Decimal | None) -> VatCategory:
    if value:
        normalized = str(value).strip().lower()
        if normalized in {"standard", "std"}:
            return VatCategory.STANDARD
        if normalized in {"zero", "zero-rated", "zerorated", "0"}:
            return VatCategory.ZERO
        if normalized in {"exempt", "exemption"}:
            return VatCategory.EXEMPT
        raise VatIngestionError(f"Unsupported VAT category: {value}")
    if vat_rate is None:
        raise VatIngestionError("Missing VAT category or VAT rate")
    if vat_rate == Decimal("0.00"):
        return VatCategory.ZERO
    if vat_rate >= Decimal("0.20"):
        return VatCategory.STANDARD
    raise VatIngestionError(f"Cannot infer VAT category from rate {vat_rate}")


def _first_value(row: dict[str, str], *keys: str) -> str | None:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


class VatIngestionLayer:
    def ingest(self, source_path: str) -> VatNormalizedBundle:
        path = Path(source_path)
        if not path.is_file():
            raise VatIngestionError(f"File not found: {source_path}")

        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)

        if not rows:
            raise VatIngestionError("Input file is empty")

        sample_columns = {str(column).strip().lower() for column in rows[0].keys() if column is not None}
        if "transaction_date" in sample_columns and "net_amount" in sample_columns:
            return self._ingest_brennan_transactions(path, rows)

        control = VatControl(source_name=path.name)
        transactions: list[VatTransaction] = []
        raw_rows: list[dict[str, str]] = []

        for raw_row in rows:
            row = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in raw_row.items()}
            raw_rows.append(row)

            record_type = _first_value(row, "record_type", "type", "row_type")
            if record_type and record_type.lower() == RecordType.CONTROL.value:
                key = _first_value(row, "control_key", "key")
                value = _first_value(row, "control_value", "value")
                if not key:
                    raise VatIngestionError("Control row missing control_key")
                key_l = key.lower()
                if key_l in {"period_start", "period_end", "filing_due_date", "prepared_on"}:
                    setattr(control, key_l, _parse_date(value))
                elif key_l == "expected_transaction_count":
                    control.expected_transaction_count = int(value) if value else None
                elif key_l == "expected_transaction_ids":
                    control.expected_transaction_ids = tuple(
                        token.strip() for token in (value or "").split("|") if token.strip()
                    )
                elif key_l == "tolerance":
                    control.tolerance = _parse_decimal(value, Decimal("0.02"))
                else:
                    setattr(control, key_l, value)
                continue

            transaction_id = _first_value(row, "transaction_id", "id", "reference")
            date_value = _parse_date(_first_value(row, "date", "transaction_date", "posting_date"))
            description = _first_value(row, "description", "narrative", "memo")
            net_amount = _first_value(row, "net_amount", "net")
            vat_amount = _first_value(row, "vat_amount", "vat")
            gross_amount = _first_value(row, "gross_amount", "gross")
            vat_rate_value = _first_value(row, "vat_rate", "rate")
            vat_category_value = _first_value(row, "vat_category", "vat_code", "category")
            sequence_value = _first_value(row, "sequence_no", "sequence")

            if not transaction_id:
                raise VatIngestionError("Transaction row missing transaction_id")
            if date_value is None or not description:
                raise VatIngestionError(f"Transaction {transaction_id} missing date or description")

            vat_rate = _parse_decimal(vat_rate_value, Decimal("0.00")) if vat_rate_value else None
            vat_category = _normalise_category(vat_category_value, vat_rate)

            if net_amount is None and gross_amount is None:
                raise VatIngestionError(f"Transaction {transaction_id} missing net or gross amount")

            net = _parse_decimal(net_amount, Decimal("0.00")) if net_amount is not None else None
            vat = _parse_decimal(vat_amount, Decimal("0.00")) if vat_amount is not None else None
            gross = _parse_decimal(gross_amount, Decimal("0.00")) if gross_amount is not None else None

            if net is None and gross is not None and vat is not None:
                net = quantize_amount(gross - vat)
            if vat is None and net is not None and gross is not None:
                vat = quantize_amount(gross - net)
            if gross is None and net is not None and vat is not None:
                gross = quantize_amount(net + vat)

            if net is None or vat is None or gross is None:
                raise VatIngestionError(f"Transaction {transaction_id} missing calculable amounts")

            transactions.append(
                VatTransaction(
                    transaction_id=transaction_id,
                    date=date_value,
                    description=description,
                    net_amount=net,
                    vat_amount=vat,
                    gross_amount=gross,
                    vat_category=vat_category,
                    source_name=path.name,
                    sequence_no=int(sequence_value) if sequence_value else None,
                )
            )

        return VatNormalizedBundle(control=control, transactions=transactions, raw_rows=raw_rows)

    def ingest_ledger(self, source_path: str) -> VatLedgerBundle:
        path = Path(source_path)
        if not path.is_file():
            raise VatIngestionError(f"File not found: {source_path}")

        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)

        if not rows:
            raise VatIngestionError("Ledger file is empty")

        entries: list[dict[str, str]] = []
        for row_number, raw_row in enumerate(rows, start=1):
            row = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in raw_row.items()}
            date_value = _first_value(row, "date", "transaction_date", "posting_date")
            supplier = _first_value(row, "supplier_or_customer", "supplier_name", "customer_name")
            net_amount = _first_value(row, "net_amount", "net")
            vat_amount = _first_value(row, "vat_amount", "vat")
            gross_amount = _first_value(row, "gross_amount", "gross")
            vat_rate_value = _first_value(row, "vat_rate", "rate")

            if date_value is None or not supplier:
                raise VatIngestionError(f"Ledger row {row_number} missing date or supplier/customer")

            _parse_date(date_value)
            category_hint = _first_value(row, "vat_category", "vat_code", "category")
            _parse_rate_and_category(vat_rate_value, category_hint)
            _parse_decimal(net_amount)
            _parse_decimal(vat_amount)
            _parse_decimal(gross_amount)
            entries.append(row)

        return VatLedgerBundle(source_name=path.name, entries=entries)

    def _ingest_brennan_transactions(
        self,
        path: Path,
        rows: list[dict[str, str]],
    ) -> VatNormalizedBundle:
        control = VatControl(source_name=path.name)
        transactions: list[VatTransaction] = []
        raw_rows: list[dict[str, str]] = []

        for row_number, raw_row in enumerate(rows, start=1):
            row = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in raw_row.items()}
            raw_rows.append(row)

            transaction_id = _first_value(row, "transaction_id", "id", "reference")
            if not transaction_id:
                transaction_id = f"{path.stem}-{row_number:04d}"

            date_value = _parse_date(_first_value(row, "date", "transaction_date", "posting_date"))
            description = _first_value(row, "description", "narrative", "memo")
            if date_value is None or not description:
                raise VatIngestionError(f"Transaction {transaction_id} missing date or description")

            net = _parse_decimal(_first_value(row, "net_amount", "net"))
            vat = _parse_decimal(_first_value(row, "vat_amount", "vat"), Decimal("0.00"))
            gross = _parse_decimal(_first_value(row, "gross_amount", "gross"))
            vat_rate_value = _first_value(row, "vat_rate", "rate")
            vat_category_value = _first_value(row, "vat_category", "vat_code", "category")
            vat_rate, vat_category = _parse_rate_and_category(vat_rate_value, vat_category_value)
            sequence_value = _first_value(row, "sequence_no", "sequence")

            transactions.append(
                VatTransaction(
                    transaction_id=transaction_id,
                    date=date_value,
                    description=description,
                    net_amount=net,
                    vat_amount=vat,
                    gross_amount=gross,
                    vat_category=vat_category,
                    source_name=path.name,
                    sequence_no=int(sequence_value) if sequence_value else row_number,
                )
            )

        return VatNormalizedBundle(control=control, transactions=transactions, raw_rows=raw_rows)


def _parse_rate_and_category(
    vat_rate_value: str | None,
    vat_category_value: str | None,
) -> tuple[Decimal | None, VatCategory]:
    if vat_category_value:
        vat_rate = _parse_decimal(vat_rate_value, Decimal("0.00")) if vat_rate_value else None
        return vat_rate, _normalise_category(vat_category_value, vat_rate)

    if vat_rate_value:
        normalized_rate = str(vat_rate_value).strip().lower()
        if normalized_rate in {"exempt", "exemption"}:
            return Decimal("0.00"), VatCategory.EXEMPT
        if normalized_rate in {"zero", "zero-rated", "zerorated", "0", "0%"}:
            return Decimal("0.00"), VatCategory.ZERO
        vat_rate = _parse_decimal(vat_rate_value, Decimal("0.00"))
        return vat_rate, _normalise_category(None, vat_rate)

    raise VatIngestionError("Missing VAT category or VAT rate")
