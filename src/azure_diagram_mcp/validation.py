"""Static safety validation for agent-supplied ``diagrams`` DSL code.

Executing arbitrary, agent-generated Python is the primary risk of this server.
Before any code is run we parse it into an AST and enforce an allowlist:

* Only ``diagrams`` (and its submodules) may be imported.
* Dangerous builtins / calls (``eval``, ``exec``, ``open``, ``__import__`` ...)
  are rejected.
* Dunder attribute access (e.g. ``obj.__class__.__bases__``) is rejected to
  block common sandbox-escape gadgets.

This is a static check only; it is paired with a restricted execution namespace
and a render timeout in :mod:`azure_diagram_mcp.renderer`.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

# Top-level modules the DSL is permitted to import. Everything starts with one
# of these prefixes (so ``diagrams.azure.compute`` is fine, ``os`` is not).
ALLOWED_IMPORT_ROOTS: frozenset[str] = frozenset({"diagrams"})

# Names that must never be called or referenced.
FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "__import__",
        "input",
        "exit",
        "quit",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "memoryview",
    }
)

# Attribute names that are dangerous gadgets for sandbox escapes.
FORBIDDEN_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "__class__",
        "__bases__",
        "__subclasses__",
        "__mro__",
        "__globals__",
        "__builtins__",
        "__dict__",
        "__getattribute__",
        "__import__",
        "__loader__",
        "__code__",
        "__closure__",
        "__base__",
    }
)


class CodeValidationError(ValueError):
    """Raised when supplied code violates the safety policy."""


@dataclass
class _Validator(ast.NodeVisitor):
    violations: list[str] = field(default_factory=list)

    def _record(self, node: ast.AST, message: str) -> None:
        lineno = getattr(node, "lineno", "?")
        self.violations.append(f"line {lineno}: {message}")

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            root = alias.name.split(".")[0]
            if root not in ALLOWED_IMPORT_ROOTS:
                self._record(
                    node,
                    f"import of '{alias.name}' is not allowed; "
                    f"only 'diagrams' may be imported",
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        root = module.split(".")[0]
        if node.level and node.level > 0:
            self._record(node, "relative imports are not allowed")
        elif root not in ALLOWED_IMPORT_ROOTS:
            self._record(
                node,
                f"import from '{module}' is not allowed; "
                f"only 'diagrams' may be imported",
            )
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in FORBIDDEN_NAMES:
            self._record(node, f"use of '{node.id}' is not allowed")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in FORBIDDEN_ATTRIBUTES or (
            node.attr.startswith("__") and node.attr.endswith("__")
        ):
            self._record(node, f"access to attribute '{node.attr}' is not allowed")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id in FORBIDDEN_NAMES:
            self._record(node, f"call to '{func.id}' is not allowed")
        self.generic_visit(node)


def validate_code(code: str) -> None:
    """Validate ``code`` against the safety policy.

    Raises :class:`CodeValidationError` if the code cannot be parsed or violates
    the policy. Returns ``None`` when the code is considered safe to execute.
    """

    if not code or not code.strip():
        raise CodeValidationError("No code was provided.")

    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:  # pragma: no cover - exercised via tests
        raise CodeValidationError(f"Syntax error in code: {exc}") from exc

    validator = _Validator()
    validator.visit(tree)

    if validator.violations:
        joined = "\n".join(f"  - {v}" for v in validator.violations)
        raise CodeValidationError(
            "Code rejected by safety policy:\n" + joined
        )
