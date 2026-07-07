from pathlib import Path

from fastapi.testclient import TestClient

from app.agents.invoice_capture.engine import InvoiceCaptureEngine
from app.agents.invoice_capture.models import InvoiceDecision
from app.main import app


FIXTURE_DIR = Path(__file__).parent / "test_data" / "invoice_capture"
client = TestClient(app)


def run_fixture(name: str, tmp_path: Path):
    engine = InvoiceCaptureEngine()
    return engine.run(str(FIXTURE_DIR / name), output_dir=str(tmp_path / "output"))


def write_purchase_ledger(tmp_path: Path) -> Path:
    ledger = tmp_path / "purchase_ledger.csv"
    ledger.write_text(
        "\n".join(
            [
                "entry_date,supplier_name,invoice_reference,net_amount,vat_amount,gross_amount,status",
                "2026-03-01,Acme Office Supplies,INV-1001,100.00,20.00,120.00,posted",
            ]
        ),
        encoding="utf-8",
    )
    return ledger


def test_status_endpoint_exposes_agent_metadata():
    response = client.get("/api/agents/invoice-capture/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ready"] is True
    assert payload["agent"]["agent_id"] == "invoice_capture"


def test_clean_invoice_autoposts_and_writes_outputs(tmp_path):
    result = run_fixture("clean_invoice.json", tmp_path)

    assert result.success is True
    assert result.run.total_documents == 1
    assert result.run.auto_posted == 1
    assert result.run.drafted == 0
    assert result.run.escalated == 0
    assert result.run.rejected == 0
    assert result.records[0].decision == InvoiceDecision.AUTO_POST
    assert result.report_path and Path(result.report_path).exists()
    assert result.audit_log_path and Path(result.audit_log_path).exists()
    assert result.json_log_path and Path(result.json_log_path).exists()


def test_engine_accepts_invoice_and_ledger_paths(tmp_path):
    ledger = write_purchase_ledger(tmp_path)
    engine = InvoiceCaptureEngine()

    result = engine.run(
        str(FIXTURE_DIR / "clean_invoice.json"),
        str(ledger),
        output_dir=str(tmp_path / "output"),
    )

    assert result.success is True
    assert result.run.ledger_file == str(ledger)
    assert result.run.total_ledger_entries == 1


def test_ocr_noise_is_drafted_and_fixed(tmp_path):
    result = run_fixture("ocr_noise.json", tmp_path)

    assert result.success is True
    assert result.run.drafted == 1
    assert result.run.auto_posted == 0
    assert result.run.escalated == 0
    assert result.run.auto_fixed >= 2
    assert result.records[0].decision == InvoiceDecision.DRAFT


def test_unknown_supplier_escalates(tmp_path):
    result = run_fixture("unknown_supplier.json", tmp_path)

    assert result.success is True
    assert result.run.escalated == 1
    assert result.records[0].decision == InvoiceDecision.ESCALATE
    assert any(issue.issue_type.value == "UNKNOWN_SUPPLIER" for issue in result.records[0].issues)


def test_duplicate_batch_escalates_every_document(tmp_path):
    result = run_fixture("duplicate_batch.json", tmp_path)

    assert result.success is True
    assert result.run.total_documents == 2
    assert result.run.escalated == 2
    assert all(record.decision == InvoiceDecision.ESCALATE for record in result.records)


def test_po_mismatch_escalates(tmp_path):
    result = run_fixture("po_mismatch.json", tmp_path)

    assert result.success is True
    assert result.run.escalated == 1
    assert result.records[0].decision == InvoiceDecision.ESCALATE


def test_missing_invoice_number_escalates(tmp_path):
    result = run_fixture("missing_invoice_number.json", tmp_path)

    assert result.success is True
    assert result.run.escalated == 1
    assert result.records[0].decision == InvoiceDecision.ESCALATE


def test_vat_mismatch_escalates(tmp_path):
    result = run_fixture("vat_mismatch.json", tmp_path)

    assert result.success is True
    assert result.run.escalated == 1
    assert result.records[0].decision == InvoiceDecision.ESCALATE


def test_multi_page_invoice_is_processed(tmp_path):
    result = run_fixture("multi_page_invoice.json", tmp_path)

    assert result.success is True
    assert result.run.drafted == 1
    assert result.run.auto_fixed >= 1
    assert result.records[0].decision == InvoiceDecision.DRAFT


def test_wrong_document_is_rejected(tmp_path):
    result = run_fixture("wrong_document.json", tmp_path)

    assert result.success is True
    assert result.run.rejected == 1
    assert result.records[0].decision == InvoiceDecision.REJECT


def test_retryable_integration_failure_retries_once(tmp_path):
    result = run_fixture("retryable_integration_failure.json", tmp_path)

    assert result.success is True
    assert result.run.retries == 1
    assert result.delivery_attempts == 2
    assert result.records[0].decision == InvoiceDecision.AUTO_POST


def test_failure_path_still_writes_evidence(tmp_path):
    invalid_fixture = tmp_path / "invalid_invoice.json"
    invalid_fixture.write_text("{not valid json", encoding="utf-8")

    engine = InvoiceCaptureEngine()
    result = engine.run(str(invalid_fixture), output_dir=str(tmp_path / "output"))

    assert result.success is False
    assert result.error is not None
    assert result.report_path and Path(result.report_path).exists()
    assert result.audit_log_path and Path(result.audit_log_path).exists()
    assert result.json_log_path and Path(result.json_log_path).exists()


def test_file_path_endpoint_runs(tmp_path):
    ledger = write_purchase_ledger(tmp_path)
    response = client.post(
        "/api/agents/invoice-capture/run/files",
        params={
            "invoice_file_path": str(FIXTURE_DIR / "clean_invoice.json"),
            "ledger_file_path": str(ledger),
            "output_dir": str(tmp_path / "output"),
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["run"]["total_documents"] == 1
    assert payload["run"]["ledger_file"] == str(ledger)


def test_upload_endpoint_runs():
    fixture = FIXTURE_DIR / "clean_invoice.json"
    with fixture.open("rb") as handle:
        response = client.post(
            "/api/agents/invoice-capture/run",
            files={"invoice_file": (fixture.name, handle, "application/json")},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["run"]["total_documents"] == 1


def test_upload_endpoint_accepts_invoice_and_ledger_files(tmp_path):
    fixture = FIXTURE_DIR / "clean_invoice.json"
    ledger = write_purchase_ledger(tmp_path)
    with fixture.open("rb") as invoice_handle, ledger.open("rb") as ledger_handle:
        response = client.post(
            "/api/agents/invoice-capture/run",
            files={
                "invoice_file": (fixture.name, invoice_handle, "application/json"),
                "ledger_file": (ledger.name, ledger_handle, "text/csv"),
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["run"]["total_documents"] == 1
    assert payload["run"]["ledger_file"].endswith(ledger.name)
