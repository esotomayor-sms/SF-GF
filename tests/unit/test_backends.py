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


def test_input_limit_rejects_before_calling_the_backend() -> None:
    backend = _Scripted(['{"findings": []}'])
    with pytest.raises(AuditorError, match="input size limit"):
        asyncio.run(
            run_auditor(
                backend,
                _request(),
                SecurityOutput,
                max_input_chars=len("prompt") + len("tarea") - 1,
            )
        )
    assert backend.tasks == []


def test_model_call_limit_includes_output_format_retries() -> None:
    backend = _Scripted(["basura", '{"findings": []}'])
    with pytest.raises(AuditorError, match="model call limit"):
        asyncio.run(run_auditor(backend, _request(), SecurityOutput, max_model_calls=1))
    assert len(backend.tasks) == 1


class _FailsThenPasses:
    def __init__(self) -> None:
        self.calls = 0

    async def run(self, request: AuditorRequest) -> str:
        self.calls += 1
        if self.calls == 1:
            raise AuditorError("HTTP 429 RetryInfo retry_delay 12.5 secret-response-body")
        return '{"findings": []}'


def test_429_retryinfo_uses_delay_with_jitter_and_no_raw_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sfgf_gatekeeper import backends

    delays: list[float] = []

    async def sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(backends, "_dormir", sleep)
    monkeypatch.setattr(backends._JITTER, "uniform", lambda low, high: 1.0)
    assert (
        asyncio.run(
            run_auditor(_FailsThenPasses(), _request(), SecurityOutput, quota_retries=1)
        ).findings
        == []
    )
    assert delays == [12.5]
    assert (
        backends.sanitized_diagnostic(AuditorError("429 secret-response-body"))
        == "provider quota exhausted (HTTP 429)"
    )


def test_retryinfo_delay_above_backoff_ceiling_is_never_shortened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sfgf_gatekeeper import backends

    delays: list[float] = []

    async def sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(backends, "_dormir", sleep)
    monkeypatch.setattr(backends._JITTER, "uniform", lambda low, high: 1.0)

    class _LongRetryInfo:
        calls = 0

        async def run(self, request: AuditorRequest) -> str:
            self.calls += 1
            if self.calls == 1:
                raise AuditorError("HTTP 429 RetryInfo retry_delay 90")
            return '{"findings": []}'

    assert (
        asyncio.run(
            run_auditor(_LongRetryInfo(), _request(), SecurityOutput, quota_retries=1)
        ).findings
        == []
    )
    assert delays == [90.0]


def test_model_call_limit_includes_provider_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    from sfgf_gatekeeper import backends

    async def no_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(backends, "_dormir", no_sleep)
    backend = _FailsThenPasses()
    with pytest.raises(AuditorError, match="model call limit"):
        asyncio.run(
            run_auditor(
                backend,
                _request(),
                SecurityOutput,
                quota_retries=1,
                max_model_calls=1,
            )
        )
    assert backend.calls == 1


@pytest.mark.parametrize("model", ["gemini-4-hydrogen", None])
def test_accepts_the_reviewed_model_only(model: str | None) -> None:
    from sfgf_gatekeeper.backends import validate_model

    assert validate_model(model) == model


def test_rejects_unreviewed_model() -> None:
    from sfgf_gatekeeper.backends import validate_model

    with pytest.raises(ValueError, match="gemini-4-hydrogen"):
        validate_model("gemini-3.8-flash")
