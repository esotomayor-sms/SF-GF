"""Invariantes de la regla de decisión del Gate 2 (PBT sobre el propio Gatekeeper)."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from sfgf_gatekeeper.models import (
    Dimension,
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
from sfgf_gatekeeper.verdict import GateInputs, evaluate

req_ids = st.lists(
    st.integers(min_value=1, max_value=20).map(lambda n: f"REQ-{n:02d}.1"),
    min_size=1,
    max_size=8,
    unique=True,
)
statuses = st.sampled_from(list(TraceStatus))
severities = st.sampled_from(list(Severity))


def _finding(severity: Severity, n: int) -> Finding:
    return Finding(
        id=f"AGY-SEC-{n:03d}",
        dimension=Dimension.SECURITY,
        severity=severity,
        related_req_or_rule="r",
        file=f"src/f{n}.py",
        lines=None,
        title=f"t{n}",
        evidence="e",
        remediation_instruction="r",
    )


@st.composite
def gate_inputs(draw: st.DrawFn) -> GateInputs:
    expected = draw(req_ids)
    reported = draw(st.lists(st.sampled_from(expected), unique=True))
    trace = [TraceItem(req_id=r, status=draw(statuses)) for r in reported]
    findings = [_finding(s, i) for i, s in enumerate(draw(st.lists(severities, max_size=6)))]
    return GateInputs(
        mode=Mode.FULL,
        expected_requirements=expected,
        expected_properties=["PROP-01"],
        preflight=PreflightResult(passed=draw(st.booleans())),
        functional=FunctionalOutput(requirements_traceability=trace, findings=[]),
        quality=QualityOutput(
            pbt_properties=[
                PropertyItem(
                    prop_id="PROP-01", status=draw(st.sampled_from(["VERIFIED", "WEAK", "MISSING"]))
                )
            ],
            findings=[],
        ),
        security=SecurityOutput(findings=findings),
        auditor_errors=draw(
            st.dictionaries(
                st.sampled_from(["functional", "quality"]), st.just("error"), max_size=1
            )
        ),
    )


@given(gate_inputs())
def test_approved_implies_every_condition(inputs: GateInputs) -> None:
    outcome = evaluate(inputs)
    if outcome.verdict == "APPROVED":
        assert inputs.preflight is not None and inputs.preflight.passed
        assert not inputs.auditor_errors
        assert {t.req_id for t in outcome.traceability} == set(inputs.expected_requirements)
        assert all(t.status is TraceStatus.VERIFIED for t in outcome.traceability)
        assert all(f.severity not in (Severity.CRITICAL, Severity.HIGH) for f in outcome.findings)


@given(gate_inputs(), st.sampled_from([Severity.CRITICAL, Severity.HIGH]))
def test_adding_a_blocking_finding_always_rejects(inputs: GateInputs, severity: Severity) -> None:
    assert inputs.security is not None
    inputs.security = SecurityOutput(findings=[*inputs.security.findings, _finding(severity, 99)])
    assert evaluate(inputs).verdict == "REJECTED"


@given(gate_inputs())
def test_traceability_always_covers_exactly_the_contract(inputs: GateInputs) -> None:
    outcome = evaluate(inputs)
    assert [t.req_id for t in outcome.traceability] == inputs.expected_requirements
    summary = outcome.summary
    assert summary["ears_requirements_verified"] + summary[
        "ears_requirements_missing_or_partial"
    ] == len(inputs.expected_requirements)


@given(gate_inputs())
def test_dropping_a_reported_requirement_rejects(inputs: GateInputs) -> None:
    assert inputs.functional is not None
    inputs.functional = FunctionalOutput(
        requirements_traceability=inputs.functional.requirements_traceability[1:]
        if len(inputs.functional.requirements_traceability) == len(inputs.expected_requirements)
        else inputs.functional.requirements_traceability,
        findings=[],
    )
    reported = {t.req_id for t in inputs.functional.requirements_traceability}
    if reported != set(inputs.expected_requirements):
        assert evaluate(inputs).verdict == "REJECTED"
