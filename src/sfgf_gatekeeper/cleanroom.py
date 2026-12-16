"""Construcción del workspace clean-room que reciben los auditores (corrige A4).

Se usa una LISTA BLANCA: solo se copia lo que es contrato o código. Así, cualquier
archivo nuevo del constructor (progreso, resúmenes, revisiones) queda afuera por defecto.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

# Rutas relativas a la raíz del producto que el auditor puede ver.
DEFAULT_ALLOWLIST: tuple[str, ...] = (
    "src",
    "tests",
    # Herramientas versionadas del framework: el contrato y los tests las citan y el auditor tiene
    # que poder abrirlas. Solo en el modo completo; `spec-only` no copia código ni scripts.
    "scripts/sfgf",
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


def _declared_readme(workspace: Path) -> Path | None:
    """Ruta relativa del `readme` que declara `pyproject.toml` (lo necesita el build del
    proyecto para que los auditores puedan ejecutar los tests). Solo dentro del workspace."""
    pyproject = workspace / "pyproject.toml"
    if not pyproject.is_file():
        return None
    try:
        project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
    except tomllib.TOMLDecodeError:
        return None
    readme = project.get("readme")
    if isinstance(readme, dict):
        readme = readme.get("file")
    if not isinstance(readme, str):
        return None
    candidate = (workspace / readme).resolve()
    if not candidate.is_file() or not candidate.is_relative_to(workspace):
        return None
    return candidate.relative_to(workspace)


# Archivos extra que un producto declara para el clean-room (p. ej. un documento operativo que
# un test lee). La declaración no puede abrir lo que el constructor escribe ni el historial.
MAX_EXTRA_ALLOW = 50
_EXTRA_RESERVADAS: tuple[str, ...] = (
    ".git",
    ".kiro/specs",
    ".kiro/progress",
    ".kiro/workflow-runs",
)


def normalize_extra_allow(workspace: Path, entries: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Valida las rutas extra y las devuelve normalizadas (relativas, con `/`, sin repetir).

    Falla cerrado: una ruta absoluta, con `..`, fuera del workspace, que pase por un symlink, que
    toque la carpeta de las Specs, el progreso, las ejecuciones del workflow o `.git`, o que no
    exista, es un error de configuración y no se ignora en silencio.
    """
    workspace = workspace.resolve()
    resultado: list[str] = []
    for bruto in entries:
        texto = bruto.strip()
        if not texto:
            continue
        rel = PurePosixPath(texto.replace("\\", "/"))
        if rel.is_absolute() or ".." in rel.parts:
            raise CleanroomError(f"Ruta extra inválida (debe ser relativa al proyecto): {texto!r}")
        norma = rel.as_posix().removeprefix("./").rstrip("/")
        if not norma or norma == ".":
            raise CleanroomError(
                f"Ruta extra inválida (no puede ser la raíz del proyecto): {texto!r}"
            )
        for reservada in _EXTRA_RESERVADAS:
            if (
                norma == reservada
                or norma.startswith(reservada + "/")
                or reservada.startswith(norma + "/")
            ):
                raise CleanroomError(
                    f"Ruta extra no permitida {texto!r}: abre {reservada}, "
                    "que el clean-room nunca incluye"
                )
        if _is_forbidden(Path(norma)):
            raise CleanroomError(
                f"Ruta extra no permitida (contenido del constructor o secretos): {texto!r}"
            )
        origen = workspace / norma
        if origen.is_symlink() or not origen.resolve().is_relative_to(workspace):
            raise CleanroomError(
                f"Ruta extra no permitida (symlink o fuera del proyecto): {texto!r}"
            )
        if not origen.exists():
            raise CleanroomError(f"Ruta extra declarada que no existe en el proyecto: {texto!r}")
        if norma not in resultado:
            resultado.append(norma)
    if len(resultado) > MAX_EXTRA_ALLOW:
        raise CleanroomError(
            f"Demasiadas rutas extra ({len(resultado)}); el máximo es {MAX_EXTRA_ALLOW}"
        )
    return tuple(resultado)


