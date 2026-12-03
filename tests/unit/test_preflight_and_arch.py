from __future__ import annotations

import sys
from pathlib import Path

from sfgf_gatekeeper.archcheck import check_architecture
from sfgf_gatekeeper.models import Severity
from sfgf_gatekeeper.preflight import CommandCheck, PythonCheck, run_preflight, skipped_preflight

PY = sys.executable


def test_all_checks_pass(tmp_path: Path) -> None:
    result = run_preflight(tmp_path, (CommandCheck("ok", "OK", (PY, "-c", "pass")),))
    assert result.passed
    assert result.findings == []
    assert result.results[0].status == "PASS"


def test_missing_tool_fails_closed(tmp_path: Path) -> None:
    result = run_preflight(
        tmp_path, (CommandCheck("x", "Herramienta", ("no-existe-este-binario",)),)
    )
    assert not result.passed
    assert result.results[0].status == "ERROR"
    assert result.findings[0].severity is Severity.CRITICAL


def test_timeout_fails_closed(tmp_path: Path) -> None:
    check = CommandCheck("slow", "Lento", (PY, "-c", "import time; time.sleep(5)"), timeout_s=1)
    result = run_preflight(tmp_path, (check,))
    assert not result.passed
    assert "Timeout" in result.findings[0].evidence


def test_usage_error_exit_code_fails(tmp_path: Path) -> None:
    # Un exit 4 (error de uso de pytest) no puede pasar desapercibido.
    result = run_preflight(
        tmp_path, (CommandCheck("t", "Tests", (PY, "-c", "raise SystemExit(4)")),)
    )
    assert not result.passed
    assert result.results[0].exit_code == 4


def test_python_check_reports_errors(tmp_path: Path) -> None:
    result = run_preflight(
        tmp_path, (PythonCheck("arch", "Arquitectura", lambda _: ["violación"]),)
    )
    assert not result.passed
    assert "violación" in result.findings[0].evidence


def test_skipped_preflight_never_passes() -> None:
    result = skipped_preflight()
    assert not result.passed
    assert result.findings[0].severity is Severity.CRITICAL


def _module(root: Path, layer: str, code: str) -> None:
    path = root / "src" / "app" / "modules" / "horas" / layer
    path.mkdir(parents=True, exist_ok=True)
    (path / "x.py").write_text(code, encoding="utf-8")


def test_architecture_detects_framework_in_domain(tmp_path: Path) -> None:
    _module(tmp_path, "domain", "import sqlalchemy\nfrom fastapi import APIRouter\n")
    rules = {v.rule for v in check_architecture(tmp_path)}
    assert rules == {"domain-purity"}


def test_architecture_detects_wrong_layer_direction(tmp_path: Path) -> None:
    _module(tmp_path, "application", "from ..infrastructure.repo import Repo\n")
    violations = check_architecture(tmp_path)
    assert [v.rule for v in violations] == ["layer-direction"]


def test_architecture_detects_environment_in_domain(tmp_path: Path) -> None:
    _module(tmp_path, "domain", "import os\nX = os.environ['A']\n")
    assert [v.detail for v in check_architecture(tmp_path)] == ["domain lee variables de entorno"]


def test_architecture_allows_clean_code(tmp_path: Path) -> None:
    _module(tmp_path, "domain", "from dataclasses import dataclass\n")
    _module(tmp_path, "application", "from ..domain.x import y\n")
    assert check_architecture(tmp_path) == []


def test_la_evidencia_conserva_los_tests_fallidos_aunque_la_salida_sea_larga() -> None:
    """Con una tabla de cobertura larga al final, los FAILED quedaban fuera de los últimos 2000
    caracteres (primer ciclo de prueba, Gate 2 de una Feature de persistencia)."""
    from sfgf_gatekeeper.preflight import _finding

    salida = (
        "..F.\n"
        "=========================== short test summary info ============================\n"
        "FAILED tests/properties/test_x.py::test_prop04[sqlite] - assert 2 == 1\n"
        "ERROR tests/integration/test_y.py::test_z - RuntimeError\n"
        + "".join(f"src/paquete/modulo_{i}.py    10   0   100%\n" for i in range(400))
        + "2 failed, 442 passed in 1359.71s\n"
    )
    evidencia = _finding("tests", "Tests", salida, "x").evidence
    assert "FAILED tests/properties/test_x.py::test_prop04[sqlite]" in evidencia
    assert "ERROR tests/integration/test_y.py::test_z" in evidencia
    assert "2 failed, 442 passed" in evidencia
    assert len(evidencia) <= 4000


def test_la_evidencia_sin_fallos_reconocibles_sigue_siendo_la_cola() -> None:
    from sfgf_gatekeeper.preflight import _finding

    salida = "x" * 5000 + "final"
    evidencia = _finding("ruff", "Lint", salida, "x").evidence
    assert evidencia.endswith("final") and len(evidencia) == 2000
