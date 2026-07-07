from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any, Optional


class InvoiceDecision(str, Enum):
    AUTO_POST = "AUTO_POST"
    DRAFT = "DRAFT"
    ESCALATE = "ESCALATE"
    REJECT = "REJECT"


class InvoiceIssueType(str, Enum):
    OCR_CORRECTION = "OCR_CORRECTION"
    FORMATTING_FIX = "FORMATTING_FIX"
    SUPPLIER_ALIAS_MAPPING = "SUPPLIER_ALIAS_MAPPING"
    UNKNOWN_SUPPLIER = "UNKNOWN_SUPPLIER"
    DUPLICATE_SUSPICION = "DUPLICATE_SUSPICION"
    MISSING_FIELDS = "MISSING_FIELDS"
    VAT_AMBIGUITY = "VAT_AMBIGUITY"
    PO_MISMATCH = "PO_MISMATCH"
    WRONG_DOCUMENT = "WRONG_DOCUMENT"


class VatCategory(str, Enum):
    STANDARD = "standard"
    ZERO = "zero"
    EXEMPT = "exempt"


@dataclass(slots=True)
class InvoiceDocumentInput:
    source_file: str
    document_id: str
    supplier_name: str
    invoice_number: Optional[str]
    invoice_date: Optional[str]
    po_number: Optional[str]
    expected_po_number: Optional[str]
    net_amount: Optional[float]
    vat_amount: Optional[float]
    gross_amount: Optional[float]
    vat_category: Optional[str]
    vat_rate: Optional[float]
    document_type: str = "invoice"
    page_count: int = 1
    raw_text: str = ""
    integration_mode: str = "success"
    supplier_alias: Optional[str] = None
    due_date: Optional[str] = None


@dataclass(slots=True)
class InvoiceIssue:
    issue_type: InvoiceIssueType
    description: str
    field_name: Optional[str] = None


@dataclass(slots=True)
class NormalizedInvoice:
    source_file: str
    document_id: str
    supplier_name: str
    invoice_number: Optional[str]
    invoice_date: Optional[date]
    po_number: Optional[str]
    expected_po_number: Optional[str]
    net_amount: float
    vat_amount: float
    gross_amount: float
    vat_category: Optional[VatCategory]
    vat_rate: Optional[float]
    document_type: str
    page_count: int
    raw_text: str
    integration_mode: str
    supplier_alias: Optional[str]
    due_date: Optional[date]
    corrections: list[str] = field(default_factory=list)
    issues: list[InvoiceIssue] = field(default_factory=list)
    confidence: float = 1.0
    duplicate_group_size: int = 1


@dataclass(slots=True)
class InvoiceDecisionResult:
    document_id: str
    supplier_name: str
    invoice_number: Optional[str]
    decision: InvoiceDecision
    issues: list[InvoiceIssue] = field(default_factory=list)
    corrections: list[str] = field(default_factory=list)
    confidence: float = 1.0
    page_count: int = 1
    integration_mode: str = "success"


@dataclass(slots=True)
class InvoiceCaptureRun:
    run_id: str
    source_file: str
    started_at: datetime
    ledger_file: Optional[str] = None
    completed_at: Optional[datetime] = None
    total_documents: int = 0
    total_ledger_entries: int = 0
    auto_posted: int = 0
    drafted: int = 0
    escalated: int = 0
    rejected: int = 0
    auto_fixed: int = 0
    retries: int = 0
    status: str = "IN_PROGRESS"


@dataclass(slots=True)
class InvoiceCaptureResult:
    run: InvoiceCaptureRun
    success: bool = False
    error: Optional[str] = None
    report_path: Optional[str] = None
    audit_log_path: Optional[str] = None
    json_log_path: Optional[str] = None
    delivery_attempts: int = 0
    notification_text: Optional[str] = None
    records: list[InvoiceDecisionResult] = field(default_factory=list)


def to_jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if is_dataclass(value):
        return {key: to_jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, list):
        return [to_jsonable(item) for item in value]
    if isinstance(value, tuple):
        return [to_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: to_jsonable(item) for key, item in value.items()}
    return value
