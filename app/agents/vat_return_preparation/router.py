from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from app.agents.vat_return_preparation.engine import VATReturnEngine
from app.agents.vat_return_preparation.manifest import DESCRIPTOR
from app.config import Environment, settings

router = APIRouter(prefix="/vat-return-preparation", tags=["Agent 3 - VAT Return Preparation"])
engine = VATReturnEngine()
ROOT_DIR = Path(__file__).resolve().parents[3]
OUTPUT_DIR = ROOT_DIR / "output" / "vat_return_preparation"
LOGS_DIR = ROOT_DIR / "logs"


@router.get("")
def vat_return_preparation_overview():
    return {"agent": DESCRIPTOR.to_dict(), "ready": True}


@router.get("/status")
def vat_return_preparation_status():
    return {"agent": DESCRIPTOR.to_dict(), "ready": True}


@router.post("/run")
async def vat_return_preparation_run(
    transaction_file: UploadFile | None = File(None, description="VAT transaction CSV file"),
    ledger_file: UploadFile | None = File(None, description="Matching VAT ledger CSV file"),
    source_file: UploadFile | None = File(None, description="Legacy VAT source CSV file"),
):
    upload = transaction_file or source_file
    if upload is None:
        raise HTTPException(status_code=400, detail="Transaction file upload is required")
    with tempfile.TemporaryDirectory(prefix="vat_return_") as tmp_dir:
        temp_path = Path(tmp_dir) / (upload.filename or "vat_input.csv")
        temp_path.write_bytes(await upload.read())
        ledger_path = None
        if ledger_file is not None:
            ledger_path = Path(tmp_dir) / (ledger_file.filename or "vat_ledger.csv")
            ledger_path.write_bytes(await ledger_file.read())
        result = engine.run(
            str(temp_path),
            str(ledger_path) if ledger_path else None,
            output_dir=str(OUTPUT_DIR),
            logs_dir=str(LOGS_DIR),
        )
        return JSONResponse(content=result.to_dict())


@router.post("/run/files")
def vat_return_preparation_run_from_paths(
    transaction_file_path: str | None = None,
    ledger_file_path: str | None = None,
    source_file_path: str | None = None,
    output_dir: str = str(OUTPUT_DIR),
    logs_dir: str = str(LOGS_DIR),
):
    transaction_path = transaction_file_path or source_file_path
    if settings.environment == Environment.PRODUCTION:
        raise HTTPException(
            status_code=403,
            detail="Direct file path access is not available in production",
        )
    if not transaction_path:
        raise HTTPException(status_code=400, detail="Transaction file path is required")
    if not Path(transaction_path).exists():
        raise HTTPException(status_code=404, detail=f"File not found: {transaction_path}")
    if ledger_file_path and not Path(ledger_file_path).exists():
        raise HTTPException(status_code=404, detail=f"File not found: {ledger_file_path}")
    result = engine.run(transaction_path, ledger_file_path, output_dir=output_dir, logs_dir=logs_dir)
    return JSONResponse(content=result.to_dict())
