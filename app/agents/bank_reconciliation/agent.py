from __future__ import annotations

import glob
import json
import os
import shutil
import tempfile

from fastapi import UploadFile

from app.services.reconciliation_engine import ReconciliationEngine, ReconciliationResult
from app.services import audit_service as _audit
from app.schemas.audit import (
    AuditEventEntry,
    AuditEventListResponse,
    ChainVerificationResponse,
)

from app.agents.bank_reconciliation.manifest import DESCRIPTOR

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
LOGS_DIR = os.path.join(ROOT_DIR, "logs")


class BankReconciliationAgent:
    """Adapter that exposes the existing reconciliation engine as Agent 1."""

    descriptor = DESCRIPTOR

    def status_payload(self) -> dict[str, object]:
        return {
            "agent": self.descriptor.to_dict(),
            "ready": True,
            "legacy_endpoints": list(self.descriptor.legacy_endpoints),
        }

    def collect_logs(self, limit: int = 200) -> list[dict[str, object]]:
        if not os.path.isdir(LOGS_DIR):
            return []

        log_files = sorted(glob.glob(os.path.join(LOGS_DIR, "*.json")), reverse=True)
        logs: list[dict[str, object]] = []
        for path in log_files[:limit]:
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    logs.append(json.load(handle))
            except (json.JSONDecodeError, OSError):
                continue
        return logs

    def run_from_paths(
        self,
        bank_file_path: str,
        ledger_file_path: str,
        output_dir: str = "output",
        db_session=None,
    ) -> ReconciliationResult:
        os.makedirs(output_dir, exist_ok=True)
        engine = ReconciliationEngine()
        return engine.run_reconciliation(bank_file_path, ledger_file_path, output_dir, db_session=db_session)

    def serialize_result(self, result: ReconciliationResult) -> dict[str, object]:
        response: dict[str, object] = {
            "agent_id": self.descriptor.agent_id,
            "run_id": result.run.run_id,
            "status": result.run.status,
            "started_at": result.run.started_at.isoformat(),
            "completed_at": result.run.completed_at.isoformat() if result.run.completed_at else None,
            "summary": {
                "total_bank_transactions": result.run.total_bank_transactions,
                "total_ledger_transactions": result.run.total_ledger_transactions,
                "matched": result.run.matched,
                "fuzzy_matched": result.run.fuzzy_matched,
                "escalated": result.run.escalated,
                "auto_fixed": result.run.auto_fixed,
            },
            "success": result.success,
        }

        if result.error:
            response["error"] = result.error

        if result.notification_text:
            response["client_notification"] = result.notification_text

        if result.report_path and os.path.exists(result.report_path):
            with open(result.report_path, "r", encoding="utf-8") as handle:
                response["report_preview"] = handle.read()[:2000]

        if result.exception_ids:
            response["exception_ids"] = result.exception_ids

        return response

    def run_from_paths_payload(
        self,
        bank_file_path: str,
        ledger_file_path: str,
        output_dir: str = "output",
        db_session=None,
    ) -> dict[str, object]:
        result = self.run_from_paths(bank_file_path, ledger_file_path, output_dir, db_session=db_session)
        payload = self.serialize_result(result)
        payload["report_path"] = result.report_path
        payload["audit_log_path"] = result.audit_log_path
        return payload

    async def run_from_uploads(
        self,
        bank_statement: UploadFile,
        ledger: UploadFile,
        db_session=None,
    ) -> dict[str, object]:
        tmp_dir = tempfile.mkdtemp(prefix="zinc_recon_")

        try:
            bank_filename = bank_statement.filename or "bank_statement.csv"
            ledger_filename = ledger.filename or "ledger.csv"
            bank_path = os.path.join(tmp_dir, bank_filename)
            ledger_path = os.path.join(tmp_dir, ledger_filename)

            with open(bank_path, "wb") as handle:
                handle.write(await bank_statement.read())

            with open(ledger_path, "wb") as handle:
                handle.write(await ledger.read())

            result = self.run_from_paths(bank_path, ledger_path, tmp_dir, db_session=db_session)
            return self.serialize_result(result)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


    # ---------------------------------------------------------------------------
    # Audit event adapter — delegates entirely to audit_service, no logic here
    # ---------------------------------------------------------------------------

    def list_run_events(self, run_id: str, db_session) -> AuditEventListResponse:
        """Return all audit events for a reconciliation run, ordered by sequence."""
        records = _audit.get_events_by_run(db_session, run_id)
        return AuditEventListResponse(
            run_id=run_id,
            event_count=len(records),
            events=[AuditEventEntry.model_validate(r) for r in records],
        )

    def list_exception_events(
        self, exception_id: str, db_session
    ) -> AuditEventListResponse:
        """Return all audit events that reference a specific exception entity."""
        records = _audit.get_events_by_entity(db_session, exception_id)
        return AuditEventListResponse(
            entity_id=exception_id,
            event_count=len(records),
            events=[AuditEventEntry.model_validate(r) for r in records],
        )

    def verify_run_event_chain(
        self, run_id: str, db_session
    ) -> ChainVerificationResponse:
        """Verify SHA-256 hash-chain integrity for all events in a run."""
        result = _audit.verify_chain(db_session, run_id)
        return ChainVerificationResponse(
            run_id=run_id,
            is_valid=result["valid"],
            event_count=result["event_count"],
            first_broken_sequence=result["first_broken_sequence"],
            errors=result["errors"],
        )


agent = BankReconciliationAgent()
