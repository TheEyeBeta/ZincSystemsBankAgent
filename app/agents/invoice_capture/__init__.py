"""Agent 2 package."""

from app.agents.invoice_capture.agent import agent
from app.agents.invoice_capture.manifest import DESCRIPTOR

__all__ = ["agent", "DESCRIPTOR"]
