from __future__ import annotations

import glob
import json
import os
import shutil
import tempfile

from fastapi import UploadFile

from app.agents.payroll_processing.engine import PayrollEngine, PayrollProcessingEngine
from app.agents.payroll_processing.manifest import DESCRIPTOR

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
LOGS_DIR = os.path.join(ROOT_DIR, "logs")


class PayrollProcessingAgent:
    descriptor = DESCRIPTOR

    def status_payload(self) -> dict[str, object]:
        return {
            "agent": self.descriptor.to_dict(),
            "ready": True,
        }

    def collect_logs(self, limit: int = 200) -> list[dict[str, object]]:
        if not os.path.isdir(LOGS_DIR):
            return []
        logs: list[dict[str, object]] = []
        for path in sorted(glob.glob(os.path.join(LOGS_DIR, "payroll_*.json")), reverse=True)[:limit]:
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    logs.append(json.load(handle))
            except (json.JSONDecodeError, OSError):
                continue
        return logs

    def run_from_paths(
        self,
        payroll_file_path: str,
        ledger_file_path: str | None = None,
        output_dir: str = "output",
    ):
        engine = PayrollEngine()
        return engine.run(payroll_file_path, ledger_file_path, output_dir)

    def run_legacy_paths(self, employee_file_path: str, timesheet_file_path: str, output_dir: str = "output"):
        engine = PayrollProcessingEngine()
        return engine.run_payroll(employee_file_path, timesheet_file_path, output_dir)

    def serialize_result(self, result) -> dict[str, object]:
        payload = {
            "agent_id": self.descriptor.agent_id,
            "run_id": result.run.run_id,
            "status": result.run.status.value,
            "approval_status": result.run.approval_status.value,
            "submission_ready": result.run.submission_ready,
            "approval_required": result.run.approval_required,
            "success": result.success,
            "notification_text": result.notification_text,
            "summary": {
                "total_employees": result.run.total_employees,
                "total_gross": result.run.total_gross,
                "total_net": result.run.total_net,
                "critical_findings": result.run.critical_findings,
                "warning_findings": result.run.warning_findings,
                "info_findings": result.run.info_findings,
            },
            "outputs": {
                "payroll_register_path": result.payroll_register_path,
                "payslip_preview_path": result.payslip_preview_path,
                "compliance_report_path": result.compliance_report_path,
                "approval_pack_path": result.approval_pack_path,
                "audit_log_path": result.audit_log_path,
                "json_log_path": result.json_log_path,
            },
            "findings": [finding.to_dict() for finding in result.findings],
            "auto_actions": list(result.auto_actions),
            "deduplicated_timesheet_rows": result.deduplicated_timesheet_rows,
            "excluded_timesheet_rows": result.excluded_timesheet_rows,
        }
        if result.error:
            payload["error"] = result.error
        return payload

    async def run_from_uploads(self, employee_file: UploadFile, timesheet_file: UploadFile, output_dir: str = "output") -> dict[str, object]:
        tmp_dir = tempfile.mkdtemp(prefix="zinc_payroll_")
        try:
            employee_path = os.path.join(tmp_dir, employee_file.filename or "employees.csv")
            timesheet_path = os.path.join(tmp_dir, timesheet_file.filename or "timesheets.csv")
            with open(employee_path, "wb") as handle:
                handle.write(await employee_file.read())
            with open(timesheet_path, "wb") as handle:
                handle.write(await timesheet_file.read())
            result = self.run_legacy_paths(employee_path, timesheet_path, output_dir)
            return self.serialize_result(result)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    async def run_payroll_uploads(
        self,
        payroll_file: UploadFile,
        ledger_file: UploadFile | None = None,
        output_dir: str = "output",
    ) -> dict[str, object]:
        tmp_dir = tempfile.mkdtemp(prefix="zinc_payroll_export_")
        try:
            payroll_path = os.path.join(tmp_dir, payroll_file.filename or "payroll_export.csv")
            with open(payroll_path, "wb") as handle:
                handle.write(await payroll_file.read())

            ledger_path = None
            if ledger_file is not None:
                ledger_path = os.path.join(tmp_dir, ledger_file.filename or "payroll_ledger.csv")
                with open(ledger_path, "wb") as handle:
                    handle.write(await ledger_file.read())

            result = self.run_from_paths(payroll_path, ledger_path, output_dir)
            return self.serialize_result(result)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


agent = PayrollProcessingAgent()
