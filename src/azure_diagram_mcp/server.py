"""FastMCP server exposing Azure diagram generation over Streamable HTTP.

Tools
-----
* ``generate_diagram`` - validate + render agent-supplied ``diagrams`` DSL into a
  PNG, returned inline (base64) and, when storage is configured, persisted to
  Azure Blob Storage with a shareable URL.
* ``list_azure_components`` - discover importable ``diagrams.azure.*`` nodes.
* ``get_diagram_example`` - a worked DSL example to anchor generation.

Run with ``python -m azure_diagram_mcp.server`` (or the ``azure-diagram-mcp``
console script). The HTTP transport is mounted at ``/mcp`` and a ``/health``
endpoint is exposed for Container Apps probes.
"""

from __future__ import annotations

import logging
import os

from mcp.server.fastmcp import FastMCP, Image
from starlette.responses import JSONResponse

from . import __version__
from .assets_loader import list_style_profiles as _list_style_profiles
from .azure_mcp_client import validate_model
from .catalog import list_components
from .model import ArchitectureModel
from .renderer import DiagramRenderError, render_diagram
from .renderers import router
from .storage import load_config, upload_artifact, upload_diagram
from .validation import CodeValidationError

logger = logging.getLogger("azure_diagram_mcp")

mcp = FastMCP(
    "Azure Diagram MCP Server",
    stateless_http=True,
    instructions=(
        "Generate Azure architecture diagrams via two pipelines.\n\n"
        "1. Quick diagrams: write `diagrams` DSL "
        "(https://diagrams.mingrammer.com) importing Azure nodes from "
        "`diagrams.azure.*` inside a `with Diagram(...):` block and call "
        "`generate_diagram`. Use `list_azure_components` / `get_diagram_example`. "
        "Do **not** set layout/style yourself — the server injects the active "
        "style profile (`style_profile`, default `caf-default`). Focus on "
        "topology: nodes, clusters, and connections. Use `Edge(label=...)` "
        "for labels and `Edge(style=\"dashed\"|\"dotted\")` for connector "
        "semantics only.\n\n"
        "2. Reference architectures: supply a declarative JSON/YAML model "
        "(VNet, subnets, resources, private endpoints, connections) to "
        "`generate_reference_diagram` for Microsoft-style SVG/PNG plus an "
        "editable .vsdx. Use `get_model_example` for the schema and "
        "`list_style_profiles` for layout/style presets.\n\n"
        "When the user mentions 'best practice', 'reference architecture', "
        "'Well-Architected', 'WAF', or 'baseline', set "
        "`enforce_best_practices=true` so the model is validated against Azure "
        "guidance and rendering is blocked on structural errors. Otherwise "
        "validation runs in warn-only mode."
    ),
)


EXAMPLE_CODE = '''from diagrams import Diagram, Cluster, Edge
from diagrams.azure.network import ApplicationGateway
from diagrams.azure.web import AppServices
from diagrams.azure.security import KeyVaults
from diagrams.azure.database import SQLDatabases

# Layout and styling are applied by the server (style_profile=caf-default).
# Describe topology only — do not pass graph_attr, direction, show, or filename.

with Diagram("Azure Web App"):
    agw = ApplicationGateway("App Gateway")

    with Cluster("Application"):
        app = AppServices("App Service")

    kv = KeyVaults("Key Vault")
    db = SQLDatabases("SQL Database")

    agw >> Edge(label="HTTPS") >> app
    app >> kv
    app >> db
'''


@mcp.tool()
def generate_diagram(
    code: str,
    filename: str = "diagram",
    title: str | None = None,
    style_profile: str = "caf-default",
) -> list:
    """Render an Azure architecture diagram from ``diagrams`` DSL code.

    Args:
        code: Python source using the ``diagrams`` package. It must contain a
            ``with Diagram(...):`` block. Only imports from ``diagrams`` are
            permitted; the code runs in an isolated, restricted sandbox.
            Do not set ``graph_attr``, ``direction``, ``show``, or ``filename``
            — the server applies the active ``style_profile`` for consistent
            layout and styling.
        filename: Base name used for the persisted blob (``.png`` appended).
        title: Optional title that overrides the diagram's display name.
        style_profile: Bundled layout/style preset (default ``caf-default``).
            Call ``list_style_profiles`` to see available profiles.

    Returns:
        The rendered PNG inline, plus a text note with the shareable Blob URL
        when storage is configured.
    """

    try:
        result = render_diagram(code, title=title, style_profile=style_profile)
    except CodeValidationError as exc:
        return [f"Code rejected by safety policy.\n\n{exc}"]
    except DiagramRenderError as exc:
        return [f"Failed to render diagram.\n\n{exc}"]

    contents: list = [Image(data=result.png_bytes, format="png")]

    try:
        url = upload_diagram(result.png_bytes, filename, load_config())
    except Exception as exc:  # storage is best-effort; never fail the render
        logger.warning("Blob upload failed: %s", exc)
        contents.append(
            "Diagram rendered. (Blob upload failed; returning inline image "
            f"only: {exc})"
        )
        return contents

    if url:
        contents.append(f"Diagram rendered and saved. Shareable URL: {url}")
    else:
        contents.append(
            "Diagram rendered (inline). Blob storage is not configured, so no "
            "shareable URL was created."
        )

    return contents


