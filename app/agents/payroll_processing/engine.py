from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from uuid import uuid4

from app.agents.payroll_processing.calculation import PayrollCalculationLayer
from app.agents.payroll_processing.compliance import ComplianceReview, PayrollComplianceLayer
from app.agents.payroll_processing.decision import PayrollDecision, PayrollDecisionLayer
from app.agents.payroll_processing.ingestion import PayrollIngestionError, PayrollIngestionLayer
from app.agents.payroll_processing.models import ApprovalStatus, PayrollProcessingResult, PayrollRun, PayrollStatus
from app.agents.payroll_processing.normalisation import PayrollNormalisationLayer
from app.agents.payroll_processing.output import PayrollOutputLayer


class PayrollEngine:
    def __init__(self) -> None:
        self.ingestion = PayrollIngestionLayer()
        self.normalisation = PayrollNormalisationLayer()
        self.calculation = PayrollCalculationLayer()
        self.compliance = PayrollComplianceLayer()
        self.decision = PayrollDecisionLayer()
        self.output = PayrollOutputLayer()

    def _empty_review(self) -> ComplianceReview:
        return ComplianceReview(employee_results=[], findings=[])

    def _empty_decision(self) -> PayrollDecision:
        return PayrollDecision(
            approval_required=True,
            submission_ready=False,
            approval_status=ApprovalStatus.REVIEW_REQUIRED,
            auto_actions=[],
            escalations=[],
            notification_text="Draft payroll could not be completed.",
        )

    def _run_bundle(
        self,
        ingested,
        output_dir: str,
        logs_dir: str,
        run: PayrollRun,
        started_at: datetime,
    ) -> PayrollProcessingResult:
        normalised = self.normalisation.normalise(ingested)
        self.output.log_action(run.run_id, "NORMALISATION_COMPLETE", "Employees and timesheets normalised.")
        calculated = self.calculation.calculate(normalised)
        self.output.log_action(run.run_id, "CALCULATION_COMPLETE", f"Gross={calculated.total_gross:.2f}; Net={calculated.total_net:.2f}")
        review = self.compliance.review(calculated)
        self.output.log_action(run.run_id, "COMPLIANCE_COMPLETE", f"Findings={len(review.findings)}")
        decision = self.decision.decide(
            review,
            deduplicated_timesheet_rows=normalised.deduplicated_timesheet_rows,
            excluded_timesheet_rows=normalised.excluded_timesheet_rows,
        )
        self.output.log_action(run.run_id, "DECISION_COMPLETE", decision.notification_text)

        payroll_result = PayrollProcessingResult(
            run=PayrollRun(
                run_id=run.run_id,
                started_at=started_at,
                completed_at=datetime.utcnow(),
                status=PayrollStatus.COMPLETED,
                approval_status=decision.approval_status,
                submission_ready=decision.submission_ready,
                approval_required=decision.approval_required,
                total_employees=len(calculated.employee_results),
                total_gross=calculated.total_gross,
                total_net=calculated.total_net,
                critical_findings=review.critical_findings,
                warning_findings=review.warning_findings,
                info_findings=review.info_findings,
                ledger_count=run.ledger_count,
                payroll_source_name=run.payroll_source_name,
                ledger_source_name=run.ledger_source_name,
            ),
            success=True,
            notification_text=decision.notification_text,
            employee_results=calculated.employee_results,
            findings=review.findings,
            auto_actions=decision.auto_actions,
            deduplicated_timesheet_rows=normalised.deduplicated_timesheet_rows,
            excluded_timesheet_rows=normalised.excluded_timesheet_rows,
        )

        self.output.log_action(run.run_id, "RUN_COMPLETED", "Draft payroll completed.")
        payroll_result.payroll_register_path = self.output.generate_payroll_register(payroll_result, output_dir)
        payroll_result.payslip_preview_path = self.output.generate_payslip_preview(payroll_result, output_dir)
        payroll_result.compliance_report_path = self.output.generate_compliance_report(payroll_result, review, output_dir)
        payroll_result.approval_pack_path = self.output.generate_approval_pack(payroll_result, decision, output_dir)
        payroll_result.audit_log_path = self.output.generate_audit_log(payroll_result, output_dir)
        payroll_result.json_log_path = self.output.generate_json_log(payroll_result, review, decision, logs_dir)
        return payroll_result

    def run(
        self,
        payroll_path: str,
        ledger_path: str | None = None,
        output_dir: str = "output",
        logs_dir: str = "logs",
    ) -> PayrollProcessingResult:
        started_at = datetime.utcnow()
        run = PayrollRun(
            run_id=str(uuid4()),
            started_at=started_at,
            payroll_source_name=payroll_path,
            ledger_source_name=ledger_path,
        )
        result = PayrollProcessingResult(run=run)
        self.output.log_action(run.run_id, "RUN_STARTED", f"Payroll={payroll_path}; Ledger={ledger_path}")

        try:
            if ledger_path:
                ledger_bundle = self.ingestion.ingest_payroll_ledger(ledger_path)
                run = replace(
                    run,
                    ledger_count=len(ledger_bundle.entries),
                    ledger_source_name=ledger_bundle.source_name,
                )
                result.run = run
                self.output.log_action(run.run_id, "LEDGER_INGESTION_COMPLETE", f"Ledger rows={run.ledger_count}")
            ingested = self.ingestion.ingest_payroll_file(payroll_path)
            self.output.log_action(run.run_id, "INGESTION_COMPLETE", "Payroll export parsed successfully.")
        except PayrollIngestionError as exc:
            completed_at = datetime.utcnow()
            failed_run = PayrollRun(
                run_id=run.run_id,
                started_at=started_at,
                completed_at=completed_at,
                status=PayrollStatus.FAILED,
                approval_required=True,
                approval_status=run.approval_status,
                ledger_count=run.ledger_count,
                payroll_source_name=run.payroll_source_name,
                ledger_source_name=run.ledger_source_name,
            )
            result.run = failed_run
            result.error = str(exc)
            result.success = False
            self.output.log_action(run.run_id, "RUN_FAILED", str(exc))
            result.audit_log_path = self.output.generate_audit_log(result, output_dir)
            review = self._empty_review()
            decision = self._empty_decision()
            result.json_log_path = self.output.generate_json_log(result, review, decision, logs_dir)
            return result
        except Exception as exc:
            completed_at = datetime.utcnow()
            failed_run = PayrollRun(
                run_id=run.run_id,
                started_at=started_at,
                completed_at=completed_at,
                status=PayrollStatus.FAILED,
                approval_required=True,
                approval_status=run.approval_status,
                ledger_count=run.ledger_count,
                payroll_source_name=run.payroll_source_name,
                ledger_source_name=run.ledger_source_name,
            )
            result.run = failed_run
            result.error = str(exc)
            result.success = False
            self.output.log_action(run.run_id, "RUN_FAILED", str(exc))
            result.audit_log_path = self.output.generate_audit_log(result, output_dir)
            review = self._empty_review()
            decision = self._empty_decision()
            result.json_log_path = self.output.generate_json_log(result, review, decision, logs_dir)
            return result

        return self._run_bundle(ingested, output_dir, logs_dir, run, started_at)

    def run_payroll(self, employee_file_path: str, timesheet_file_path: str, output_dir: str = "output") -> PayrollProcessingResult:
        started_at = datetime.utcnow()
        run = PayrollRun(run_id=str(uuid4()), started_at=started_at, payroll_source_name=employee_file_path, ledger_source_name=timesheet_file_path)
        result = PayrollProcessingResult(run=run)
        self.output.log_action(run.run_id, "RUN_STARTED", f"Employees={employee_file_path}; Timesheets={timesheet_file_path}")

        try:
            ingested = self.ingestion.ingest(employee_file_path, timesheet_file_path)
            self.output.log_action(run.run_id, "INGESTION_COMPLETE", "Input files parsed successfully.")
        except PayrollIngestionError as exc:
            completed_at = datetime.utcnow()
            failed_run = PayrollRun(
                run_id=run.run_id,
                started_at=started_at,
                completed_at=completed_at,
                status=PayrollStatus.FAILED,
                approval_required=True,
                approval_status=run.approval_status,
                payroll_source_name=run.payroll_source_name,
                ledger_source_name=run.ledger_source_name,
            )
            result.run = failed_run
            result.error = str(exc)
            result.success = False
            self.output.log_action(run.run_id, "RUN_FAILED", str(exc))
            result.audit_log_path = self.output.generate_audit_log(result, output_dir)
            review = self._empty_review()
            decision = self._empty_decision()
            result.json_log_path = self.output.generate_json_log(result, review, decision, "logs")
            return result
        except Exception as exc:
            completed_at = datetime.utcnow()
            failed_run = PayrollRun(
                run_id=run.run_id,
                started_at=started_at,
                completed_at=completed_at,
                status=PayrollStatus.FAILED,
                approval_required=True,
                approval_status=run.approval_status,
                payroll_source_name=run.payroll_source_name,
                ledger_source_name=run.ledger_source_name,
            )
            result.run = failed_run
            result.error = str(exc)
            result.success = False
            self.output.log_action(run.run_id, "RUN_FAILED", str(exc))
            result.audit_log_path = self.output.generate_audit_log(result, output_dir)
            review = self._empty_review()
            decision = self._empty_decision()
            result.json_log_path = self.output.generate_json_log(result, review, decision, "logs")
            return result

        return self._run_bundle(ingested, output_dir, "logs", run, started_at)


PayrollProcessingEngine = PayrollEngine
