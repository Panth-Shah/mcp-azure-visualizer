"""Execute validated ``diagrams`` DSL code and render a PNG.

The user-supplied code is run in a **separate Python process** with its working
directory set to an isolated temporary folder and a hard wall-clock timeout. We
monkeypatch :class:`diagrams.Diagram` inside the child so that:

* ``show`` is forced to ``False`` (never opens a viewer on the server),
* the output ``filename`` / ``outformat`` are forced to a path we control,
* the diagram title is overridden when the caller provides one, and
* layout/style tokens from the active style profile are injected so agents only
  need to describe topology.

The combination of static validation (:mod:`azure_diagram_mcp.validation`),
process isolation, a restricted builtins set, and the timeout is what makes
executing agent-generated code acceptable.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .dsl_style import load_dsl_style
from .validation import validate_code

DEFAULT_TIMEOUT_SECONDS = 30

# Child-process script. It patches diagrams.Diagram, then execs the user code
# with a builtins set that has the most dangerous entry points removed.
_RUNNER_SOURCE = r'''
import json
import sys
from pathlib import Path

out_base = sys.argv[1]
title = sys.argv[2]
code_path = sys.argv[3]
style_path = sys.argv[4]

style = json.loads(Path(style_path).read_text(encoding="utf-8"))

import diagrams
from diagrams import Edge as _Edge

_orig_diagram_init = diagrams.Diagram.__init__
_orig_cluster_init = diagrams.Cluster.__init__
_orig_edge_init = _Edge.__init__


def _patched_diagram_init(self, name="diagram", *args, **kwargs):
    kwargs["show"] = False
    kwargs["filename"] = out_base
    kwargs["outformat"] = "png"
    if title:
        name = title
    kwargs["direction"] = style.get("direction", "TB")
    kwargs["graph_attr"] = dict(style.get("graph_attr", {}))
    kwargs["node_attr"] = dict(style.get("node_attr", {}))
    kwargs["edge_attr"] = dict(style.get("edge_attr", {}))
    return _orig_diagram_init(self, name, *args, **kwargs)


def _patched_cluster_init(self, label="cluster", *args, **kwargs):
    kwargs["graph_attr"] = dict(style.get("cluster_attr", {}))
    return _orig_cluster_init(self, label, *args, **kwargs)


def _patched_edge_init(
    self,
    node=None,
    forward=False,
    reverse=False,
    label="",
    color="",
    style="",
    **attrs,
):
    connectors = style_bundle.get("connectors", {})
    key = style or "solid"
    preset = connectors.get(key, connectors.get("solid", {}))
    if style or not color:
        color = preset.get("color", color)
    if not style:
        style = preset.get("style", style)
    return _orig_edge_init(
        self, node, forward, reverse, label, color, style, **attrs
    )


style_bundle = style
diagrams.Diagram.__init__ = _patched_diagram_init
diagrams.Cluster.__init__ = _patched_cluster_init
_Edge.__init__ = _patched_edge_init

with open(code_path, "r", encoding="utf-8") as handle:
    source = handle.read()

import builtins as _builtins

_safe = {k: getattr(_builtins, k) for k in dir(_builtins)}
for _name in ("open", "eval", "exec", "compile", "input"):
    _safe.pop(_name, None)

_globals = {"__name__": "__main__", "__builtins__": _safe}

exec(compile(source, "<diagram>", "exec"), _globals)
'''


class DiagramRenderError(RuntimeError):
    """Raised when the diagram code fails to execute or produce an image."""


@dataclass
class RenderResult:
    png_bytes: bytes
    png_path: Path


def render_diagram(
    code: str,
    *,
    title: str | None = None,
    style_profile: str = "caf-default",
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> RenderResult:
    """Validate and render ``code`` into a PNG.

    Returns a :class:`RenderResult` containing the PNG bytes and the path to the
    rendered file (inside a temporary directory that is cleaned up by the
    caller's context, so read the bytes promptly).

    Raises :class:`azure_diagram_mcp.validation.CodeValidationError` if the code
    is unsafe, or :class:`DiagramRenderError` on execution / rendering failure.
    """

    validate_code(code)

    workdir = Path(tempfile.mkdtemp(prefix="azdiagram_"))
    code_path = workdir / "diagram_code.py"
    runner_path = workdir / "_runner.py"
    style_path = workdir / "style.json"
    out_base = workdir / "diagram"

    style_path.write_text(
        json.dumps(load_dsl_style(style_profile)), encoding="utf-8"
    )
    code_path.write_text(code, encoding="utf-8")
    runner_path.write_text(_RUNNER_SOURCE, encoding="utf-8")

    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(runner_path),
                str(out_base),
                title or "",
                str(code_path),
                str(style_path),
            ],
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise DiagramRenderError(
            f"Diagram rendering timed out after {timeout}s."
        ) from exc

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise DiagramRenderError(
            "Diagram code failed to execute:\n" + detail
        )

    png_path = out_base.with_suffix(".png")
    if not png_path.exists():
        # Fall back to any PNG that landed in the work dir.
        candidates = sorted(workdir.glob("*.png"))
        if not candidates:
            raise DiagramRenderError(
                "Code ran but no PNG was produced. Make sure it uses a "
                "`with Diagram(...):` block from the diagrams package."
            )
        png_path = candidates[0]

    return RenderResult(png_bytes=png_path.read_bytes(), png_path=png_path)
