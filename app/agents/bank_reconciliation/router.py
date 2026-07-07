from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from app.config import Environment, settings
from app.models.database import get_sqlite_session
from app.agents.bank_reconciliation.agent import agent
from app.schemas.exceptions import (
    ApproveRequest,
    ExceptionDetail,
    ExceptionSummary,
    OverrideRequest,
    RejectRequest,
    ActionHistoryEntry,
)
from app.schemas.audit import AuditEventListResponse, ChainVerificationResponse
from app.services import exception_workflow as _wf

router = APIRouter(prefix="/bank-reconciliation", tags=["Agent 1 - Bank Reconciliation"])


# ---------------------------------------------------------------------------
# Dependency: database session
# ---------------------------------------------------------------------------

def get_db():
    """Yield a SQLAlchemy session; close it when the request is done."""
    session = get_sqlite_session()
    try:
        yield session
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Existing endpoints — unchanged contracts
# ---------------------------------------------------------------------------

@router.get("")
def bank_reconciliation_overview():
    return agent.status_payload()


@router.get("/status")
def bank_reconciliation_status():
    return agent.status_payload()


@router.get("/logs")
def bank_reconciliation_logs(limit: int = 200):
    return JSONResponse(content=agent.collect_logs(limit=limit))


@router.post("/run")
async def bank_reconciliation_run(
    bank_statement: UploadFile = File(..., description="Bank statement file (CSV)"),
    ledger: UploadFile = File(..., description="Internal ledger file (CSV/XLSX)"),
    db=Depends(get_db),
):
    return JSONResponse(content=await agent.run_from_uploads(bank_statement, ledger, db_session=db))


@router.post("/run/files")
async def bank_reconciliation_run_from_paths(
    bank_file_path: str,
    ledger_file_path: str,
    output_dir: str = "output",
    db=Depends(get_db),
):
    if settings.environment == Environment.PRODUCTION:
        raise HTTPException(
            status_code=403,
            detail="Direct file path access is not available in production",
        )

    return JSONResponse(
        content=agent.run_from_paths_payload(bank_file_path, ledger_file_path, output_dir, db_session=db)
    )


# ---------------------------------------------------------------------------
# Exception workflow endpoints
# ---------------------------------------------------------------------------

@router.get("/exceptions", response_model=list[ExceptionSummary])
def list_exceptions(
    run_id: Optional[str] = None,
    status: Optional[str] = None,
    db=Depends(get_db),
):
    return _wf.list_exceptions(db, run_id=run_id, status=status)


@router.get("/exceptions/{exception_id}", response_model=ExceptionDetail)
def get_exception(exception_id: str, db=Depends(get_db)):
    try:
        return _wf.get_exception(db, exception_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/exceptions/{exception_id}/approve", response_model=ActionHistoryEntry)
def approve_exception(exception_id: str, body: ApproveRequest, db=Depends(get_db)):
    try:
        action = _wf.approve_exception(db, exception_id, body)
        db.commit()
        return ActionHistoryEntry.model_validate(action)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/exceptions/{exception_id}/reject", response_model=ActionHistoryEntry)
def reject_exception(exception_id: str, body: RejectRequest, db=Depends(get_db)):
    try:
        action = _wf.reject_exception(db, exception_id, body)
        db.commit()
        return ActionHistoryEntry.model_validate(action)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/exceptions/{exception_id}/override", response_model=ActionHistoryEntry)
def override_exception(exception_id: str, body: OverrideRequest, db=Depends(get_db)):
    try:
        action = _wf.override_exception(db, exception_id, body)
        db.commit()
        return ActionHistoryEntry.model_validate(action)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/exceptions/{exception_id}/history", response_model=list[ActionHistoryEntry])
def get_exception_history(exception_id: str, db=Depends(get_db)):
    try:
        return _wf.get_exception_history(db, exception_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ---------------------------------------------------------------------------
# Audit event endpoints
# ---------------------------------------------------------------------------

@router.get(
    "/runs/{run_id}/events/verify",
    response_model=ChainVerificationResponse,
    summary="Verify hash-chain integrity for a run's audit events",
)
def verify_run_audit_chain(run_id: str, db=Depends(get_db)):
    """
    Recompute the SHA-256 hash chain for every audit event in the run and
    report whether the chain is intact.

    Returns valid=true with event_count=0 for runs that have no audit events
    (e.g. runs executed before the audit system was deployed, or unknown IDs).
    """
    return agent.verify_run_event_chain(run_id, db)


@router.get(
    "/runs/{run_id}/events",
    response_model=AuditEventListResponse,
    summary="List audit events for a reconciliation run",
)
def list_run_audit_events(run_id: str, db=Depends(get_db)):
    """
    Return all tamper-evident audit events recorded for the given run,
    ordered by sequence_number ascending.

    Returns an empty events list for unknown or uneventful run IDs.
    """
    return agent.list_run_events(run_id, db)


@router.get(
    "/exceptions/{exception_id}/events",
    response_model=AuditEventListResponse,
    summary="List audit events for a specific exception entity",
)
def list_exception_audit_events(exception_id: str, db=Depends(get_db)):
    """
    Return all audit events whose target_entity_id matches the given
    exception_id, ordered by timestamp then sequence_number ascending.

    This covers EXCEPTION_CREATED, EXCEPTION_APPROVED, EXCEPTION_REJECTED,
    and EXCEPTION_OVERRIDDEN events.  Returns an empty list for unknown IDs.
    """
    return agent.list_exception_events(exception_id, db)
