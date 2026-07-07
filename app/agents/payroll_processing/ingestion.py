from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from app.agents.payroll_processing.models import (
    EmployeeRecord,
    FindingSeverity,
    Jurisdiction,
    PayrollFinding,
    TimesheetEntry,
)


class PayrollIngestionError(ValueError):
    pass


@dataclass(slots=True)
class IngestedPayrollBundle:
    employees: list[EmployeeRecord]
    timesheets: list[TimesheetEntry]
    findings: list[PayrollFinding] = field(default_factory=list)
    deduplicated_timesheet_rows: int = 0


@dataclass(slots=True)
class PayrollLedgerBundle:
    source_name: str
    entries: list[dict[str, str]]


class PayrollIngestionLayer:
    def _require_csv(self, path: str) -> Path:
        if not path:
            raise PayrollIngestionError("File path is required.")

        file_path = Path(path)
        if not file_path.exists():
            raise PayrollIngestionError(f"File not found: {path}")
        if file_path.suffix.lower() != ".csv":
            raise PayrollIngestionError(f"Unsupported file format: {path}")
        return file_path

    def _read_csv(self, path: Path) -> list[dict[str, str]]:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise PayrollIngestionError(f"CSV file has no header row: {path}")
            rows = [dict(row) for row in reader]
        if not rows:
            raise PayrollIngestionError(f"CSV file is empty: {path}")
        return rows

    def _parse_date(self, value: str) -> date:
        value = (value or "").strip()
        if not value:
            raise PayrollIngestionError("Date value is required.")

        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
            try:
                return datetime.strptime(value, fmt).date()
            except ValueError:
                continue
        raise PayrollIngestionError(f"Unsupported date value: {value}")

    def _parse_float(self, value: str, field_name: str) -> float:
        text = (value or "").strip()
        if not text:
            return 0.0
        try:
            return float(text)
        except ValueError as exc:
            raise PayrollIngestionError(f"Invalid numeric value for {field_name}: {value}") from exc

    def _parse_employee_row(self, row: dict[str, str]) -> EmployeeRecord:
        required = ["employee_id", "full_name", "jurisdiction", "tax_code", "hourly_rate", "standard_hours", "start_date"]
        missing = [field for field in required if not (row.get(field) or "").strip()]
        if missing:
            raise PayrollIngestionError(f"Missing employee fields: {', '.join(missing)}")

        jurisdiction_text = row["jurisdiction"].strip().upper()
        if jurisdiction_text not in {"IE", "UK", "IRELAND", "UNITED KINGDOM"}:
            raise PayrollIngestionError(f"Unsupported jurisdiction: {row['jurisdiction']}")

        jurisdiction = Jurisdiction.IRELAND if jurisdiction_text in {"IE", "IRELAND"} else Jurisdiction.UK
        end_date = (row.get("end_date") or "").strip()

        return EmployeeRecord(
            employee_id=row["employee_id"].strip(),
            full_name=row["full_name"].strip(),
            jurisdiction=jurisdiction,
            tax_code=row["tax_code"].strip(),
            bank_account=(row.get("bank_account") or "").strip(),
            hourly_rate=self._parse_float(row["hourly_rate"], "hourly_rate"),
            standard_hours=self._parse_float(row["standard_hours"], "standard_hours"),
            start_date=self._parse_date(row["start_date"]),
            end_date=self._parse_date(end_date) if end_date else None,
            department=(row.get("department") or "").strip(),
        )

    def _parse_timesheet_row(self, row: dict[str, str]) -> TimesheetEntry:
        required = ["employee_id", "work_date"]
        missing = [field for field in required if not (row.get(field) or "").strip()]
        if missing:
            raise PayrollIngestionError(f"Missing timesheet fields: {', '.join(missing)}")

        return TimesheetEntry(
            employee_id=row["employee_id"].strip(),
            work_date=self._parse_date(row["work_date"]),
            regular_hours=self._parse_float(row.get("regular_hours", ""), "regular_hours"),
            overtime_hours=self._parse_float(row.get("overtime_hours", ""), "overtime_hours"),
            sick_leave_hours=self._parse_float(row.get("sick_leave_hours", ""), "sick_leave_hours"),
            unpaid_leave_hours=self._parse_float(row.get("unpaid_leave_hours", ""), "unpaid_leave_hours"),
            bonus=self._parse_float(row.get("bonus", ""), "bonus"),
            notes=(row.get("notes") or "").strip(),
        )

    def ingest_payroll_file(self, payroll_path: str) -> IngestedPayrollBundle:
        payroll_file = self._require_csv(payroll_path)
        payroll_rows = self._read_csv(payroll_file)

        sample_columns = {column.strip().lower() for column in payroll_rows[0].keys()}
        required = {
            "employee_id",
            "employee_name",
            "pps_number",
            "hours_worked",
            "hourly_rate",
            "gross_pay",
            "paye",
            "prsi",
            "usc",
            "net_pay",
            "pay_date",
        }
        missing = sorted(required - sample_columns)
        if missing:
            raise PayrollIngestionError(f"Missing payroll export fields: {', '.join(missing)}")

        employees: list[EmployeeRecord] = []
        timesheets: list[TimesheetEntry] = []
        employee_signatures: dict[str, EmployeeRecord] = {}
        findings: list[PayrollFinding] = []

        for row in payroll_rows:
            normalised = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
            employee_id = (normalised.get("employee_id") or "").strip()
            if not employee_id:
                raise PayrollIngestionError("Payroll export row missing employee_id")

            pay_date_text = (normalised.get("pay_date") or "").strip()
            if not pay_date_text:
                raise PayrollIngestionError(f"Payroll export row missing pay_date for {employee_id}")
            pay_date = self._parse_date(pay_date_text)

            hourly_rate = self._parse_float(normalised.get("hourly_rate", ""), "hourly_rate")
            hours_worked = self._parse_float(normalised.get("hours_worked", ""), "hours_worked")
            gross_pay = self._parse_float(normalised.get("gross_pay", ""), "gross_pay")
            net_pay = self._parse_float(normalised.get("net_pay", ""), "net_pay")
            paye = self._parse_float(normalised.get("paye", ""), "paye")
            prsi = self._parse_float(normalised.get("prsi", ""), "prsi")
            usc = self._parse_float(normalised.get("usc", ""), "usc")

            expected_gross = round(hours_worked * hourly_rate, 2)
            if abs(expected_gross - gross_pay) > 0.01:
                raise PayrollIngestionError(
                    f"Payroll export gross pay does not reconcile for {employee_id}: "
                    f"expected {expected_gross:.2f}, found {gross_pay:.2f}"
                )

            deductions = round(paye + prsi + usc, 2)
            expected_net = round(gross_pay - deductions, 2)
            if abs(expected_net - net_pay) > 0.01:
                raise PayrollIngestionError(
                    f"Payroll export net pay does not reconcile for {employee_id}: "
                    f"expected {expected_net:.2f}, found {net_pay:.2f}"
                )

            employee = EmployeeRecord(
                employee_id=employee_id,
                full_name=(normalised.get("employee_name") or "").strip(),
                jurisdiction=Jurisdiction.IRELAND,
                tax_code="IE_STD",
                bank_account=(normalised.get("pps_number") or "").strip(),
                hourly_rate=hourly_rate,
                standard_hours=hours_worked,
                start_date=pay_date,
                department=(normalised.get("employment_type") or "").strip(),
            )
            existing = employee_signatures.get(employee.employee_id)
            if existing is None:
                employee_signatures[employee.employee_id] = employee
                employees.append(employee)
            elif existing != employee:
                raise PayrollIngestionError(f"Conflicting payroll rows found for {employee_id}")

            notes = f"gross={gross_pay:.2f}; net={net_pay:.2f}; payroll_export"
            timesheets.append(
                TimesheetEntry(
                    employee_id=employee_id,
                    work_date=pay_date,
                    regular_hours=hours_worked,
                    overtime_hours=0.0,
                    sick_leave_hours=0.0,
                    unpaid_leave_hours=0.0,
                    bonus=0.0,
                    notes=notes,
                )
            )

            findings.append(
                PayrollFinding(
                    employee_id=employee_id,
                    code="PAYROLL_EXPORT_INGESTED",
                    severity=FindingSeverity.INFO,
                    message="Payroll export row was mapped into the draft payroll interface.",
                    auto_fixed=True,
                    details=f"gross={gross_pay:.2f}; net={net_pay:.2f}",
                )
            )

        return IngestedPayrollBundle(
            employees=employees,
            timesheets=timesheets,
            findings=findings,
            deduplicated_timesheet_rows=0,
        )

    def ingest_payroll_ledger(self, ledger_path: str) -> PayrollLedgerBundle:
        ledger_file = self._require_csv(ledger_path)
        ledger_rows = self._read_csv(ledger_file)

        sample_columns = {column.strip().lower() for column in ledger_rows[0].keys()}
        required = {
            "employee_id",
            "employee_name",
            "pps_number",
            "gross_pay",
            "paye",
            "prsi",
            "usc",
            "net_pay",
            "pay_date",
            "status",
        }
        missing = sorted(required - sample_columns)
        if missing:
            raise PayrollIngestionError(f"Missing payroll ledger fields: {', '.join(missing)}")

        entries: list[dict[str, str]] = []
        for row in ledger_rows:
            normalised = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
            employee_id = (normalised.get("employee_id") or "").strip()
            if not employee_id:
                raise PayrollIngestionError("Payroll ledger row missing employee_id")
            self._parse_date((normalised.get("pay_date") or "").strip())
            for field_name in ("gross_pay", "paye", "prsi", "usc", "net_pay"):
                self._parse_float(normalised.get(field_name, ""), field_name)
            entries.append(normalised)

        return PayrollLedgerBundle(source_name=ledger_file.name, entries=entries)

    def ingest(self, employee_path: str, timesheet_path: str) -> IngestedPayrollBundle:
        employee_file = self._require_csv(employee_path)
        timesheet_file = self._require_csv(timesheet_path)

        employee_rows = self._read_csv(employee_file)
        timesheet_rows = self._read_csv(timesheet_file)

        employees = [self._parse_employee_row(row) for row in employee_rows]
        timesheets = [self._parse_timesheet_row(row) for row in timesheet_rows]

        findings: list[PayrollFinding] = []
        deduplicated_timesheet_rows = 0

        unique_timesheets: list[TimesheetEntry] = []
        seen_timesheets: set[tuple] = set()
        for row in timesheets:
            signature = (
                row.employee_id,
                row.work_date,
                row.regular_hours,
                row.overtime_hours,
                row.sick_leave_hours,
                row.unpaid_leave_hours,
                row.bonus,
                row.notes,
            )
            if signature in seen_timesheets:
                deduplicated_timesheet_rows += 1
                findings.append(
                    PayrollFinding(
                        employee_id=row.employee_id,
                        code="DUPLICATE_TIMESHEET_ROW",
                        severity=FindingSeverity.INFO,
                        message="Duplicate timesheet row removed from the draft payroll.",
                        auto_fixed=True,
                    )
                )
                continue
            seen_timesheets.add(signature)
            unique_timesheets.append(row)

        employee_signatures: dict[str, EmployeeRecord] = {}
        deduplicated_employees: list[EmployeeRecord] = []
        for employee in employees:
            existing = employee_signatures.get(employee.employee_id)
            if existing is None:
                employee_signatures[employee.employee_id] = employee
                deduplicated_employees.append(employee)
                continue
            if existing == employee:
                findings.append(
                    PayrollFinding(
                        employee_id=employee.employee_id,
                        code="DUPLICATE_EMPLOYEE_RECORD",
                        severity=FindingSeverity.INFO,
                        message="Duplicate employee record removed from the draft payroll.",
                        auto_fixed=True,
                    )
                )
                continue
            raise PayrollIngestionError(f"Conflicting employee records found for {employee.employee_id}")

        return IngestedPayrollBundle(
            employees=deduplicated_employees,
            timesheets=unique_timesheets,
            findings=findings,
            deduplicated_timesheet_rows=deduplicated_timesheet_rows,
        )
