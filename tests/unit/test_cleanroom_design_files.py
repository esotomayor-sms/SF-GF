"""El clean-room suma los archivos que lista el mapa de impacto de `design.md` (§2)."""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path
from typing import Any

import pytest

from sfgf_gatekeeper.backends import FixtureBackend
from sfgf_gatekeeper.cleanroom import build_cleanroom, design_declared_files
from sfgf_gatekeeper.orchestrator import GateConfig, run_gate
from sfgf_gatekeeper.preflight import CommandCheck
from sfgf_gatekeeper.spec import extract_design_files

SPEC = ".kiro/specs/FEAT-001-demo"
FIXTURES = Path(__file__).parent.parent / "fixtures"

# Tal como la genera la plantilla de design.md del framework.
TABLA = """\
## 1. Visión

Texto.

## 2. Componentes y Archivos Afectados (Mapa de Impacto)
| Capa | Ruta del Archivo | Acción (`NEW` / `MOD`) | Responsabilidad | Requisitos EARS Cubiertos |
| :--- | :--- | :---: | :--- | :---: |
| **Domain** | `src/app/modules/demo/domain/services.py` | `NEW` | Cálculo | `REQ-01.1` |
| **Shared** | `docs/operacion.md` | `MOD` | Comando de arranque | `REQ-01.13` |
| **Config** | `pyproject.toml` | `MOD` | Configuración | — |

## 3. Contratos
| Campo | Tipo |
| :--- | :--- |
| `docs/no-es-del-mapa.md` | texto |
"""


def _archivos(room: Path) -> set[str]:
    return {p.relative_to(room).as_posix() for p in room.rglob("*") if p.is_file()}


def _con_diseno(workspace: Path, filas: str = "", *, tabla: str = TABLA) -> Path:
    """Agrega el mapa de impacto (más `filas` extra) al design.md del producto de prueba."""
    spec = workspace / SPEC
    texto = tabla.replace("| **Config**", filas + "| **Config**") if filas else tabla
    (spec / "design.md").write_text(texto, encoding="utf-8")
    (workspace / "docs").mkdir(exist_ok=True)
    (workspace / "docs" / "operacion.md").write_text("comando de arranque", encoding="utf-8")
    (workspace / "docs" / "no-es-del-mapa.md").write_text("otra prosa", encoding="utf-8")
    return spec


# --- Parser ---------------------------------------------------------------------------------------


def test_extrae_las_rutas_de_la_columna_ruta_del_archivo() -> None:
    assert extract_design_files(TABLA) == [
        "src/app/modules/demo/domain/services.py",
        "docs/operacion.md",
        "pyproject.toml",
    ]


def test_no_toma_tablas_de_otras_secciones_ni_codigos_de_otras_columnas() -> None:
    rutas = extract_design_files(TABLA)
    assert "docs/no-es-del-mapa.md" not in rutas
    assert "NEW" not in rutas and "REQ-01.1" not in rutas


def test_la_columna_puede_estar_en_otra_posicion() -> None:
    texto = (
        "## 2. Archivos Afectados\n"
        "| Acción | Responsabilidad | Ruta |\n"
        "| :--- | :--- | :--- |\n"
        "| `NEW` | Algo | `docs/a.md`, `docs/b.md` |\n"
    )
    assert extract_design_files(texto) == ["docs/a.md", "docs/b.md"]


@pytest.mark.parametrize(
    "texto",
    [
        "",
        "## 1. Visión\nSin mapa.\n",
        "## 2. Componentes y Archivos Afectados\nSolo prosa, sin tabla.\n",
        "## 2. Mapa de Impacto\n| Capa | Responsabilidad |\n| :--- | :--- |\n| X | `docs/a.md` |\n",
    ],
)
def test_sin_seccion_o_sin_columna_no_devuelve_nada(texto: str) -> None:
    assert extract_design_files(texto) == []


def test_descarta_lo_que_no_parece_una_ruta_de_archivo() -> None:
    texto = (
        "## 2. Mapa de Impacto\n"
        "| Capa | Ruta del Archivo |\n| :--- | :--- |\n"
        "| A | `src/carpeta/` |\n| B | `dos palabras.md` |\n| C | `NEW` |\n"
        "| D | `$(rm -rf x)` |\n| E | `docs/ok.md` |\n"
    )
    assert extract_design_files(texto) == ["docs/ok.md"]


# --- Clean-room -----------------------------------------------------------------------------------


def test_el_clean_room_incluye_el_documento_del_mapa(workspace: Path, tmp_path: Path) -> None:
    spec = _con_diseno(workspace)
    room = build_cleanroom(workspace, spec, tmp_path / "room")
    archivos = _archivos(room)
    assert "docs/operacion.md" in archivos
    # Lo que el mapa no lista, o es de otra tabla, sigue afuera.
    assert "docs/no-es-del-mapa.md" not in archivos
    assert not any("progress" in f or "code-summary" in f for f in archivos)


def test_sin_mapa_de_impacto_el_clean_room_queda_como_antes(
    workspace: Path, tmp_path: Path
) -> None:
    (workspace / "docs").mkdir()
    (workspace / "docs" / "operacion.md").write_text("x", encoding="utf-8")
    room = build_cleanroom(workspace, workspace / SPEC, tmp_path / "room")
    assert "docs/operacion.md" not in _archivos(room)


