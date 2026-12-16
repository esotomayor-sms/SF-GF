"""Armado, validación contra schema y render del reporte del Gate 2."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict
from importlib import resources
from pathlib import Path
from typing import Any

import jsonschema

from . import __version__
from .models import Dimension, EvaluationClassification, Finding, Mode, Severity
from .preflight import PreflightResult
from .verdict import GateOutcome

SCHEMA_VERSION = "1.3"  # 1.2: feature_id admite UNKNOWN (una falla sin Feature identificable)


def load_schema() -> dict[str, Any]:
    text = (
        resources.files("sfgf_gatekeeper")
        .joinpath("schemas/validation-report.schema.json")
        .read_text(encoding="utf-8")
    )
    schema: dict[str, Any] = json.loads(text)
    return schema


def build_report(
    *,
    outcome: GateOutcome,
    feature_id: str,
    spec_version: str,
    commit: str,
    mode: Mode,
    preflight: PreflightResult | None,
    engine: str,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "feature_id": feature_id,
        "spec_version": spec_version,
        "evaluated_commit": commit,
        "timestamp": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "validator_engine": engine,
        "gatekeeper_version": __version__,
        "mode": mode.value,
        "pre_flight_checks_passed": bool(preflight and preflight.passed),
        "pre_flight_results": [asdict(r) for r in preflight.results] if preflight else [],
        "verdict": outcome.verdict,
        "evaluation_classification": outcome.classification.value,
        "summary": outcome.summary,
        "requirements_traceability": [t.model_dump(mode="json") for t in outcome.traceability],
        "pbt_properties": [p.model_dump(mode="json") for p in outcome.properties],
        "findings": [f.model_dump(mode="json") for f in outcome.findings],
    }


def build_failure_report(
    *,
    feature_id: str,
    spec_version: str,
    commit: str,
    mode: Mode,
    engine: str,
    prefix: str,
    title: str,
    evidence: str,
    remediation: str,
) -> dict[str, Any]:
    """Reporte REJECTED mínimo para una falla del propio Gate.

    No pasa por `evaluate` ni por el pre-flight: se arma a mano para que siga siendo posible cuando
    lo que falló es justamente alguna de esas piezas.
    """
    finding = Finding(
        id=f"{prefix}-001",
        dimension=Dimension.GATEKEEPER,
        severity=Severity.CRITICAL,
        related_req_or_rule=prefix,
        file="gatekeeper",
        lines=None,
        title=title,
        evidence=evidence[:1500] or "(sin detalle)",
        remediation_instruction=remediation,
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "feature_id": feature_id,
        "spec_version": spec_version,
        "evaluated_commit": commit or "UNKNOWN",
        "timestamp": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "validator_engine": engine,
        "gatekeeper_version": __version__,
        "mode": mode.value,
        "pre_flight_checks_passed": False,
        "pre_flight_results": [],
        "verdict": "REJECTED",
        "evaluation_classification": EvaluationClassification.INFRASTRUCTURE_INCIDENT.value,
        "summary": {
            "ears_requirements_total": 0,
            "ears_requirements_verified": 0,
            "ears_requirements_missing_or_partial": 0,
            "pbt_properties_total": 0,
            "pbt_properties_verified": 0,
            "critical_count": 1,
            "high_count": 0,
            "medium_count": 0,
            "low_count": 0,
            "auditor_errors": 0,
        },
        "requirements_traceability": [],
        "pbt_properties": [],
        "findings": [finding.model_dump(mode="json")],
    }


def validate_report(report: dict[str, Any]) -> None:
    jsonschema.Draft202012Validator(load_schema()).validate(report)


def _cell(text: str | None) -> str:
    return (text or "—").replace("|", "\\|").replace("\n", " ")


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    badge = "✅ APPROVED" if report["verdict"] == "APPROVED" else "❌ REJECTED"
    lines = [
        f"# Reporte del Gate 2 — `{report['feature_id']}`",
        "",
        f"- **Veredicto**: **{badge}**",
        f"- **Clasificación**: `{report['evaluation_classification']}`",
        f"- **Modo**: `{report['mode']}` · **Versión de spec**: `{report['spec_version']}`",
        f"- **Commit evaluado**: `{report['evaluated_commit']}`",
        f"- **Gatekeeper**: `{report['gatekeeper_version']}` sobre `{report['validator_engine']}`",
        f"- **Fecha**: `{report['timestamp']}`",
        "",
        "## 1. Pre-flight determinista",
        "| Check | Estado | Exit | Duración (s) |",
        "| :--- | :---: | :---: | ---: |",
    ]
    if report["evaluation_classification"] == EvaluationClassification.INFRASTRUCTURE_INCIDENT:
        lines[2:2] = [
            "> **Incidente de infraestructura**: no es una evaluación formal de la Feature y no "
            "consume un intento de Gate 2.",
            "",
        ]
    for r in report["pre_flight_results"]:
        lines.append(
            f"| {r['label']} | `{r['status']}` | {r['exit_code']} | {r['duration_s']:.1f} |"
        )
    if not report["pre_flight_results"]:
        lines.append("| (no aplica) | — | — | — |")
    lines += [
        "",
        "## 2. Resumen",
        "| Métrica | Valor |",
        "| :--- | :---: |",
        f"| Cláusulas EARS verificadas | {s['ears_requirements_verified']}"
        f" / {s['ears_requirements_total']} |",
        f"| Propiedades PBT verificadas | {s['pbt_properties_verified']}"
        f" / {s['pbt_properties_total']} |",
        f"| Hallazgos CRITICAL / HIGH | {s['critical_count']} / {s['high_count']} |",
        f"| Hallazgos MEDIUM / LOW | {s['medium_count']} / {s['low_count']} |",
        f"| Auditores con error | {s['auditor_errors']} |",
        "",
        "## 3. Trazabilidad de requisitos",
        "| Requisito | Estado | Implementación | Tests | Brecha |",
        "| :---: | :---: | :--- | :--- | :--- |",
    ]
    for t in report["requirements_traceability"]:
        impl = ", ".join(f"`{x}`" for x in t["implementation_refs"]) or "—"
        tests = ", ".join(f"`{x}`" for x in t["test_refs"]) or "—"
        lines.append(
            f"| `{t['req_id']}` | `{t['status']}` | {impl} | {tests}"
            f" | {_cell(t.get('gap_description'))} |"
        )
    lines += [
        "",
        "## 4. Propiedades de correctitud",
        "| Propiedad | Estado | Tests | Notas |",
        "| :---: | :---: | :--- | :--- |",
    ]
    for p in report["pbt_properties"]:
        tests = ", ".join(f"`{x}`" for x in p["test_refs"]) or "—"
        lines.append(f"| `{p['prop_id']}` | `{p['status']}` | {tests} | {_cell(p.get('notes'))} |")
    lines += ["", "## 5. Hallazgos"]
    if not report["findings"]:
        lines.append("Sin hallazgos.")
    for f in report["findings"]:
        lines += [
            f"### [{f['severity']}] `{f['id']}` — {f['title']}",
            f"- **Dimensión**: `{f['dimension']}` · **Regla o requisito**:"
            f" `{f['related_req_or_rule']}`",
            f"- **Ubicación**: `{f['file']}`"
            + (f" (líneas `{f['lines']}`)" if f.get("lines") else ""),
            f"- **Evidencia**: {f['evidence']}",
            f"- **Remediación**: {f['remediation_instruction']}",
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"


def write_outputs(report: dict[str, Any], output_dir: Path, qa_markdown: str | None) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = [output_dir / "validation-report.json", output_dir / "validation-report.md"]
    paths[0].write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    paths[1].write_text(render_markdown(report), encoding="utf-8")
    if qa_markdown:
        qa = output_dir / "qa-report.md"
        qa.write_text(qa_markdown.rstrip() + "\n", encoding="utf-8")
        paths.append(qa)
    return paths
