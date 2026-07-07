from __future__ import annotations

from app.agents.models import AgentDescriptor


class ScaffoldedAgent:
    """Shared status payload for agents that are planned but not yet executable."""

    def __init__(self, descriptor: AgentDescriptor) -> None:
        self.descriptor = descriptor

    def status_payload(self) -> dict[str, object]:
        return {
            "agent": self.descriptor.to_dict(),
            "ready": False,
            "message": (
                f"{self.descriptor.name} is scaffolded in the repo, but its "
                "execution pipeline is not implemented yet."
            ),
        }

    def not_implemented_detail(self) -> dict[str, object]:
        next_phase = self.descriptor.planned_phases[0] if self.descriptor.planned_phases else None
        payload = self.status_payload()
        payload["next_build_phase"] = next_phase
        return payload
