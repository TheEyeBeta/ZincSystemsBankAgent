from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents.payroll_processing.engine import PayrollEngine, PayrollProcessingEngine
from app.agents.payroll_processing.models import FindingSeverity
from app.agents.payroll_processing.router import router as payroll_router


SCENARIO_ROOT = Path(__file__).resolve().parent / "test_data" / "payroll_processing"


def scenario_file(scenario: str, filename: str) -> str:
    return str(SCENARIO_ROOT / scenario / filename)


def run_scenario(scenario: str):
    engine = PayrollProcessingEngine()
    tmp = tempfile.mkdtemp(prefix="zinc_payroll_test_")
    return engine.run_payroll(
        scenario_file(scenario, "employees.csv"),
        scenario_file(scenario, "timesheets.csv"),
        tmp,
    )


def write_payroll_export(tmp_path: Path) -> tuple[Path, Path]:
    payroll = tmp_path / "payroll_export.csv"
    ledger = tmp_path / "payroll_ledger.csv"
    payroll.write_text(
        "\n".join(
            [
                "employee_id,employee_name,pps_number,employment_type,hours_worked,hourly_rate,gross_pay,paye,prsi,usc,net_pay,pay_date",
                "EMP001,Alice Example,1234567A,full_time,40.00,20.00,800.00,160.00,32.00,0.00,608.00,2026-03-31",
                "EMP002,Bob Example,7654321B,hourly,30.00,15.00,450.00,90.00,18.00,0.00,342.00,2026-03-31",
            ]
        ),
        encoding="utf-8",
    )
    ledger.write_text(
        "\n".join(
            [
                "employee_id,employee_name,pps_number,gross_pay,paye,prsi,usc,net_pay,pay_date,status",
                "EMP001,Alice Example,1234567A,800.00,160.00,32.00,0.00,608.00,2026-03-31,posted",
                "EMP002,Bob Example,7654321B,450.00,90.00,18.00,0.00,342.00,2026-03-31,posted",
            ]
        ),
        encoding="utf-8",
    )
    return payroll, ledger


def test_clean_payroll_creates_draft_outputs():
    result = run_scenario("clean")
    assert result.success is True
    assert result.run.status.value == "COMPLETED"
    assert result.run.submission_ready is True
    assert result.run.approval_required is True
    assert result.run.critical_findings == 0
    assert result.payroll_register_path and Path(result.payroll_register_path).exists()
    assert result.payslip_preview_path and Path(result.payslip_preview_path).exists()
    assert result.compliance_report_path and Path(result.compliance_report_path).exists()
    assert result.approval_pack_path and Path(result.approval_pack_path).exists()
    assert result.audit_log_path and Path(result.audit_log_path).exists()
    assert result.json_log_path and Path(result.json_log_path).exists()


def test_new_starter_is_processed_without_escalation():
    result = run_scenario("new_starter")
    assert result.success is True
    assert result.run.status.value == "COMPLETED"
    assert result.run.total_employees == 2
    assert result.run.critical_findings == 0
    assert result.run.submission_ready is True


def test_leaver_mid_month_excludes_late_hours():
    result = run_scenario("leaver_mid_month")
    assert result.success is True
    assert result.excluded_timesheet_rows == 1
    assert any(f.code == "TIMESHEET_AFTER_END_DATE" for f in result.findings)
    assert all(f.severity != FindingSeverity.CRITICAL for f in result.findings)
    assert result.run.submission_ready is True


def test_sick_leave_reduces_pay_without_failure():
    result = run_scenario("sick_leave_deduction")
    assert result.success is True
    assert result.run.total_employees == 2
    assert result.employee_results[0].total_sick_leave_hours > 0
    assert result.run.total_net < result.run.total_gross


def test_overtime_is_calculated():
    result = run_scenario("overtime")
    assert result.success is True
    assert any(employee.total_overtime_hours > 0 for employee in result.employee_results)
    assert result.run.total_gross > 0


