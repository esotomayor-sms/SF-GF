"""Regla de decisión del Gate 2: función pura y determinista.

El LLM aporta juicio (trazabilidad, hallazgos); esta función decide. Corrige A2 y B3:
- Los requisitos esperados salen del spec, no del auditor.
- Requisito ausente, PARTIAL o MISSING genera un hallazgo CRITICAL.
- Propiedad PBT faltante o débil genera un hallazgo HIGH.
- Un auditor que falla o devuelve una salida inválida genera un hallazgo CRITICAL.
- Una falla del propio proceso (clean-room que no se arma, `feature-meta.yaml` que no se puede
  leer o actualizar, error interno) genera un hallazgo CRITICAL: el Gate no aprueba por una
  falla propia.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .models import (
    Dimension,
    EvaluationClassification,
    Finding,
    FunctionalOutput,
    Mode,
    PropertyItem,
    QualityOutput,
    SecurityOutput,
    Severity,
    SpecOnlyOutput,
    TraceItem,
    TraceStatus,
)
from .preflight import PreflightResult

BLOCKING = (Severity.CRITICAL, Severity.HIGH)


@dataclass(frozen=True)
class ProcessFinding:
    """Falla del proceso del Gate (no del código auditado). CRITICAL salvo que se indique."""

    prefix: str  # GK-CLEANROOM, GK-META, GK-INTEGRITY, GK-REFS, GK-INTERNAL
    rule: str
    title: str
    evidence: str
    remediation: str
    severity: Severity = Severity.CRITICAL


@dataclass
class GateInputs:
    mode: Mode
    expected_requirements: list[str]
    expected_properties: list[str]
    preflight: PreflightResult | None = None
    functional: FunctionalOutput | None = None
    quality: QualityOutput | None = None
    security: SecurityOutput | None = None
    spec_only: SpecOnlyOutput | None = None
    auditor_errors: dict[str, str] = field(default_factory=dict)
    auditors_skipped: bool = False
    # Por qué no corrieron los auditores cuando no fue por el pre-flight (texto de la trazabilidad).
    skip_reason: str | None = None
    process_findings: list[ProcessFinding] = field(default_factory=list)


@dataclass
class GateOutcome:
    verdict: str
    classification: EvaluationClassification
    traceability: list[TraceItem]
    properties: list[PropertyItem]
    findings: list[Finding]
    summary: dict[str, int]


class _Ids:
    def __init__(self) -> None:
        self._counters: Counter[str] = Counter()

    def next(self, prefix: str) -> str:
        self._counters[prefix] += 1
        return f"{prefix}-{self._counters[prefix]:03d}"


def _gk(
    ids: _Ids,
    prefix: str,
    severity: Severity,
    rule: str,
    title: str,
    evidence: str,
    remediation: str,
    file: str = "spec",
) -> Finding:
    return Finding(
        id=ids.next(prefix),
        dimension=Dimension.GATEKEEPER,
        severity=severity,
        related_req_or_rule=rule,
        file=file,
        lines=None,
        title=title,
        evidence=evidence,
        remediation_instruction=remediation,
    )


def _with_dimension(findings: list[Finding], dimension: Dimension) -> list[Finding]:
    # La dimensión la determina qué auditor reportó el hallazgo, no el texto del LLM.
    return [f.model_copy(update={"dimension": dimension}) for f in findings]


def _dedupe(findings: list[Finding]) -> list[Finding]:
    seen: set[tuple[str, str, str, str, str]] = set()
    unique: list[Finding] = []
    for f in findings:
        key = (f.dimension, f.file, f.lines or "", f.related_req_or_rule, f.title.strip().lower())
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def _complete_traceability(inputs: GateInputs, ids: _Ids) -> tuple[list[TraceItem], list[Finding]]:
    reported = {
        t.req_id: t
        for t in (inputs.functional.requirements_traceability if inputs.functional else [])
    }
    findings: list[Finding] = []
    trace: list[TraceItem] = []
    for req_id in inputs.expected_requirements:
        item = reported.get(req_id)
        if inputs.auditors_skipped:
            trace.append(
                TraceItem(
                    req_id=req_id,
                    status=TraceStatus.MISSING,
                    gap_description=inputs.skip_reason or "No evaluado: el pre-flight falló.",
                )
            )
            continue
        if item is None:
            item = TraceItem(
                req_id=req_id,
                status=TraceStatus.MISSING,
                gap_description="El auditor funcional no informó resultado para esta cláusula.",
            )
        trace.append(item)
        if item.status is not TraceStatus.VERIFIED:
            findings.append(
                _gk(
                    ids,
                    "GK-TRACE",
                    Severity.CRITICAL,
                    req_id,
                    f"Cláusula {req_id} en estado {item.status}",
                    item.gap_description or "Sin implementación o test verificable.",
                    "Implementar la cláusula y agregar un test que falle si se rompe.",
                )
            )
    unknown = sorted(set(reported) - set(inputs.expected_requirements))
    for req_id in unknown:
        findings.append(
            _gk(
                ids,
                "GK-SCOPE",
                Severity.LOW,
                req_id,
                f"Trazabilidad sobre un ID que no existe en requirements.md: {req_id}",
                "El auditor reportó un requisito que no figura en el contrato.",
                "Revisar el prompt del auditor o la numeración del spec.",
            )
        )
    return trace, findings


def _complete_properties(inputs: GateInputs, ids: _Ids) -> tuple[list[PropertyItem], list[Finding]]:
    reported = {p.prop_id: p for p in (inputs.quality.pbt_properties if inputs.quality else [])}
    props: list[PropertyItem] = []
    findings: list[Finding] = []
    if inputs.auditors_skipped:
        return [
            PropertyItem(prop_id=p, status="MISSING", notes="No evaluado")
            for p in inputs.expected_properties
        ], []
    for prop_id in inputs.expected_properties:
        item = reported.get(prop_id) or PropertyItem(
            prop_id=prop_id, status="MISSING", notes="El auditor de calidad no informó resultado."
        )
        props.append(item)
        if item.status != "VERIFIED":
            findings.append(
                _gk(
                    ids,
                    "GK-PROP",
                    Severity.HIGH,
                    prop_id,
                    f"Propiedad {prop_id} en estado {item.status}",
                    item.notes or "Sin test de propiedad que la verifique de forma real.",
                    "Escribir o reforzar el test de propiedad con generadores del dominio "
                    "declarado.",
                )
            )
    return props, findings


def evaluate(inputs: GateInputs) -> GateOutcome:
    ids = _Ids()
    findings: list[Finding] = []
    trace: list[TraceItem] = []
    props: list[PropertyItem] = []

    for name, error in sorted(inputs.auditor_errors.items()):
        findings.append(
            _gk(
                ids,
                "GK-AUDITOR",
                Severity.CRITICAL,
                f"auditor:{name}",
                f"El auditor {name} no produjo una salida válida",
                error,
                "Revisar la ejecución del auditor; sin su dictamen el Gate no puede aprobar.",
                file="gatekeeper",
            )
        )

    for pf in inputs.process_findings:
        findings.append(
            _gk(
                ids,
                pf.prefix,
                pf.severity,
                pf.rule,
                pf.title,
                pf.evidence,
                pf.remediation,
                file="gatekeeper",
            )
        )

    if inputs.mode is Mode.FULL:
        if inputs.preflight is None:
            findings.append(
                _gk(
                    ids,
                    "GK-PREFLIGHT",
                    Severity.CRITICAL,
                    "preflight",
                    "Pre-flight no ejecutado",
                    "No hay resultado de pre-flight.",
                    "Ejecutar el pre-flight.",
                    file="gatekeeper",
                )
            )
        else:
            findings.extend(inputs.preflight.findings)
        if not inputs.expected_requirements:
            findings.append(
                _gk(
                    ids,
                    "GK-SPEC",
                    Severity.CRITICAL,
                    "requirements.md",
                    "requirements.md no tiene cláusulas identificables",
                    "No se encontraron IDs REQ-XX.Y en las líneas de definición.",
                    "Numerar cada criterio EARS con su ID inmutable.",
                )
            )
        trace, trace_findings = _complete_traceability(inputs, ids)
        props, prop_findings = _complete_properties(inputs, ids)
        findings.extend(trace_findings)
        findings.extend(prop_findings)
        if inputs.functional:
            findings.extend(_with_dimension(inputs.functional.findings, Dimension.FUNCTIONAL_SPEC))
        if inputs.quality:
            findings.extend(_with_dimension(inputs.quality.findings, Dimension.QUALITY_ARCH))
        if inputs.security:
            findings.extend(_with_dimension(inputs.security.findings, Dimension.SECURITY))
    elif inputs.spec_only:
        findings.extend(inputs.spec_only.findings)

    findings = _dedupe(findings)
    counts = Counter(f.severity for f in findings)
    verified = sum(1 for t in trace if t.status is TraceStatus.VERIFIED)
    missing_or_partial = len(trace) - verified
    preflight_ok = inputs.mode is Mode.SPEC_ONLY or bool(
        inputs.preflight and inputs.preflight.passed
    )

    approved = (
        preflight_ok
        and not inputs.auditor_errors
        and not inputs.auditors_skipped
        and missing_or_partial == 0
        and counts[Severity.CRITICAL] == 0
        and counts[Severity.HIGH] == 0
        and (inputs.mode is Mode.SPEC_ONLY or bool(inputs.expected_requirements))
    )
    summary = {
        "ears_requirements_total": len(trace),
        "ears_requirements_verified": verified,
        "ears_requirements_missing_or_partial": missing_or_partial,
        "pbt_properties_total": len(props),
        "pbt_properties_verified": sum(1 for p in props if p.status == "VERIFIED"),
        "critical_count": counts[Severity.CRITICAL],
        "high_count": counts[Severity.HIGH],
        "medium_count": counts[Severity.MEDIUM],
        "low_count": counts[Severity.LOW],
        "auditor_errors": len(inputs.auditor_errors),
    }
    # La clasificación la decide esta función pura, igual que el veredicto: un auditor que falló o
    # que omitió cobertura obligatoria hace de la corrida un incidente, no una evaluación formal.
    classification = (
        EvaluationClassification.INFRASTRUCTURE_INCIDENT
        if inputs.auditor_errors
        else EvaluationClassification.FORMAL_EVALUATION
    )
    return GateOutcome(
        "APPROVED" if approved else "REJECTED", classification, trace, props, findings, summary
    )
