"""Validate an architecture model against Azure best practices.

Two layers of validation:

1. **Local structural checks** (deterministic): inspect the model for common
   reference-architecture gaps -- public ingress without a WAF, AI workloads
   without private endpoints, subnets without NSGs, etc. These produce the
   ``errors``/``warnings`` that drive strict-mode enforcement, so the behaviour
   is predictable and does not depend on parsing free-form guidance.

2. **Azure MCP guidance** (best-effort): spawn the official
   `@azure/mcp <https://learn.microsoft.com/azure/developer/azure-mcp-server/tools/azure-best-practices>`_
   server over stdio (read-only) and call its best-practices / Well-Architected
   / documentation tools, attaching the returned guidance as ``recommendations``.
   If Node/``npx`` or the package is unavailable the diagram pipeline still works;
   guidance is simply omitted with a note.

The strict-vs-warn decision itself lives in the caller (see ``server.py``):
``enforce_best_practices`` blocks rendering when ``errors`` is non-empty.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from dataclasses import dataclass, field

from .model import ArchitectureModel

logger = logging.getLogger("azure_diagram_mcp")

# Services we treat as "AI workloads" for private-endpoint / isolation checks.
_AI_SERVICES = {
    "FoundryAccount",
    "FoundryProject",
    "FoundryAgent",
    "OpenAI",
    "AIServices",
    "AISearch",
    "SearchServices",
}
# Services that should normally sit behind a private endpoint in a baseline.
# Foundry Project/Agent are logical children reached through the Foundry account
# endpoint, so they are intentionally excluded here.
_PE_RECOMMENDED = {
    "FoundryAccount",
    "OpenAI",
    "AIServices",
    "AISearch",
    "SearchServices",
    "KeyVault",
    "StorageAccount",
    "CosmosDB",
    "SQLDatabase",
    "ContainerRegistry",
    "Redis",
}
_EDGE_SERVICES = {"ApplicationGateway", "FrontDoor", "WebApplicationFirewall"}

_DEFAULT_NAMESPACES = ("bestpractices", "wellarchitectedframework", "documentation")
_MCP_PACKAGE = os.environ.get("AZURE_MCP_PACKAGE", "@azure/mcp@latest")


@dataclass
class ValidationResult:
    passed: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "errors": self.errors,
            "warnings": self.warnings,
            "recommendations": self.recommendations,
        }


def validate_model(
    model: ArchitectureModel,
    *,
    consult_azure_mcp: bool = True,
) -> ValidationResult:
    """Run local checks plus (optionally) Azure MCP guidance."""

    errors, warnings = _structural_findings(model)
    recommendations: list[str] = []

    if consult_azure_mcp:
        try:
            recommendations = _azure_mcp_guidance(model)
        except Exception as exc:  # never fail validation on guidance issues
            logger.info("Azure MCP guidance unavailable: %s", exc)
            recommendations = [
                "Azure MCP best-practices guidance was unavailable "
                f"({exc}). Structural checks still applied."
            ]

    return ValidationResult(
        passed=not errors,
        errors=errors,
        warnings=warnings,
        recommendations=recommendations,
    )


# -- local structural checks --------------------------------------------------


def _structural_findings(model: ArchitectureModel) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    services = _all_services(model)
    has_ai = bool(services & _AI_SERVICES)
    has_edge = bool(services & _EDGE_SERVICES)
    pe_targets = _private_endpoint_targets(model)

    # 1. Public ingress should be fronted by a WAF.
    ingress_from_internet = any(
        c.from_ in {"User", "Users", "Internet"} for c in model.connections
    )
    if ingress_from_internet and not has_edge:
        warnings.append(
            "Public ingress detected without an Application Gateway/WAF or Front "
            "Door. Front internet-facing traffic with a Web Application Firewall."
        )

    # 2. Sensitive services should be reached via private endpoints.
    for res in _platform_and_subnet_resources(model):
        if res.service in _PE_RECOMMENDED and res.name not in pe_targets:
            msg = (
                f"'{res.name}' ({res.service}) is not reached through a private "
                "endpoint; baseline architectures isolate PaaS data/AI services "
                "with Private Link."
            )
            (errors if has_ai and res.service in _AI_SERVICES else warnings).append(msg)

    # 3. Subnets hosting workloads should have an NSG.
    if model.vnet:
        for sn in model.vnet.subnets:
            if sn.resources and not sn.nsg:
                warnings.append(
                    f"Subnet '{sn.name}' hosts resources but has no NSG. Apply a "
                    "network security group to enforce subnet-level controls."
                )

    # 4. AI workloads should be network-isolated inside a VNet.
    if has_ai and model.vnet is None:
        errors.append(
            "AI/Foundry services are present but no VNet is defined. A baseline "
            "Azure AI Foundry architecture places resources in a private network."
        )

    return errors, warnings


def _all_services(model: ArchitectureModel) -> set[str]:
    out = {r.service for r in model.external} | {r.service for r in model.resources}
    if model.vnet:
        for sn in model.vnet.subnets:
            out |= {r.service for r in sn.resources}
            out |= {pe.service for pe in sn.private_endpoints}
    return out


def _platform_and_subnet_resources(model: ArchitectureModel):
    yield from model.resources
    if model.vnet:
        for sn in model.vnet.subnets:
            yield from sn.resources


def _private_endpoint_targets(model: ArchitectureModel) -> set[str]:
    targets: set[str] = set()
    if model.vnet:
        for sn in model.vnet.subnets:
            for pe in sn.private_endpoints:
                targets.add(pe.target)
    return targets


# -- Azure MCP integration ----------------------------------------------------


def _azure_mcp_guidance(model: ArchitectureModel) -> list[str]:
    """Best-effort call into the Azure MCP server; returns guidance snippets."""

    if os.environ.get("DISABLE_AZURE_MCP") == "1":
        return ["Azure MCP guidance disabled via DISABLE_AZURE_MCP=1."]
    if shutil.which("npx") is None:
        raise RuntimeError("`npx` (Node.js) not found on PATH")

    prompt = _summarize(model)
    return asyncio.run(_collect_guidance(prompt))


async def _collect_guidance(prompt: str) -> list[str]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    args = ["-y", _MCP_PACKAGE, "server", "start", "--read-only", "true"]
    for ns in _DEFAULT_NAMESPACES:
        args += ["--namespace", ns]

    params = StdioServerParameters(command="npx", args=args)
    findings: list[str] = []

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            wanted = [
                t.name
                for t in tools
                if "bestpractice" in t.name.lower()
                or "best_practice" in t.name.lower()
                or "wellarchitected" in t.name.lower()
            ][:3]
            for name in wanted:
                try:
                    result = await session.call_tool(name, {"intent": prompt})
                except Exception as exc:
                    logger.info("Azure MCP tool %s failed: %s", name, exc)
                    continue
                text = _result_text(result)
                if text:
                    findings.append(f"[{name}] {text[:1200]}")

    return findings or ["Azure MCP returned no best-practice guidance for this model."]


def _result_text(result) -> str:
    chunks: list[str] = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            chunks.append(text)
    return "\n".join(chunks).strip()


def _summarize(model: ArchitectureModel) -> str:
    services = sorted(_all_services(model))
    subnets = [sn.name for sn in model.vnet.subnets] if model.vnet else []
    pe = sorted(_private_endpoint_targets(model))
    return (
        "Review this Azure architecture for best practices and reference "
        f"architecture alignment. Title: {model.title}. "
        f"Services: {', '.join(services) or 'none'}. "
        f"VNet: {model.vnet.name if model.vnet else 'none'}. "
        f"Subnets: {', '.join(subnets) or 'none'}. "
        f"Private endpoints for: {', '.join(pe) or 'none'}. "
        "Focus on network isolation, private endpoints, WAF, managed identity, "
        "and Well-Architected security/reliability pillars."
    )