def test_wrong_tax_code_blocks_submission_ready():
    result = run_scenario("wrong_tax_code")
    assert result.success is True
    assert any(f.code == "INVALID_TAX_CODE" for f in result.findings)
    assert result.run.critical_findings >= 1
    assert result.run.submission_ready is False


def test_duplicate_input_is_deduplicated():
    result = run_scenario("duplicate_input")
    assert result.success is True
    assert result.deduplicated_timesheet_rows == 1
    assert any(f.code == "DUPLICATE_TIMESHEET_ROW" for f in result.findings)
    assert any(f.auto_fixed for f in result.findings)


def test_missing_bank_details_requires_review():
    result = run_scenario("missing_bank_details")
    assert result.success is True
    assert any(f.code == "MISSING_BANK_DETAILS" for f in result.findings)
    assert result.run.critical_findings >= 1
    assert result.run.submission_ready is False


def test_negative_net_pay_is_flagged():
    result = run_scenario("negative_net_pay")
    assert result.success is True
    assert any(f.code == "NEGATIVE_NET_PAY" for f in result.findings)
    assert result.run.critical_findings >= 1
    assert result.run.submission_ready is False


def test_mixed_jurisdiction_payroll_supported():
    result = run_scenario("mixed_jurisdiction")
    assert result.success is True
    assert {employee.employee.jurisdiction.value for employee in result.employee_results} == {"IE", "UK"}
    assert result.run.critical_findings == 0
    assert result.run.submission_ready is True


def test_payroll_engine_accepts_payroll_and_ledger_paths(tmp_path):
    payroll, ledger = write_payroll_export(tmp_path)
    engine = PayrollEngine()

    result = engine.run(str(payroll), str(ledger), output_dir=str(tmp_path / "output"), logs_dir=str(tmp_path / "logs"))

    assert result.success is True
    assert result.run.status.value == "COMPLETED"
    assert result.run.total_employees == 2
    assert result.run.ledger_count == 2
    assert result.run.submission_ready is True
    assert result.json_log_path and Path(result.json_log_path).exists()


def test_router_endpoints_work_with_local_app():
    app = FastAPI()
    app.include_router(payroll_router)
    client = TestClient(app)

    status = client.get("/payroll-processing/status")
    assert status.status_code == 200
    assert status.json()["ready"] is True

    with open(scenario_file("clean", "employees.csv"), "rb") as employees, open(
        scenario_file("clean", "timesheets.csv"), "rb"
    ) as timesheets:
        response = client.post(
            "/payroll-processing/run",
            files={
                "employee_file": ("employees.csv", employees, "text/csv"),
                "timesheet_file": ("timesheets.csv", timesheets, "text/csv"),
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["summary"]["total_employees"] == 2


def test_router_upload_accepts_payroll_and_ledger_files(tmp_path):
    payroll, ledger = write_payroll_export(tmp_path)
    app = FastAPI()
    app.include_router(payroll_router)
    client = TestClient(app)

    with payroll.open("rb") as payroll_handle, ledger.open("rb") as ledger_handle:
        response = client.post(
            "/payroll-processing/run",
            files={
                "payroll_file": (payroll.name, payroll_handle, "text/csv"),
                "ledger_file": (ledger.name, ledger_handle, "text/csv"),
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["summary"]["total_employees"] == 2
    assert payload["summary"]["critical_findings"] == 0


def test_route_accepts_payroll_and_ledger_paths(tmp_path):
    payroll, ledger = write_payroll_export(tmp_path)
    app = FastAPI()
    app.include_router(payroll_router)
    client = TestClient(app)

    response = client.post(
        "/payroll-processing/run/files",
        params={
            "payroll_file_path": str(payroll),
            "ledger_file_path": str(ledger),
            "output_dir": str(tmp_path / "route_output"),
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["summary"]["total_employees"] == 2
