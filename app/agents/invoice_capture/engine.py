from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app.agents.invoice_capture.decision import InvoiceDecisionLayer
from app.agents.invoice_capture.errors import IngestionError, RetryableIntegrationError
from app.agents.invoice_capture.ingestion import InvoiceIngestionLayer, build_document_inputs
from app.agents.invoice_capture.matching import InvoiceMatchingLayer
from app.agents.invoice_capture.models import (
    InvoiceCaptureResult,
    InvoiceCaptureRun,
    InvoiceDecision,
)
from app.agents.invoice_capture.normalisation import InvoiceNormalisationLayer
from app.agents.invoice_capture.output import InvoiceOutputLayer


class InvoiceCaptureEngine:
    """Coordinate the invoice-capture pipeline end to end."""

    def __init__(self) -> None:
        self.ingestion = InvoiceIngestionLayer()
        self.normalisation = InvoiceNormalisationLayer()
        self.matching = InvoiceMatchingLayer()
        self.decision = InvoiceDecisionLayer()
        self.output = InvoiceOutputLayer()

    def run(
        self,
        invoice_path: str,
        ledger_path: str | None = None,
        output_dir: str = "output",
    ) -> InvoiceCaptureResult:
        started_at = datetime.utcnow()
        run = InvoiceCaptureRun(
            run_id=f"invoice_{Path(invoice_path).stem}_{started_at.strftime('%Y%m%d_%H%M%S')}",
            source_file=invoice_path,
            started_at=started_at,
            ledger_file=ledger_path,
        )
        result = InvoiceCaptureResult(run=run)

        try:
            if ledger_path:
                purchase_ledger = self.ingestion.ingest_purchase_ledger(ledger_path)
                run.total_ledger_entries = len(purchase_ledger.entries)

            batch = self.ingestion.ingest(invoice_path)
            documents = build_document_inputs(batch)
            normalized, auto_fix_count = self.normalisation.normalise(documents)
            duplicate_fix_count = self.matching.match(normalized)
            decisions = self.decision.decide(normalized)

            run.total_documents = len(decisions)
            run.auto_fixed = auto_fix_count + duplicate_fix_count
            run.auto_posted = sum(1 for item in decisions if item.decision == InvoiceDecision.AUTO_POST)
            run.drafted = sum(1 for item in decisions if item.decision == InvoiceDecision.DRAFT)
            run.escalated = sum(1 for item in decisions if item.decision == InvoiceDecision.ESCALATE)
            run.rejected = sum(1 for item in decisions if item.decision == InvoiceDecision.REJECT)

            delivery_attempt = 1
            try:
                self.output.deliver(decisions, attempt=delivery_attempt)
            except RetryableIntegrationError:
                delivery_attempt += 1
                self.output.deliver(decisions, attempt=delivery_attempt)
                run.retries = 1

            run.completed_at = datetime.utcnow()
            run.status = "COMPLETED"
            report_path, audit_path, json_path = self.output.write_outputs(
                run=run,
                records=decisions,
                output_dir=output_dir,
                logs_dir="logs",
            )
            result.success = True
            result.report_path = report_path
            result.audit_log_path = audit_path
            result.json_log_path = json_path
            result.delivery_attempts = delivery_attempt
            result.records = decisions
            fatal_records = [record for record in decisions if record.decision.value in {"ESCALATE", "REJECT"}]
            if fatal_records:
                top = fatal_records[0]
                result.notification_text = (
                    f"{len(fatal_records)} invoice(s) need review before posting. "
                    f"Document {top.document_id} was marked {top.decision.value.lower()}."
                )
            return result

        except IngestionError as exc:
            return self._finalize_failure(result, run, str(exc), output_dir)
        except Exception as exc:
            return self._finalize_failure(result, run, str(exc), output_dir)

    def _finalize_failure(
        self,
        result: InvoiceCaptureResult,
        run: InvoiceCaptureRun,
        error_message: str,
        output_dir: str,
    ) -> InvoiceCaptureResult:
        run.completed_at = datetime.utcnow()
        run.status = "FAILED"
        result.success = False
        result.error = error_message
        result.records = []
        report_path, audit_path, json_path = self.output.write_outputs(
            run=run,
            records=[],
            output_dir=output_dir,
            logs_dir="logs",
        )
        result.report_path = report_path
        result.audit_log_path = audit_path
        result.json_log_path = json_path
        return result
