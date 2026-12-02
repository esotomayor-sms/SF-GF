"""Pre-flight determinista del Gate 2.

Reglas (corrigen A1, A2 y B1 del análisis):
- Los comandos los define el Gatekeeper por perfil; el producto solo elige el perfil.
- Falla cerrado: herramienta ausente, timeout o código de salida distinto de 0 es CRITICAL.
- No se usan flags inexistentes: los ejemplos de Hypothesis se controlan con perfiles.
"""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .archcheck import check_architecture
from .models import Dimension, Finding, Severity


@dataclass(frozen=True)
class CommandCheck:
    key: str
    label: str
    argv: tuple[str, ...]
    timeout_s: int = 600


@dataclass(frozen=True)
class PythonCheck:
    """Chequeo que corre dentro del proceso del Gatekeeper. Devuelve los errores encontrados."""

    key: str
    label: str
    func: Callable[[Path], list[str]]


Check = CommandCheck | PythonCheck


@dataclass
class CheckResult:
    key: str
    label: str
    status: str  # PASS | FAIL | ERROR
    exit_code: int | None
    duration_s: float


@dataclass
class PreflightResult:
    passed: bool
    results: list[CheckResult] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


def _architecture(workspace: Path) -> list[str]:
    return [f"{v.file}:{v.line} [{v.rule}] {v.detail}" for v in check_architecture(workspace)]


PROFILES: dict[str, tuple[Check, ...]] = {
    "python-uv": (
        CommandCheck("ruff", "Linter (ruff)", ("uv", "run", "ruff", "check", ".")),
        CommandCheck(
            "format", "Formato (ruff format)", ("uv", "run", "ruff", "format", "--check", ".")
        ),
        CommandCheck("mypy", "Tipos (mypy)", ("uv", "run", "mypy", "src")),
        PythonCheck("architecture", "Fronteras de arquitectura", _architecture),
        CommandCheck(
            "tests",
            "Tests unitarios, de integración y PBT con cobertura",
            (
                "uv",
                "run",
                "pytest",
                "-q",
                "--hypothesis-profile=gate",
                "--cov=src",
                "--cov-fail-under=85",
            ),
            timeout_s=1800,
        ),
        CommandCheck(
            "bandit",
            "SAST (bandit)",
            ("uv", "run", "--with", "bandit", "bandit", "-q", "-r", "src"),
        ),
        CommandCheck(
            "pip-audit",
            "Dependencias vulnerables (pip-audit)",
            ("uv", "run", "--with", "pip-audit", "pip-audit", "--progress-spinner", "off"),
        ),
    ),
}


_COLA = 2000
_MAX_LINEAS_DE_FALLO = 10
_MARCAS_DE_FALLO = ("FAILED ", "ERROR ", "Falsifying example", "Failing test case")


def _evidencia(salida: str) -> str:
    """Cola de la salida, precedida de las líneas que nombran fallos: sin esto, una tabla de
    cobertura larga deja los `FAILED` de pytest fuera de la evidencia."""
    cola = salida[-_COLA:]
    fallos = [
        linea
        for linea in salida.splitlines()
        if linea.startswith(_MARCAS_DE_FALLO) and linea not in cola
    ][:_MAX_LINEAS_DE_FALLO]
    if not fallos:
        return cola
    resumen = "\n".join(linea[:200] for linea in fallos)
    return f"Fallos detectados:\n{resumen}\n…\n{cola}"


def _finding(key: str, label: str, evidence: str, remediation: str) -> Finding:
    return Finding(
        id=f"PREFLIGHT-{key.upper()}-001",
        dimension=Dimension.PREFLIGHT,
        severity=Severity.CRITICAL,
        related_req_or_rule="tech.md#comandos-estandar",
        file="workspace",
        lines=None,
        title=f"Falla en el check determinista: {label}",
        evidence=_evidencia(evidence) or "(sin salida)",
        remediation_instruction=remediation,
    )


def run_preflight(workspace: Path, checks: tuple[Check, ...]) -> PreflightResult:
    result = PreflightResult(passed=True)
    env = {**os.environ, "HYPOTHESIS_PROFILE": "gate"}
    for check in checks:
        start = time.monotonic()
        if isinstance(check, PythonCheck):
            try:
                errors = check.func(workspace)
            except Exception as exc:  # un chequeo que lanza cuenta como fallido, no tumba el Gate
                result.passed = False
                result.findings.append(
                    _finding(
                        check.key,
                        check.label,
                        f"El chequeo lanzó {type(exc).__name__}: {exc}",
                        "Corregir lo que impide ejecutar el chequeo (por ejemplo, un archivo con "
                        "error de sintaxis). Un chequeo que no corre cuenta como fallido.",
                    )
                )
                result.results.append(
                    CheckResult(check.key, check.label, "ERROR", None, time.monotonic() - start)
                )
                continue
            status = "PASS" if not errors else "FAIL"
            if errors:
                result.findings.append(
                    _finding(
                        check.key,
                        check.label,
                        "\n".join(errors),
                        "Corregir las violaciones reportadas respetando structure.md.",
                    )
                )
            result.results.append(
                CheckResult(check.key, check.label, status, None, time.monotonic() - start)
            )
            result.passed &= not errors
            continue

        command = " ".join(check.argv)
        try:
            proc = subprocess.run(
                list(check.argv),
                cwd=workspace,
                capture_output=True,
                text=True,
                timeout=check.timeout_s,
                check=False,
                env=env,
            )
        except OSError as exc:  # no está instalada, no tiene permiso de ejecución, etc.
            motivo = (
                "Herramienta no disponible para ejecutar"
                if isinstance(exc, FileNotFoundError)
                else f"No se pudo ejecutar ({type(exc).__name__}: {exc})"
            )
            result.passed = False
            result.findings.append(
                _finding(
                    check.key,
                    check.label,
                    f"{motivo}: {command}",
                    "Instalar la herramienta o corregir sus permisos en el entorno de CI. Un "
                    "check que no corre cuenta como fallido.",
                )
            )
            result.results.append(
                CheckResult(check.key, check.label, "ERROR", None, time.monotonic() - start)
            )
            continue
        except subprocess.TimeoutExpired:
            result.passed = False
            result.findings.append(
                _finding(
                    check.key,
                    check.label,
                    f"Timeout de {check.timeout_s}s ejecutando: {command}",
                    "Investigar tests colgados o lentos; un timeout cuenta como fallido.",
                )
            )
            result.results.append(
                CheckResult(check.key, check.label, "ERROR", None, time.monotonic() - start)
            )
            continue

        ok = proc.returncode == 0
        if not ok:
            result.passed = False
            result.findings.append(
                _finding(
                    check.key,
                    check.label,
                    f"$ {command}\n(exit {proc.returncode})\n{proc.stdout}\n{proc.stderr}".strip(),
                    f"Corregir los errores reportados por `{command}`.",
                )
            )
        result.results.append(
            CheckResult(
                check.key,
                check.label,
                "PASS" if ok else "FAIL",
                proc.returncode,
                time.monotonic() - start,
            )
        )
    return result


def skipped_preflight() -> PreflightResult:
    """Pre-flight omitido explícitamente: queda registrado y fuerza REJECTED."""
    return PreflightResult(
        passed=False,
        results=[CheckResult("skipped", "Pre-flight omitido", "ERROR", None, 0.0)],
        findings=[
            _finding(
                "skipped",
                "Pre-flight omitido",
                "Se ejecutó con --skip-preflight (modo demostración).",
                "Ejecutar el Gate 2 completo en CI; un pre-flight omitido nunca aprueba.",
            )
        ],
    )
