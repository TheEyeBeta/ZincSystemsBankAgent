from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.agents.vat_return_preparation.engine import VATReturnEngine, VatReturnPreparationEngine
from app.main import app


FIXTURE_DIR = Path(__file__).parent / "test_data" / "vat_return_preparation"
client = TestClient(app)


def _run(name: str, tmp_path: Path):
    engine = VatReturnPreparationEngine()
    output_dir = tmp_path / "output"
    logs_dir = tmp_path / "logs"
    return engine.run(str(FIXTURE_DIR / f"{name}.csv"), output_dir=str(output_dir), logs_dir=str(logs_dir))


def _write_ledger(tmp_path: Path) -> Path:
    ledger = tmp_path / "ledger.csv"
    ledger.write_text(
        "\n".join(
            [
                "transaction_date,supplier_or_customer,vat_number,net_amount,vat_rate,vat_amount,gross_amount,return_period,status",
                "2026-03-01,Acme Office Supplies,IE1234567A,100.00,23%,23.00,123.00,2026-Q1,posted",
                "2026-03-02,Northbridge Stationery,IE7654321B,50.00,0%,0.00,50.00,2026-Q1,posted",
                "2026-03-03,Liffey Print Services,IE1111111C,80.00,EXEMPT,0.00,80.00,2026-Q1,posted",
                "2026-03-04,Bennett Logistics,IE2222222D,40.00,23%,9.20,49.20,2026-Q1,posted",
            ]
        ),
        encoding="utf-8",
    )
    return ledger


def test_clean_return(tmp_path):
    result = _run("clean", tmp_path)

    assert result.success is True
    assert result.run.status.value == "DRAFT_READY"
    assert result.requires_review is False
    assert result.findings == []
    assert result.draft_return is not None
    assert result.draft_return.standard_vat == result.draft_return.adjusted_total_vat

    for path in result.report_paths.values():
        assert Path(path).exists()
    assert Path(result.json_log_path).exists()


def test_mixed_vat_rates(tmp_path):
    result = _run("mixed_rates", tmp_path)

    assert result.success is True
    assert result.run.status.value == "DRAFT_READY"
    assert result.draft_return is not None
    assert result.draft_return.standard_net > 0
    assert result.draft_return.zero_net > 0
    assert result.draft_return.exempt_net > 0


def test_rounding_discrepancy_flagged(tmp_path):
    result = _run("rounding_discrepancy", tmp_path)

    codes = {finding.code for finding in result.findings}
    assert "ROUNDING_DISCREPANCY" in codes
    assert result.requires_review is False


def test_late_filing_risk_flagged(tmp_path):
    result = _run("late_filing_risk", tmp_path)

    codes = {finding.code for finding in result.findings}
    assert "LATE_FILING_RISK" in codes
    assert result.requires_review is True


def test_missing_transactions_flagged(tmp_path):
    result = _run("missing_transactions", tmp_path)

    codes = {finding.code for finding in result.findings}
    assert "MISSING_TRANSACTION" in codes
    assert result.run.status.value == "REVIEW_REQUIRED"


def test_duplicate_transactions_flagged(tmp_path):
    result = _run("duplicate_transactions", tmp_path)

    codes = {finding.code for finding in result.findings}
    assert "DUPLICATE_TRANSACTION" in codes
    assert result.run.status.value == "REVIEW_REQUIRED"


def test_engine_accepts_transaction_and_ledger_paths(tmp_path):
    ledger = _write_ledger(tmp_path)
    engine = VATReturnEngine()
    output_dir = tmp_path / "output"
    logs_dir = tmp_path / "logs"

    result = engine.run(
        str(FIXTURE_DIR / "clean.csv"),
        str(ledger),
        output_dir=str(output_dir),
        logs_dir=str(logs_dir),
    )

    assert result.success is True
    assert result.run.ledger_count == 4
    assert result.run.ledger_source_name == ledger.name
    assert Path(result.json_log_path).exists()


def test_route_runs_end_to_end(tmp_path):
    source_file = FIXTURE_DIR / "clean.csv"
    ledger = _write_ledger(tmp_path)
    response = client.post(
        "/api/agents/vat-return-preparation/run/files",
        params={
            "transaction_file_path": str(source_file),
            "ledger_file_path": str(ledger),
            "output_dir": str(tmp_path / "route_output"),
            "logs_dir": str(tmp_path / "route_logs"),
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["run"]["status"] == "DRAFT_READY"
    assert payload["run"]["ledger_count"] == 4
    assert Path(payload["json_log_path"]).exists()


def test_upload_route_accepts_transaction_and_ledger_files(tmp_path):
    source_file = FIXTURE_DIR / "clean.csv"
    ledger = _write_ledger(tmp_path)

    with source_file.open("rb") as source_handle, ledger.open("rb") as ledger_handle:
        response = client.post(
            "/api/agents/vat-return-preparation/run",
            files={
                "transaction_file": (source_file.name, source_handle, "text/csv"),
                "ledger_file": (ledger.name, ledger_handle, "text/csv"),
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["run"]["status"] == "DRAFT_READY"
    assert payload["run"]["ledger_count"] == 4
