"""Gate 2 de punta a punta con auditores grabados (sin credenciales de Antigravity)."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

import yaml

from sfgf_gatekeeper.backends import FixtureBackend
from sfgf_gatekeeper.cli import main
from sfgf_gatekeeper.models import Mode
from sfgf_gatekeeper.orchestrator import GateConfig, run_gate
from sfgf_gatekeeper.preflight import CommandCheck
from sfgf_gatekeeper.report import validate_report

FIXTURES = Path(__file__).parents[1] / "fixtures"
OK_CHECKS = (CommandCheck("ok", "OK", (sys.executable, "-c", "pass")),)


def _config(workspace: Path, fixtures: Path, **kw: object) -> GateConfig:
    spec = workspace / ".kiro/specs/FEAT-001-demo"
    base: dict[str, object] = dict(
        workspace=workspace,
        spec_dir=spec,
        output_dir=spec,
        backend=FixtureBackend(fixtures),
        engine="fixtures",
        checks=OK_CHECKS,
        update_meta=True,
        commit="abc1234",
    )
    base.update(kw)
    return GateConfig(**base)  # type: ignore[arg-type]


def _meta(workspace: Path) -> dict[str, object]:
    loaded: dict[str, object] = yaml.safe_load(
        (workspace / ".kiro/specs/FEAT-001-demo/feature-meta.yaml").read_text(encoding="utf-8")
    )
    return loaded


def test_approved_flow_writes_reports_and_updates_meta(workspace: Path) -> None:
    result = asyncio.run(run_gate(_config(workspace, FIXTURES / "auditors_ok")))
    assert result.exit_code == 0
    assert result.new_status == "CLIENT_SHOWCASE"
    spec = workspace / ".kiro/specs/FEAT-001-demo"
    report = json.loads((spec / "validation-report.json").read_text(encoding="utf-8"))
    validate_report(report)
    assert report["evaluated_commit"] == "abc1234"
    assert (spec / "validation-report.md").is_file()
    assert (spec / "qa-report.md").is_file()
    gate = _meta(workspace)["lifecycle"]["gate_2_antigravity_validation"]  # type: ignore[index]
    assert gate["attempts"] == 1 and gate["verdict"] == "APPROVED"
    # Los comentarios del YAML se preservan.
    assert "# estado de prueba" in (spec / "feature-meta.yaml").read_text(encoding="utf-8")


def test_missing_requirement_del_auditor_es_incidente_y_no_consumo_intentos(
    workspace: Path, tmp_path: Path
) -> None:
    fixtures = tmp_path / "auditors"
    shutil.copytree(FIXTURES / "auditors_ok", fixtures)
    functional = json.loads((fixtures / "functional.json").read_text(encoding="utf-8"))
    functional["requirements_traceability"] = functional["requirements_traceability"][:-1]
    (fixtures / "functional.json").write_text(json.dumps(functional), encoding="utf-8")

    results = [asyncio.run(run_gate(_config(workspace, fixtures))) for _ in range(3)]
    assert [result.new_status for result in results] == [None, None, None]
    assert all(
        result.report["evaluation_classification"] == "INFRASTRUCTURE_INCIDENT"
        for result in results
    )
    gate = _meta(workspace)["lifecycle"]["gate_2_antigravity_validation"]  # type: ignore[index]
    assert gate["attempts"] == 0


def test_failed_preflight_does_not_call_auditors(workspace: Path, tmp_path: Path) -> None:
    failing = (CommandCheck("tests", "Tests", (sys.executable, "-c", "raise SystemExit(1)")),)
    result = asyncio.run(run_gate(_config(workspace, tmp_path / "vacío", checks=failing)))
    assert result.exit_code == 1
    assert result.report["summary"]["auditor_errors"] == 0  # no se llegó a invocar auditores


def test_spec_only_mode_does_not_touch_meta(workspace: Path) -> None:
    before = _meta(workspace)
    result = asyncio.run(
        run_gate(_config(workspace, FIXTURES / "auditors_ok", mode=Mode.SPEC_ONLY))
    )
    assert result.exit_code == 0
    assert result.report["mode"] == "spec-only"
    assert _meta(workspace) == before


def test_cli_returns_usage_error_without_requirements(tmp_path: Path) -> None:
    assert main(["run", "--workspace", str(tmp_path), "--spec", "nada"]) == 2


def test_cli_skip_preflight_never_approves(workspace: Path) -> None:
    code = main(
        [
            "run",
            "--workspace",
            str(workspace),
            "--spec",
            ".kiro/specs/FEAT-001-demo",
            "--backend",
            "fixtures",
            "--fixtures-dir",
            str(FIXTURES / "auditors_ok"),
            "--skip-preflight",
        ]
    )
    assert code == 1
