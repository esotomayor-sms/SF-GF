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


def test_retryinfo_delay_is_used_with_bounded_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    from sfgf_gatekeeper import backends

    monkeypatch.setattr(backends.random, "uniform", lambda _a, _b: 1.0)
    assert backends.retry_delay_seconds(AuditorError('RetryInfo retryDelay: "54.8s"')) == 54.8
    assert backends._retry_wait(AuditorError('RetryInfo retryDelay: "54.8s"'), 15) == 54.8


def test_backend_configura_presupuesto_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    # La firma se vigila con test_sdk_contract; este constructor retiene los límites configurados.
    from sfgf_gatekeeper.backends import AntigravityBackend

    backend = AntigravityBackend(max_input_tokens=100, max_model_calls=2)
    assert backend._max_input_tokens == 100
    assert backend._max_model_calls == 2
