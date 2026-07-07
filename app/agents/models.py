from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class AgentLayerDefinition:
    """Describes one layer in an agent pipeline."""

    key: str
    name: str
    responsibility: str


@dataclass(frozen=True, slots=True)
class AgentDescriptor:
    """Metadata used to expose an agent in the platform registry."""

    agent_id: str
    agent_number: int
    slug: str
    name: str
    status: str
    implementation_state: str
    summary: str
    architecture_document: str
    scope_boundaries: tuple[str, ...]
    layers: tuple[AgentLayerDefinition, ...]
    outputs: tuple[str, ...]
    legacy_endpoints: tuple[str, ...] = ()
    planned_phases: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
