"""Tests confirming that the legacy reconciliation routes return 410 Gone."""

import io

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_reconcile_returns_410():
    dummy = io.BytesIO(b"date,amount,description\n2024-01-01,100.00,test")
    response = client.post(
        "/reconcile",
        files={
            "bank_statement": ("bank.csv", dummy, "text/csv"),
            "ledger": ("ledger.csv", io.BytesIO(b"date,amount,description\n2024-01-01,100.00,test"), "text/csv"),
        },
    )
    assert response.status_code == 410


def test_reconcile_files_returns_410():
    response = client.post(
        "/reconcile/files",
        params={"bank_file_path": "dummy.csv", "ledger_file_path": "dummy.csv"},
    )
    assert response.status_code == 410
