"""Write a :class:`LayoutGraph` to an editable ``.vsdx`` from scratch.

A VSDX file is an Open Packaging Convention (OPC) ZIP of XML parts. Rather than
customizing a bundled baseline drawing, this module emits a complete, minimal
package whose shapes are positioned from the computed layout. Everything opens
in Microsoft Visio as ordinary editable rectangles, text, and connectors.

Only the parts Visio needs are written:
``[Content_Types].xml`` -> ``visio/document.xml`` -> ``visio/pages/pages.xml``
-> ``visio/pages/page1.xml`` (plus the relationship parts that link them).

Visio uses inches with a bottom-left origin, so layout pixels are divided by the
DPI constant and the Y axis is flipped.
"""

from __future__ import annotations

import io
import math
import zipfile
from xml.sax.saxutils import escape

from .layout_engine import LayoutBox, LayoutGraph

DPI = 96.0  # layout pixels per inch

_LINE_PATTERN = {"solid": 1, "dashed": 2, "dotted": 4}

NS_MAIN = "http://schemas.microsoft.com/office/visio/2012/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def render_vsdx(graph: LayoutGraph) -> bytes:
    """Return the bytes of a ``.vsdx`` package rendering ``graph``."""

    page_w = graph.width / DPI
    page_h = graph.height / DPI
    shapes_xml = _shapes(graph)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _ROOT_RELS)
        z.writestr("visio/document.xml", _DOCUMENT)
        z.writestr("visio/_rels/document.xml.rels", _DOCUMENT_RELS)
        z.writestr("visio/pages/pages.xml", _pages(page_w, page_h))
        z.writestr("visio/pages/_rels/pages.xml.rels", _PAGES_RELS)
        z.writestr(
            "visio/pages/page1.xml",
            _PAGE_TEMPLATE.format(shapes=shapes_xml),
        )
    return buffer.getvalue()


# -- shape emission -----------------------------------------------------------


def _shapes(graph: LayoutGraph) -> str:
    out: list[str] = []
    next_id = _counter()

    # Containers first (drawn underneath), then connectors, then nodes/labels.
    for box in graph.boxes:
        if box.kind == "vnet":
            out.append(_rect_shape(next_id(), box, graph.height, graph.style["vnet"]["fill"], graph.style["vnet"]["border"], top_text=True))
    for box in graph.boxes:
        if box.kind == "subnet":
            out.append(_rect_shape(next_id(), box, graph.height, graph.style["subnet"]["fill"], graph.style["subnet"]["border"], top_text=True, dashed=True))

    for conn in graph.connectors:
        if conn.points:
            out.append(_line_shape(next_id(), conn, graph.height, graph.style))

    for box in graph.boxes:
        if box.kind in ("resource", "external", "platform", "private_endpoint"):
            fill = box.color or "#0078D4"
            label = box.label if not box.abbr else f"{box.abbr}\n{box.label}"
            out.append(_rect_shape(next_id(), box, graph.height, fill, fill, text=label, text_color="#FFFFFF"))

    return "\n".join(out)


def _rect_shape(
    sid: int,
    box: LayoutBox,
    canvas_h: float,
    fill: str,
    line: str,
    *,
    text: str | None = None,
    text_color: str = "#202020",
    top_text: bool = False,
    dashed: bool = False,
) -> str:
    pin_x = (box.x + box.w / 2) / DPI
    pin_y = (canvas_h - (box.y + box.h / 2)) / DPI
    w = box.w / DPI
    h = box.h / DPI
    label = escape(text if text is not None else box.label)
    valign = 0 if top_text else 1
    line_pattern = 2 if dashed else 1

    return f"""<Shape ID="{sid}" Type="Shape">
  <Cell N="PinX" V="{pin_x:.4f}"/>
  <Cell N="PinY" V="{pin_y:.4f}"/>
  <Cell N="Width" V="{w:.4f}"/>
  <Cell N="Height" V="{h:.4f}"/>
  <Cell N="LocPinX" V="{w / 2:.4f}" F="Width*0.5"/>
  <Cell N="LocPinY" V="{h / 2:.4f}" F="Height*0.5"/>
  <Cell N="Angle" V="0"/>
  <Cell N="FillForegnd" V="{fill}"/>
  <Cell N="FillPattern" V="1"/>
  <Cell N="LineColor" V="{line}"/>
  <Cell N="LinePattern" V="{line_pattern}"/>
  <Cell N="LineWeight" V="0.013"/>
  <Cell N="Rounding" V="0.06"/>
  <Cell N="VerticalAlign" V="{valign}"/>
  <Cell N="Char.Color" V="{text_color}"/>
  <Section N="Geometry" IX="0">
    <Cell N="NoFill" V="0"/>
    <Cell N="NoLine" V="0"/>
    <Row T="RelMoveTo" IX="1"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>
    <Row T="RelLineTo" IX="2"><Cell N="X" V="1"/><Cell N="Y" V="0"/></Row>
    <Row T="RelLineTo" IX="3"><Cell N="X" V="1"/><Cell N="Y" V="1"/></Row>
    <Row T="RelLineTo" IX="4"><Cell N="X" V="0"/><Cell N="Y" V="1"/></Row>
    <Row T="RelLineTo" IX="5"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>
  </Section>
  <Text>{label}</Text>
</Shape>"""


