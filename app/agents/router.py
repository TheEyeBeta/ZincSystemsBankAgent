from fastapi import APIRouter, HTTPException

from app.agents.bank_reconciliation.router import router as bank_reconciliation_router
from app.agents.invoice_capture.router import router as invoice_capture_router
from app.agents.payroll_processing.router import router as payroll_processing_router
from app.agents.registry import get_agent_descriptor, list_agent_descriptors
from app.agents.vat_return_preparation.router import (
    router as vat_return_preparation_router,
)

router = APIRouter(prefix="/api/agents", tags=["Agents"])


@router.get("")
def list_agents():
    agents = [descriptor.to_dict() for descriptor in list_agent_descriptors()]
    return {"count": len(agents), "agents": agents}


router.include_router(bank_reconciliation_router)
router.include_router(invoice_capture_router)
router.include_router(vat_return_preparation_router)
router.include_router(payroll_processing_router)


@router.get("/{agent_id}")
def get_agent(agent_id: str):
    try:
        return get_agent_descriptor(agent_id).to_dict()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
