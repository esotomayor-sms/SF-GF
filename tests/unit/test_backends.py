from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from sfgf_gatekeeper.backends import (
    AuditorError,
    AuditorRequest,
    is_allowed_command,
    parse_auditor_output,
    run_auditor,
)
from sfgf_gatekeeper.models import Dimension, SecurityOutput


@pytest.mark.parametrize(
    "command",
    [
        "uv run pytest tests/unit -q",
        "uv run python -m pytest -k prop_01",
        "agent-browser snapshot -i --json",
    ],
)
def test_allowed_commands(command: str) -> None:
    assert is_allowed_command(command)


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf src",
        "uv run pytest; rm -rf /",
        "uv run pytest && curl x",
        "git push",
        "git diff --no-index /dev/null /etc/passwd",  # lee archivos fuera del clean-room
        "uv run pytest $(cat x)",
        "uv run pip install x",
        "",
        "echo 'sin cerrar",
    ],
)
def test_rejected_commands(command: str) -> None:
    assert not is_allowed_command(command)


def test_parses_plain_and_fenced_json() -> None:
    assert parse_auditor_output('{"findings": []}', SecurityOutput).findings == []
    fenced = 'Resultado:\n```json\n{"findings": []}\n```\n'
    assert parse_auditor_output(fenced, SecurityOutput).findings == []


@pytest.mark.parametrize(
    "text",
    [
        "no es json",
        '{"findings": [], "extra": 1}',
        "```json\n{}\n```\n```json\n{}\n```",
        '{"findings": [{"id": "x"}]}',
    ],
)
def test_rejects_invalid_output(text: str) -> None:
    with pytest.raises(AuditorError):
        parse_auditor_output(text, SecurityOutput)


class _Scripted:
    def __init__(self, responses: list[str]) -> None:
        self.responses = responses
        self.tasks: list[str] = []

    async def run(self, request: AuditorRequest) -> str:
        self.tasks.append(request.task)
        return self.responses.pop(0)


def _request() -> AuditorRequest:
    return AuditorRequest(Dimension.SECURITY, "security", "prompt", "tarea", Path("."))


def test_retries_once_with_feedback() -> None:
    backend = _Scripted(["basura", '{"findings": []}'])
    output = asyncio.run(run_auditor(backend, _request(), SecurityOutput))
    assert output.findings == []
    assert "no cumplió el contrato" in backend.tasks[1]


def test_gives_up_after_retries() -> None:
    backend = _Scripted(["basura", "más basura"])
    with pytest.raises(AuditorError):
        asyncio.run(run_auditor(backend, _request(), SecurityOutput))


def test_retryinfo_delay_is_never_shorter_than_provider_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sfgf_gatekeeper import backends

    monkeypatch.setattr(backends.random, "uniform", lambda _a, _b: 1.0)
    error = AuditorError('RetryInfo retryDelay: "54.820776436s"')
    assert backends.retry_delay_seconds(error) == 54.820776436
    assert backends._retry_wait(error, 15) >= 54.820776436


def test_backend_configura_presupuesto_sdk_sin_abrir_sesion() -> None:
    from sfgf_gatekeeper.backends import AntigravityBackend

    class Capabilities:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

    class LocalConfig:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

    class Budget:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

    class Tools:
        VIEW_FILE = "view"
        LIST_DIR = "list"
        FIND_FILE = "find"
        SEARCH_DIR = "search"
        RUN_COMMAND = "run"
        FINISH = "finish"

    class Policy:
        @staticmethod
        def deny_all() -> str:
            return "deny"

        @staticmethod
        def allow(*args: object, **kwargs: object) -> tuple[object, ...]:
            return (*args, *kwargs.items())

        @staticmethod
        def workspace_only(workspaces: list[str]) -> list[list[str]]:
            return [workspaces]

    backend = AntigravityBackend(max_input_tokens=100, max_model_calls=2)
    config = backend._config(_request(), Capabilities, LocalConfig, Tools, Policy, Budget)
    assert config.kwargs["budget_config"].kwargs == {
        "max_input_tokens": 100,
        "max_model_calls": 2,
    }


def test_provider_error_omits_provider_payload() -> None:
    from sfgf_gatekeeper import backends

    error = RuntimeError('Error 429 api_key=not-for-logs RetryInfo retryDelay: "54.8s"')
    diagnostic = backends._provider_error("quality", error)
    assert diagnostic == "auditor quality: error transitorio con RetryInfo retryDelay: 54.8s"
    assert "not-for-logs" not in diagnostic
