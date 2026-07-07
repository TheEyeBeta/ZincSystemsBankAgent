from __future__ import annotations

import csv
import json
import os
from datetime import datetime
from pathlib import Path

from app.agents.payroll_processing.compliance import ComplianceReview
from app.agents.payroll_processing.decision import PayrollDecision
from app.agents.payroll_processing.models import PayrollProcessingResult


class PayrollOutputLayer:
    def __init__(self) -> None:
        self.audit_log: list[dict[str, object]] = []

    def log_action(self, run_id: str, action: str, details: str, employee_id: str | None = None) -> None:
        self.audit_log.append(
            {
                "timestamp": datetime.utcnow().isoformat(),
                "run_id": run_id,
                "action": action,
                "employee_id": employee_id or "",
                "details": details,
            }
        )

    def _unique_path(self, directory: str, filename: str) -> str:
        os.makedirs(directory, exist_ok=True)
        path = Path(directory) / filename
        if not path.exists():
            return str(path)

        stem = path.stem
        suffix = path.suffix
        counter = 1
        while True:
            candidate = Path(directory) / f"{stem}_{counter}{suffix}"
            if not candidate.exists():
                return str(candidate)
            counter += 1

    def generate_payroll_register(self, result: PayrollProcessingResult, output_dir: str) -> str:
        path = self._unique_path(output_dir, "payroll_register.csv")
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow([
                "employee_id",
                "full_name",
                "jurisdiction",
                "gross_pay",
                "income_tax",
                "social_charge",
                "unpaid_leave_deduction",
                "net_pay",
                "approval_required",
                "submission_ready",
            ])
            for employee_result in result.employee_results:
                breakdown = employee_result.breakdown
                gross_pay = breakdown.regular_pay + breakdown.overtime_pay + breakdown.sick_pay + breakdown.bonus_pay
                writer.writerow([
                    employee_result.employee.employee_id,
                    employee_result.employee.full_name,
                    employee_result.employee.jurisdiction.value,
                    f"{gross_pay:.2f}",
                    f"{breakdown.income_tax:.2f}",
                    f"{breakdown.social_charge:.2f}",
                    f"{breakdown.unpaid_leave_deduction:.2f}",
                    f"{breakdown.net_pay:.2f}",
                    "yes" if result.run.approval_required else "no",
                    "yes" if result.run.submission_ready else "no",
                ])
        self.log_action(result.run.run_id, "PAYROLL_REGISTER_WRITTEN", path)
        return path

    def generate_payslip_preview(self, result: PayrollProcessingResult, output_dir: str) -> str:
        path = self._unique_path(output_dir, "payslip_preview.csv")
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow([
                "employee_id",
                "full_name",
                "regular_hours",
                "overtime_hours",
                "sick_leave_hours",
                "unpaid_leave_hours",
                "bonus",
                "gross_pay",
                "net_pay",
            ])
            for employee_result in result.employee_results:
                breakdown = employee_result.breakdown
                gross_pay = breakdown.regular_pay + breakdown.overtime_pay + breakdown.sick_pay + breakdown.bonus_pay
                writer.writerow([
                    employee_result.employee.employee_id,
                    employee_result.employee.full_name,
                    f"{employee_result.total_regular_hours:.2f}",
                    f"{employee_result.total_overtime_hours:.2f}",
                    f"{employee_result.total_sick_leave_hours:.2f}",
                    f"{employee_result.total_unpaid_leave_hours:.2f}",
                    f"{employee_result.total_bonus:.2f}",
                    f"{gross_pay:.2f}",
                    f"{breakdown.net_pay:.2f}",
                ])
        self.log_action(result.run.run_id, "PAYSLIP_PREVIEW_WRITTEN", path)
        return path

    def generate_compliance_report(self, result: PayrollProcessingResult, review: ComplianceReview, output_dir: str) -> str:
        path = self._unique_path(output_dir, "compliance_report.csv")
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["severity", "employee_id", "code", "message", "auto_fixed", "details"])
            if review.findings:
                for finding in review.findings:
                    writer.writerow([
                        finding.severity.value,
                        finding.employee_id,
                        finding.code,
                        finding.message,
                        "yes" if finding.auto_fixed else "no",
                        finding.details,
                    ])
            else:
                writer.writerow(["INFO", "", "NO_FINDINGS", "No compliance issues were detected.", "no", ""])
        self.log_action(result.run.run_id, "COMPLIANCE_REPORT_WRITTEN", path)
        return path

    def generate_approval_pack(self, result: PayrollProcessingResult, decision: PayrollDecision, output_dir: str) -> str:
        path = self._unique_path(output_dir, "approval_pack.csv")
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["item_type", "employee_id", "description"])
            writer.writerow(["summary", "", decision.notification_text])
            for finding in decision.escalations:
                writer.writerow(["escalation", finding.employee_id, finding.message])
        self.log_action(result.run.run_id, "APPROVAL_PACK_WRITTEN", path)
        return path

    def generate_audit_log(self, result: PayrollProcessingResult, output_dir: str) -> str:
        path = self._unique_path(output_dir, "audit_log.csv")
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["timestamp", "run_id", "action", "employee_id", "details"])
            for entry in self.audit_log:
                writer.writerow([
                    entry["timestamp"],
                    entry["run_id"],
                    entry["action"],
                    entry["employee_id"],
                    entry["details"],
                ])
        return path

    def generate_json_log(
        self,
        result: PayrollProcessingResult,
        review: ComplianceReview,
        decision: PayrollDecision,
        logs_dir: str,
    ) -> str:
        os.makedirs(logs_dir, exist_ok=True)
        timestamp = result.run.started_at.strftime("%Y%m%d_%H%M%S")
        path = Path(logs_dir) / f"payroll_{timestamp}.json"
        counter = 1
        while path.exists():
            path = Path(logs_dir) / f"payroll_{timestamp}_{counter}.json"
            counter += 1

        payload = {
            "run": result.run.to_dict(),
            "employee_count": len(result.employee_results),
            "total_gross": result.run.total_gross,
            "total_net": result.run.total_net,
            "findings": [finding.to_dict() for finding in review.findings],
            "approval_status": decision.approval_status.value,
            "submission_ready": decision.submission_ready,
            "approval_required": decision.approval_required,
            "auto_actions": list(decision.auto_actions),
            "deduplicated_timesheet_rows": result.deduplicated_timesheet_rows,
            "excluded_timesheet_rows": result.excluded_timesheet_rows,
        }

        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
        self.log_action(result.run.run_id, "JSON_LOG_WRITTEN", str(path))
        return str(path)