def test_en_spec_only_no_se_copia_nada_del_mapa(workspace: Path, tmp_path: Path) -> None:
    spec = _con_diseno(workspace)
    room = build_cleanroom(workspace, spec, tmp_path / "room", include_code=False)
    assert "docs/operacion.md" not in _archivos(room)


def test_lo_que_ya_cubre_la_lista_blanca_no_se_reporta_como_extra(workspace: Path) -> None:
    spec = _con_diseno(workspace)
    assert design_declared_files(workspace, spec) == ("docs/operacion.md",)


def test_una_ruta_inexistente_se_omite_sin_error(workspace: Path, tmp_path: Path) -> None:
    spec = _con_diseno(workspace, "| **Shared** | `docs/falta.md` | `NEW` | x | `REQ-01.1` |\n")
    room = build_cleanroom(workspace, spec, tmp_path / "room")
    assert "docs/falta.md" not in _archivos(room)
    assert "docs/operacion.md" in _archivos(room)


@pytest.mark.parametrize(
    "ruta",
    [
        ".kiro/specs/FEAT-001-demo/feature-meta.yaml",
        ".kiro/progress/FEAT-001.md",
        "docs/code-summary.md",
        "docs/.env.local",
        "../fuera.md",
        "/etc/passwd",
        ".git/config",
    ],
)
def test_el_mapa_no_puede_abrir_lo_que_el_constructor_escribe(
    ruta: str, workspace: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (workspace / "docs").mkdir(exist_ok=True)
    (workspace / "docs" / "code-summary.md").write_text("resumen", encoding="utf-8")
    (workspace / "docs" / ".env.local").write_text("TOKEN=x", encoding="utf-8")
    spec = _con_diseno(workspace, f"| **Shared** | `{ruta}` | `NEW` | x | `REQ-01.1` |\n")
    with caplog.at_level(logging.WARNING):
        room = build_cleanroom(workspace, spec, tmp_path / "room")  # no debe romper la corrida
    archivos = _archivos(room)
    assert "docs/operacion.md" in archivos  # lo legítimo sigue entrando
    assert "docs/code-summary.md" not in archivos and "docs/.env.local" not in archivos
    assert not any(f.startswith(".git/") or "feature-meta" in f for f in archivos)
    assert not any("progress" in f for f in archivos)


def test_el_mapa_omite_un_symlink_con_advertencia(
    workspace: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secreto = tmp_path / "secreto.txt"
    secreto.write_text("token", encoding="utf-8")
    (workspace / "docs").mkdir(exist_ok=True)
    (workspace / "docs" / "enlace.md").symlink_to(secreto)
    spec = _con_diseno(workspace, "| **Shared** | `docs/enlace.md` | `NEW` | x | `REQ-01.1` |\n")
    with caplog.at_level(logging.WARNING):
        room = build_cleanroom(workspace, spec, tmp_path / "room")
    assert "docs/enlace.md" not in _archivos(room)
    assert any("omitida" in r.message for r in caplog.records)


def test_el_mapa_omite_un_archivo_muy_grande(workspace: Path, tmp_path: Path) -> None:
    (workspace / "docs").mkdir(exist_ok=True)
    (workspace / "docs" / "enorme.md").write_bytes(b"x" * (256 * 1024 + 1))
    spec = _con_diseno(workspace, "| **Shared** | `docs/enorme.md` | `NEW` | x | `REQ-01.1` |\n")
    assert "docs/enorme.md" not in _archivos(build_cleanroom(workspace, spec, tmp_path / "room"))


def test_el_mapa_no_copia_carpetas(workspace: Path) -> None:
    (workspace / "docs" / "sub").mkdir(parents=True, exist_ok=True)
    (workspace / "docs" / "sub" / "x.md").write_text("x", encoding="utf-8")
    spec = _con_diseno(workspace, "| **Shared** | `docs/sub` | `NEW` | x | `REQ-01.1` |\n")
    assert design_declared_files(workspace, spec) == ("docs/operacion.md",)


def test_lo_declarado_a_mano_y_lo_del_mapa_se_suman_sin_repetirse(
    workspace: Path, tmp_path: Path
) -> None:
    spec = _con_diseno(workspace)
    room = build_cleanroom(
        workspace,
        spec,
        tmp_path / "room",
        extra_allow=("docs/no-es-del-mapa.md", "docs/operacion.md"),
    )
    assert {"docs/operacion.md", "docs/no-es-del-mapa.md"} <= _archivos(room)


def test_el_orquestador_arma_el_clean_room_con_lo_que_lista_el_mapa(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _con_diseno(workspace)
    visto: list[bool] = []

    def espia(workspace: Path, spec_dir: Path, destino: Path, **kwargs: Any) -> Path:
        sala = build_cleanroom(workspace, spec_dir, destino, **kwargs)
        visto.append((sala / "docs" / "operacion.md").is_file())
        return sala

    monkeypatch.setattr("sfgf_gatekeeper.orchestrator.build_cleanroom", espia)
    cfg = GateConfig(
        workspace=workspace,
        spec_dir=spec,
        output_dir=spec,
        backend=FixtureBackend(FIXTURES / "auditors_ok"),
        engine="fixtures",
        checks=(CommandCheck("ok", "OK", (sys.executable, "-c", "pass")),),
        commit="abc1234",
    )
    # El design.md de prueba no trae las propiedades del contrato: el veredicto no importa.
    asyncio.run(run_gate(cfg))
    assert visto == [True]
