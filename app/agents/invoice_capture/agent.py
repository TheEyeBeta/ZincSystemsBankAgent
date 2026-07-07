from __future__ import annotations

import glob
import json
import os
import shutil
import tempfile

from fastapi import UploadFile

from app.agents.invoice_capture.engine import InvoiceCaptureEngine
from app.agents.invoice_capture.models import InvoiceCaptureResult, to_jsonable
from app.agents.invoice_capture.manifest import DESCRIPTOR

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
LOGS_DIR = os.path.join(ROOT_DIR, "logs")
OUTPUT_DIR = os.path.join(ROOT_DIR, "output", "invoice_capture")


class InvoiceCaptureAgent:
    """Expose the invoice capture engine through the platform routers."""

    descriptor = DESCRIPTOR

    def __init__(self) -> None:
        self.engine = InvoiceCaptureEngine()

    def status_payload(self) -> dict[str, object]:
        return {
            "agent": self.descriptor.to_dict(),
            "ready": True,
            "legacy_endpoints": ["/api/agents/invoice-capture/run", "/api/agents/invoice-capture/run/files"],
        }

    def compatibility_detail(self, message: str) -> dict[str, object]:
        return {
            "agent": self.descriptor.to_dict(),
            "ready": False,
            "message": message,
        }

    def collect_logs(self, limit: int = 200) -> list[dict[str, object]]:
        if not os.path.isdir(LOGS_DIR):
            return []

        candidates = sorted(glob.glob(os.path.join(LOGS_DIR, "invoice_capture_*.json")), reverse=True)
        logs: list[dict[str, object]] = []
        for path in candidates[:limit]:
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    logs.append(json.load(handle))
            except (json.JSONDecodeError, OSError):
                continue
        return logs

    def run_from_paths(
        self,
        invoice_file_path: str,
        ledger_file_path: str | None = None,
        output_dir: str = "output",
    ) -> InvoiceCaptureResult:
        os.makedirs(output_dir, exist_ok=True)
        return self.engine.run(invoice_file_path, ledger_file_path, output_dir)

    def serialize_result(self, result: InvoiceCaptureResult) -> dict[str, object]:
        payload = {
            "agent_id": self.descriptor.agent_id,
            "run": to_jsonable(result.run),
            "success": result.success,
            "delivery_attempts": result.delivery_attempts,
            "report_path": result.report_path,
            "audit_log_path": result.audit_log_path,
            "json_log_path": result.json_log_path,
            "documents": [to_jsonable(record) for record in result.records],
        }
        if result.notification_text:
            payload["notification_text"] = result.notification_text
        if result.error:
            payload["error"] = result.error
        return payload

    async def run_from_uploads(
        self,
        invoice_file: UploadFile,
        ledger_file: UploadFile | None = None,
        output_dir: str = OUTPUT_DIR,
    ) -> dict[str, object]:
        tmp_dir = tempfile.mkdtemp(prefix="invoice_capture_")
        try:
            filename = invoice_file.filename or "invoice_capture.json"
            file_path = os.path.join(tmp_dir, filename)
            with open(file_path, "wb") as handle:
                handle.write(await invoice_file.read())

            ledger_path = None
            if ledger_file is not None:
                ledger_name = ledger_file.filename or "purchase_ledger.csv"
                ledger_path = os.path.join(tmp_dir, ledger_name)
                with open(ledger_path, "wb") as handle:
                    handle.write(await ledger_file.read())

            result = self.run_from_paths(file_path, ledger_path, output_dir=output_dir)
            return self.serialize_result(result)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


agent = InvoiceCaptureAgent()
