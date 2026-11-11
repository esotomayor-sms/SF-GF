from __future__ import annotations

from sfgf_gatekeeper.models import (
    Dimension,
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
from sfgf_gatekeeper.preflight import PreflightResult
from sfgf_gatekeeper.verdict import GateInputs, evaluate

REQS = ["REQ-01.1", "REQ-01.2"]
PROPS = ["PROP-01"]


def finding(severity: Severity, title: str = "x", dim: Dimension = Dimension.SECURITY) -> Finding:
    return Finding(
        id="AGY-SEC-001",
        dimension=dim,
        severity=severity,
        related_req_or_rule="r",
        file="src/a.py",
        lines="1",
        title=title,
        evidence="e",
        remediation_instruction="r",
    )


def good_inputs(**overrides: object) -> GateInputs:
    base: dict[str, object] = {
        "mode": Mode.FULL,
        "expected_requirements": REQS,
        "expected_properties": PROPS,
        "preflight": PreflightResult(passed=True),
        "functional": FunctionalOutput(
            requirements_traceability=[
                TraceItem(req_id=r, status=TraceStatus.VERIFIED) for r in REQS
            ],
            findings=[],
        ),
        "quality": QualityOutput(
            pbt_properties=[PropertyItem(prop_id="PROP-01", status="VERIFIED")], findings=[]
        ),
        "security": SecurityOutput(findings=[]),
    }
    base.update(overrides)
    return GateInputs(**base)  # type: ignore[arg-type]


def test_everything_verified_is_approved() -> None:
    outcome = evaluate(good_inputs())
    assert outcome.verdict == "APPROVED"
    assert outcome.summary["ears_requirements_verified"] == 2


def test_requirement_omitted_by_auditor_is_rejected() -> None:
    functional = FunctionalOutput(
        requirements_traceability=[TraceItem(req_id="REQ-01.1", status=TraceStatus.VERIFIED)],
        findings=[],
    )
    outcome = evaluate(good_inputs(functional=functional))
    assert outcome.verdict == "REJECTED"
    assert any(
        f.id.startswith("GK-TRACE") and f.related_req_or_rule == "REQ-01.2"
        for f in outcome.findings
    )


def test_empty_traceability_cannot_approve() -> None:
    # El caso fail-open del original: lista vacía => 0 faltantes => APPROVED.
    outcome = evaluate(
        good_inputs(functional=FunctionalOutput(requirements_traceability=[], findings=[]))
    )
    assert outcome.verdict == "REJECTED"
    assert outcome.summary["ears_requirements_missing_or_partial"] == 2


def test_spec_without_clauses_is_rejected() -> None:
    outcome = evaluate(good_inputs(expected_requirements=[]))
    assert outcome.verdict == "REJECTED"
    assert any(f.id.startswith("GK-SPEC") for f in outcome.findings)


def test_partial_requirement_generates_critical() -> None:
    functional = FunctionalOutput(
        requirements_traceability=[
            TraceItem(req_id="REQ-01.1", status=TraceStatus.VERIFIED),
            TraceItem(
                req_id="REQ-01.2", status=TraceStatus.PARTIAL, gap_description="falta el 422"
            ),
        ],
        findings=[],
    )
    outcome = evaluate(good_inputs(functional=functional))
    assert outcome.verdict == "REJECTED"
    assert outcome.summary["critical_count"] == 1


def test_weak_property_blocks() -> None:
    quality = QualityOutput(
        pbt_properties=[PropertyItem(prop_id="PROP-01", status="WEAK")], findings=[]
    )
    outcome = evaluate(good_inputs(quality=quality))
    assert outcome.verdict == "REJECTED"
    assert outcome.summary["high_count"] == 1


def test_auditor_error_blocks() -> None:
    outcome = evaluate(good_inputs(security=None, auditor_errors={"security": "timeout"}))
    assert outcome.verdict == "REJECTED"
    assert any(f.id.startswith("GK-AUDITOR") for f in outcome.findings)


def test_failed_preflight_skips_auditors_and_rejects() -> None:
    outcome = evaluate(
        good_inputs(
            preflight=PreflightResult(passed=False),
            functional=None,
            quality=None,
            security=None,
            auditors_skipped=True,
        )
    )
    assert outcome.verdict == "REJECTED"
    assert all(
        t.gap_description == "No evaluado: el pre-flight falló." for t in outcome.traceability
    )


def test_medium_and_low_do_not_block() -> None:
    sec = SecurityOutput(findings=[finding(Severity.MEDIUM), finding(Severity.LOW, "otro")])
    assert evaluate(good_inputs(security=sec)).verdict == "APPROVED"


def test_high_blocks() -> None:
    assert (
        evaluate(good_inputs(security=SecurityOutput(findings=[finding(Severity.HIGH)]))).verdict
        == "REJECTED"
    )


def test_dimension_is_forced_by_auditor_and_duplicates_removed() -> None:
    wrong_dim = finding(Severity.LOW, dim=Dimension.FUNCTIONAL_SPEC)
    outcome = evaluate(good_inputs(security=SecurityOutput(findings=[wrong_dim, wrong_dim])))
    reported = [f for f in outcome.findings if f.id == "AGY-SEC-001"]
    assert len(reported) == 1
    assert reported[0].dimension is Dimension.SECURITY


def test_spec_only_mode() -> None:
    ok = GateInputs(
        mode=Mode.SPEC_ONLY,
        expected_requirements=REQS,
        expected_properties=PROPS,
        spec_only=SpecOnlyOutput(findings=[finding(Severity.MEDIUM)]),
    )
    assert evaluate(ok).verdict == "APPROVED"
    blocked = GateInputs(
        mode=Mode.SPEC_ONLY,
        expected_requirements=REQS,
        expected_properties=PROPS,
        spec_only=SpecOnlyOutput(findings=[finding(Severity.HIGH)]),
    )
    assert evaluate(blocked).verdict == "REJECTED"
