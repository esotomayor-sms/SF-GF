"""Backends de ejecución de auditores y parseo estricto de sus salidas.

- `AntigravityBackend`: agentes reales vía Google Antigravity SDK, con capacidades y
  políticas EXPLÍCITAS (no se depende de valores por defecto del SDK). Corrige A3.
- `FixtureBackend`: devuelve salidas grabadas; sirve para tests y para ensayar el
  pipeline completo sin credenciales.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from .models import Dimension

T = TypeVar("T", bound=BaseModel)
log = logging.getLogger(__name__)

# Comandos que un auditor puede ejecutar dentro del clean-room (prefijos exactos de argv).
ALLOWED_COMMAND_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("uv", "run", "pytest"),
    ("uv", "run", "python", "-m", "pytest"),
    ("agent-browser",),
)
# `git` no está: el clean-room no tiene `.git` (`git log/show` no devuelven nada) y
# `git diff --no-index <ruta> <ruta>` lee cualquier archivo del runner (verificado ejecutándolo).
_SHELL_METACHARS = re.compile(r"[;&|<>`$\\\n]")
_FENCED_JSON = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


class AuditorError(RuntimeError):
    """El auditor no pudo ejecutarse o no devolvió una salida válida."""


ALLOWED_MODELS = frozenset({"gemini-4-hydrogen"})


def validate_model(model: str | None) -> str | None:
    """Only permit the reviewed provider model identifier; never pass arbitrary model names."""
    if model is None:
        return None
    if model not in ALLOWED_MODELS:
        raise ValueError("modelo no permitido; usar gemini-4-hydrogen")
    return model


@dataclass(frozen=True)
class AuditorRequest:
    dimension: Dimension
    name: str
    system_prompt: str
    task: str
    cleanroom: Path


class AuditorBackend(Protocol):
    async def run(self, request: AuditorRequest) -> str: ...


@dataclass
class _CallBudget:
    """Cuenta llamadas al modelo por auditor, incluidos los reintentos."""

    max_calls: int | None
    used_calls: int = 0

    def consume(self, auditor: str) -> None:
        if self.max_calls is not None and self.used_calls >= self.max_calls:
            raise AuditorError(f"auditor {auditor}: model call limit exceeded")
        self.used_calls += 1


_PYTEST_PREFIJOS = (("uv", "run", "pytest"), ("uv", "run", "python", "-m", "pytest"))
_BROWSER_PREFIJO = ("agent-browser",)
# Banderas de `pytest` sin valor que solo cambian qué se muestra o cuánto se ejecuta.
_PYTEST_SIN_VALOR = frozenset(
    {
        "-q", "-qq", "-v", "-vv", "-vvv", "-x", "-s", "-l", "--showlocals", "--no-header",
        "--collect-only", "--co", "--lf", "--ff", "--lfnf=all",
    }
)  # fmt: skip
# Banderas con valor pegado (`--bandera=valor`): el valor tiene que cumplir el patrón.
_PYTEST_CON_VALOR = (
    re.compile(r"^--tb=(auto|long|short|line|native|no)$"),
    re.compile(r"^--maxfail=\d+$"),
    re.compile(r"^--durations=\d+$"),
    re.compile(r"^--hypothesis-profile=[A-Za-z0-9_-]+$"),
    re.compile(r"^--hypothesis-seed=\d+$"),
    re.compile(r"^--cov=[A-Za-z0-9_][A-Za-z0-9_./-]*$"),
    re.compile(r"^--cov-report=(term|term-missing|term:skip-covered)$"),
    re.compile(r"^--cov-fail-under=\d+(\.\d+)?$"),
    re.compile(r"^-r[a-zA-Z]+$"),
    re.compile(r"^-pno:[A-Za-z0-9_]+$"),
)
_PYTEST_SEGUIDA_DE_VALOR = frozenset({"-k", "-m"})
_PLUGIN_NEGADO = re.compile(r"^no:[A-Za-z0-9_]+$")


def _ruta_del_clean_room(argumento: str) -> bool:
    """Ruta relativa que no sale del clean-room; admite `ruta::test`."""
    ruta = argumento.split("::", 1)[0]
    if not ruta or ruta.startswith(("/", "~", "-")):
        return False
    return ".." not in ruta.split("/")


def _pytest_permitido(args: tuple[str, ...]) -> bool:
    """Solo selección y reporte: nada que cambie la configuración, los plugins o la raíz."""
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in _PYTEST_SIN_VALOR or any(patron.match(arg) for patron in _PYTEST_CON_VALOR):
            i += 1
        elif arg in _PYTEST_SEGUIDA_DE_VALOR:
            if i + 1 >= len(args) or not args[i + 1]:
                return False
            i += 2
        elif arg == "-p":
            # Solo se puede DESACTIVAR un plugin (`-p no:cacheprovider`), nunca cargar uno.
            if i + 1 >= len(args) or not _PLUGIN_NEGADO.match(args[i + 1]):
                return False
            i += 2
        elif arg.startswith("-"):
            return False
        elif _ruta_del_clean_room(arg):
            i += 1
        else:
            return False
    return True


def is_allowed_command(command_line: str) -> bool:
    """True solo para un comando permitido, sin metacaracteres de shell y con banderas acotadas."""
    if not command_line.strip() or _SHELL_METACHARS.search(command_line):
        return False
    try:
        argv = tuple(shlex.split(command_line))
    except ValueError:
        return False
    if argv[: len(_BROWSER_PREFIJO)] == _BROWSER_PREFIJO:
        return True
    for prefijo in _PYTEST_PREFIJOS:
        if argv[: len(prefijo)] == prefijo:
            return _pytest_permitido(argv[len(prefijo) :])
    return False


def parse_auditor_output[T: BaseModel](text: str, model: type[T]) -> T:
    """Parsea la respuesta del auditor: JSON puro o un único bloque ```json```."""
    candidate = text.strip()
    data: Any
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        blocks = _FENCED_JSON.findall(candidate)
        if len(blocks) != 1:
            raise AuditorError(
                "La respuesta no es JSON puro ni contiene exactamente un bloque ```json```."
            ) from None
        try:
            data = json.loads(blocks[0])
        except json.JSONDecodeError as exc:
            raise AuditorError(f"El bloque JSON es inválido: {exc}") from exc
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise AuditorError(
            f"La salida no cumple el contrato: {exc.error_count()} errores. {exc}"
        ) from exc


class FixtureBackend:
    """Lee `<fixtures_dir>/<name>.json`."""

    def __init__(self, fixtures_dir: Path) -> None:
        self._dir = fixtures_dir

    async def run(self, request: AuditorRequest) -> str:
        path = self._dir / f"{request.name}.json"
        if not path.is_file():
            raise AuditorError(f"No existe el fixture {path}")
        return path.read_text(encoding="utf-8")


class AntigravityBackend:
    """Auditor real en Google Antigravity, de solo lectura y con shell restringido."""

    def __init__(self, model: str | None = None) -> None:
        self._model = validate_model(model)

    async def run(self, request: AuditorRequest) -> str:
        try:
            from google.antigravity import Agent, CapabilitiesConfig, LocalAgentConfig
            from google.antigravity.hooks import policy
            from google.antigravity.types import BuiltinTools
        except ImportError as exc:  # pragma: no cover - depende del entorno de CI
            raise AuditorError(
                "Falta el SDK de Antigravity: instalar con `uv sync --extra antigravity`."
            ) from exc

        workspace = str(request.cleanroom.resolve())
        capabilities = CapabilitiesConfig(
            enabled_tools=[
                BuiltinTools.VIEW_FILE,
                BuiltinTools.LIST_DIR,
                BuiltinTools.FIND_FILE,
                BuiltinTools.SEARCH_DIR,
                BuiltinTools.RUN_COMMAND,
                BuiltinTools.FINISH,
            ],
            enable_subagents=False,
        )
        policies = [
            policy.deny_all(),
            policy.allow("view_file"),
            policy.allow("list_directory"),
            policy.allow("find_file"),
            policy.allow("search_directory"),
            policy.allow("finish"),
            policy.allow(
                "run_command",
                when=lambda args: is_allowed_command(str(args.get("CommandLine", ""))),
            ),
            *policy.workspace_only([workspace]),
        ]
        kwargs: dict[str, Any] = {
            "system_instructions": request.system_prompt,
            "capabilities": capabilities,
            "policies": policies,
            "workspaces": [workspace],
        }
        if self._model:
            kwargs["model"] = self._model
        config = LocalAgentConfig(**kwargs)
        try:
            async with Agent(config) as agent:
                response = await agent.chat(request.task)
                return str(await response.text())
        except Exception as exc:  # pragma: no cover - depende del servicio externo
            raise AuditorError(f"Falló la ejecución del auditor {request.name}: {exc}") from exc


_TRANSITORIO = re.compile(r"\b(429|503)\b|RESOURCE_EXHAUSTED|UNAVAILABLE")
_RETRY_SECONDS = re.compile(r"(?:retry (?:in|after)|retry_delay[^0-9]*)([0-9]+(?:\.[0-9]+)?)", re.I)
_JITTER = random.SystemRandom()
_ESPERA_INICIAL_S = 15.0
_ESPERA_MAXIMA_S = 60.0


def _retry_delay(exc: BaseException, fallback: float) -> float:
    """Honor provider RetryInfo/retry-after values and add only positive jitter."""
    found = _RETRY_SECONDS.search(str(exc))
    requested = float(found.group(1)) if found else fallback
    return min(requested * _JITTER.uniform(1.0, 1.2), _ESPERA_MAXIMA_S)


def sanitized_diagnostic(exc: BaseException) -> str:
    """Safe provider category for reports; response bodies can contain untrusted data."""
    text = str(exc)
    if "429" in text or "RESOURCE_EXHAUSTED" in text:
        return "provider quota exhausted (HTTP 429)"
    if "503" in text or "UNAVAILABLE" in text:
        return "provider unavailable (HTTP 503)"
    return f"{type(exc).__name__}: auditor execution failed"


def es_error_transitorio(exc: BaseException) -> bool:
    """Cuota agotada (429) o alta demanda del servicio (503): reintentar tiene sentido.

    Un 401, un SDK ausente o un fixture inexistente son permanentes: reintentar solo demora.
    """
    return bool(_TRANSITORIO.search(str(exc)))


async def _dormir(segundos: float) -> None:
    await asyncio.sleep(segundos)


async def _ejecutar(
    backend: AuditorBackend,
    request: AuditorRequest,
    quota_retries: int,
    call_budget: _CallBudget,
) -> str:
    """`backend.run` con espera creciente ante errores transitorios del proveedor."""
    espera = _ESPERA_INICIAL_S
    for intento in range(quota_retries + 1):
        try:
            call_budget.consume(request.name)
            return await backend.run(request)
        except AuditorError as exc:
            if intento == quota_retries or not es_error_transitorio(exc):
                raise
            demora = _retry_delay(exc, espera)
            log.warning(
                "auditor %s: error transitorio, reintento %d/%d en %.0f s",
                request.name,
                intento + 1,
                quota_retries,
                demora,
            )
            await _dormir(demora)
            espera = min(espera * 2, _ESPERA_MAXIMA_S)
    raise AssertionError("inalcanzable")  # pragma: no cover


def _validar_limite(valor: int | None, nombre: str) -> None:
    if valor is not None and valor < 1:
        raise ValueError(f"{nombre} debe ser al menos 1")


def _verificar_tamano_de_entrada(request: AuditorRequest, limite: int | None) -> None:
    if limite is None:
        return
    tamano = len(request.system_prompt) + len(request.task)
    if tamano > limite:
        raise AuditorError(f"auditor {request.name}: input size limit exceeded")


async def run_auditor[T: BaseModel](
    backend: AuditorBackend,
    request: AuditorRequest,
    model: type[T],
    retries: int = 1,
    quota_retries: int = 0,
    max_input_chars: int | None = None,
    max_model_calls: int | None = None,
) -> T:
    """Ejecuta un auditor y valida su salida.

    `retries` repite si el formato es inválido; `quota_retries`, si el proveedor responde con
    cuota agotada o alta demanda (con espera creciente). Los límites opcionales se aplican por
    auditor e incluyen los reintentos; omitirlos conserva el patrón de llamadas anterior.
    """
    _validar_limite(max_input_chars, "max_input_chars")
    _validar_limite(max_model_calls, "max_model_calls")
    call_budget = _CallBudget(max_model_calls)
    last_error: AuditorError | None = None
    current = request
    for _ in range(retries + 1):
        _verificar_tamano_de_entrada(current, max_input_chars)
        text = await _ejecutar(backend, current, quota_retries, call_budget)
        try:
            return parse_auditor_output(text, model)
        except AuditorError as exc:
            last_error = exc
            current = AuditorRequest(
                dimension=request.dimension,
                name=request.name,
                system_prompt=request.system_prompt,
                task=(
                    request.task
                    + "\n\nIMPORTANTE: tu respuesta anterior no cumplió el contrato de salida "
                    + f"({exc}). Respondé únicamente el objeto JSON solicitado."
                ),
                cleanroom=request.cleanroom,
            )
    raise last_error or AuditorError(f"El auditor {request.name} no se ejecutó")
