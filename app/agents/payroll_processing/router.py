from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from app.agents.payroll_processing.agent import agent
from app.config import Environment, settings

router = APIRouter(prefix="/payroll-processing", tags=["Agent 4 - Payroll Processing"])


@router.get("")
def payroll_processing_overview():
    return agent.status_payload()


@router.get("/status")
def payroll_processing_status():
    return agent.status_payload()


@router.get("/logs")
def payroll_processing_logs(limit: int = 200):
    return JSONResponse(content=agent.collect_logs(limit=limit))


@router.post("/run")
async def payroll_processing_run(
    payroll_file: UploadFile | None = File(None, description="Payroll export file (CSV)"),
    ledger_file: UploadFile | None = File(None, description="Matching payroll ledger file (CSV)"),
    employee_file: UploadFile | None = File(None, description="Legacy employee file (CSV)"),
    timesheet_file: UploadFile | None = File(None, description="Legacy timesheet file (CSV)"),
):
    if payroll_file is not None:
        return JSONResponse(content=await agent.run_payroll_uploads(payroll_file, ledger_file))
    if employee_file is None or timesheet_file is None:
        raise HTTPException(
            status_code=400,
            detail="Provide payroll_file for the new payroll flow or employee_file plus timesheet_file for the legacy flow",
        )
    return JSONResponse(content=await agent.run_from_uploads(employee_file, timesheet_file))


@router.post("/run/files")
def payroll_processing_run_from_paths(
    payroll_file_path: str | None = None,
    ledger_file_path: str | None = None,
    employee_file_path: str | None = None,
    timesheet_file_path: str | None = None,
    output_dir: str = "output",
):
    if settings.environment == Environment.PRODUCTION:
        raise HTTPException(
            status_code=403,
            detail="Direct file path access is not available in production",
        )
    if payroll_file_path:
        return JSONResponse(
            content=agent.serialize_result(agent.run_from_paths(payroll_file_path, ledger_file_path, output_dir))
        )
    return JSONResponse(
        content=agent.serialize_result(agent.run_legacy_paths(employee_file_path, timesheet_file_path, output_dir))
    )
