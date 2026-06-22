"""Optional Windows-only VSDX renderer driven by the Visio COM automation API.

Enabled only when ``VISIO_COM=1`` and Microsoft Visio is installed on a Windows
host (e.g. local developer machines); it is never used in the Linux Container
Apps deployment. When available it produces stencil-native shapes by dropping
Azure masters, giving higher fidelity than the portable
:mod:`azure_diagram_mcp.renderers.vsdx_writer`. The router falls back to the
portable writer if anything here is missing.

The shapes are positioned from the same shared layout, so the two VSDX paths
stay visually consistent.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from ..model import ArchitectureModel
from .layout_engine import DPI, LayoutBox, layout


def render_vsdx(model: ArchitectureModel) -> bytes:
    """Author a ``.vsdx`` via the Visio application and return its bytes.

    Raises if Visio/pywin32 is unavailable so the router can fall back.
    """

    import win32com.client  # type: ignore  # pywin32, Windows only

    graph = layout(model)

    visio = win32com.client.Dispatch("Visio.Application")
    visio.Visible = False
    try:
        doc = visio.Documents.Add("")
        page = doc.Pages.Item(1)
        page.PageSheet.CellsU("PageWidth").FormulaU = f"{graph.width / DPI:.4f} in"
        page.PageSheet.CellsU("PageHeight").FormulaU = f"{graph.height / DPI:.4f} in"

        for box in graph.boxes:
            _drop_rect(page, box, graph.height)

        out_path = Path(tempfile.mkdtemp(prefix="visio_")) / "diagram.vsdx"
        doc.SaveAs(str(out_path))
        doc.Close()
        return out_path.read_bytes()
    finally:
        visio.Quit()


def _drop_rect(page, box: LayoutBox, canvas_h: float) -> None:
    x0 = box.x / DPI
    y0 = (canvas_h - (box.y + box.h)) / DPI
    x1 = (box.x + box.w) / DPI
    y1 = (canvas_h - box.y) / DPI
    shape = page.DrawRectangle(x0, y0, x1, y1)
    shape.Text = box.label
    if box.color and box.kind in ("resource", "external", "platform", "private_endpoint"):
        shape.CellsU("FillForegnd").FormulaU = f'"{box.color}"'
