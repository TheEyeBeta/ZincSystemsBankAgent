"""Agent 4 package."""

from app.agents.payroll_processing.agent import agent
from app.agents.payroll_processing.engine import PayrollEngine, PayrollProcessingEngine
from app.agents.payroll_processing.manifest import DESCRIPTOR
from app.agents.payroll_processing.router import router

__all__ = ["agent", "router", "DESCRIPTOR", "PayrollEngine", "PayrollProcessingEngine"]
