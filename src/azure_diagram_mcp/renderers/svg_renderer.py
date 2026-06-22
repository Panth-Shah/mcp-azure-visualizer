"""Render a :class:`LayoutGraph` to SVG (and optionally PNG).

The SVG mirrors the Microsoft reference visual language: a light VNet container
with a coloured border, dashed subnet bands with optional NSG badges, official
icons (when vendored) or clean generated badges, typed connectors (solid /
dashed / dotted), and numbered workflow annotations.

PNG export is best-effort via ``cairosvg``; when it is not installed the
pipeline still returns SVG.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

from ..assets_loader import icon_png_path, icon_svg_path, service_meta
from .layout_engine import LayoutBox, LayoutGraph


def render_svg(graph: LayoutGraph) -> str:
    s = graph.style
    typ = s["typography"]
    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{graph.width:.0f}" height="{graph.height:.0f}" '
        f'viewBox="0 0 {graph.width:.0f} {graph.height:.0f}" '
        f'font-family="{escape(typ["font"])}">'
    )
    parts.append(_defs(s))
    parts.append(
        f'<rect x="0" y="0" width="{graph.width:.0f}" height="{graph.height:.0f}" '
        f'fill="{s["canvas"]["background"]}"/>'
    )
    parts.append(
        f'<text x="{s["canvas"]["margin"]}" y="{s["canvas"]["margin"]}" '
        f'font-size="{typ["title_size"]}" font-weight="700" fill="#1B1B1B">'
        f"{escape(graph.title)}</text>"
    )

    # Containers first (z-order), then connectors, then nodes, then annotations.
    for box in graph.boxes:
        if box.kind == "vnet":
            parts.append(_container(box, s, s["vnet"]))
    for box in graph.boxes:
        if box.kind == "subnet":
            parts.append(_subnet(box, s))

    for conn in graph.connectors:
        parts.append(_connector(conn, s))

    for box in graph.boxes:
        if box.kind in ("resource", "external", "platform", "private_endpoint"):
            parts.append(_node(box, s))

    for ann in graph.annotations:
        parts.append(_annotation(ann, s))

    parts.append("</svg>")
    return "".join(parts)


def render_png(svg: str) -> bytes | None:
    """Rasterise ``svg`` to PNG via cairosvg, or return ``None`` if unavailable."""

    try:
        import cairosvg
    except Exception:
        return None
    try:
        return cairosvg.svg2png(bytestring=svg.encode("utf-8"))
    except Exception:
        return None


def _defs(s: dict) -> str:
    arrow = s["connectors"]["arrow_size"]
    return (
        "<defs>"
        f'<marker id="arrow" markerWidth="{arrow}" markerHeight="{arrow}" '
        f'refX="{arrow - 1}" refY="{arrow / 2}" orient="auto" markerUnits="userSpaceOnUse">'
        f'<path d="M0,0 L{arrow},{arrow / 2} L0,{arrow} z" fill="#444444"/>'
        "</marker>"
        "</defs>"
    )


def _container(box: LayoutBox, s: dict, tokens: dict) -> str:
    typ = s["typography"]
    return (
        f'<g><rect x="{box.x:.1f}" y="{box.y:.1f}" width="{box.w:.1f}" '
        f'height="{box.h:.1f}" rx="6" fill="{tokens["fill"]}" '
        f'stroke="{tokens["border"]}" stroke-width="{tokens["border_width"]}"/>'
        f'<text x="{box.x + 12:.1f}" y="{box.y + 20:.1f}" '
        f'font-size="{typ["label_size"]}" font-weight="700" '
        f'fill="{tokens["label_color"]}">{escape(box.label)}</text></g>'
    )


def _subnet(box: LayoutBox, s: dict) -> str:
    tokens = s["subnet"]
    typ = s["typography"]
    out = [
        f'<g><rect x="{box.x:.1f}" y="{box.y:.1f}" width="{box.w:.1f}" '
        f'height="{box.h:.1f}" rx="4" fill="{tokens["fill"]}" '
        f'stroke="{tokens["border"]}" stroke-width="{tokens["border_width"]}" '
        f'stroke-dasharray="{tokens["dash"]}"/>'
        f'<text x="{box.x + 12:.1f}" y="{box.y + 18:.1f}" '
        f'font-size="{typ["label_size"]}" font-weight="600" '
        f'fill="{tokens["label_color"]}">{escape(box.label)}</text>'
    ]
    if box.nsg:
        bx = box.x + box.w - 46
        by = box.y + 6
        out.append(
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="40" height="16" rx="8" '
            f'fill="{tokens["nsg_badge"]}"/>'
            f'<text x="{bx + 20:.1f}" y="{by + 12:.1f}" font-size="10" '
            f'fill="#FFFFFF" text-anchor="middle" font-weight="700">NSG</text>'
        )
    out.append("</g>")
    return "".join(out)


def _node(box: LayoutBox, s: dict) -> str:
    """Render a resource node as a white card with the icon centred inside
    and the label placed below the card — matching the Microsoft reference
    architecture visual style.
    """

    typ = s["typography"]
    rs = s["resource"]
    radius = rs["radius"]
    card_fill = rs.get("card_fill", "#FFFFFF")
    card_border = rs.get("card_border", "#C8C6C4")
    card_bw = rs.get("card_border_width", 1)

    out = [
        f'<g>'
        f'<rect x="{box.x:.1f}" y="{box.y:.1f}" width="{box.w:.1f}" '
        f'height="{box.h:.1f}" rx="{radius}" '
        f'fill="{card_fill}" stroke="{card_border}" stroke-width="{card_bw}"/>'
    ]

    icon = _icon_svg_inline(box, s) or _icon_png_inline(box, s)
    if icon:
        out.append(icon)
    elif box.abbr:
        # Fallback: coloured abbreviation badge centred in the card.
        out.append(
            f'<text x="{box.cx:.1f}" y="{box.y + box.h * 0.56:.1f}" '
            f'font-size="{typ["abbr_size"]}" font-weight="700" '
            f'fill="{rs["badge_color"]}" text-anchor="middle">'
            f"{escape(box.abbr)}</text>"
        )

    # Label below the card.
    label_height = rs.get("label_height", 36)
    label_y = box.y + box.h + label_height * 0.55
    lines = _wrap(box.label, limit=14)
    lsize = typ["label_size"]
    lcolor = rs["text_color"]
    for i, line in enumerate(lines):
        ly = label_y + i * (lsize + 2)
        out.append(
            f'<text x="{box.cx:.1f}" y="{ly:.1f}" '
            f'font-size="{lsize}" fill="{lcolor}" '
            f'text-anchor="middle">{escape(line)}</text>'
        )

    out.append("</g>")
    return "".join(out)


def _icon_svg_inline(box: LayoutBox, s: dict) -> str | None:
    """Embed a vendored SVG icon centred inside the card with comfortable padding."""

    if not box.service:
        return None
    path = icon_svg_path(service_meta(box.service))
    if not path:
        return None
    try:
        svg = Path(path).read_text(encoding="utf-8")
    except Exception:
        return None
    open_idx = svg.find("<svg")
    if open_idx < 0:
        return None
    body_start = svg.find(">", open_idx) + 1
    body_end = svg.rfind("</svg>")
    inner = svg[body_start:body_end] if body_end > 0 else svg[body_start:]
    padding = box.w * 0.18
    size = box.w - 2 * padding
    ix = box.x + padding
    iy = box.y + (box.h - size) / 2
    return (
        f'<svg x="{ix:.1f}" y="{iy:.1f}" width="{size:.1f}" height="{size:.1f}" '
        f'viewBox="0 0 32 32">{inner}</svg>'
    )


def _icon_png_inline(box: LayoutBox, s: dict) -> str | None:
    """Embed a PNG icon from the ``diagrams`` package as a base64 ``<image>``
    centred inside the card with comfortable padding.
    """

    if not box.service:
        return None
    path = icon_png_path(service_meta(box.service))
    if not path:
        return None
    try:
        import base64

        data = base64.b64encode(path.read_bytes()).decode("ascii")
    except Exception:
        return None
    padding = box.w * 0.18
    size = box.w - 2 * padding
    ix = box.x + padding
    iy = box.y + (box.h - size) / 2
    return (
        f'<image x="{ix:.1f}" y="{iy:.1f}" width="{size:.1f}" height="{size:.1f}" '
        f'href="data:image/png;base64,{data}" preserveAspectRatio="xMidYMid meet"/>'
    )


def _connector(conn, s: dict) -> str:
    tokens = s["connectors"][conn.style]
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in conn.points)
    dash = "" if tokens["dash"] == "none" else f' stroke-dasharray="{tokens["dash"]}"'
    out = [
        f'<polyline points="{pts}" fill="none" stroke="{tokens["color"]}" '
        f'stroke-width="{tokens["width"]}"{dash} marker-end="url(#arrow)"/>'
    ]
    if conn.label and conn.points:
        mx, my = conn.points[len(conn.points) // 2]
        out.append(
            f'<text x="{mx:.1f}" y="{my - 4:.1f}" font-size="11" '
            f'fill="{tokens["color"]}" text-anchor="middle">{escape(conn.label)}</text>'
        )
    return "".join(out)


def _annotation(ann, s: dict) -> str:
    tokens = s["annotation"]
    r = tokens["radius"]
    cx = ann.x
    cy = ann.y
    return (
        f'<g><circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r}" fill="{tokens["fill"]}" '
        f'stroke="#FFFFFF" stroke-width="2"/>'
        f'<text x="{cx:.1f}" y="{cy + 4:.1f}" font-size="{s["typography"]["annotation_size"]}" '
        f'fill="{tokens["text_color"]}" text-anchor="middle" font-weight="700">'
        f"{ann.number}</text></g>"
    )


def _truncate(text: str, limit: int = 20) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _wrap(text: str, limit: int = 14) -> list[str]:
    """Split ``text`` into lines of at most ``limit`` characters, breaking on
    word boundaries where possible.  Returns at most 3 lines.
    """

    if len(text) <= limit:
        return [text]
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= limit:
            current += " " + word
        else:
            lines.append(current)
            current = word
            if len(lines) == 2:
                break
    if current:
        if len(lines) < 3:
            lines.append(current)
        else:
            lines[-1] = lines[-1][: limit - 1] + "\u2026"
    return lines or [text[:limit]]
