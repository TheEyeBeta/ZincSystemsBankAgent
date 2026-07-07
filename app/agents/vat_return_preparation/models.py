from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any


class VatCategory(str, Enum):
    STANDARD = "standard"
    ZERO = "zero"
    EXEMPT = "exempt"


class RecordType(str, Enum):
    TRANSACTION = "transaction"
    CONTROL = "control"


class FindingSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    HIGH = "high"


class ReturnStatus(str, Enum):
    DRAFT_READY = "DRAFT_READY"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    FAILED = "FAILED"


def quantize_amount(value: Decimal | str | float | int) -> Decimal:
    amount = value if isinstance(value, Decimal) else Decimal(str(value))
    return amount.quantize(Decimal("0.01"))


@dataclass(slots=True)
class VatControl:
    period_start: date | None = None
    period_end: date | None = None
    filing_due_date: date | None = None
    prepared_on: date | None = None
    expected_transaction_count: int | None = None
    expected_transaction_ids: tuple[str, ...] = ()
    source_name: str | None = None
    tolerance: Decimal = Decimal("0.02")

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["tolerance"] = str(self.tolerance)
        payload["period_start"] = self.period_start.isoformat() if self.period_start else None
        payload["period_end"] = self.period_end.isoformat() if self.period_end else None
        payload["filing_due_date"] = self.filing_due_date.isoformat() if self.filing_due_date else None
        payload["prepared_on"] = self.prepared_on.isoformat() if self.prepared_on else None
        return payload


@dataclass(slots=True)
class VatTransaction:
    transaction_id: str
    date: date
    description: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    vat_category: VatCategory
    source_name: str | None = None
    sequence_no: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["date"] = self.date.isoformat()
        payload["net_amount"] = str(self.net_amount)
        payload["vat_amount"] = str(self.vat_amount)
        payload["gross_amount"] = str(self.gross_amount)
        payload["vat_category"] = self.vat_category.value
        return payload


@dataclass(slots=True)
class VatFinding:
    code: str
    severity: FindingSeverity
    message: str
    transaction_id: str | None = None
    auto_fixable: bool = False
    suggested_action: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["severity"] = self.severity.value
        return payload


@dataclass(slots=True)
class VatDraftReturn:
    standard_net: Decimal = Decimal("0.00")
    standard_vat: Decimal = Decimal("0.00")
    zero_net: Decimal = Decimal("0.00")
    zero_vat: Decimal = Decimal("0.00")
    exempt_net: Decimal = Decimal("0.00")
    exempt_vat: Decimal = Decimal("0.00")
    total_net: Decimal = Decimal("0.00")
    total_vat: Decimal = Decimal("0.00")
    total_gross: Decimal = Decimal("0.00")
    adjusted_total_vat: Decimal = Decimal("0.00")
    adjusted_total_gross: Decimal = Decimal("0.00")

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        for key, value in list(payload.items()):
            payload[key] = str(value)
        return payload


@dataclass(slots=True)
class VatRun:
    run_id: str
    started_at: datetime
    completed_at: datetime | None = None
    status: ReturnStatus = ReturnStatus.DRAFT_READY
    transaction_count: int = 0
    ledger_count: int = 0
    control_count: int = 0
    finding_count: int = 0
    ledger_source_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "started_at": self.started_at.isoformat(),
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "status": self.status.value,
            "transaction_count": self.transaction_count,
            "ledger_count": self.ledger_count,
            "control_count": self.control_count,
            "finding_count": self.finding_count,
            "ledger_source_name": self.ledger_source_name,
        }


@dataclass(slots=True)
class VatNormalizedBundle:
    control: VatControl
    transactions: list[VatTransaction]
    raw_rows: list[dict[str, str]]


@dataclass(slots=True)
class VatReturnResult:
    success: bool
    run: VatRun
    control: VatControl
    draft_return: VatDraftReturn | None = None
    findings: list[VatFinding] = field(default_factory=list)
    report_paths: dict[str, str] = field(default_factory=dict)
    json_log_path: str | None = None
    error: str | None = None
    requires_review: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "run": self.run.to_dict(),
            "control": self.control.to_dict(),
            "draft_return": self.draft_return.to_dict() if self.draft_return else None,
            "findings": [finding.to_dict() for finding in self.findings],
            "report_paths": dict(self.report_paths),
            "json_log_path": self.json_log_path,
            "error": self.error,
            "requires_review": self.requires_review,
        }
