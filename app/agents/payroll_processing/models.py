from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any


class Jurisdiction(str, Enum):
    IRELAND = "IE"
    UK = "UK"


class FindingSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class PayrollStatus(str, Enum):
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ApprovalStatus(str, Enum):
    DRAFT_CREATED = "DRAFT_CREATED"
    READY_FOR_APPROVAL = "READY_FOR_APPROVAL"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


@dataclass(frozen=True, slots=True)
class EmployeeRecord:
    employee_id: str
    full_name: str
    jurisdiction: Jurisdiction
    tax_code: str
    bank_account: str
    hourly_rate: float
    standard_hours: float
    start_date: date
    end_date: date | None = None
    department: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["jurisdiction"] = self.jurisdiction.value
        payload["start_date"] = self.start_date.isoformat()
        payload["end_date"] = self.end_date.isoformat() if self.end_date else None
        return payload


@dataclass(frozen=True, slots=True)
class TimesheetEntry:
    employee_id: str
    work_date: date
    regular_hours: float
    overtime_hours: float
    sick_leave_hours: float
    unpaid_leave_hours: float
    bonus: float
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["work_date"] = self.work_date.isoformat()
        return payload


@dataclass(frozen=True, slots=True)
class PayrollFinding:
    employee_id: str
    code: str
    severity: FindingSeverity
    message: str
    auto_fixed: bool = False
    details: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["severity"] = self.severity.value
        return payload


@dataclass(frozen=True, slots=True)
class PayrollBreakdown:
    regular_pay: float
    overtime_pay: float
    sick_pay: float
    bonus_pay: float
    unpaid_leave_deduction: float
    income_tax: float
    social_charge: float
    net_pay: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class EmployeePayrollResult:
    employee: EmployeeRecord
    breakdown: PayrollBreakdown
    total_regular_hours: float
    total_overtime_hours: float
    total_sick_leave_hours: float
    total_unpaid_leave_hours: float
    total_bonus: float
    findings: tuple[PayrollFinding, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "employee": self.employee.to_dict(),
            "breakdown": self.breakdown.to_dict(),
            "total_regular_hours": self.total_regular_hours,
            "total_overtime_hours": self.total_overtime_hours,
            "total_sick_leave_hours": self.total_sick_leave_hours,
            "total_unpaid_leave_hours": self.total_unpaid_leave_hours,
            "total_bonus": self.total_bonus,
            "findings": [finding.to_dict() for finding in self.findings],
        }


@dataclass(frozen=True, slots=True)
class PayrollRun:
    run_id: str
    started_at: datetime
    completed_at: datetime | None = None
    status: PayrollStatus = PayrollStatus.COMPLETED
    approval_status: ApprovalStatus = ApprovalStatus.DRAFT_CREATED
    submission_ready: bool = False
    approval_required: bool = True
    total_employees: int = 0
    total_gross: float = 0.0
    total_net: float = 0.0
    critical_findings: int = 0
    warning_findings: int = 0
    info_findings: int = 0
    ledger_count: int = 0
    payroll_source_name: str | None = None
    ledger_source_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["started_at"] = self.started_at.isoformat()
        payload["completed_at"] = self.completed_at.isoformat() if self.completed_at else None
        payload["status"] = self.status.value
        payload["approval_status"] = self.approval_status.value
        return payload


@dataclass
class PayrollProcessingResult:
    run: PayrollRun
    success: bool = False
    error: str | None = None
    notification_text: str | None = None
    payroll_register_path: str | None = None
    payslip_preview_path: str | None = None
    compliance_report_path: str | None = None
    approval_pack_path: str | None = None
    audit_log_path: str | None = None
    json_log_path: str | None = None
    employee_results: list[EmployeePayrollResult] = field(default_factory=list)
    findings: list[PayrollFinding] = field(default_factory=list)
    auto_actions: list[str] = field(default_factory=list)
    deduplicated_timesheet_rows: int = 0
    excluded_timesheet_rows: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "run": self.run.to_dict(),
            "success": self.success,
            "error": self.error,
            "notification_text": self.notification_text,
            "payroll_register_path": self.payroll_register_path,
            "payslip_preview_path": self.payslip_preview_path,
            "compliance_report_path": self.compliance_report_path,
            "approval_pack_path": self.approval_pack_path,
            "audit_log_path": self.audit_log_path,
            "json_log_path": self.json_log_path,
            "employee_results": [item.to_dict() for item in self.employee_results],
            "findings": [finding.to_dict() for finding in self.findings],
            "auto_actions": list(self.auto_actions),
            "deduplicated_timesheet_rows": self.deduplicated_timesheet_rows,
            "excluded_timesheet_rows": self.excluded_timesheet_rows,
        }
