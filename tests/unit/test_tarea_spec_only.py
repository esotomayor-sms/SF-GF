"""En modo `spec-only` la tarea del auditor no promete código ni tests que no existen.

Hallado en la primera auditoría spec-only real (Gemini, FEAT-000 de un producto nuevo): la tarea
decía «Código: `src/` · Tests: `tests/`» pero el clean-room de ese modo no los trae, y el auditor
rechazó la spec con un CRITICAL «workspace vacío: faltan el código y los tests». Una spec correcta
quedó REJECTED por una instrucción que contradecía el clean-room.
"""

from __future__ import annotations

from pathlib import Path

from sfgf_gatekeeper.models import Mode
from sfgf_gatekeeper.orchestrator import _task

SPEC = Path(".kiro/specs/FEAT-001-demo")


def _t(modo: Mode) -> str:
    return _task("FEAT-001", SPEC, ["REQ-01.1"], ["PROP-01"], None, modo)


def test_spec_only_no_nombra_el_codigo_ni_los_tests_como_si_existieran() -> None:
    texto = _t(Mode.SPEC_ONLY)
    assert "`src/`" not in texto
    assert "`tests/`" not in texto


def test_spec_only_dice_que_no_hay_codigo_y_que_eso_no_es_un_hallazgo() -> None:
    texto = " ".join(_t(Mode.SPEC_ONLY).split()).lower()
    assert "spec-only" in texto
    assert "no hay código" in texto
    assert "no es un hallazgo" in texto


def test_spec_only_sigue_indicando_el_contrato_y_las_expectativas() -> None:
    texto = _t(Mode.SPEC_ONLY)
    assert f"{SPEC}/requirements.md" in texto and f"{SPEC}/design.md" in texto
    assert "REQ-01.1" in texto and "PROP-01" in texto
    assert "solo con el JSON" in texto


def test_el_modo_completo_no_cambia() -> None:
    texto = _t(Mode.FULL)
    assert "Código: `src/` · Tests: `tests/`." in texto
    assert "no hay código" not in texto.lower()


def test_run_gate_en_spec_only_le_entrega_al_auditor_la_tarea_de_ese_modo(
    workspace: Path,
) -> None:
    import asyncio

    from sfgf_gatekeeper.backends import AuditorRequest, FixtureBackend
    from sfgf_gatekeeper.orchestrator import GateConfig, run_gate
    from sfgf_gatekeeper.preflight import CommandCheck

    tareas: list[str] = []

    class Registra:
        def __init__(self) -> None:
            self._fx = FixtureBackend(Path(__file__).parents[1] / "fixtures" / "auditors_ok")

        async def run(self, request: AuditorRequest) -> str:
            tareas.append(request.task)
            return await self._fx.run(request)

    spec = workspace / ".kiro/specs/FEAT-001-demo"
    cfg = GateConfig(
        workspace=workspace,
        spec_dir=spec,
        output_dir=spec,
        backend=Registra(),
        engine="fixtures",
        mode=Mode.SPEC_ONLY,
        checks=(CommandCheck("ok", "OK", ("python3", "-c", "pass")),),
        commit="abc1234",
    )
    asyncio.run(run_gate(cfg))
    assert tareas, "el auditor spec_only no se ejecutó"
    assert "no hay código" in " ".join(tareas[0].split()).lower()
    assert "`src/`" not in tareas[0]
