"""Chequeo determinista de fronteras de la arquitectura hexagonal.

Vive en el Gatekeeper (no en el producto) para que el constructor no pueda relajarlo.
Convención: `src/<paquete>/modules/<modulo>/{domain,application,infrastructure,presentation}/`.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

_FRAMEWORKS = ("fastapi", "starlette", "sqlalchemy", "alembic", "httpx", "requests", "aiohttp")

# Capa -> capas propias del módulo que NO puede importar.
_FORBIDDEN_LAYERS: dict[str, tuple[str, ...]] = {
    "domain": ("application", "infrastructure", "presentation"),
    "application": ("infrastructure", "presentation"),
    "infrastructure": ("presentation",),
    "presentation": ("infrastructure",),
}


@dataclass(frozen=True)
class Violation:
    file: str
    line: int
    rule: str
    detail: str


def _layer_of(path: Path) -> str | None:
    parts = path.parts
    if "modules" not in parts:
        return None
    idx = parts.index("modules")
    if len(parts) > idx + 2 and parts[idx + 2] in _FORBIDDEN_LAYERS:
        return parts[idx + 2]
    return None


def _imported_names(tree: ast.AST) -> list[tuple[int, str]]:
    names: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            prefix = "." * node.level
            names.append((node.lineno, prefix + module))
    return names


def _uses_environment(tree: ast.AST) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
            and node.attr in {"environ", "getenv"}
        ):
            lines.append(node.lineno)
    return lines


def check_architecture(workspace: Path) -> list[Violation]:
    src = workspace / "src"
    violations: list[Violation] = []
    if not src.is_dir():
        return violations
    for py in sorted(src.rglob("*.py")):
        layer = _layer_of(py.relative_to(src))
        if layer is None:
            continue
        rel = str(py.relative_to(workspace))
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=rel)
        for lineno, name in _imported_names(tree):
            root = name.lstrip(".").split(".")[0]
            if layer == "domain" and root in _FRAMEWORKS:
                violations.append(
                    Violation(rel, lineno, "domain-purity", f"domain importa '{name}'")
                )
            segments = name.lstrip(".").split(".")
            for forbidden in _FORBIDDEN_LAYERS[layer]:
                if forbidden in segments:
                    violations.append(
                        Violation(
                            rel, lineno, "layer-direction", f"{layer} importa la capa {forbidden}"
                        )
                    )
        if layer == "domain":
            violations.extend(
                Violation(rel, lineno, "domain-purity", "domain lee variables de entorno")
                for lineno in _uses_environment(tree)
            )
    return violations
