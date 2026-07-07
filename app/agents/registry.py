from __future__ import annotations

from app.agents.bank_reconciliation.manifest import DESCRIPTOR as BANK_RECONCILIATION_DESCRIPTOR
from app.agents.invoice_capture.manifest import DESCRIPTOR as INVOICE_CAPTURE_DESCRIPTOR
from app.agents.models import AgentDescriptor
from app.agents.payroll_processing.manifest import DESCRIPTOR as PAYROLL_PROCESSING_DESCRIPTOR
from app.agents.vat_return_preparation.manifest import (
    DESCRIPTOR as VAT_RETURN_PREPARATION_DESCRIPTOR,
)

AGENT_DESCRIPTORS: tuple[AgentDescriptor, ...] = (
    BANK_RECONCILIATION_DESCRIPTOR,
    INVOICE_CAPTURE_DESCRIPTOR,
    VAT_RETURN_PREPARATION_DESCRIPTOR,
    PAYROLL_PROCESSING_DESCRIPTOR,
)


def list_agent_descriptors() -> list[AgentDescriptor]:
    return list(AGENT_DESCRIPTORS)


def get_agent_descriptor(agent_id: str) -> AgentDescriptor:
    normalised = agent_id.strip().lower().replace("-", "_")

    for descriptor in AGENT_DESCRIPTORS:
        if normalised in {
            descriptor.agent_id,
            descriptor.slug.replace("-", "_"),
        }:
            return descriptor

    raise KeyError(f"Unknown agent '{agent_id}'.")
