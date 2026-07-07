from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.payroll_processing.ingestion import IngestedPayrollBundle
from app.agents.payroll_processing.models import (
    EmployeeRecord,
    FindingSeverity,
    PayrollFinding,
    TimesheetEntry,
)


@dataclass(slots=True)
class EmployeeWorkload:
    employee: EmployeeRecord
    timesheets: list[TimesheetEntry]


@dataclass(slots=True)
class NormalisedPayrollBundle:
    workloads: list[EmployeeWorkload]
    findings: list[PayrollFinding] = field(default_factory=list)
    deduplicated_timesheet_rows: int = 0
    excluded_timesheet_rows: int = 0


class PayrollNormalisationLayer:
    def normalise(self, bundle: IngestedPayrollBundle) -> NormalisedPayrollBundle:
        employee_map = {employee.employee_id: employee for employee in bundle.employees}
        findings = list(bundle.findings)
        workloads: list[EmployeeWorkload] = []
        excluded_rows = 0

        grouped: dict[str, list[TimesheetEntry]] = {}
        for entry in bundle.timesheets:
            grouped.setdefault(entry.employee_id, []).append(entry)

        for employee in bundle.employees:
            employee_rows: list[TimesheetEntry] = []
            for entry in grouped.get(employee.employee_id, []):
                if entry.work_date < employee.start_date:
                    excluded_rows += 1
                    findings.append(
                        PayrollFinding(
                            employee_id=employee.employee_id,
                            code="TIMESHEET_BEFORE_START_DATE",
                            severity=FindingSeverity.WARNING,
                            message="Timesheet rows before the employee start date were excluded from the draft payroll.",
                            details=entry.work_date.isoformat(),
                        )
                    )
                    continue
                if employee.end_date and entry.work_date > employee.end_date:
                    excluded_rows += 1
                    findings.append(
                        PayrollFinding(
                            employee_id=employee.employee_id,
                            code="TIMESHEET_AFTER_END_DATE",
                            severity=FindingSeverity.WARNING,
                            message="Timesheet rows after the employee end date were excluded from the draft payroll.",
                            details=entry.work_date.isoformat(),
                        )
                    )
                    continue

                if entry.regular_hours < 0 or entry.overtime_hours < 0 or entry.sick_leave_hours < 0 or entry.unpaid_leave_hours < 0:
                    raise ValueError(f"Negative hours are not allowed for employee {employee.employee_id}")

                employee_rows.append(entry)

            workloads.append(EmployeeWorkload(employee=employee, timesheets=employee_rows))

        # Surface any timesheets with no matching employee.
        for employee_id, entries in grouped.items():
            if employee_id in employee_map:
                continue
            for entry in entries:
                findings.append(
                    PayrollFinding(
                        employee_id=employee_id,
                        code="UNKNOWN_EMPLOYEE",
                        severity=FindingSeverity.CRITICAL,
                        message="A timesheet row references an unknown employee.",
                        details=entry.work_date.isoformat(),
                    )
                )

        return NormalisedPayrollBundle(
            workloads=workloads,
            findings=findings,
            deduplicated_timesheet_rows=bundle.deduplicated_timesheet_rows,
            excluded_timesheet_rows=excluded_rows,
        )
