"""Prueba previa al Gate 2: arma el clean-room y corre ahí los tests, sin modelos ni credenciales.

El pre-flight del Gate corre sobre el repositorio completo, donde un archivo que los tests leen
siempre está. El auditor, en cambio, corre los tests en el clean-room (una copia reducida): si
falta un archivo, el test falla recién ahí y el intento ya está gastado. Esta prueba reproduce
ese entorno antes: usa el mismo `build_cleanroom` (con el mapa de impacto de `design.md` y las
rutas declaradas) y el mismo comando de tests del perfil.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .cleanroom import build_cleanroom, design_declared_files, normalize_extra_allow
from .preflight import PROFILES, CommandCheck

_COLA = 3000
# `FileNotFoundError: [Errno 2] No such file or directory: '<ruta>'`
_ARCHIVO_AUSENTE = re.compile(r"No such file or directory: '([^']+)'")
# `ModuleNotFoundError: No module named 'scripts.showcase'`
_MODULO_AUSENTE = re.compile(r"No module named '([\w.]+)'")


@dataclass
class CleanroomCheckResult:
    passed: bool
    files: int
    del_mapa: tuple[str, ...]
    declarados: tuple[str, ...]
    exit_code: int | None
    duration_s: float
    cola: str = ""
    hints: list[str] = field(default_factory=list)


def _comando_de_tests(profile: str) -> CommandCheck:
    for check in PROFILES[profile]:
        if isinstance(check, CommandCheck) and check.key == "tests":
            return check
    raise ValueError(f"el perfil {profile!r} no define el chequeo de tests")


def _pistas(salida: str, workspace: Path, room: Path) -> list[str]:
    """Si algo falló por un archivo o un módulo ausente que SÍ existe en el proyecto, dice cuál."""
    ausentes: list[tuple[str, str]] = []  # (ruta relativa, descripción)

    def agregar(rel: Path, descripcion: str) -> None:
        texto = rel.as_posix()
        if ".." in rel.parts or any(texto == ya for ya, _ in ausentes):
            return
        if (workspace / rel).exists() and not (room / rel).exists():
            ausentes.append((texto, descripcion))

    for bruto in _ARCHIVO_AUSENTE.findall(salida):
        ruta = Path(bruto)
        try:
            rel = ruta.relative_to(room) if ruta.is_absolute() else ruta
        except ValueError:
            continue
        if (workspace / rel).is_file():
            agregar(rel, f"`{rel.as_posix()}`")
    for modulo in _MODULO_AUSENTE.findall(salida):
        base = Path(*modulo.split("."))
        for candidata in (base, base.with_suffix(".py")):
            if (workspace / candidata).exists():
                agregar(candidata, f"el módulo `{modulo}` (`{candidata.as_posix()}`)")
                break
    return [
        f"{descripcion} existe en el proyecto pero no entra al clean-room: listalo en la tabla de "
        "impacto de `design.md` §2 (columna «Ruta del Archivo») o, si el diseño ya está aprobado, "
        f"declaralo con --extra-allow {rel}"
        for rel, descripcion in ausentes
    ]


def check_cleanroom(
    workspace: Path,
    spec_dir: Path,
    extra_allow: tuple[str, ...] = (),
    command: CommandCheck | None = None,
    profile: str = "python-uv",
) -> CleanroomCheckResult:
    """Arma el clean-room completo y corre ahí el comando de tests. Lanza `CleanroomError` si el
    clean-room no se puede armar (rutas declaradas inválidas, contrato ausente, etc.)."""
    workspace = workspace.resolve()
    spec_dir = spec_dir.resolve()
    comando = command or _comando_de_tests(profile)
    declarados = normalize_extra_allow(workspace, extra_allow)
    del_mapa = tuple(r for r in design_declared_files(workspace, spec_dir) if r not in declarados)
    with tempfile.TemporaryDirectory(prefix="sfgf-cleanroom-check-") as tmp:
        room = build_cleanroom(workspace, spec_dir, Path(tmp), extra_allow=declarados)
        archivos = sum(1 for p in room.rglob("*") if p.is_file())
        inicio = time.monotonic()
        try:
            proc = subprocess.run(
                list(comando.argv),
                cwd=room,
                capture_output=True,
                text=True,
                timeout=comando.timeout_s,
                check=False,
                env={**os.environ, "HYPOTHESIS_PROFILE": "gate"},
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return CleanroomCheckResult(
                passed=False,
                files=archivos,
                del_mapa=del_mapa,
                declarados=declarados,
                exit_code=None,
                duration_s=time.monotonic() - inicio,
                cola=f"No se pudo ejecutar {' '.join(comando.argv)}: {type(exc).__name__}: {exc}",
            )
        salida = (proc.stdout or "") + (proc.stderr or "")
        return CleanroomCheckResult(
            passed=proc.returncode == 0,
            files=archivos,
            del_mapa=del_mapa,
            declarados=declarados,
            exit_code=proc.returncode,
            duration_s=time.monotonic() - inicio,
            cola="" if proc.returncode == 0 else salida[-_COLA:],
            hints=[] if proc.returncode == 0 else _pistas(salida, workspace, room),
        )
