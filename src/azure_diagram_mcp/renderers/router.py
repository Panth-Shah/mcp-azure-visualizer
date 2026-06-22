"""Route a model through layout and the requested output formats.

The router is the single entry point for the reference-architecture pipeline. It
computes the shared layout once and renders each requested format from it. The
optional Windows Visio COM path replaces the from-scratch VSDX writer only when
``VISIO_COM=1`` and Visio is actually available.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

from ..model import ArchitectureModel
from . import svg_renderer, vsdx_writer
from .layout_engine import layout

logger = logging.getLogger("azure_diagram_mcp")

SUPPORTED_FORMATS = ("svg", "png", "vsdx")


@dataclass
class RenderArtifacts:
    svg: str | None = None
    png: bytes | None = None
    vsdx: bytes | None = None
    notes: list[str] = field(default_factory=list)


def render(model: ArchitectureModel, formats: list[str] | None = None) -> RenderArtifacts:
    formats = [f.lower() for f in (formats or ["svg", "vsdx"])]
    unknown = [f for f in formats if f not in SUPPORTED_FORMATS]
    if unknown:
        raise ValueError(
            f"Unsupported format(s): {', '.join(unknown)}. "
            f"Choose from {', '.join(SUPPORTED_FORMATS)}."
        )

    graph = layout(model)
    artifacts = RenderArtifacts()

    svg = svg_renderer.render_svg(graph)
    # SVG underpins inline display and PNG, so keep it even if not requested.
    if "svg" in formats or "png" in formats:
        artifacts.svg = svg

    if "png" in formats:
        png = svg_renderer.render_png(svg)
        if png is None:
            artifacts.notes.append(
                "PNG export unavailable (cairosvg not installed); returning SVG."
            )
        artifacts.png = png

    if "vsdx" in formats:
        artifacts.vsdx = _render_vsdx(model, graph, artifacts)

    return artifacts


def _render_vsdx(model, graph, artifacts: RenderArtifacts) -> bytes:
    if os.environ.get("VISIO_COM") == "1":
        try:
            from . import visio_com

            return visio_com.render_vsdx(model)
        except Exception as exc:  # fall back to the portable writer
            logger.info("Visio COM path unavailable, using VSDX writer: %s", exc)
            artifacts.notes.append(
                f"Visio COM rendering failed ({exc}); used portable VSDX writer."
            )
    return vsdx_writer.render_vsdx(graph)
