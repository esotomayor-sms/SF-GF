"""El Gatekeeper falla cerrado: ante cualquier falla propia termina en un reporte REJECTED.

Antes, una excepción (un `feature-meta.yaml` incompleto, un chequeo que lanza, un auditor que
revienta con algo que no es `AuditorError`, un `feature_id` que no valida contra el schema) escapaba
sin reporte, o peor: dejaba escrito un reporte APPROVED y salía con código 1 (el KeyError de
`meta.py` ocurría DESPUÉS de escribir el reporte). Un veredicto que depende de que nada falle no es
un control.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest
import yaml

from sfgf_gatekeeper import cli, orchestrator
from sfgf_gatekeeper.backends import AuditorBackend, AuditorError, AuditorRequest, FixtureBackend
from sfgf_gatekeeper.cli import main
from sfgf_gatekeeper.models import Mode
from sfgf_gatekeeper.orchestrator import GateConfig, GateResult, run_gate
from sfgf_gatekeeper.preflight import CommandCheck, PythonCheck, _architecture
from sfgf_gatekeeper.report import validate_report

FIXTURES = Path(__file__).parents[1] / "fixtures"
OK_CHECKS = (CommandCheck("ok", "OK", (sys.executable, "-c", "pass")),)
SPEC = ".kiro/specs/FEAT-001-demo"


def _cfg(workspace: Path, spec: str = SPEC, **kw: object) -> GateConfig:
    base: dict[str, object] = dict(
        workspace=workspace,
        spec_dir=workspace / spec,
        output_dir=workspace / spec,
        backend=FixtureBackend(FIXTURES / "auditors_ok"),
        engine="fixtures",
        checks=OK_CHECKS,
        update_meta=True,
        commit="abc1234",
    )
    base.update(kw)
    return GateConfig(**base)  # type: ignore[arg-type]


def _correr(workspace: Path, spec: str = SPEC, **kw: object) -> GateResult:
    return asyncio.run(run_gate(_cfg(workspace, spec, **kw)))


def _meta_path(workspace: Path, spec: str = SPEC) -> Path:
    return workspace / spec / "feature-meta.yaml"


def _reporte(workspace: Path, spec: str = SPEC) -> dict[str, object]:
    texto = (workspace / spec / "validation-report.json").read_text(encoding="utf-8")
    reporte: dict[str, object] = json.loads(texto)
    validate_report(reporte)  # el reporte de una falla también tiene que ser válido
    return reporte


def _ids(reporte: dict[str, object]) -> list[str]:
    return [f["id"] for f in reporte["findings"]]  # type: ignore[attr-defined]


# --- feature-meta.yaml incompleto o ilegible ---------------------------------------------------


def test_un_meta_sin_lifecycle_se_completa_y_registra_el_intento(workspace: Path) -> None:
    _meta_path(workspace).write_text("feature_id: FEAT-001\n", encoding="utf-8")
    resultado = _correr(workspace)
    assert resultado.exit_code == 0
    assert resultado.new_status is None  # sin estado previo no hay transición que informar
    gate = yaml.safe_load(_meta_path(workspace).read_text(encoding="utf-8"))["lifecycle"][
        "gate_2_antigravity_validation"
    ]
    assert gate["attempts"] == 1 and gate["verdict"] == "APPROVED"
    assert _reporte(workspace)["verdict"] == "APPROVED"


def test_un_meta_sin_el_bloque_del_gate_2_se_completa(workspace: Path) -> None:
    _meta_path(workspace).write_text(
        "feature_id: FEAT-001\nlifecycle:\n  status: AGENT_BUILDING\n  spec_version: '1.0.0'\n",
        encoding="utf-8",
    )
    resultado = _correr(workspace)
    assert resultado.exit_code == 0
    assert resultado.new_status == "CLIENT_SHOWCASE"


def test_un_meta_que_no_es_un_mapa_rechaza_con_reporte_y_no_se_toca(workspace: Path) -> None:
    _meta_path(workspace).write_text("- una\n- lista\n", encoding="utf-8")
    resultado = _correr(workspace)
    assert resultado.exit_code == 1
    reporte = _reporte(workspace)
    assert reporte["verdict"] == "REJECTED"
    assert any(i.startswith("GK-META") for i in _ids(reporte))
    assert reporte["feature_id"] == "FEAT-001"  # sale del nombre de la carpeta
    assert _meta_path(workspace).read_text(encoding="utf-8") == "- una\n- lista\n"


def test_un_meta_con_yaml_invalido_rechaza_con_reporte(workspace: Path) -> None:
    _meta_path(workspace).write_text("lifecycle: [sin cerrar\n", encoding="utf-8")
    resultado = _correr(workspace)
    assert resultado.exit_code == 1
    assert any(i.startswith("GK-META") for i in _ids(_reporte(workspace)))


def test_un_meta_vacio_rechaza_con_reporte(workspace: Path) -> None:
    _meta_path(workspace).write_text("", encoding="utf-8")
    resultado = _correr(workspace)
    assert resultado.exit_code == 1
    assert _reporte(workspace)["verdict"] == "REJECTED"


def test_si_no_se_puede_registrar_el_intento_el_reporte_no_dice_aprobado(workspace: Path) -> None:
    # El caso original: el reporte quedaba escrito APPROVED y después reventaba el KeyError.
    original = "feature_id: FEAT-001\nlifecycle: no-es-un-mapa\n"
    _meta_path(workspace).write_text(original, encoding="utf-8")
    resultado = _correr(workspace)
    assert resultado.exit_code == 1
    assert resultado.new_status is None
    reporte = _reporte(workspace)
    assert reporte["verdict"] == "REJECTED"
    assert any(i.startswith("GK-META") for i in _ids(reporte))
    assert _meta_path(workspace).read_text(encoding="utf-8") == original


def test_el_meta_se_escribe_de_forma_atomica(workspace: Path) -> None:
    resultado = _correr(workspace)
    assert resultado.exit_code == 0
    sobrantes = [p.name for p in (workspace / SPEC).iterdir() if p.name.startswith(".tmp")]
    assert sobrantes == []
    assert "# estado de prueba" in _meta_path(workspace).read_text(encoding="utf-8")


# --- identidad de la Feature -------------------------------------------------------------------


def test_un_bug_se_identifica_por_la_carpeta(workspace: Path) -> None:
    # `spec_dir.name[:8]` daba "BUG-001-", que no valida contra el schema: sin reporte.
    destino = workspace / ".kiro/specs/BUG-001-desborde"
    shutil.move(str(workspace / SPEC), str(destino))
    (destino / "feature-meta.yaml").write_text(
        "lifecycle:\n  status: AGENT_BUILDING\n  spec_version: '1.0.0'\n"
        "  gate_2_antigravity_validation:\n    attempts: 0\n",
        encoding="utf-8",
    )
    resultado = _correr(workspace, ".kiro/specs/BUG-001-desborde")
    assert resultado.exit_code == 0
    assert _reporte(workspace, ".kiro/specs/BUG-001-desborde")["feature_id"] == "BUG-001"


def test_un_feature_id_invalido_en_el_meta_rechaza_y_usa_la_carpeta(workspace: Path) -> None:
    _meta_path(workspace).write_text(
        "feature_id: 'una feature'\nlifecycle:\n  status: AGENT_BUILDING\n", encoding="utf-8"
    )
    resultado = _correr(workspace)
    assert resultado.exit_code == 1
    reporte = _reporte(workspace)
    assert reporte["feature_id"] == "FEAT-001"
    assert any(i.startswith("GK-META") for i in _ids(reporte))


def test_sin_forma_de_saber_la_feature_el_reporte_dice_unknown_y_rechaza(workspace: Path) -> None:
    destino = workspace / ".kiro/specs/algo-sin-id"
    shutil.move(str(workspace / SPEC), str(destino))
    (destino / "feature-meta.yaml").write_text("lifecycle: {status: AGENT_BUILDING}\n")
    resultado = _correr(workspace, ".kiro/specs/algo-sin-id")
    assert resultado.exit_code == 1
    reporte = _reporte(workspace, ".kiro/specs/algo-sin-id")
    assert reporte["feature_id"] == "UNKNOWN"


# --- chequeos del pre-flight que fallan ---------------------------------------------------------


def test_un_chequeo_de_python_que_lanza_es_un_hallazgo_y_el_resto_corre(workspace: Path) -> None:
    def explota(_: Path) -> list[str]:
        raise ValueError("falla interna del chequeo")

    checks = (
        PythonCheck("roto", "Chequeo roto", explota),
        CommandCheck("despues", "Siguiente", (sys.executable, "-c", "pass")),
    )
    resultado = _correr(workspace, checks=checks)
    assert resultado.exit_code == 1
    reporte = _reporte(workspace)
    estados = {r["label"]: r["status"] for r in reporte["pre_flight_results"]}  # type: ignore[attr-defined]
    assert estados == {"Chequeo roto": "ERROR", "Siguiente": "PASS"}
    assert "PREFLIGHT-ROTO-001" in _ids(reporte)
    texto = json.dumps(reporte["findings"])
    assert "falla interna del chequeo" in texto


def test_un_archivo_con_error_de_sintaxis_no_tumba_el_chequeo_de_arquitectura(
    workspace: Path,
) -> None:
    malo = workspace / "src/app/modules/demo/domain/roto.py"
    malo.write_text("def (:\n", encoding="utf-8")
    checks = (PythonCheck("architecture", "Fronteras de arquitectura", _architecture),)
    resultado = _correr(workspace, checks=checks)
    assert resultado.exit_code == 1
    reporte = _reporte(workspace)
    assert "PREFLIGHT-ARCHITECTURE-001" in _ids(reporte)
    assert "SyntaxError" in json.dumps(reporte["findings"])


@pytest.mark.skipif(os.name == "nt", reason="los permisos de ejecución son de POSIX")
def test_un_comando_sin_permiso_de_ejecucion_es_un_hallazgo_no_una_excepcion(
    workspace: Path, tmp_path: Path
) -> None:
    herramienta = tmp_path / "herramienta"
    herramienta.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    herramienta.chmod(herramienta.stat().st_mode & ~(stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
    checks = (CommandCheck("sinpermiso", "Sin permiso", (str(herramienta),)),)
    resultado = _correr(workspace, checks=checks)
    assert resultado.exit_code == 1
    reporte = _reporte(workspace)
    assert reporte["pre_flight_results"][0]["status"] == "ERROR"  # type: ignore[index]
    assert "PREFLIGHT-SINPERMISO-001" in _ids(reporte)


# --- auditores que fallan -----------------------------------------------------------------------


class _Explota:
    """Backend que lanza una excepción que NO es `AuditorError` en un auditor."""

    def __init__(self, nombre: str, error: BaseException) -> None:
        self._nombre, self._error = nombre, error
        self._real: AuditorBackend = FixtureBackend(FIXTURES / "auditors_ok")

    async def run(self, request: AuditorRequest) -> str:
        if request.name == self._nombre:
            raise self._error
        return await self._real.run(request)


@pytest.mark.parametrize(
    "error", [RuntimeError("se cayó el SDK"), TimeoutError("sin respuesta"), OSError("red")]
)
def test_un_auditor_que_revienta_con_cualquier_excepcion_rechaza_con_reporte(
    workspace: Path, error: Exception
) -> None:
    resultado = _correr(workspace, backend=_Explota("security", error))
    assert resultado.exit_code == 1
    reporte = _reporte(workspace)
    assert reporte["verdict"] == "REJECTED"
    assert "GK-AUDITOR-001" in _ids(reporte)
    assert reporte["summary"]["auditor_errors"] == 1  # type: ignore[index]
    # los otros dos auditores sí informaron
    assert reporte["summary"]["ears_requirements_verified"] > 0  # type: ignore[index]


# --- clean-room ---------------------------------------------------------------------------------


def test_un_cleanroom_que_no_se_puede_armar_rechaza_con_reporte_y_cuenta_el_intento(
    workspace: Path,
) -> None:
    (workspace / "src" / ".env").write_text("SECRETO=x\n", encoding="utf-8")
    resultado = _correr(workspace)
    assert resultado.exit_code == 1
    reporte = _reporte(workspace)
    assert "GK-CLEANROOM-001" in _ids(reporte)
    assert "src/.env" in json.dumps(reporte["findings"])
    gate = yaml.safe_load(_meta_path(workspace).read_text(encoding="utf-8"))["lifecycle"][
        "gate_2_antigravity_validation"
    ]
    assert gate["attempts"] == 1 and gate["verdict"] == "REJECTED"


def test_spec_only_con_el_contrato_incompleto_rechaza_con_reporte(workspace: Path) -> None:
    # El Gate 1 (spec-only) también falla cerrado: sin design.md el clean-room no se puede armar.
    (workspace / SPEC / "design.md").unlink()
    resultado = _correr(workspace, mode=Mode.SPEC_ONLY, update_meta=False)
    assert resultado.exit_code == 1
    reporte = _reporte(workspace)
    assert reporte["mode"] == "spec-only"
    assert "GK-CLEANROOM-001" in _ids(reporte)
    assert "design.md" in json.dumps(reporte["findings"])


# --- falla interna del propio Gatekeeper ---------------------------------------------------------


def test_una_excepcion_interna_rechaza_con_reporte_y_no_cuenta_el_intento(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    llamadas = {"n": 0}
    real = orchestrator.evaluate

    def evaluar_roto(inputs: object) -> object:
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            raise RuntimeError("bug del Gatekeeper")
        return real(inputs)  # type: ignore[arg-type]

    monkeypatch.setattr(orchestrator, "evaluate", evaluar_roto)
    resultado = _correr(workspace)
    assert resultado.exit_code == 1
    reporte = _reporte(workspace)
    assert reporte["verdict"] == "REJECTED"
    assert "GK-INTERNAL-001" in _ids(reporte)
    assert "bug del Gatekeeper" in json.dumps(reporte["findings"])
    # un fallo del Gatekeeper no es culpa del constructor: no consume uno de sus intentos
    gate = yaml.safe_load(_meta_path(workspace).read_text(encoding="utf-8"))["lifecycle"][
        "gate_2_antigravity_validation"
    ]
    assert gate["attempts"] == 0


def test_el_reporte_del_fallo_interno_no_incluye_el_traceback(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = orchestrator.evaluate
    estado = {"primera": True}

    def evaluar_roto(inputs: object) -> object:
        if estado["primera"]:
            estado["primera"] = False
            raise RuntimeError("detalle")
        return real(inputs)  # type: ignore[arg-type]

    monkeypatch.setattr(orchestrator, "evaluate", evaluar_roto)
    _correr(workspace)
    assert "Traceback" not in json.dumps(_reporte(workspace))


# --- CLI ------------------------------------------------------------------------------------------


def test_cli_si_no_puede_escribir_el_reporte_sale_con_1_y_un_mensaje(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ocupado = tmp_path / "es-un-archivo"
    ocupado.write_text("x", encoding="utf-8")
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
            "--output-dir",
            str(ocupado),
            "--skip-preflight",
        ]
    )
    capturado = capsys.readouterr()
    assert codigo == 1
    assert "error" in capturado.err.lower()
    assert "Traceback" not in capturado.err


def test_cli_un_spec_fuera_del_workspace_es_un_error_de_uso(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    afuera = tmp_path / "otro" / "FEAT-009-x"
    afuera.mkdir(parents=True)
    (afuera / "requirements.md").write_text("- **`REQ-01.1`**: x\n", encoding="utf-8")
    codigo = main(["run", "--workspace", str(workspace), "--spec", str(afuera), "--skip-preflight"])
    assert codigo == 2
    assert "dentro del workspace" in capsys.readouterr().err


def test_cli_un_cleanroom_roto_ya_no_sale_con_2_sin_reporte(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Con el pre-flight real los auditores no correrían y el clean-room nunca se armaría: se
    # sustituye por uno que pasa para llegar al punto que se quiere probar.
    monkeypatch.setitem(cli.PROFILES, "python-uv", OK_CHECKS)
    (workspace / "src" / ".env").write_text("SECRETO=x\n", encoding="utf-8")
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
        ]
    )
    assert codigo == 1
    assert "GK-CLEANROOM-001" in _ids(_reporte(workspace))


class _Salidas:
    """Backend local que sustituye respuestas puntuales sin invocar un proveedor."""

    def __init__(self, respuestas: dict[str, list[str]]) -> None:
        self._respuestas = respuestas
        self._real: AuditorBackend = FixtureBackend(FIXTURES / "auditors_ok")

    async def run(self, request: AuditorRequest) -> str:
        if respuestas := self._respuestas.get(request.name):
            return respuestas.pop(0)
        return await self._real.run(request)


def _attempts(workspace: Path) -> int:
    meta = yaml.safe_load(_meta_path(workspace).read_text(encoding="utf-8"))
    return meta["lifecycle"]["gate_2_antigravity_validation"]["attempts"]


def test_429_agotado_es_incidente_y_no_consumo_intento(workspace: Path) -> None:
    resultado = _correr(
        workspace,
        backend=_Explota("quality", AuditorError("Error 429 quota")),
        quota_retries=0,
    )
    assert resultado.exit_code == 1
    assert resultado.report["evaluation_classification"] == "INFRASTRUCTURE_INCIDENT"
    assert resultado.report["summary"]["auditor_errors"] == 1
    assert any(item["status"] == "MISSING" for item in resultado.report["pbt_properties"])
    assert _attempts(workspace) == 0


def test_no_json_tras_reintento_de_formato_es_incidente(workspace: Path) -> None:
    resultado = _correr(
        workspace,
        backend=_Salidas({"quality": ["no es JSON", "todavía no es JSON"]}),
    )
    assert resultado.exit_code == 1
    assert resultado.report["evaluation_classification"] == "INFRASTRUCTURE_INCIDENT"
    assert resultado.report["summary"]["auditor_errors"] == 1
    assert _attempts(workspace) == 0


@pytest.mark.parametrize(
    ("auditor", "campo", "clave"),
    [
        ("functional", "requirements_traceability", "requirements_traceability"),
        ("quality", "pbt_properties", "pbt_properties"),
    ],
)
def test_cobertura_obligatoria_incompleta_es_incidente_y_preserva_missing(
    workspace: Path, auditor: str, campo: str, clave: str
) -> None:
    salida = json.loads((FIXTURES / "auditors_ok" / f"{auditor}.json").read_text(encoding="utf-8"))
    salida[campo] = []
    resultado = _correr(workspace, backend=_Salidas({auditor: [json.dumps(salida)]}))
    reporte = resultado.report
    assert resultado.exit_code == 1
    assert reporte["evaluation_classification"] == "INFRASTRUCTURE_INCIDENT"
    assert reporte["summary"]["auditor_errors"] == 1
    assert any(item["status"] == "MISSING" for item in reporte[clave])
    assert _attempts(workspace) == 0
