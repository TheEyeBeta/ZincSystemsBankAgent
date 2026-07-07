from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from app.agents.invoice_capture.agent import agent
from app.config import Environment, settings

router = APIRouter(prefix="/invoice-capture", tags=["Agent 2 - Invoice Capture"])


@router.get("")
def invoice_capture_overview():
    return agent.status_payload()


@router.get("/status")
def invoice_capture_status():
    return agent.status_payload()


@router.get("/logs")
def invoice_capture_logs(limit: int = 200):
    return JSONResponse(content=agent.collect_logs(limit=limit))


@router.post("/run")
async def invoice_capture_run(
    invoice_file: UploadFile | None = File(None, description="Invoice capture batch file (JSON or CSV)"),
    ledger_file: UploadFile | None = File(None, description="Matching purchase ledger file (CSV)"),
):
    if invoice_file is None:
        raise HTTPException(
            status_code=400,
            detail=agent.compatibility_detail("Invoice file upload is required."),
        )
    return JSONResponse(content=await agent.run_from_uploads(invoice_file, ledger_file))


@router.post("/run/files")
async def invoice_capture_run_from_paths(
    invoice_file_path: str | None = None,
    ledger_file_path: str | None = None,
    output_dir: str = "output",
):
    if not invoice_file_path:
        raise HTTPException(
            status_code=400,
            detail=agent.compatibility_detail("Invoice file path is required."),
        )
    if settings.environment == Environment.PRODUCTION:
        raise HTTPException(
            status_code=403,
            detail="Direct file path access is not available in production",
        )

    return JSONResponse(
        content=agent.serialize_result(
            agent.run_from_paths(invoice_file_path, ledger_file_path, output_dir)
        )
    )
