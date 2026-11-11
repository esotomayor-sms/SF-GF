"""Construcción del workspace clean-room que reciben los auditores (corrige A4).

Se usa una LISTA BLANCA: solo se copia lo que es contrato o código. Así, cualquier
archivo nuevo del constructor (progreso, resúmenes, revisiones) queda afuera por defecto.
"""

from __future__ import annotations

import shutil
from pathlib import Path

# Rutas relativas a la raíz del producto que el auditor puede ver.
DEFAULT_ALLOWLIST: tuple[str, ...] = (
    "src",
    "tests",
    ".kiro/steering",
    "docs/api/openapi.yaml",
    "docs/adr",
    "migrations",
    "alembic.ini",
    "pyproject.toml",
    "uv.lock",
)
# Archivos de la carpeta de la Spec que forman el contrato aprobado.
SPEC_CONTRACT_FILES: tuple[str, ...] = ("requirements.md", "design.md")
# Nunca deben aparecer en el clean-room, aunque alguien los agregue a la lista blanca.
DENYLIST_MARKERS: tuple[str, ...] = (
    ".kiro/progress",
    ".kiro/workflow-runs",
    "code-summary.md",
    "review-a.md",
    "review-b.md",
    "internal-code-review.json",
    "design-review.json",
)
_IGNORED_NAMES = {
    "__pycache__",
    ".venv",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".hypothesis",
}


class CleanroomError(RuntimeError):
    pass


def _is_forbidden(rel: Path) -> bool:
    text = rel.as_posix()
    if any(marker in text for marker in DENYLIST_MARKERS):
        return True
    # Archivos de entorno con posibles secretos (.env, .env.local); se admite .env.example.
    return any(
        part == ".env" or (part.startswith(".env.") and part != ".env.example")
        for part in rel.parts
    )


def _ignore(directory: str, names: list[str]) -> set[str]:
    base = Path(directory)
    return {
        n for n in names if n in _IGNORED_NAMES or (base / n).is_symlink() or n.endswith(".pyc")
    }


def _copy(src: Path, dst: Path) -> None:
    if src.is_symlink():
        return
    if src.is_dir():
        shutil.copytree(src, dst, ignore=_ignore, symlinks=False)
    elif src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def build_cleanroom(
    workspace: Path,
    spec_dir: Path,
    destination: Path,
    allowlist: tuple[str, ...] = DEFAULT_ALLOWLIST,
    include_code: bool = True,
) -> Path:
    workspace = workspace.resolve()
    spec_dir = spec_dir.resolve()
    destination.mkdir(parents=True, exist_ok=True)

    for rel in allowlist:
        if not include_code and rel not in (".kiro/steering",):
            continue
        _copy(workspace / rel, destination / rel)

    spec_rel = spec_dir.relative_to(workspace)
    for name in SPEC_CONTRACT_FILES:
        source = spec_dir / name
        if not source.is_file():
            raise CleanroomError(f"Falta el archivo de contrato {spec_rel / name}")
        _copy(source, destination / spec_rel / name)

    leaked = [
        str(p.relative_to(destination))
        for p in destination.rglob("*")
        if _is_forbidden(p.relative_to(destination))
    ]
    if leaked:
        raise CleanroomError(f"Archivos prohibidos en el clean-room: {', '.join(sorted(leaked))}")
    return destination
