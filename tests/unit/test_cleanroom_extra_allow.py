"""Archivos extra que el producto declara para el clean-room (`--extra-allow`)."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

from sfgf_gatekeeper.backends import FixtureBackend
from sfgf_gatekeeper.cleanroom import (
    MAX_EXTRA_ALLOW,
    CleanroomError,
    build_cleanroom,
    normalize_extra_allow,
)
from sfgf_gatekeeper.cli import _extra_allow, main
from sfgf_gatekeeper.orchestrator import GateConfig, GateResult, run_gate
from sfgf_gatekeeper.preflight import CommandCheck

SPEC = ".kiro/specs/FEAT-001-demo"
FIXTURES = Path(__file__).parent.parent / "fixtures"


def _archivos(room: Path) -> set[str]:
    return {p.relative_to(room).as_posix() for p in room.rglob("*") if p.is_file()}


@pytest.fixture
def con_documento(workspace: Path) -> Path:
    (workspace / "docs").mkdir()
    (workspace / "docs" / "operacion.md").write_text("comando de arranque", encoding="utf-8")
    return workspace


def test_sin_declaracion_el_documento_no_entra(con_documento: Path, tmp_path: Path) -> None:
    room = build_cleanroom(con_documento, con_documento / SPEC, tmp_path / "room")
    assert "docs/operacion.md" not in _archivos(room)


def test_el_documento_declarado_entra_en_modo_completo(con_documento: Path, tmp_path: Path) -> None:
    room = build_cleanroom(
        con_documento, con_documento / SPEC, tmp_path / "room", extra_allow=("docs/operacion.md",)
    )
    assert (room / "docs" / "operacion.md").read_text(encoding="utf-8") == "comando de arranque"
    # Lo del constructor sigue afuera.
    assert not any("progress" in f or "code-summary" in f for f in _archivos(room))


def test_en_modo_spec_only_no_se_copia_nada_extra(con_documento: Path, tmp_path: Path) -> None:
    room = build_cleanroom(
        con_documento,
        con_documento / SPEC,
        tmp_path / "room",
        include_code=False,
        extra_allow=("docs/operacion.md",),
    )
    assert "docs/operacion.md" not in _archivos(room)


def test_una_carpeta_declarada_con_archivos_del_constructor_falla_cerrado(
    con_documento: Path, tmp_path: Path
) -> None:
    (con_documento / "docs" / "code-summary.md").write_text("resumen", encoding="utf-8")
    with pytest.raises(CleanroomError, match="prohibidos"):
        build_cleanroom(
            con_documento, con_documento / SPEC, tmp_path / "room", extra_allow=("docs",)
        )


@pytest.mark.parametrize(
    "ruta",
    [
        "/etc/passwd",
        "../fuera.md",
        "docs/../../fuera.md",
        ".",
        "./",
        ".git",
        ".git/config",
        ".kiro",  # abre .kiro/specs y .kiro/progress
        ".kiro/specs",
        ".kiro/specs/FEAT-001-demo/feature-meta.yaml",
        ".kiro/progress/FEAT-001.md",
        ".kiro/workflow-runs",
        ".env",
        "docs/.env.local",
        "docs/code-summary.md",
    ],
)
def test_rutas_peligrosas_se_rechazan(ruta: str, con_documento: Path) -> None:
    (con_documento / ".env").write_text("TOKEN=x", encoding="utf-8")
    (con_documento / "docs" / ".env.local").write_text("TOKEN=x", encoding="utf-8")
    (con_documento / "docs" / "code-summary.md").write_text("resumen", encoding="utf-8")
    with pytest.raises(CleanroomError):
        normalize_extra_allow(con_documento, (ruta,))


def test_una_ruta_inexistente_es_un_error_y_no_se_ignora(con_documento: Path) -> None:
    with pytest.raises(CleanroomError, match="no existe"):
        normalize_extra_allow(con_documento, ("docs/no-esta.md",))


def test_un_symlink_se_rechaza(con_documento: Path, tmp_path: Path) -> None:
    secreto = tmp_path / "secreto.txt"
    secreto.write_text("token", encoding="utf-8")
    (con_documento / "docs" / "enlace.md").symlink_to(secreto)
    with pytest.raises(CleanroomError, match="symlink"):
        normalize_extra_allow(con_documento, ("docs/enlace.md",))


def test_un_directorio_que_es_symlink_a_fuera_se_rechaza(
    con_documento: Path, tmp_path: Path
) -> None:
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "x.md").write_text("x", encoding="utf-8")
    (con_documento / "docs" / "ext").symlink_to(fuera, target_is_directory=True)
    with pytest.raises(CleanroomError):
        normalize_extra_allow(con_documento, ("docs/ext/x.md",))


def test_normaliza_y_no_repite(con_documento: Path) -> None:
    assert normalize_extra_allow(
        con_documento, (" ./docs/operacion.md ", "docs/operacion.md", "docs/operacion.md/", "")
    ) == ("docs/operacion.md",)


def test_hay_un_maximo_de_rutas(con_documento: Path) -> None:
    for i in range(MAX_EXTRA_ALLOW + 1):
        (con_documento / "docs" / f"d{i}.md").write_text("x", encoding="utf-8")
    rutas = tuple(f"docs/d{i}.md" for i in range(MAX_EXTRA_ALLOW + 1))
    with pytest.raises(CleanroomError, match="máximo"):
        normalize_extra_allow(con_documento, rutas)


def test_la_opcion_y_la_variable_de_entorno_se_suman(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GATEKEEPER_EXTRA_ALLOW", "docs/a.md, docs/b.md\ndocs/c.md")
    args = argparse.Namespace(extra_allow=["docs/d.md,docs/e.md"])
    assert _extra_allow(args) == [
        "docs/d.md",
        "docs/e.md",
        "docs/a.md",
        "docs/b.md",
        "docs/c.md",
    ]


def test_el_cli_corta_con_uso_incorrecto_si_la_ruta_extra_es_peligrosa(workspace: Path) -> None:
    codigo = main(
        [
            "run",
            "--workspace",
            str(workspace),
            "--spec",
            SPEC,
            "--backend",
            "fixtures",
            "--fixtures-dir",
            str(FIXTURES / "auditors_ok"),
            "--extra-allow",
            ".kiro/progress",
        ]
    )
    assert codigo == 2


def test_el_cli_entrega_las_rutas_declaradas_a_la_configuracion(
    con_documento: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configuraciones: list[GateConfig] = []

    async def espia(cfg: GateConfig) -> GateResult:
        configuraciones.append(cfg)
        return await run_gate(cfg)

    monkeypatch.setattr("sfgf_gatekeeper.cli.run_gate", espia)
    monkeypatch.setenv("GATEKEEPER_EXTRA_ALLOW", "docs/operacion.md")
    codigo = main(
        [
            "run",
            "--workspace",
            str(con_documento),
            "--spec",
            SPEC,
            "--backend",
            "fixtures",
            "--fixtures-dir",
            str(FIXTURES / "auditors_ok"),
            "--skip-preflight",
        ]
    )
    assert (
        codigo == 1
    )  # --skip-preflight nunca aprueba; lo que importa es que no sea un error de uso
    assert [c.extra_allow for c in configuraciones] == [("docs/operacion.md",)]


def test_el_orquestador_construye_el_clean_room_con_la_ruta_declarada(
    con_documento: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    visto: list[bool] = []

    def espia(workspace: Path, spec_dir: Path, destino: Path, **kwargs: Any) -> Path:
        sala = build_cleanroom(workspace, spec_dir, destino, **kwargs)
        visto.append((sala / "docs" / "operacion.md").is_file())
        return sala

    monkeypatch.setattr("sfgf_gatekeeper.orchestrator.build_cleanroom", espia)
    spec = con_documento / SPEC
    cfg = GateConfig(
        workspace=con_documento,
        spec_dir=spec,
        output_dir=spec,
        backend=FixtureBackend(FIXTURES / "auditors_ok"),
        engine="fixtures",
        checks=(CommandCheck("ok", "OK", (sys.executable, "-c", "pass")),),
        commit="abc1234",
        extra_allow=("docs/operacion.md",),
    )
    resultado = asyncio.run(run_gate(cfg))
    assert resultado.exit_code == 0
    assert visto == [True]
