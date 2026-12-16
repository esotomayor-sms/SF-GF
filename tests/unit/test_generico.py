"""El Gatekeeper es genérico: ningún archivo, y en particular ningún prompt, nombra un producto."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).parents[2]
OMITIR = {
    ".venv",
    ".git",
    ".worktrees",  # otros checkouts del repo (ramas de trabajo), no archivos propios
    "__pycache__",
    ".ruff_cache",
    ".mypy_cache",
    ".pytest_cache",
    ".hypothesis",
}
PROHIBIDO = re.compile(
    r"libreta|gestion[-_]notebooks|registro[-_]horas|notebooks?\b|colaborador|legajo|proyectos-y-asignaciones",
    re.IGNORECASE,
)


def _archivos() -> list[Path]:
    return [
        p
        for p in RAIZ.rglob("*")
        if p.is_file()
        and p.suffix in {".md", ".py", ".toml", ".json", ".yaml", ".yml"}
        and not (set(p.relative_to(RAIZ).parts) & OMITIR)
        and p.resolve() != Path(__file__).resolve()
    ]


@pytest.mark.parametrize("archivo", _archivos(), ids=lambda p: p.relative_to(RAIZ).as_posix())
def test_el_archivo_no_nombra_un_producto_concreto(archivo: Path) -> None:
    texto = archivo.read_text(encoding="utf-8", errors="ignore")
    hallazgos = [
        f"{n}: {ln.strip()[:100]}"
        for n, ln in enumerate(texto.splitlines(), 1)
        if PROHIBIDO.search(ln)
    ]
    assert not hallazgos, "\n".join(hallazgos)
