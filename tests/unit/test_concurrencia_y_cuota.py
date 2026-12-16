"""Límites de proveedor: concurrencia configurable y reintentos ante cuota agotada (429).

Hallado en la primera corrida real con una clave de free tier (15 pedidos por minuto): los tres
auditores en paralelo recibieron 429 y el Gate terminó en REJECTED por errores de infraestructura.
Un límite de cuota no puede confundirse con un hallazgo, pero tampoco debe aprobar nada: sigue
fallando cerrado si los reintentos se agotan.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from sfgf_gatekeeper import backends, cli
from sfgf_gatekeeper.backends import (
    AuditorBackend,
    AuditorError,
    AuditorRequest,
    FixtureBackend,
    es_error_transitorio,
    run_auditor,
)
from sfgf_gatekeeper.models import Dimension, FunctionalOutput
from sfgf_gatekeeper.orchestrator import GateConfig, run_gate
from sfgf_gatekeeper.preflight import CommandCheck

FIXTURES = Path(__file__).parents[1] / "fixtures"
SPEC = ".kiro/specs/FEAT-001-demo"
OK_CHECKS = (CommandCheck("ok", "OK", ("python3", "-c", "pass")),)


# --- clasificación del error ----------------------------------------------------------------


@pytest.mark.parametrize(
    "mensaje",
    [
        "Falló la ejecución del auditor quality: Error 429, You exceeded your current quota",
        "Falló la ejecución del auditor x: RESOURCE_EXHAUSTED",
        "Falló la ejecución del auditor x: Error 503, Status: UNAVAILABLE, high demand",
    ],
)
def test_cuota_y_alta_demanda_son_errores_transitorios(mensaje: str) -> None:
    assert es_error_transitorio(AuditorError(mensaje))


def test_un_503_a_secas_tambien_es_transitorio() -> None:
    assert es_error_transitorio(AuditorError("Falló la ejecución del auditor x: Error 503"))


def test_un_numero_que_contiene_429_no_es_un_error_de_cuota() -> None:
    assert not es_error_transitorio(AuditorError("línea 14290 del archivo"))


@pytest.mark.parametrize(
    "mensaje",
    [
        "No existe el fixture /tmp/x/functional.json",
        "Falta el SDK de Antigravity: instalar con `uv sync --extra antigravity`.",
        "Falló la ejecución del auditor x: Error 401, API key not valid",
        "La salida del auditor no es JSON válido",
    ],
)
def test_un_error_permanente_no_se_reintenta(mensaje: str) -> None:
    assert not es_error_transitorio(AuditorError(mensaje))


# --- reintentos con espera --------------------------------------------------------------------


class _Falla429HastaElIntento:
    def __init__(self, fallos: int, texto_ok: str) -> None:
        self.fallos = fallos
        self.llamadas = 0
        self._texto_ok = texto_ok

    async def run(self, request: AuditorRequest) -> str:
        self.llamadas += 1
        if self.llamadas <= self.fallos:
            raise AuditorError("Falló la ejecución del auditor functional: Error 429 quota")
        return self._texto_ok


def _pedido() -> AuditorRequest:
    return AuditorRequest(Dimension.FUNCTIONAL_SPEC, "functional", "sys", "tarea", Path("."))


@pytest.fixture
def sin_esperas(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    esperas: list[float] = []

    async def falso(segundos: float) -> None:
        esperas.append(segundos)

    monkeypatch.setattr(backends, "_dormir", falso)
    return esperas


def _json_ok() -> str:
    return (FIXTURES / "auditors_ok" / "functional.json").read_text(encoding="utf-8")


def test_reintenta_ante_429_y_termina_bien(sin_esperas: list[float]) -> None:
    backend = _Falla429HastaElIntento(fallos=2, texto_ok=_json_ok())
    salida = asyncio.run(run_auditor(backend, _pedido(), FunctionalOutput, quota_retries=3))
    assert salida is not None
    assert backend.llamadas == 3
    assert len(sin_esperas) == 2
    assert sin_esperas[1] > sin_esperas[0]  # espera creciente
    assert all(s <= 60 for s in sin_esperas)


def test_si_se_agotan_los_reintentos_sigue_fallando(sin_esperas: list[float]) -> None:
    backend = _Falla429HastaElIntento(fallos=99, texto_ok=_json_ok())
    with pytest.raises(AuditorError, match="429"):
        asyncio.run(run_auditor(backend, _pedido(), FunctionalOutput, quota_retries=2))
    assert backend.llamadas == 3  # 1 intento + 2 reintentos
    assert len(sin_esperas) == 2


def test_un_error_permanente_no_espera_ni_reintenta(sin_esperas: list[float]) -> None:
    class Permanente:
        llamadas = 0

        async def run(self, request: AuditorRequest) -> str:
            Permanente.llamadas += 1
            raise AuditorError("Falló la ejecución del auditor x: Error 401 API key not valid")

    with pytest.raises(AuditorError):
        asyncio.run(run_auditor(Permanente(), _pedido(), FunctionalOutput, quota_retries=3))
    assert Permanente.llamadas == 1
    assert sin_esperas == []


def test_sin_reintentos_configurados_no_reintenta(sin_esperas: list[float]) -> None:
    backend = _Falla429HastaElIntento(fallos=1, texto_ok=_json_ok())
    with pytest.raises(AuditorError):
        asyncio.run(run_auditor(backend, _pedido(), FunctionalOutput, quota_retries=0))
    assert backend.llamadas == 1


# --- concurrencia ------------------------------------------------------------------------------


class _Contador:
    """Respeta el contrato del backend y mide cuántos auditores corren a la vez."""

    def __init__(self) -> None:
        self.activos = 0
        self.maximo = 0
        self._fixtures = FixtureBackend(FIXTURES / "auditors_ok")

    async def run(self, request: AuditorRequest) -> str:
        self.activos += 1
        self.maximo = max(self.maximo, self.activos)
        try:
            await asyncio.sleep(0.02)
            return await self._fixtures.run(request)
        finally:
            self.activos -= 1


def _correr(workspace: Path, backend: AuditorBackend, **kw: object) -> None:
    cfg = GateConfig(
        workspace=workspace,
        spec_dir=workspace / SPEC,
        output_dir=workspace / SPEC,
        backend=backend,
        engine="fixtures",
        checks=OK_CHECKS,
        commit="abc1234",
        **kw,  # type: ignore[arg-type]
    )
    asyncio.run(run_gate(cfg))


def test_por_defecto_los_tres_auditores_corren_en_paralelo(workspace: Path) -> None:
    contador = _Contador()
    _correr(workspace, contador)
    assert contador.maximo == 3


def test_concurrency_1_los_corre_de_a_uno(workspace: Path) -> None:
    contador = _Contador()
    _correr(workspace, contador, concurrency=1)
    assert contador.maximo == 1


def test_concurrency_2_acota_a_dos(workspace: Path) -> None:
    contador = _Contador()
    _correr(workspace, contador, concurrency=2)
    assert contador.maximo == 2


def test_serializar_no_cambia_el_veredicto(workspace: Path, tmp_path: Path) -> None:
    _correr(workspace, _Contador(), concurrency=1)
    secuencial = json.loads((workspace / SPEC / "validation-report.json").read_text("utf-8"))
    _correr(workspace, _Contador(), concurrency=3)
    paralelo = json.loads((workspace / SPEC / "validation-report.json").read_text("utf-8"))
    assert secuencial["verdict"] == paralelo["verdict"]
    assert secuencial["summary"] == paralelo["summary"]


class _Flaky:
    """429 en el primer pedido de cada auditor; después responde con los fixtures."""

    def __init__(self) -> None:
        self._vistos: set[str] = set()
        self._fixtures = FixtureBackend(FIXTURES / "auditors_ok")

    async def run(self, request: AuditorRequest) -> str:
        if request.name not in self._vistos:
            self._vistos.add(request.name)
            raise AuditorError(f"Falló la ejecución del auditor {request.name}: Error 429 quota")
        return await self._fixtures.run(request)


def test_run_gate_reintenta_los_429_y_aprueba(workspace: Path, sin_esperas: list[float]) -> None:
    _correr(workspace, _Flaky(), quota_retries=3)
    reporte = json.loads((workspace / SPEC / "validation-report.json").read_text("utf-8"))
    assert reporte["summary"]["auditor_errors"] == 0
    assert len(sin_esperas) == 3  # uno por auditor


def test_run_gate_sin_reintentos_registra_el_error_y_rechaza(
    workspace: Path, sin_esperas: list[float]
) -> None:
    _correr(workspace, _Flaky(), quota_retries=0)
    reporte = json.loads((workspace / SPEC / "validation-report.json").read_text("utf-8"))
    assert reporte["verdict"] == "REJECTED"  # falla cerrado, no se confunde con un hallazgo
    assert reporte["summary"]["auditor_errors"] == 3
    assert sin_esperas == []


# --- CLI -----------------------------------------------------------------------------------------


def test_la_cli_acepta_concurrency_y_quota_retries() -> None:
    args = cli._parser().parse_args(
        ["run", "--spec", "x", "--concurrency", "1", "--quota-retries", "5"]
    )
    assert args.concurrency == 1
    assert args.quota_retries == 5


def test_la_cli_tiene_valores_por_defecto_razonables() -> None:
    args = cli._parser().parse_args(["run", "--spec", "x"])
    assert args.concurrency == 3
    assert args.quota_retries == 3


@pytest.mark.parametrize("valor", ["0", "-1", "abc"])
def test_la_cli_rechaza_una_concurrencia_invalida(valor: str) -> None:
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["run", "--spec", "x", "--concurrency", valor])


def test_cli_valida_modelo_hydrogen_desde_la_opcion() -> None:
    args = cli._parser().parse_args(["run", "--spec", "x", "--model", "gemini-4-hydrogen"])
    assert args.model == "gemini-4-hydrogen"
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["run", "--spec", "x", "--model", "Gemini-4-hydrogen"])


def test_cli_valida_modelo_hydrogen_desde_el_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GATEKEEPER_MODEL", "gemini-4-hydrogen")
    assert cli._parser().parse_args(["run", "--spec", "x"]).model == "gemini-4-hydrogen"
    monkeypatch.setenv("GATEKEEPER_MODEL", "Gemini-4-hydrogen")
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["run", "--spec", "x"])


class _PideEsperar:
    """Backend que falla con 429 y un `RetryInfo.retryDelay` de `segundos`, `fallos` veces."""

    def __init__(self, segundos: float, fallos: int, texto_ok: str = "") -> None:
        self.segundos = segundos
        self.fallos = fallos
        self.texto_ok = texto_ok
        self.llamadas = 0

    async def run(self, request: AuditorRequest) -> str:
        self.llamadas += 1
        if self.llamadas <= self.fallos:
            raise AuditorError(
                f'auditor functional: Error 429 RetryInfo retryDelay: "{self.segundos}s"'
            )
        return self.texto_ok


@pytest.mark.parametrize("pedido", [30.0, 120.0])
def test_una_espera_pedida_hasta_el_tope_se_respeta_y_se_reintenta(
    sin_esperas: list[float], pedido: float
) -> None:
    backend = _PideEsperar(pedido, fallos=2, texto_ok=_json_ok())
    asyncio.run(run_auditor(backend, _pedido(), FunctionalOutput, quota_retries=3))
    assert backend.llamadas == 3
    assert len(sin_esperas) == 2
    assert all(
        espera >= pedido for espera in sin_esperas
    )  # nunca menos de lo que pide el proveedor


@pytest.mark.parametrize("pedido", [120.5, 3600.0])
def test_una_espera_pedida_mayor_al_tope_no_se_espera_ni_se_reintenta(
    sin_esperas: list[float], pedido: float
) -> None:
    backend = _PideEsperar(pedido, fallos=99)
    with pytest.raises(AuditorError, match="retryDelay"):
        asyncio.run(run_auditor(backend, _pedido(), FunctionalOutput, quota_retries=3))
    assert (
        backend.llamadas == 1
    )  # falla enseguida: el auditor queda como error, y la corrida como incidente
    assert sin_esperas == []
