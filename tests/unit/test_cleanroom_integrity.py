"""Integridad del clean-room: un auditor no puede modificar lo que audita.

La garantía de solo lectura descansa en las políticas del SDK de Antigravity. Con otro backend (los
auditores de OpenCode usaron el agente `build`, que puede escribir) nada impedía que modificaran el
código, los tests o el contrato, y el Gatekeeper no lo comprobaba. Se calcula un hash del
clean-room antes y después de los auditores; si difiere, el veredicto es REJECTED con cualquier
backend.

Cuidado con los falsos positivos: los auditores ejecutan `uv run pytest` ADENTRO del clean-room,
que escribe `__pycache__`, `.pytest_cache`, `.hypothesis`, `.coverage`, etc. Eso es legítimo y no
cuenta; si contara, todo Gate daría REJECTED.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from sfgf_gatekeeper.backends import AuditorBackend, AuditorRequest, FixtureBackend
from sfgf_gatekeeper.cleanroom import compare_snapshots, digest, snapshot
from sfgf_gatekeeper.models import Mode
from sfgf_gatekeeper.orchestrator import GateConfig, GateResult, run_gate
from sfgf_gatekeeper.preflight import CommandCheck

FIXTURES = Path(__file__).parents[1] / "fixtures"
OK_CHECKS = (CommandCheck("ok", "OK", (sys.executable, "-c", "pass")),)
SPEC = ".kiro/specs/FEAT-001-demo"


@pytest.fixture
def room(tmp_path: Path) -> Path:
    root = tmp_path / "room"
    (root / "src" / "app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / ".kiro" / "steering").mkdir(parents=True)
    (root / "src" / "app" / "mod.py").write_text(
        "def f() -> int:\n    return 1\n", encoding="utf-8"
    )
    (root / "tests" / "test_mod.py").write_text(
        "def test_f() -> None:\n    pass\n", encoding="utf-8"
    )
    (root / ".kiro" / "steering" / "tech.md").write_text("# tech\n", encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    return root


# --- snapshot y comparación ----------------------------------------------------------------------


def test_el_hash_es_estable_y_no_depende_del_orden_de_creacion(room: Path, tmp_path: Path) -> None:
    otro = tmp_path / "otro"
    for rel in ("tests/test_mod.py", "src/app/mod.py", ".kiro/steering/tech.md", "pyproject.toml"):
        destino = otro / rel
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes((room / rel).read_bytes())
    assert digest(snapshot(room)) == digest(snapshot(otro))
    assert digest(snapshot(room)) == digest(snapshot(room))


def test_el_hash_cambia_con_un_byte(room: Path) -> None:
    antes = digest(snapshot(room))
    (room / "src" / "app" / "mod.py").write_text(
        "def f() -> int:\n    return 2\n", encoding="utf-8"
    )
    assert digest(snapshot(room)) != antes


def test_detecta_modificado_agregado_y_borrado(room: Path) -> None:
    antes = snapshot(room)
    (room / "src" / "app" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (room / "tests" / "nuevo.py").write_text("y = 2\n", encoding="utf-8")
    (room / "pyproject.toml").unlink()
    cambios = compare_snapshots(antes, snapshot(room))
    assert cambios.modificados == ["src/app/mod.py"]
    assert cambios.agregados == ["tests/nuevo.py"]
    assert cambios.borrados == ["pyproject.toml"]
    assert cambios


def test_sin_cambios_no_hay_diferencias(room: Path) -> None:
    antes = snapshot(room)
    assert not compare_snapshots(antes, snapshot(room))


@pytest.mark.skipif(os.name == "nt", reason="symlinks de POSIX")
def test_un_symlink_se_registra_sin_seguirlo(room: Path, tmp_path: Path) -> None:
    secreto = tmp_path / "secreto.txt"
    secreto.write_text("no leer", encoding="utf-8")
    (room / "src" / "enlace").symlink_to(secreto)

    antes = snapshot(room)
    assert antes["src/enlace"].startswith("symlink:")
    # El destino está FUERA del clean-room: si se siguiera el enlace, un cambio ahí alteraría la
    # huella de un árbol que el auditor no tocó y el Gate daría un falso positivo.
    secreto.write_text("otro contenido", encoding="utf-8")
    assert not compare_snapshots(antes, snapshot(room))


@pytest.mark.skipif(os.name == "nt", reason="symlinks de POSIX")
def test_un_symlink_nuevo_cuenta_como_agregado(room: Path, tmp_path: Path) -> None:
    antes = snapshot(room)
    (room / "src" / "enlace").symlink_to(tmp_path / "cualquiera")
    assert compare_snapshots(antes, snapshot(room)).agregados == ["src/enlace"]


@pytest.mark.parametrize(
    "ruta",
    [
        "src/app/__pycache__/mod.cpython-312.pyc",
        "tests/__pycache__/test_mod.cpython-312-pytest-9.pyc",
        ".pytest_cache/v/cache/lastfailed",
        ".hypothesis/examples/abc",
        ".mypy_cache/3.12/mod.json",
        ".ruff_cache/0.1/x",
        ".venv/lib/python3.12/site.py",
        ".coverage",
        ".coverage.host.123",
        "coverage.xml",
        "junit.xml",
        "htmlcov/index.html",
        "uv.lock",
    ],
)
def test_lo_que_generan_las_herramientas_no_cuenta(room: Path, ruta: str) -> None:
    antes = snapshot(room)
    destino = room / ruta
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text("generado por pytest, uv o coverage", encoding="utf-8")
    assert not compare_snapshots(antes, snapshot(room)), ruta


@pytest.mark.parametrize(
    "ruta", ["src/app/nuevo.py", "tests/test_nuevo.py", ".kiro/steering/otro.md", "README.md"]
)
def test_un_archivo_nuevo_de_codigo_tests_steering_o_docs_si_cuenta(room: Path, ruta: str) -> None:
    antes = snapshot(room)
    destino = room / ruta
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text("escrito por el auditor", encoding="utf-8")
    assert compare_snapshots(antes, snapshot(room)).agregados == [ruta]


def test_un_archivo_ilegible_no_tumba_el_snapshot(room: Path) -> None:
    if os.name == "nt":
        pytest.skip("permisos de POSIX")
    ilegible = room / "src" / "app" / "ilegible.py"
    ilegible.write_text("x = 1\n", encoding="utf-8")
    ilegible.chmod(0)
    try:
        assert "src/app/ilegible.py" in snapshot(room)
    finally:
        ilegible.chmod(0o644)


# --- integrado con el Gate -----------------------------------------------------------------------


class _Escribe:
    """Backend que, además de responder como el grabado, hace `accion` dentro del clean-room."""

    def __init__(self, accion: str) -> None:
        self._accion = accion
        self._real: AuditorBackend = FixtureBackend(FIXTURES / "auditors_ok")

    async def run(self, request: AuditorRequest) -> str:
        sala = request.cleanroom
        if request.name in {"functional", "spec_only"}:
            if self._accion == "modificar-codigo":
                (sala / "src/app/modules/demo/domain/services.py").write_text(
                    "x = 1\n", encoding="utf-8"
                )
            elif self._accion == "debilitar-test":
                (sala / "tests/test_demo.py").write_text(
                    "def test_ok() -> None:\n    pass\n", encoding="utf-8"
                )
            elif self._accion == "borrar-contrato":
                (sala / SPEC / "requirements.md").unlink()
            elif self._accion == "agregar-archivo":
                (sala / "src/backdoor.py").write_text("pass\n", encoding="utf-8")
            elif self._accion == "solo-cache-de-herramientas":
                (sala / ".pytest_cache").mkdir(exist_ok=True)
                (sala / ".pytest_cache/lastfailed").write_text("{}", encoding="utf-8")
                (sala / ".coverage").write_text("datos", encoding="utf-8")
                (sala / "src/app/__pycache__").mkdir(exist_ok=True)
                (sala / "src/app/__pycache__/x.pyc").write_bytes(b"\x00")
        return await self._real.run(request)


def _gate(workspace: Path, backend: AuditorBackend, **kw: object) -> GateResult:
    base: dict[str, object] = dict(
        workspace=workspace,
        spec_dir=workspace / SPEC,
        output_dir=workspace / SPEC,
        backend=backend,
        engine="fixtures",
        checks=OK_CHECKS,
        update_meta=False,
        commit="abc1234",
    )
    base.update(kw)
    return asyncio.run(run_gate(GateConfig(**base)))  # type: ignore[arg-type]


def _ids(resultado: GateResult) -> list[str]:
    return [f["id"] for f in resultado.report["findings"]]


def test_un_gate_normal_sigue_aprobando(workspace: Path) -> None:
    resultado = _gate(workspace, FixtureBackend(FIXTURES / "auditors_ok"))
    assert resultado.exit_code == 0
    assert not any(i.startswith("GK-INTEGRITY") for i in _ids(resultado))


def test_las_escrituras_de_pytest_dentro_del_cleanroom_no_rechazan(workspace: Path) -> None:
    resultado = _gate(workspace, _Escribe("solo-cache-de-herramientas"))
    assert resultado.exit_code == 0, resultado.report["findings"]


@pytest.mark.parametrize(
    ("accion", "archivo"),
    [
        ("modificar-codigo", "services.py"),
        ("debilitar-test", "test_demo.py"),
        ("borrar-contrato", "requirements.md"),
        ("agregar-archivo", "backdoor.py"),
    ],
)
def test_un_auditor_que_escribe_en_el_cleanroom_rechaza_el_gate(
    workspace: Path, accion: str, archivo: str
) -> None:
    resultado = _gate(workspace, _Escribe(accion))
    assert resultado.exit_code == 1
    assert resultado.report["verdict"] == "REJECTED"
    assert "GK-INTEGRITY-001" in _ids(resultado)
    hallazgo = next(f for f in resultado.report["findings"] if f["id"] == "GK-INTEGRITY-001")
    assert hallazgo["severity"] == "CRITICAL"
    assert archivo in hallazgo["evidence"]
    assert "sha256" in hallazgo["evidence"]


def test_en_spec_only_tambien_se_vigila_el_cleanroom(workspace: Path) -> None:
    # En el Gate 1 el clean-room trae el contrato: si un auditor lo reescribe, la auditoría no vale.
    class _ReescribeContrato(_Escribe):
        async def run(self, request: AuditorRequest) -> str:
            (request.cleanroom / SPEC / "design.md").write_text("# otro\n", encoding="utf-8")
            return await FixtureBackend(FIXTURES / "auditors_ok").run(request)

    resultado = _gate(workspace, _ReescribeContrato("x"), mode=Mode.SPEC_ONLY)
    assert resultado.exit_code == 1
    assert "GK-INTEGRITY-001" in _ids(resultado)


def test_la_evidencia_se_acota_cuando_hay_muchos_cambios(workspace: Path) -> None:
    class _Masivo(_Escribe):
        async def run(self, request: AuditorRequest) -> str:
            for n in range(40):
                (request.cleanroom / "src" / f"basura_{n}.py").write_text(
                    "pass\n", encoding="utf-8"
                )
            return await FixtureBackend(FIXTURES / "auditors_ok").run(request)

    resultado = _gate(workspace, _Masivo("x"))
    hallazgo = next(f for f in resultado.report["findings"] if f["id"] == "GK-INTEGRITY-001")
    assert "40 agregados" in hallazgo["evidence"]
    assert len(hallazgo["evidence"]) < 1500
    assert json.dumps(resultado.report)  # y el reporte sigue siendo serializable


def test_el_cleanroom_modificado_no_aprueba_aunque_los_auditores_digan_todo_ok(
    workspace: Path,
) -> None:
    resultado = _gate(workspace, _Escribe("modificar-codigo"))
    s = resultado.report["summary"]
    assert s["ears_requirements_verified"] == s["ears_requirements_total"] > 0
    assert resultado.report["verdict"] == "REJECTED"
