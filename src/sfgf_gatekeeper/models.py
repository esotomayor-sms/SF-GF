"""Contratos de datos del Gatekeeper: salidas de los auditores y piezas del reporte."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Dimension(StrEnum):
    FUNCTIONAL_SPEC = "FUNCTIONAL_SPEC"
    QUALITY_ARCH = "QUALITY_ARCH"
    SECURITY = "SECURITY"
    PREFLIGHT = "PREFLIGHT"
    GATEKEEPER = "GATEKEEPER"


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class TraceStatus(StrEnum):
    VERIFIED = "VERIFIED"
    PARTIAL = "PARTIAL"
    MISSING = "MISSING"


class Mode(StrEnum):
    FULL = "full"
    SPEC_ONLY = "spec-only"


class EvaluationClassification(StrEnum):
    """Si el reporte es una evaluación formal de la Feature o un incidente de infraestructura.

    Un incidente conserva el reporte `REJECTED` y su evidencia, pero no registra ni consume un
    intento de Gate 2. Los valores no dependen del modo: valen también para `spec-only`.
    """

    FORMAL_EVALUATION = "FORMAL_EVALUATION"
    INFRASTRUCTURE_INCIDENT = "INFRASTRUCTURE_INCIDENT"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Finding(_Strict):
    id: str = Field(pattern=r"^[A-Z][A-Z0-9-]*-\d{3}$")
    dimension: Dimension
    severity: Severity
    related_req_or_rule: str = Field(min_length=1)
    file: str = Field(min_length=1)
    lines: str | None = None
    title: str = Field(min_length=1)
    evidence: str = Field(min_length=1)
    remediation_instruction: str = Field(min_length=1)


class TraceItem(_Strict):
    req_id: str = Field(pattern=r"^REQ-(?:[A-Z]+-)?\d{2}(?:\.\d+)?$")
    status: TraceStatus
    implementation_refs: list[str] = Field(default_factory=list)
    test_refs: list[str] = Field(default_factory=list)
    gap_description: str | None = None


class PropertyItem(_Strict):
    prop_id: str = Field(pattern=r"^PROP-\d{2}$")
    status: Literal["VERIFIED", "WEAK", "MISSING"]
    test_refs: list[str] = Field(default_factory=list)
    notes: str | None = None


class FunctionalOutput(_Strict):
    requirements_traceability: list[TraceItem]
    findings: list[Finding]
    qa_report_markdown: str | None = None


class QualityOutput(_Strict):
    pbt_properties: list[PropertyItem]
    findings: list[Finding]


class SecurityOutput(_Strict):
    findings: list[Finding]


class SpecOnlyOutput(_Strict):
    findings: list[Finding]


AuditorOutput = FunctionalOutput | QualityOutput | SecurityOutput | SpecOnlyOutput
