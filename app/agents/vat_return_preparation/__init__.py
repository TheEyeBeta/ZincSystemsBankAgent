"""Agent 3 package."""

from app.agents.vat_return_preparation.engine import VATReturnEngine, VatReturnPreparationEngine
from app.agents.vat_return_preparation.manifest import DESCRIPTOR

__all__ = ["DESCRIPTOR", "VATReturnEngine", "VatReturnPreparationEngine"]
