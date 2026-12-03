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


@dataclass(frozen=True)
class AuditorRequest:
    dimension: Dimension
    name: str
    system_prompt: str
    task: str
    cleanroom: Path


class AuditorBackend(Protocol):
    async def run(self, request: AuditorRequest) -> str: ...


def is_allowed_command(command_line: str) -> bool:
    """True solo si el comando es un prefijo permitido y no usa metacaracteres de shell."""
    if not command_line.strip() or _SHELL_METACHARS.search(command_line):
        return False
    try:
        argv = tuple(shlex.split(command_line))
    except ValueError:
        return False
    return any(argv[: len(prefix)] == prefix for prefix in ALLOWED_COMMAND_PREFIXES)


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
        self._model = model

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
_ESPERA_INICIAL_S = 15.0
_ESPERA_MAXIMA_S = 60.0


def es_error_transitorio(exc: BaseException) -> bool:
    """Cuota agotada (429) o alta demanda del servicio (503): reintentar tiene sentido.

    Un 401, un SDK ausente o un fixture inexistente son permanentes: reintentar solo demora.
    """
    return bool(_TRANSITORIO.search(str(exc)))


async def _dormir(segundos: float) -> None:
    await asyncio.sleep(segundos)


async def _ejecutar(backend: AuditorBackend, request: AuditorRequest, quota_retries: int) -> str:
    """`backend.run` con espera creciente ante errores transitorios del proveedor."""
    espera = _ESPERA_INICIAL_S
    for intento in range(quota_retries + 1):
        try:
            return await backend.run(request)
        except AuditorError as exc:
            if intento == quota_retries or not es_error_transitorio(exc):
                raise
            log.warning(
                "auditor %s: error transitorio, reintento %d/%d en %.0f s",
                request.name,
                intento + 1,
                quota_retries,
                espera,
            )
            await _dormir(espera)
            espera = min(espera * 2, _ESPERA_MAXIMA_S)
    raise AssertionError("inalcanzable")  # pragma: no cover


async def run_auditor[T: BaseModel](
    backend: AuditorBackend,
    request: AuditorRequest,
    model: type[T],
    retries: int = 1,
    quota_retries: int = 0,
) -> T:
    """Ejecuta un auditor y valida su salida.

    `retries` repite si el formato es inválido; `quota_retries`, si el proveedor responde con
    cuota agotada o alta demanda (con espera creciente).
    """
    last_error: AuditorError | None = None
    current = request
    for _ in range(retries + 1):
        text = await _ejecutar(backend, current, quota_retries)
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
