"""Declarative architecture model for the reference-diagram pipeline.

This is the second pipeline (alongside the Graphviz ``diagrams`` DSL): the agent
supplies a structured model -- in JSON or YAML -- describing an Azure topology
(VNet, subnets, resources, private endpoints, connections) rather than Python
code. The model is rendered by the shared CAF layout engine into SVG/PNG and an
editable ``.vsdx`` (see :mod:`azure_diagram_mcp.renderers`).

The schema intentionally mirrors what a Visio reference architecture expresses
but Graphviz cannot: VNet -> Subnet -> Resource nesting, NSG boundaries,
dedicated private-endpoint nodes, and typed connectors.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ConnectionStyle = Literal["solid", "dashed", "dotted"]


class _Base(BaseModel):
    # Accept both the field name and its alias so agents can use the more
    # natural ``from``/``privateEndpoints`` keys or the pythonic names.
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class Resource(_Base):
    """A single Azure resource placed inside a subnet or at the platform tier."""

    name: str
    service: str
    label: str | None = None

    @property
    def display(self) -> str:
        return self.label or self.name


class PrivateEndpoint(_Base):
    """A private endpoint node, rendered inside the private-endpoint subnet."""

    service: str
    target: str
    name: str | None = None

    @property
    def node_name(self) -> str:
        return self.name or f"{self.target} PE"


class Zone(_Base):
    """An availability-zone band inside a subnet (purely a visual grouping)."""

    name: str
    resources: list[str] = Field(default_factory=list)


class Subnet(_Base):
    name: str
    nsg: bool = False
    resources: list[Resource] = Field(default_factory=list)
    private_endpoints: list[PrivateEndpoint] = Field(
        default_factory=list, alias="privateEndpoints"
    )
    zones: list[Zone] = Field(default_factory=list)


class VNet(_Base):
    name: str
    subnets: list[Subnet] = Field(default_factory=list)


class Connection(_Base):
    from_: str = Field(alias="from")
    to: str
    via: str | None = None
    style: ConnectionStyle = "solid"
    label: str | None = None


class Annotation(_Base):
    """A numbered workflow step anchored to a node (the ``1..7`` style markers)."""

    number: int
    target: str
    text: str | None = None


class ArchitectureModel(_Base):
    """Top-level reference-architecture description.

    ``external`` holds nodes outside the VNet (User, Internet, SaaS).
    ``resources`` holds platform/global services reached via private endpoints
    (Key Vault, Cosmos DB, AI Search, Foundry) that are not bound to a subnet.
    """

    title: str
    style_profile: str = Field(default="caf-default", alias="style_profile")
    external: list[Resource] = Field(default_factory=list)
    vnet: VNet | None = None
    resources: list[Resource] = Field(default_factory=list)
    connections: list[Connection] = Field(default_factory=list)
    annotations: list[Annotation] = Field(default_factory=list)

    @classmethod
    def from_text(cls, text: str) -> "ArchitectureModel":
        """Parse a model from a JSON or YAML string."""

        data = _loads(text)
        if not isinstance(data, dict):
            raise ValueError("Architecture model must be a JSON/YAML object.")
        return cls.model_validate(data)


def _loads(text: str) -> object:
    text = (text or "").strip()
    if not text:
        raise ValueError("No architecture model was provided.")
    # Prefer JSON; fall back to YAML for the friendlier authoring format.
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            import yaml
        except ModuleNotFoundError as exc:  # pragma: no cover - yaml is a dep
            raise ValueError(
                "Model is not valid JSON and PyYAML is unavailable to parse YAML."
            ) from exc
        return yaml.safe_load(text)
