"""Orquestación del Gate 2: pre-flight → clean-room → auditores en paralelo → veredicto."""

from __future__ import annotations

import asyncio
import subprocess
import tempfile
from collections.abc import Awaitable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from .backends import AuditorBackend, AuditorError, AuditorRequest, run_auditor
from .cleanroom import build_cleanroom
from .meta import update_feature_meta
from .models import (
    Dimension,
    FunctionalOutput,
    Mode,
    QualityOutput,
    SecurityOutput,
    SpecOnlyOutput,
)
from .preflight import Check, PreflightResult, run_preflight, skipped_preflight
from .report import build_report, validate_report, write_outputs
from .spec import extract_property_ids, extract_requirement_ids
from .verdict import GateInputs, evaluate


@dataclass
class GateConfig:
    workspace: Path
    spec_dir: Path
    output_dir: Path
    backend: AuditorBackend
    engine: str
    mode: Mode = Mode.FULL
    checks: tuple[Check, ...] = ()
    skip_preflight: bool = False
    update_meta: bool = False
    max_attempts: int = 3
    preview_url: str | None = None
    commit: str | None = None


@dataclass
class GateResult:
    report: dict[str, Any]
    exit_code: int
    new_status: str | None


def _prompt(name: str) -> str:
    base = resources.files("sfgf_gatekeeper").joinpath("prompts")
    return (
        base.joinpath(name).read_text(encoding="utf-8")
        + "\n\n"
        + base.joinpath("_contract.md").read_text(encoding="utf-8")
    )


def _git_commit(workspace: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=workspace, capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        return "UNKNOWN"
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "UNKNOWN"


def _task(
    feature_id: str, spec_rel: Path, reqs: list[str], props: list[str], preview: str | None
) -> str:
    return "\n".join(
        [
            f"Auditá en modo clean-room la Feature {feature_id}.",
            f"- Contrato: `{spec_rel}/requirements.md` y `{spec_rel}/design.md`.",
            "- Políticas: `.kiro/steering/`.",
            "- Código: `src/` · Tests: `tests/`.",
            f"- Cláusulas esperadas ({len(reqs)}): {', '.join(reqs) or '(ninguna)'}",
            f"- Propiedades esperadas ({len(props)}): {', '.join(props) or '(ninguna)'}",
            f"- URL de preview: {preview or 'no disponible'}",
            "Respondé solo con el JSON de tu rol.",
        ]
    )


async def _guarded[T](coro: Awaitable[T], name: str, errors: dict[str, str]) -> T | None:
    try:
        return await coro
    except AuditorError as exc:
        errors[name] = str(exc)
        return None


async def run_gate(cfg: GateConfig) -> GateResult:
    workspace = cfg.workspace.resolve()
    spec_dir = cfg.spec_dir.resolve()
    meta_path = spec_dir / "feature-meta.yaml"
    meta: dict[str, Any] = (
        yaml.safe_load(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    )
    feature_id = str(meta.get("feature_id") or spec_dir.name[:8])
    spec_version = str((meta.get("lifecycle") or {}).get("spec_version") or "0.0.0")
    requirements = (spec_dir / "requirements.md").read_text(encoding="utf-8")
    design_path = spec_dir / "design.md"
    design = design_path.read_text(encoding="utf-8") if design_path.is_file() else ""
    reqs = extract_requirement_ids(requirements)
    props = extract_property_ids(design)
    commit = cfg.commit or _git_commit(workspace)
    spec_rel = spec_dir.relative_to(workspace)
    task = _task(feature_id, spec_rel, reqs, props, cfg.preview_url)
    errors: dict[str, str] = {}

    preflight: PreflightResult | None = None
    inputs: GateInputs
    qa_markdown: str | None = None

    with tempfile.TemporaryDirectory(prefix="sfgf-cleanroom-") as tmp:
        if cfg.mode is Mode.SPEC_ONLY:
            room = build_cleanroom(workspace, spec_dir, Path(tmp), include_code=False)
            spec_out = await _guarded(
                run_auditor(
                    cfg.backend,
                    AuditorRequest(
                        Dimension.FUNCTIONAL_SPEC,
                        "spec_only",
                        _prompt("04_spec_only_auditor.md"),
                        task,
                        room,
                    ),
                    SpecOnlyOutput,
                ),
                "spec_only",
                errors,
            )
            inputs = GateInputs(
                mode=cfg.mode,
                expected_requirements=reqs,
                expected_properties=props,
                spec_only=spec_out,
                auditor_errors=errors,
            )
        else:
            preflight = (
                skipped_preflight() if cfg.skip_preflight else run_preflight(workspace, cfg.checks)
            )
            if not preflight.passed:
                inputs = GateInputs(
                    mode=cfg.mode,
                    expected_requirements=reqs,
                    expected_properties=props,
                    preflight=preflight,
                    auditors_skipped=True,
                )
            else:
                room = build_cleanroom(workspace, spec_dir, Path(tmp))

                def req(dim: Dimension, name: str, prompt: str) -> AuditorRequest:
                    return AuditorRequest(dim, name, _prompt(prompt), task, room)

                functional, quality, security = await asyncio.gather(
                    _guarded(
                        run_auditor(
                            cfg.backend,
                            req(
                                Dimension.FUNCTIONAL_SPEC,
                                "functional",
                                "01_functional_spec_auditor.md",
                            ),
                            FunctionalOutput,
                        ),
                        "functional",
                        errors,
                    ),
                    _guarded(
                        run_auditor(
                            cfg.backend,
                            req(Dimension.QUALITY_ARCH, "quality", "02_quality_arch_auditor.md"),
                            QualityOutput,
                        ),
                        "quality",
                        errors,
                    ),
                    _guarded(
                        run_auditor(
                            cfg.backend,
                            req(Dimension.SECURITY, "security", "03_security_devsecops_auditor.md"),
                            SecurityOutput,
                        ),
                        "security",
                        errors,
                    ),
                )
                qa_markdown = functional.qa_report_markdown if functional else None
                inputs = GateInputs(
                    mode=cfg.mode,
                    expected_requirements=reqs,
                    expected_properties=props,
                    preflight=preflight,
                    functional=functional,
                    quality=quality,
                    security=security,
                    auditor_errors=errors,
                )

    outcome = evaluate(inputs)
    report = build_report(
        outcome=outcome,
        feature_id=feature_id,
        spec_version=spec_version,
        commit=commit,
        mode=cfg.mode,
        preflight=preflight,
        engine=cfg.engine,
    )
    validate_report(report)
    write_outputs(report, cfg.output_dir, qa_markdown)

    new_status: str | None = None
    if cfg.update_meta and cfg.mode is Mode.FULL and meta_path.is_file():
        rel_report = (
            str((cfg.output_dir / "validation-report.json").resolve().relative_to(workspace))
            if cfg.output_dir.resolve().is_relative_to(workspace)
            else "validation-report.json"
        )
        new_status = update_feature_meta(
            meta_path,
            verdict=outcome.verdict,
            commit=commit,
            report_path=rel_report,
            max_attempts=cfg.max_attempts,
        )
    return GateResult(
        report=report, exit_code=0 if outcome.verdict == "APPROVED" else 1, new_status=new_status
    )
