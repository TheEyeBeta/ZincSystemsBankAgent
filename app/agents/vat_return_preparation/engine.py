from __future__ import annotations

import uuid
from datetime import datetime

from app.agents.vat_return_preparation.calculation import VatCalculationLayer
from app.agents.vat_return_preparation.decision import VatDecisionLayer
from app.agents.vat_return_preparation.ingestion import VatIngestionError, VatIngestionLayer
from app.agents.vat_return_preparation.models import (
    FindingSeverity,
    ReturnStatus,
    VatControl,
    VatDraftReturn,
    VatFinding,
    VatReturnResult,
    VatRun,
)
from app.agents.vat_return_preparation.normalisation import VatNormalisationLayer
from app.agents.vat_return_preparation.output import VatOutputLayer


class VATReturnEngine:
    def __init__(self) -> None:
        self.ingestion = VatIngestionLayer()
        self.normalisation = VatNormalisationLayer()
        self.calculation = VatCalculationLayer()
        self.decision = VatDecisionLayer()
        self.output = VatOutputLayer()

    def run(
        self,
        transaction_path: str,
        ledger_path: str | None = None,
        output_dir: str = "output",
        logs_dir: str = "logs",
    ) -> VatReturnResult:
        run = VatRun(run_id=str(uuid.uuid4()), started_at=datetime.utcnow())
        run.ledger_source_name = ledger_path
        empty_control = VatControl()
        result = VatReturnResult(success=False, run=run, control=empty_control)

        try:
            if ledger_path:
                ledger_bundle = self.ingestion.ingest_ledger(ledger_path)
                run.ledger_count = len(ledger_bundle.entries)
                run.ledger_source_name = ledger_bundle.source_name

            bundle = self.ingestion.ingest(transaction_path)
            run.transaction_count = len(bundle.transactions)
            if ledger_path and bundle.control.expected_transaction_count is None:
                bundle.control.expected_transaction_count = run.ledger_count

            control, transactions, normalisation_findings = self.normalisation.normalise(bundle)
            run.control_count = 1

            draft_return, calculation_findings = self.calculation.calculate(control, transactions)
            decision_findings = self.decision.decide(control, transactions, normalisation_findings + calculation_findings)
            findings = decision_findings

            run.status = ReturnStatus.REVIEW_REQUIRED if findings else ReturnStatus.DRAFT_READY
            run.finding_count = len(findings)
            run.completed_at = datetime.utcnow()

            report_paths = self.output.write_reports(
                run=run,
                control=control,
                transactions=transactions,
                draft_return=draft_return,
                findings=findings,
                output_dir=output_dir,
                logs_dir=logs_dir,
            )

            result.success = True
            result.run = run
            result.control = control
            result.draft_return = draft_return
            result.findings = findings
            result.report_paths = report_paths
            result.json_log_path = report_paths["json_log"]
            result.requires_review = any(finding.severity == FindingSeverity.HIGH for finding in findings)
            return result

        except VatIngestionError as exc:
            run.status = ReturnStatus.FAILED
            run.completed_at = datetime.utcnow()
            result.error = str(exc)
            result.run = run
            result.findings = [
                VatFinding(
                    code="INGESTION_ERROR",
                    severity=FindingSeverity.HIGH,
                    message=str(exc),
                )
            ]
            report_paths = self.output.write_reports(
                run=run,
                control=empty_control,
                transactions=[],
                draft_return=VatDraftReturn(),
                findings=result.findings,
                output_dir=output_dir,
                logs_dir=logs_dir,
            )
            result.report_paths = report_paths
            result.json_log_path = report_paths["json_log"]
            return result

        except Exception as exc:  # pragma: no cover - defensive fallback
            run.status = ReturnStatus.FAILED
            run.completed_at = datetime.utcnow()
            result.error = str(exc)
            result.run = run
            result.findings = [
                VatFinding(
                    code="UNEXPECTED_ERROR",
                    severity=FindingSeverity.HIGH,
                    message=str(exc),
                )
            ]
            report_paths = self.output.write_reports(
                run=run,
                control=empty_control,
                transactions=[],
                draft_return=VatDraftReturn(),
                findings=result.findings,
                output_dir=output_dir,
                logs_dir=logs_dir,
            )
            result.report_paths = report_paths
            result.json_log_path = report_paths["json_log"]
            return result


VatReturnPreparationEngine = VATReturnEngine
