"""Introspect the ``diagrams.azure`` package for available node classes.

The calling agent writes the DSL, so it benefits from knowing exactly which
Azure nodes it can import (e.g. ``from diagrams.azure.compute import
FunctionApps``). This module discovers the submodules and their node classes at
runtime, so the catalog stays in sync with whatever version of ``diagrams`` is
installed.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from functools import lru_cache


def _is_node_class(obj: object) -> bool:
    try:
        from diagrams import Node
    except Exception:  # pragma: no cover - diagrams always present at runtime
        return False
    return inspect.isclass(obj) and issubclass(obj, Node) and obj is not Node


@lru_cache(maxsize=1)
def build_catalog() -> dict[str, list[str]]:
    """Return a mapping of ``azure.<category>`` -> sorted node class names."""

    import diagrams.azure as azure_pkg

    catalog: dict[str, list[str]] = {}

    for module_info in pkgutil.iter_modules(azure_pkg.__path__):
        category = module_info.name
        module_name = f"diagrams.azure.{category}"
        try:
            module = importlib.import_module(module_name)
        except Exception:  # pragma: no cover - skip any unimportable submodule
            continue

        names = sorted(
            name
            for name, obj in vars(module).items()
            if not name.startswith("_") and _is_node_class(obj)
        )
        if names:
            catalog[category] = names

    return catalog


def list_components(category: str | None = None) -> dict[str, list[str]]:
    """List available Azure node classes.

    When ``category`` is provided (e.g. ``"compute"``), only that category is
    returned. Otherwise the full catalog is returned.
    """

    catalog = build_catalog()
    if category is None:
        return catalog

    key = category.strip().lower()
    if key.startswith("azure."):
        key = key[len("azure.") :]

    if key not in catalog:
        available = ", ".join(sorted(catalog)) or "(none)"
        raise KeyError(
            f"Unknown category '{category}'. Available categories: {available}"
        )

    return {key: catalog[key]}
