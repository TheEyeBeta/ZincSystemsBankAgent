import importlib

from fastapi.testclient import TestClient

from app.agents.registry import get_agent_descriptor, list_agent_descriptors
from app.config import Environment, settings
from app.main import app

client = TestClient(app)
payroll_agent_module = importlib.import_module("app.agents.payroll_processing.agent")


def test_registry_exposes_four_agents():
    descriptors = list_agent_descriptors()
    assert [descriptor.agent_number for descriptor in descriptors] == [1, 2, 3, 4]
    assert {descriptor.agent_id for descriptor in descriptors} == {
        "bank_reconciliation",
        "invoice_capture",
        "vat_return_preparation",
        "payroll_processing",
    }


def test_bank_agent_is_marked_implemented():
    descriptor = get_agent_descriptor("bank-reconciliation")
    assert descriptor.implementation_state == "implemented"
    assert "/reconcile" in descriptor.legacy_endpoints


def test_agents_endpoint_lists_every_agent():
    response = client.get("/api/agents")
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 4
    assert {agent["slug"] for agent in payload["agents"]} == {
        "bank-reconciliation",
        "invoice-capture",
        "vat-return-preparation",
        "payroll-processing",
    }


def test_root_page_renders_futuristic_platform_ui():
    response = client.get("/")
    assert response.status_code == 200
    assert "Clean control surface for four specialized workflows." in response.text
    assert "Open Agent Registry" in response.text
    assert "Bank Reconciliation" in response.text


def test_invoice_capture_missing_input_is_bad_request():
    response = client.post("/api/agents/invoice-capture/run")
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["agent"]["agent_id"] == "invoice_capture"
    assert detail["ready"] is False


def test_invoice_file_path_run_blocked_in_production(monkeypatch):
    monkeypatch.setattr(settings, "environment", Environment.PRODUCTION)
    response = client.post("/api/agents/invoice-capture/run/files")
    assert response.status_code == 400

    response = client.post(
        "/api/agents/invoice-capture/run/files",
        params={"invoice_file_path": "missing.json"},
    )
    assert response.status_code == 403


def test_vat_file_path_run_blocked_in_production(monkeypatch):
    monkeypatch.setattr(settings, "environment", Environment.PRODUCTION)
    response = client.post("/api/agents/vat-return-preparation/run/files", params={"source_file_path": "missing.csv"})
    assert response.status_code == 403


def test_payroll_file_path_run_blocked_in_production(monkeypatch):
    monkeypatch.setattr(settings, "environment", Environment.PRODUCTION)
    response = client.post(
        "/api/agents/payroll-processing/run/files",
        params={
            "employee_file_path": "employees.csv",
            "timesheet_file_path": "timesheets.csv",
        },
    )
    assert response.status_code == 403


def test_payroll_logs_are_scoped_to_payroll_json(monkeypatch, tmp_path):
    payroll_log = tmp_path / "payroll_20260330_010203.json"
    bank_log = tmp_path / "FILE_01_bank_20260330_015708.json"
    payroll_log.write_text('{"kind":"payroll"}', encoding="utf-8")
    bank_log.write_text('{"kind":"bank"}', encoding="utf-8")

    monkeypatch.setattr(payroll_agent_module, "LOGS_DIR", str(tmp_path))

    logs = payroll_agent_module.agent.collect_logs()
    assert logs == [{"kind": "payroll"}]