def build_cleanroom(
    workspace: Path,
    spec_dir: Path,
    destination: Path,
    allowlist: tuple[str, ...] = DEFAULT_ALLOWLIST,
    include_code: bool = True,
    extra_allow: tuple[str, ...] = (),
) -> Path:
    workspace = workspace.resolve()
    spec_dir = spec_dir.resolve()
    extras = normalize_extra_allow(workspace, extra_allow) if include_code else ()
    destination.mkdir(parents=True, exist_ok=True)

    for rel in allowlist:
        if not include_code and rel not in (".kiro/steering",):
            continue
        _copy(workspace / rel, destination / rel)

    for rel in extras:
        _copy(workspace / rel, destination / rel)

    if include_code:
        readme = _declared_readme(workspace)
        if readme is not None:
            _copy(workspace / readme, destination / readme)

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


# --- Integridad: un auditor no puede modificar lo que audita -------------------------------------
#
# Se toma una huella del clean-room antes de los auditores y otra después. La garantía de solo
# lectura descansa en las políticas del SDK de Antigravity; con otro backend (por ejemplo auditores
# de OpenCode con un agente que puede escribir) nada impedía que cambiaran el código, los tests o el
# contrato. Esta comprobación no depende del backend.
#
# Los auditores ejecutan `uv run pytest` ADENTRO del clean-room, y eso genera cachés, cobertura y
# hasta reescribe `uv.lock`. Esas escrituras son legítimas y no cuentan; si contaran, todo Gate
# daría REJECTED. Cuenta todo lo demás: código, tests, steering, contrato, configuración.

_GENERADOS_DIR = _IGNORED_NAMES | {"htmlcov"}
_GENERADOS_ARCHIVO = {".coverage", "coverage.xml", "junit.xml", "uv.lock"}


def _es_generado(nombre: str) -> bool:
    return (
        nombre in _GENERADOS_ARCHIVO or nombre.startswith(".coverage.") or nombre.endswith(".pyc")
    )


def _huella_archivo(ruta: Path) -> str:
    if ruta.is_symlink():
        return f"symlink:{os.readlink(ruta)}"  # no se sigue: el destino puede estar fuera
    try:
        return hashlib.sha256(ruta.read_bytes()).hexdigest()
    except OSError:
        return "ilegible"


def snapshot(root: Path) -> dict[str, str]:
    """Huella (ruta relativa → sha256) de todo lo que cuenta en el clean-room."""
    huellas: dict[str, str] = {}
    for carpeta, subcarpetas, archivos in os.walk(root, followlinks=False):
        subcarpetas[:] = sorted(d for d in subcarpetas if d not in _GENERADOS_DIR)
        base = Path(carpeta)
        for nombre in sorted(archivos):
            if _es_generado(nombre):
                continue
            ruta = base / nombre
            huellas[ruta.relative_to(root).as_posix()] = _huella_archivo(ruta)
        for nombre in subcarpetas:  # un symlink a una carpeta aparece como subcarpeta
            ruta = base / nombre
            if ruta.is_symlink():
                huellas[ruta.relative_to(root).as_posix()] = _huella_archivo(ruta)
    return huellas


def digest(huellas: dict[str, str]) -> str:
    """Resumen único del clean-room: no depende del orden en que se crearon los archivos."""
    resumen = hashlib.sha256()
    for ruta in sorted(huellas):
        resumen.update(f"{ruta}\0{huellas[ruta]}\n".encode())
    return resumen.hexdigest()


@dataclass
class Cambios:
    modificados: list[str] = field(default_factory=list)
    agregados: list[str] = field(default_factory=list)
    borrados: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.modificados or self.agregados or self.borrados)


def compare_snapshots(antes: dict[str, str], despues: dict[str, str]) -> Cambios:
    return Cambios(
        modificados=sorted(r for r in antes.keys() & despues.keys() if antes[r] != despues[r]),
        agregados=sorted(despues.keys() - antes.keys()),
        borrados=sorted(antes.keys() - despues.keys()),
    )
