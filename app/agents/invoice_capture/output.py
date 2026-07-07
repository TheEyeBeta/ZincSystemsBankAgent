from __future__ import annotations

import csv
import json
import os
from datetime import datetime
from pathlib import Path

from app.agents.invoice_capture.errors import RetryableIntegrationError
from app.agents.invoice_capture.models import (
    InvoiceCaptureRun,
    InvoiceDecision,
    InvoiceDecisionResult,
    to_jsonable,
)


class InvoiceOutputLayer:
    """Write reports, audit logs, and JSON evidence for each run."""

    def write_outputs(
        self,
        run: InvoiceCaptureRun,
        records: list[InvoiceDecisionResult],
        output_dir: str,
        logs_dir: str,
    ) -> tuple[str, str, str]:
        report_path = self._unique_path(output_dir, "invoice_report", run.source_file, ".csv")
        audit_path = self._unique_path(output_dir, "invoice_audit", run.source_file, ".csv")
        json_path = self._unique_path(logs_dir, "invoice_capture", run.source_file, ".json")

        os.makedirs(os.path.dirname(report_path), exist_ok=True)
        os.makedirs(os.path.dirname(audit_path), exist_ok=True)
        os.makedirs(os.path.dirname(json_path), exist_ok=True)

        self._write_report(report_path, run, records)
        self._write_audit(audit_path, run, records)
        self._write_json_log(json_path, run, records)

        return report_path, audit_path, json_path

    def deliver(self, records: list[InvoiceDecisionResult], *, attempt: int) -> dict[str, object]:
        retry_requested = any(record.integration_mode == "retry_once" for record in records)
        if retry_requested and attempt == 1:
            raise RetryableIntegrationError("Temporary accounting integration failure.")

        return {
            "delivered": True,
            "attempt": attempt,
            "posted": sum(1 for record in records if record.decision == InvoiceDecision.AUTO_POST),
            "drafted": sum(1 for record in records if record.decision == InvoiceDecision.DRAFT),
        }

    def _write_report(self, path: str, run: InvoiceCaptureRun, records: list[InvoiceDecisionResult]) -> None:
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["INVOICE CAPTURE REPORT"])
            writer.writerow(["Run ID", run.run_id])
            writer.writerow(["Started", run.started_at.isoformat()])
            writer.writerow(["Completed", run.completed_at.isoformat() if run.completed_at else ""])
            writer.writerow(["Status", run.status])
            writer.writerow([])
            writer.writerow(["SUMMARY"])
            writer.writerow(["Total Documents", run.total_documents])
            writer.writerow(["Auto Posted", run.auto_posted])
            writer.writerow(["Drafted", run.drafted])
            writer.writerow(["Escalated", run.escalated])
            writer.writerow(["Rejected", run.rejected])
            writer.writerow(["Auto Fixed", run.auto_fixed])
            writer.writerow(["Retries", run.retries])
            writer.writerow([])
            writer.writerow(["DOCUMENTS"])
            writer.writerow([
                "Document ID",
                "Supplier",
                "Invoice Number",
                "Decision",
                "Confidence",
                "Page Count",
                "Corrections",
                "Issues",
            ])
            for record in records:
                writer.writerow([
                    record.document_id,
                    record.supplier_name,
                    record.invoice_number or "",
                    record.decision.value,
                    f"{record.confidence:.2f}",
                    record.page_count,
                    " | ".join(record.corrections),
                    " | ".join(issue.description for issue in record.issues),
                ])

    def _write_audit(self, path: str, run: InvoiceCaptureRun, records: list[InvoiceDecisionResult]) -> None:
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Timestamp", "Run ID", "Action", "Document ID", "Details"])
            now = datetime.utcnow().isoformat()
            writer.writerow([now, run.run_id, "RUN_STARTED", "", f"Invoice capture started for {run.source_file}"])
            for record in records:
                writer.writerow([
                    now,
                    run.run_id,
                    f"DECISION_{record.decision.value}",
                    record.document_id,
                    "; ".join(record.corrections + [issue.description for issue in record.issues]),
                ])
            writer.writerow([datetime.utcnow().isoformat(), run.run_id, "RUN_COMPLETED", "", "Invoice capture completed."])

    def _write_json_log(self, path: str, run: InvoiceCaptureRun, records: list[InvoiceDecisionResult]) -> None:
        payload = {
            "run": to_jsonable(run),
            "documents": [to_jsonable(record) for record in records],
        }
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)

    def _unique_path(self, base_dir: str, stem: str, source_file: str, extension: str) -> str:
        base = Path(base_dir)
        base.mkdir(parents=True, exist_ok=True)
        source_stem = Path(source_file).stem
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        candidate = base / f"{stem}_{source_stem}_{timestamp}{extension}"
        counter = 1
        while candidate.exists():
            candidate = base / f"{stem}_{source_stem}_{timestamp}_{counter}{extension}"
            counter += 1
        return str(candidate)
