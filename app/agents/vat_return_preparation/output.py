from __future__ import annotations

import csv
import json
from pathlib import Path

from app.agents.vat_return_preparation.models import (
    VatControl,
    VatDraftReturn,
    VatFinding,
    VatRun,
    VatTransaction,
)


def _ensure_dir(path: str | Path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _unique_path(directory: Path, stem: str, suffix: str) -> Path:
    candidate = directory / f"{stem}{suffix}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{stem}_{counter}{suffix}"
        counter += 1
    return candidate


class VatOutputLayer:
    def write_reports(
        self,
        run: VatRun,
        control: VatControl,
        transactions: list[VatTransaction],
        draft_return: VatDraftReturn,
        findings: list[VatFinding],
        output_dir: str,
        logs_dir: str,
    ) -> dict[str, str]:
        output_root = _ensure_dir(output_dir)
        logs_root = _ensure_dir(logs_dir)
        timestamp = run.started_at.strftime("%Y%m%d_%H%M%S")
        stem = f"vat_return_{Path(control.source_name or 'input').stem}_{timestamp}"

        draft_path = _unique_path(output_root, f"{stem}_draft", ".csv")
        exception_path = _unique_path(output_root, f"{stem}_exceptions", ".csv")
        reconciliation_path = _unique_path(output_root, f"{stem}_reconciliation", ".csv")
        audit_path = _unique_path(output_root, f"{stem}_audit", ".csv")
        json_log_path = _unique_path(logs_root, stem, ".json")

        with draft_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["VAT DRAFT RETURN"])
            writer.writerow(["Run ID", run.run_id])
            writer.writerow(["Status", run.status.value])
            writer.writerow(["Source File", control.source_name or ""])
            writer.writerow([])
            writer.writerow(["Category", "Net Amount", "VAT Amount"])
            writer.writerow(["Standard", f"{draft_return.standard_net:.2f}", f"{draft_return.standard_vat:.2f}"])
            writer.writerow(["Zero", f"{draft_return.zero_net:.2f}", f"{draft_return.zero_vat:.2f}"])
            writer.writerow(["Exempt", f"{draft_return.exempt_net:.2f}", f"{draft_return.exempt_vat:.2f}"])
            writer.writerow([])
            writer.writerow(["Total Net", f"{draft_return.total_net:.2f}"])
            writer.writerow(["Total VAT", f"{draft_return.total_vat:.2f}"])
            writer.writerow(["Total Gross", f"{draft_return.total_gross:.2f}"])
            writer.writerow(["Adjusted Total VAT", f"{draft_return.adjusted_total_vat:.2f}"])
            writer.writerow(["Adjusted Total Gross", f"{draft_return.adjusted_total_gross:.2f}"])

        with exception_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["Code", "Severity", "Message", "Transaction ID", "Suggested Action"])
            for finding in findings:
                writer.writerow([
                    finding.code,
                    finding.severity.value,
                    finding.message,
                    finding.transaction_id or "",
                    finding.suggested_action or "",
                ])

        with reconciliation_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["Transaction ID", "Date", "Description", "Net", "VAT", "Gross", "Category"])
            for txn in transactions:
                writer.writerow([
                    txn.transaction_id,
                    txn.date.isoformat(),
                    txn.description,
                    f"{txn.net_amount:.2f}",
                    f"{txn.vat_amount:.2f}",
                    f"{txn.gross_amount:.2f}",
                    txn.vat_category.value,
                ])

        with audit_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["Timestamp", "Run ID", "Action", "Details"])
            writer.writerow([run.started_at.isoformat(), run.run_id, "RUN_STARTED", control.source_name or ""])
            writer.writerow([run.completed_at.isoformat() if run.completed_at else "", run.run_id, "RUN_COMPLETED", run.status.value])

        with json_log_path.open("w", encoding="utf-8") as fh:
            json.dump(
                {
                    "run": run.to_dict(),
                    "run_id": run.run_id,
                    "started_at": run.started_at.isoformat(),
                    "completed_at": run.completed_at.isoformat() if run.completed_at else None,
                    "status": run.status.value,
                    "source_name": control.source_name,
                    "ledger_source_name": run.ledger_source_name,
                    "transaction_count": len(transactions),
                    "ledger_count": run.ledger_count,
                    "finding_count": len(findings),
                    "control": control.to_dict(),
                    "draft_return": draft_return.to_dict(),
                    "findings": [finding.to_dict() for finding in findings],
                    "report_paths": {
                        "draft_return": str(draft_path),
                        "exception_report": str(exception_path),
                        "reconciliation_report": str(reconciliation_path),
                        "audit_log": str(audit_path),
                    },
                },
                fh,
                indent=2,
                ensure_ascii=False,
            )

        return {
            "draft_return": str(draft_path),
            "exception_report": str(exception_path),
            "reconciliation_report": str(reconciliation_path),
            "audit_log": str(audit_path),
            "json_log": str(json_log_path),
        }