@mcp.tool()
def list_azure_components(category: str | None = None) -> dict:
    """List importable Azure node classes from the ``diagrams`` package.

    Args:
        category: Optional category such as ``compute``, ``network``,
            ``database``, ``web``, ``storage``, ``security``, ``identity``,
            ``integration``, or ``analytics``. Omit to list everything.

    Returns:
        A mapping of category name to the list of node class names that can be
        imported via ``from diagrams.azure.<category> import <Name>``.
    """

    try:
        return list_components(category)
    except KeyError as exc:
        return {"error": str(exc)}


@mcp.tool()
def get_diagram_example() -> str:
    """Return a worked ``diagrams`` DSL example for an Azure web app."""

    return EXAMPLE_CODE


EXAMPLE_MODEL = '''title: Azure AI Foundry Reference
style_profile: caf-default
external:
  - { name: User, service: User }
resources:
  - { name: Key Vault, service: KeyVault }
  - { name: Cosmos DB, service: CosmosDB }
  - { name: Foundry, service: FoundryAccount }
vnet:
  name: hub-vnet
  subnets:
    - name: Application Gateway subnet
      nsg: true
      resources:
        - { name: App Gateway, service: ApplicationGateway }
    - name: Application subnet
      nsg: true
      resources:
        - { name: App Service, service: AppService }
    - name: Private endpoint subnet
      nsg: true
      privateEndpoints:
        - { service: KeyVault, target: Key Vault }
        - { service: CosmosDB, target: Cosmos DB }
        - { service: FoundryAccount, target: Foundry }
connections:
  - { from: User, to: App Gateway, style: solid, label: HTTPS }
  - { from: App Gateway, to: App Service, style: solid }
  - { from: App Service, to: Key Vault, via: Key Vault PE, style: solid }
  - { from: App Service, to: Foundry, via: Foundry PE, style: dashed }
annotations:
  - { number: 1, target: App Gateway, text: Ingress }
  - { number: 2, target: App Service, text: Workload }
'''


# ---------------------------------------------------------------------------
# Pipeline 2 (declarative reference-diagram) is temporarily disabled.
# All diagram generation is routed through pipeline 1 (generate_diagram).
# The underlying implementation modules are intact; re-enable by restoring
# the @mcp.tool() decorators and the _append_findings helper below.
# ---------------------------------------------------------------------------

def _pipeline2_disabled_notice() -> list:
    return [
        "The declarative reference-diagram pipeline (pipeline 2) is currently "
        "disabled. Please use `generate_diagram` with `diagrams` DSL code instead. "
        "Call `get_diagram_example` for a worked example, or "
        "`list_azure_components` to browse available Azure service nodes."
    ]


@mcp.tool()
def list_style_profiles() -> dict:
    """List bundled layout/style presets for ``generate_diagram``.

    Returns:
        Available profile names. The default is ``caf-default`` (CAF reference
        architecture visual language). Agents should not hard-code styling —
        pass ``style_profile`` to ``generate_diagram`` instead.
    """

    return {"style_profiles": _list_style_profiles(), "default": "caf-default"}


def validate_architecture_model(  # not registered as MCP tool
    model: str, consult_azure_mcp: bool = True
) -> dict:
    return {"error": "Pipeline 2 is currently disabled."}


def generate_reference_diagram(  # not registered as MCP tool
    model: str,
    filename: str = "diagram",
    formats: list[str] | None = None,
    enforce_best_practices: bool = False,
) -> list:
    return _pipeline2_disabled_notice()


def get_model_example(  # not registered as MCP tool
    style_profile: str | None = None,
) -> str:
    return "Pipeline 2 is currently disabled."


def _append_findings(contents: list, findings, enforced: bool) -> None:
    if findings.errors or findings.warnings or findings.recommendations:
        mode = "strict" if enforced else "warn-only"
        lines = [f"Best-practice validation ({mode}):"]
        lines += [f"  ERROR: {e}" for e in findings.errors]
        lines += [f"  warning: {w}" for w in findings.warnings]
        for r in findings.recommendations:
            lines.append(f"  guidance: {r}")
        contents.append("\n".join(lines))


@mcp.custom_route("/health", methods=["GET"])
async def health(_request):  # noqa: ANN001 - starlette request
    return JSONResponse({"status": "ok", "version": __version__})


def build_app():
    """Return the Starlette ASGI app serving the MCP Streamable HTTP transport."""

    return mcp.streamable_http_app()


def main() -> None:
    import uvicorn

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    logger.info("Starting Azure Diagram MCP Server on %s:%s (/mcp)", host, port)
    uvicorn.run(build_app(), host=host, port=port)


if __name__ == "__main__":
    main()
