"""Resolve server-side layout/style tokens for the ``diagrams`` DSL pipeline.

Agents should describe topology only (imports, nodes, clusters, connections).
The renderer applies the active style profile when executing code so output
stays consistent regardless of which model generated the DSL.
"""

from __future__ import annotations

from copy import deepcopy

from .assets_loader import load_style

_BUILTIN_DEFAULTS: dict = {
    "direction": "TB",
    "graph_attr": {
        "fontsize": "22",
        "bgcolor": "white",
        "splines": "spline",
        "pad": "0.6",
        "nodesep": "0.7",
        "ranksep": "1.0",
        "fontname": "Segoe UI",
    },
    "node_attr": {
        "fontsize": "12",
        "fontname": "Segoe UI",
    },
    "edge_attr": {
        "fontsize": "11",
        "fontname": "Segoe UI",
        "color": "#323130",
    },
    "cluster_attr": {
        "style": "rounded,dashed",
        "bgcolor": "#F5F5F5",
        "color": "#BDBDBD",
        "fontcolor": "#323130",
        "fontsize": "14",
    },
    "connectors": {
        "solid": {"style": "solid", "color": "#323130"},
        "dashed": {"style": "dashed", "color": "#605E5C"},
        "dotted": {"style": "dotted", "color": "#A19F9D"},
    },
}


def load_dsl_style(style_profile: str = "caf-default") -> dict:
    """Return Graphviz layout/style tokens for ``style_profile``.

    Reads the ``diagrams_dsl`` section from the bundled YAML profile. Missing
    keys fall back to built-in defaults so rendering always has a complete
    style bundle.
    """

    profile = load_style(style_profile)
    configured = deepcopy(profile.get("diagrams_dsl") or {})
    resolved = deepcopy(_BUILTIN_DEFAULTS)

    for key in ("direction", "graph_attr", "node_attr", "edge_attr", "cluster_attr", "connectors"):
        if key not in configured:
            continue
        if isinstance(resolved.get(key), dict) and isinstance(configured[key], dict):
            resolved[key].update(configured[key])
        else:
            resolved[key] = configured[key]

    return resolved
