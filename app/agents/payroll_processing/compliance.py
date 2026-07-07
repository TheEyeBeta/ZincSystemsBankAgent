from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.payroll_processing.calculation import CalculatedPayrollBundle
from app.agents.payroll_processing.models import EmployeePayrollResult, FindingSeverity, PayrollFinding
from app.agents.payroll_processing.rules import DEFAULT_RULE_TABLE


@dataclass(slots=True)
class ComplianceReview:
    employee_results: list[EmployeePayrollResult]
    findings: list[PayrollFinding] = field(default_factory=list)
    critical_findings: int = 0
    warning_findings: int = 0
    info_findings: int = 0


class PayrollComplianceLayer:
    def __init__(self, rule_table: dict | None = None) -> None:
        self.rule_table = rule_table or DEFAULT_RULE_TABLE

    def review(self, bundle: CalculatedPayrollBundle) -> ComplianceReview:
        findings = list(bundle.findings)

        for result in bundle.employee_results:
            employee = result.employee
            rule = self.rule_table[employee.jurisdiction]

            if not (employee.bank_account or "").strip():
                findings.append(
                    PayrollFinding(
                        employee_id=employee.employee_id,
                        code="MISSING_BANK_DETAILS",
                        severity=FindingSeverity.CRITICAL,
                        message="The employee is missing bank details and cannot be released for payment.",
                    )
                )

            if employee.tax_code not in rule.valid_tax_codes:
                findings.append(
                    PayrollFinding(
                        employee_id=employee.employee_id,
                        code="INVALID_TAX_CODE",
                        severity=FindingSeverity.CRITICAL,
                        message="The configured tax code is not valid for this jurisdiction.",
                        details=employee.tax_code,
                    )
                )

        critical = sum(1 for finding in findings if finding.severity == FindingSeverity.CRITICAL)
        warning = sum(1 for finding in findings if finding.severity == FindingSeverity.WARNING)
        info = sum(1 for finding in findings if finding.severity == FindingSeverity.INFO)

        return ComplianceReview(
            employee_results=bundle.employee_results,
            findings=findings,
            critical_findings=critical,
            warning_findings=warning,
            info_findings=info,
        )