def _line_shape(sid: int, conn, canvas_h: float, style: dict) -> str:
    bx, by = conn.points[0]
    ex, ey = conn.points[-1]
    begin_x = bx / DPI
    begin_y = (canvas_h - by) / DPI
    end_x = ex / DPI
    end_y = (canvas_h - ey) / DPI
    dx = end_x - begin_x
    dy = end_y - begin_y
    length = math.hypot(dx, dy) or 0.0001
    angle = math.atan2(dy, dx)
    color = style["connectors"][conn.style]["color"]
    pattern = _LINE_PATTERN.get(conn.style, 1)

    return f"""<Shape ID="{sid}" Type="Shape">
  <Cell N="PinX" V="{begin_x:.4f}"/>
  <Cell N="PinY" V="{begin_y:.4f}"/>
  <Cell N="Width" V="{length:.4f}"/>
  <Cell N="Height" V="0"/>
  <Cell N="LocPinX" V="0"/>
  <Cell N="LocPinY" V="0"/>
  <Cell N="Angle" V="{angle:.4f}"/>
  <Cell N="BeginX" V="{begin_x:.4f}"/>
  <Cell N="BeginY" V="{begin_y:.4f}"/>
  <Cell N="EndX" V="{end_x:.4f}"/>
  <Cell N="EndY" V="{end_y:.4f}"/>
  <Cell N="LineColor" V="{color}"/>
  <Cell N="LinePattern" V="{pattern}"/>
  <Cell N="LineWeight" V="0.015"/>
  <Cell N="EndArrow" V="13"/>
  <Section N="Geometry" IX="0">
    <Cell N="NoFill" V="1"/>
    <Row T="MoveTo" IX="1"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>
    <Row T="LineTo" IX="2"><Cell N="X" V="{length:.4f}" F="Width*1"/><Cell N="Y" V="0"/></Row>
  </Section>
</Shape>"""


def _counter():
    state = {"n": 0}

    def nxt() -> int:
        state["n"] += 1
        return state["n"]

    return nxt


# -- static package parts -----------------------------------------------------

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/visio/document.xml" ContentType="application/vnd.ms-visio.drawing.main+xml"/>
  <Override PartName="/visio/pages/pages.xml" ContentType="application/vnd.ms-visio.pages+xml"/>
  <Override PartName="/visio/pages/page1.xml" ContentType="application/vnd.ms-visio.page+xml"/>
</Types>"""

_ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/document" Target="visio/document.xml"/>
</Relationships>"""

_DOCUMENT = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<VisioDocument xmlns="{NS_MAIN}" xmlns:r="{NS_REL}" xml:space="preserve">
  <DocumentSettings TopPage="0" DefaultTextStyle="0" DefaultLineStyle="0" DefaultFillStyle="0" DefaultGuideStyle="0"/>
  <FaceNames>
    <FaceName ID="1" Name="Segoe UI"/>
  </FaceNames>
  <StyleSheets>
    <StyleSheet ID="0" NameU="No Style" Name="No Style"/>
  </StyleSheets>
</VisioDocument>"""

_DOCUMENT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/pages" Target="pages/pages.xml"/>
</Relationships>"""

_PAGES_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/page" Target="page1.xml"/>
</Relationships>"""

_PAGE_TEMPLATE = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<PageContents xmlns="{NS_MAIN}" xmlns:r="{NS_REL}" xml:space="preserve">
  <Shapes>
{{shapes}}
  </Shapes>
</PageContents>"""


def _pages(page_w: float, page_h: float) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Pages xmlns="{NS_MAIN}" xmlns:r="{NS_REL}" xml:space="preserve">
  <Page ID="0" NameU="Page-1" Name="Page-1" ViewScale="-1" ViewCenterX="{page_w / 2:.4f}" ViewCenterY="{page_h / 2:.4f}">
    <PageSheet>
      <Cell N="PageWidth" V="{page_w:.4f}"/>
      <Cell N="PageHeight" V="{page_h:.4f}"/>
      <Cell N="PageScale" V="1" U="IN_F"/>
      <Cell N="DrawingScale" V="1" U="IN_F"/>
      <Cell N="DrawingSizeType" V="3"/>
      <Cell N="DrawingScaleType" V="0"/>
    </PageSheet>
    <Rel r:id="rId1"/>
  </Page>
</Pages>"""
