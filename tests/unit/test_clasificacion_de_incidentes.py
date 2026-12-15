"""La clasificación (evaluación formal o incidente de infraestructura) la decide el veredicto.

Antes eran cadenas sueltas repartidas entre el reporte y el orquestador. Ahora `evaluate` la
calcula, igual que el veredicto, y el reporte, el informe `.md` y el schema la comparten.
"""

from __future__ import annotations

import pytest

from sfgf_gatekeeper.models import (
    Dimension,
    EvaluationClassification,
    Finding,
    FunctionalOutput,
    Mode,
    PropertyItem,
    QualityOutput,
    SecurityOutput,
    Severity,
    TraceItem,
    TraceStatus,
)
from sfgf_gatekeeper.preflight import PreflightResult
from sfgf_gatekeeper.report import (
    build_failure_report,
    build_report,
    load_schema,
    render_markdown,
    validate_report,
)
from sfgf_gatekeeper.verdict import GateInputs, GateOutcome, evaluate

FORMAL = EvaluationClassification.FORMAL_EVALUATION
INCIDENTE = EvaluationClassification.INFRASTRUCTURE_INCIDENT


def _entradas(**cambios: object) -> GateInputs:
    base: dict[str, object] = {
        "mode": Mode.FULL,
        "expected_requirements": ["REQ-01.1"],
        "expected_properties": ["PROP-01"],
        "preflight": PreflightResult(passed=True),
        "functional": FunctionalOutput(
            requirements_traceability=[TraceItem(req_id="REQ-01.1", status=TraceStatus.VERIFIED)],
            findings=[],
        ),
        "quality": QualityOutput(
            pbt_properties=[PropertyItem(prop_id="PROP-01", status="VERIFIED")], findings=[]
        ),
        "security": SecurityOutput(findings=[]),
    }
    base.update(cambios)
    return GateInputs(**base)  # type: ignore[arg-type]


def _reporte(outcome: GateOutcome) -> dict[str, object]:
    return build_report(
        outcome=outcome,
        feature_id="FEAT-001",
        spec_version="1.0.0",
        commit="abc1234",
        mode=Mode.FULL,
        preflight=PreflightResult(passed=True),
        engine="fixtures",
    )


def test_una_corrida_sin_errores_de_auditor_es_una_evaluacion_formal() -> None:
    assert evaluate(_entradas()).classification is FORMAL


def test_un_rechazo_por_un_hallazgo_real_sigue_siendo_una_evaluacion_formal() -> None:
    hallazgo = Finding(
        id="AGY-SEC-001",
        dimension=Dimension.SECURITY,
        severity=Severity.HIGH,
        related_req_or_rule="r",
        file="src/a.py",
        lines="1",
        title="x",
        evidence="e",
        remediation_instruction="r",
    )
    outcome = evaluate(_entradas(security=SecurityOutput(findings=[hallazgo])))
    assert outcome.verdict == "REJECTED"
    assert outcome.classification is FORMAL  # un rechazo del código consume intento


def test_un_error_de_auditor_es_un_incidente_aunque_el_veredicto_sea_rejected() -> None:
    outcome = evaluate(_entradas(security=None, auditor_errors={"security": "timeout"}))
    assert outcome.verdict == "REJECTED"
    assert outcome.classification is INCIDENTE


def test_el_reporte_lleva_la_clasificacion_que_decidio_el_veredicto() -> None:
    for outcome in (
        evaluate(_entradas()),
        evaluate(_entradas(security=None, auditor_errors={"s": "x"})),
    ):
        reporte = _reporte(outcome)
        assert reporte["evaluation_classification"] == outcome.classification.value
        validate_report(reporte)  # y el schema la admite


def test_el_schema_y_el_enum_admiten_los_mismos_valores() -> None:
    enum_del_schema = load_schema()["properties"]["evaluation_classification"]["enum"]
    assert sorted(enum_del_schema) == sorted(m.value for m in EvaluationClassification)


def test_el_reporte_de_una_falla_del_propio_gate_es_un_incidente() -> None:
    reporte = build_failure_report(
        feature_id="FEAT-001",
        spec_version="1.0.0",
        commit="abc1234",
        mode=Mode.FULL,
        engine="fixtures",
        prefix="GK-TEST",
        title="falla",
        evidence="detalle",
        remediation="reintentar",
    )
    assert reporte["evaluation_classification"] == INCIDENTE.value
    validate_report(reporte)


@pytest.mark.parametrize(
    ("outcome", "avisa"),
    [
        (evaluate(_entradas()), False),
        (evaluate(_entradas(security=None, auditor_errors={"security": "timeout"})), True),
    ],
)
def test_el_informe_markdown_muestra_la_clasificacion_y_avisa_si_es_un_incidente(
    outcome: GateOutcome, avisa: bool
) -> None:
    texto = render_markdown(_reporte(outcome))
    assert f"**Clasificación**: `{outcome.classification.value}`" in texto
    assert ("Incidente de infraestructura" in texto) is avisa
    assert ("no consume un intento" in texto) is avisa
