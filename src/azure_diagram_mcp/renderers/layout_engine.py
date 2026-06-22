"""CAF tier auto-layout engine.

Turns an :class:`~azure_diagram_mcp.model.ArchitectureModel` into a
:class:`LayoutGraph` of absolute-positioned boxes, connectors, and annotations.
This is a domain-specific layout (Azure Cloud Adoption Framework tier bands and
VNet/subnet nesting), *not* a general graph layout like Graphviz, and it shares
its output with both the SVG and VSDX renderers so they stay visually identical.

Coordinates are in pixels with the origin at the top-left; the SVG renderer uses
them directly and the VSDX writer converts to inches (flipping the Y axis).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..assets_loader import load_style, service_meta
from ..model import ArchitectureModel, Resource

BoxKind = str  # "vnet" | "subnet" | "resource" | "private_endpoint" | "external" | "platform"


@dataclass
class LayoutBox:
    id: str
    kind: BoxKind
    label: str
    x: float
    y: float
    w: float
    h: float
    tier: str = "app"
    service: str | None = None
    color: str | None = None
    abbr: str | None = None
    nsg: bool = False

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


@dataclass
class LayoutConnector:
    src: str
    dst: str
    points: list[tuple[float, float]]
    style: str = "solid"
    label: str | None = None


@dataclass
class LayoutAnnotation:
    number: int
    x: float
    y: float
    text: str | None = None


@dataclass
class LayoutGraph:
    title: str
    width: float
    height: float
    style: dict
    boxes: list[LayoutBox] = field(default_factory=list)
    connectors: list[LayoutConnector] = field(default_factory=list)
    annotations: list[LayoutAnnotation] = field(default_factory=list)

    def box(self, box_id: str) -> LayoutBox | None:
        return self._index.get(box_id)

    def __post_init__(self) -> None:
        self._index = {b.id: b for b in self.boxes}


def _chunk(items: list, size: int) -> list[list]:
    return [items[i : i + size] for i in range(0, len(items), size)] or [[]]


def layout(model: ArchitectureModel) -> LayoutGraph:
    """Compute a :class:`LayoutGraph` for ``model``."""

    style = load_style(model.style_profile)
    eng = _Engine(model, style)
    return eng.run()


class _Engine:
    def __init__(self, model: ArchitectureModel, style: dict) -> None:
        self.model = model
        self.style = style
        self.boxes: list[LayoutBox] = []
        self.connectors: list[LayoutConnector] = []
        self.annotations: list[LayoutAnnotation] = []
        # name -> box id, for resolving connections/annotations/PE targets.
        self.by_name: dict[str, str] = {}

        s = style
        self.margin = s["canvas"]["margin"]
        self.title_h = s["canvas"]["title_height"]
        self.tier_order: list[str] = s["tiers"]["order"]

        self.rw = s["resource"]["width"]
        self.rh = s["resource"]["height"]
        # Total vertical footprint per node = card height + below-card label space.
        self.label_h = s["resource"].get("label_height", 0)
        self.row_h = self.rh + self.label_h
        self.rgap = s["resource"]["gap"]
        self.per_row = s["resource"]["per_row"]

        self.pe_w = s["private_endpoint"]["width"]
        self.pe_h = s["private_endpoint"].get("height", s["private_endpoint"].get("height", 64))
        self.pe_label_h = s["private_endpoint"].get("label_height", 0)

    # -- helpers ---------------------------------------------------------

    def _meta(self, service: str) -> dict:
        return service_meta(service)

    def _register(self, name: str, box: LayoutBox) -> None:
        self.boxes.append(box)
        self.by_name[name] = box.id

    def _resource_box(self, res: Resource, x: float, y: float, kind: BoxKind = "resource") -> LayoutBox:
        meta = self._meta(res.service)
        return LayoutBox(
            id=f"res::{res.name}",
            kind=kind,
            label=res.display,
            x=x,
            y=y,
            w=self.rw,
            h=self.rh,
            tier=meta.get("tier", "app"),
            service=res.service,
            color=meta.get("color"),
            abbr=meta.get("abbr"),
        )

    def _tier_index(self, tier: str) -> int:
        try:
            return self.tier_order.index(tier)
        except ValueError:
            return len(self.tier_order)

    # -- main ------------------------------------------------------------

    def run(self) -> LayoutGraph:
        vnet_x = self.margin
        vnet_y = self.margin + self.title_h

        # External nodes occupy a column to the left of the VNet.
        ext_w = self.style["external"]["width"]
        ext_gap = self.style["external"]["gap"]
        has_external = bool(self.model.external)
        if has_external:
            vnet_x = self.margin + ext_w + ext_gap

        vnet_w, vnet_h = self._layout_vnet(vnet_x, vnet_y)

        # Platform/global resources occupy a column to the right of the VNet.
        plat_w = self.style["platform"]["width"]
        plat_gap = self.style["platform"]["gap"]
        plat_x = vnet_x + vnet_w + plat_gap
        plat_bottom = self._layout_platform(plat_x, vnet_y)

        # Externals are centred vertically against the VNet band.
        if has_external:
            self._layout_external(self.margin, vnet_y, vnet_h, ext_w)

        right_edge = plat_x + (plat_w if self.model.resources else -plat_gap)
        if not self.model.resources:
            right_edge = vnet_x + vnet_w
        width = right_edge + self.margin
        height = max(vnet_y + vnet_h, plat_bottom) + self.margin

        self._route_connections()
        self._place_annotations()

        return LayoutGraph(
            title=self.model.title,
            width=width,
            height=height,
            style=self.style,
            boxes=self.boxes,
            connectors=self.connectors,
            annotations=self.annotations,
        )

    def _layout_vnet(self, x: float, y: float) -> tuple[float, float]:
        if not self.model.vnet:
            return 0.0, 0.0

        vp = self.style["vnet"]["padding"]
        vhead = self.style["vnet"]["header_height"]
        vgap = self.style["vnet"]["gap"]

        sp = self.style["subnet"]["padding"]
        shead = self.style["subnet"]["header_height"]

        subnets = sorted(
            self.model.vnet.subnets,
            key=lambda sn: min(
                (self._tier_index(self._meta(r.service).get("tier", "app")) for r in sn.resources),
                default=len(self.tier_order),
            ),
        )

        # Determine the inner width from the widest subnet row.
        max_per_row = 1
        for sn in subnets:
            count = len(sn.resources) + len(sn.private_endpoints)
            max_per_row = max(max_per_row, min(count, self.per_row))
        inner_w = max_per_row * self.rw + (max_per_row + 1) * self.rgap
        subnet_w = inner_w

        cursor_y = y + vhead + vp
        subnet_x = x + vp

        for sn in subnets:
            items: list[tuple[str, object]] = [("res", r) for r in sn.resources]
            items += [("pe", pe) for pe in sn.private_endpoints]
            rows = _chunk(items, self.per_row)
            body_rows = len([r for r in rows if r])
            subnet_h = shead + sp + body_rows * (self.row_h + self.rgap)
            if body_rows == 0:
                subnet_h = shead + sp

            self.boxes.append(
                LayoutBox(
                    id=f"subnet::{sn.name}",
                    kind="subnet",
                    label=sn.name,
                    x=subnet_x,
                    y=cursor_y,
                    w=subnet_w,
                    h=subnet_h,
                    nsg=sn.nsg,
                )
            )

            item_y = cursor_y + shead + sp
            for row in rows:
                if not row:
                    continue
                row_w = len(row) * self.rw + (len(row) - 1) * self.rgap
                item_x = subnet_x + (subnet_w - row_w) / 2
                for kind, obj in row:
                    if kind == "res":
                        box = self._resource_box(obj, item_x, item_y)
                        self._register(obj.name, box)
                    else:  # private endpoint
                        meta = self._meta(obj.service)
                        box = LayoutBox(
                            id=f"pe::{obj.node_name}",
                            kind="private_endpoint",
                            label=obj.node_name,
                            x=item_x + (self.rw - self.pe_w) / 2,
                            y=item_y + (self.rh - self.pe_h) / 2,
                            w=self.pe_w,
                            h=self.pe_h,
                            tier="network",
                            service=obj.service,
                            color=self.style["private_endpoint"].get("fill", "#FFFFFF"),
                            abbr=meta.get("abbr", "PE"),
                        )
                        self._register(obj.node_name, box)
                        # Dashed PE -> target link (resolved later if target is
                        # a platform resource laid out afterwards).
                        self.connectors.append(
                            LayoutConnector(
                                src=box.id,
                                dst=f"res::{obj.target}",
                                points=[],
                                style="dashed",
                            )
                        )
                    item_x += self.rw + self.rgap
                item_y += self.row_h + self.rgap

            cursor_y += subnet_h + vgap

        vnet_h = (cursor_y - y) - vgap + vp
        vnet_w = subnet_w + 2 * vp

        self.boxes.insert(
            0,
            LayoutBox(
                id=f"vnet::{self.model.vnet.name}",
                kind="vnet",
                label=self.model.vnet.name,
                x=x,
                y=y,
                w=vnet_w,
                h=vnet_h,
            ),
        )
        return vnet_w, vnet_h

    def _layout_platform(self, x: float, y: float) -> float:
        plat_w = self.style["platform"]["width"]
        gap = self.style["platform"]["gap"]
        cursor_y = y
        for res in self.model.resources:
            meta = self._meta(res.service)
            box = LayoutBox(
                id=f"res::{res.name}",
                kind="platform",
                label=res.display,
                x=x,
                y=cursor_y,
                w=plat_w,
                h=self.rh,
                tier=meta.get("tier", "platform"),
                service=res.service,
                color=meta.get("color"),
                abbr=meta.get("abbr"),
            )
            self._register(res.name, box)
            cursor_y += self.row_h + gap
        return cursor_y

    def _layout_external(self, x: float, vnet_y: float, vnet_h: float, ext_w: float) -> None:
        gap = self.style["external"]["gap"]
        n = len(self.model.external)
        block_h = n * self.row_h + (n - 1) * gap
        start_y = vnet_y + max(0.0, (vnet_h - block_h) / 2)
        cursor_y = start_y
        for res in self.model.external:
            meta = self._meta(res.service)
            box = LayoutBox(
                id=f"res::{res.name}",
                kind="external",
                label=res.display,
                x=x,
                y=cursor_y,
                w=ext_w,
                h=self.rh,
                tier="external",
                service=res.service,
                color=meta.get("color"),
                abbr=meta.get("abbr"),
            )
            self._register(res.name, box)
            cursor_y += self.row_h + gap

    # -- connectors / annotations ---------------------------------------

    def _resolve(self, name: str) -> LayoutBox | None:
        box_id = self.by_name.get(name)
        if box_id is None:
            return None
        return next((b for b in self.boxes if b.id == box_id), None)

    def _route_connections(self) -> None:
        # First, fill in PE->target geometry now that all boxes exist.
        for conn in self.connectors:
            if conn.points:
                continue
            src = next((b for b in self.boxes if b.id == conn.src), None)
            dst = next((b for b in self.boxes if b.id == conn.dst), None)
            if src and dst:
                conn.points = _orthogonal(src, dst)

        for c in self.model.connections:
            hops = [c.from_]
            if c.via:
                hops.append(c.via)
            hops.append(c.to)
            for a, b in zip(hops, hops[1:]):
                src = self._resolve(a)
                dst = self._resolve(b)
                if not src or not dst:
                    continue
                self.connectors.append(
                    LayoutConnector(
                        src=src.id,
                        dst=dst.id,
                        points=_orthogonal(src, dst),
                        style=c.style,
                        label=c.label,
                    )
                )

    def _place_annotations(self) -> None:
        for ann in self.model.annotations:
            target = self._resolve(ann.target)
            if not target:
                continue
            self.annotations.append(
                LayoutAnnotation(
                    number=ann.number,
                    x=target.x,
                    y=target.y,
                    text=ann.text,
                )
            )


def _orthogonal(src: LayoutBox, dst: LayoutBox) -> list[tuple[float, float]]:
    """A simple 3-segment elbow route between two box centres.

    Exits horizontally toward the target, turns at the horizontal midpoint, then
    enters the target. Good enough to read clearly without crossing containers in
    the common tiered layout; the VSDX writer simplifies to a straight connector.
    """

    if abs(dst.cx - src.cx) >= abs(dst.cy - src.cy):
        # Predominantly horizontal: exit left/right edges.
        if dst.cx >= src.cx:
            x0, x1 = src.x + src.w, dst.x
        else:
            x0, x1 = src.x, dst.x + dst.w
        midx = (x0 + x1) / 2
        return [(x0, src.cy), (midx, src.cy), (midx, dst.cy), (x1, dst.cy)]
    # Predominantly vertical: exit top/bottom edges.
    if dst.cy >= src.cy:
        y0, y1 = src.y + src.h, dst.y
    else:
        y0, y1 = src.y, dst.y + dst.h
    midy = (y0 + y1) / 2
    return [(src.cx, y0), (src.cx, midy), (dst.cx, midy), (dst.cx, y1)]


def angle_between(p0: tuple[float, float], p1: tuple[float, float]) -> float:
    return math.atan2(p1[1] - p0[1], p1[0] - p0[0])
