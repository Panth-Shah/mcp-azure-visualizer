"""Load bundled style profiles and the service icon map.

Assets live under ``azure_diagram_mcp/assets``. Style profiles and the icon map
are small YAML files; results are cached because they never change at runtime.

Icon resolution order for pipeline 2 (reference diagram):
1. Vendored SVG under ``assets/icons/<icon>`` (opt-in via ``icon:`` key).
2. PNG bundled with the installed ``diagrams`` package (``icon_diagrams:`` key).
3. Falls back to a coloured abbreviation badge.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

_ASSETS = Path(__file__).parent / "assets"


def _load_yaml(path: Path) -> dict:
    import yaml

    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    return data or {}


@lru_cache(maxsize=8)
def load_style(name: str = "caf-default") -> dict:
    """Return the style-profile tokens for ``name``."""

    path = _ASSETS / "style" / f"{name}.yaml"
    if not path.exists():
        path = _ASSETS / "style" / "caf-default.yaml"
    return _load_yaml(path)


@lru_cache(maxsize=1)
def load_icon_map() -> dict:
    """Return the full service icon map (``services`` + ``defaults``)."""

    return _load_yaml(_ASSETS / "icon_map.yaml")


def list_style_profiles() -> list[str]:
    style_dir = _ASSETS / "style"
    if not style_dir.exists():
        return ["caf-default"]
    return sorted(p.stem for p in style_dir.glob("*.yaml"))


def service_meta(service: str) -> dict:
    """Resolve visual metadata (``abbr``, ``tier``, ``color``, ``icon``,
    ``icon_diagrams``) for a service key, falling back to configured defaults.
    """

    icon_map = load_icon_map()
    defaults = icon_map.get("defaults", {})
    services = icon_map.get("services", {})
    meta = dict(defaults)
    meta.update(services.get(service, {}))
    return meta


def icon_svg_path(meta: dict) -> Path | None:
    """Return the absolute path to a vendored icon SVG, if one is configured."""

    rel = meta.get("icon")
    if not rel:
        return None
    path = _ASSETS / "icons" / rel
    return path if path.exists() else None


@lru_cache(maxsize=1)
def _diagrams_resources_dir() -> Path | None:
    """Return the ``resources`` directory shipped with the ``diagrams`` package.

    The ``diagrams`` package (hatch build) places ``resources/`` as a sibling of
    the ``diagrams/`` package directory inside ``site-packages``, so we look one
    level above ``diagrams.__file__``:
        …/site-packages/diagrams/__init__.py
        …/site-packages/resources/azure/…   ← here
    """

    try:
        import diagrams

        # resources/ is a sibling of the diagrams package directory.
        p = Path(diagrams.__file__).parent.parent / "resources"
        return p if p.is_dir() else None
    except Exception:
        return None


def icon_png_path(meta: dict) -> Path | None:
    """Return the absolute path to a PNG icon bundled with the ``diagrams``
    package (``resources/azure/…``), if the ``icon_diagrams`` key is set and
    the package is installed.
    """

    rel = meta.get("icon_diagrams")
    if not rel:
        return None
    base = _diagrams_resources_dir()
    if base is None:
        return None
    path = base / rel
    return path if path.exists() else None
