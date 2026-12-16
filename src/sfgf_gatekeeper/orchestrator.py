"""Orquestación del Gate 2: pre-flight → clean-room → auditores en paralelo → veredicto."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import tempfile
from collections.abc import Awaitable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from .backends import AuditorBackend, AuditorRequest, run_auditor
from .cleanroom import (
    CleanroomError,
    build_cleanroom,
    compare_snapshots,
    design_declared_files,
    digest,
    snapshot,
)
from .meta import Identidad, MetaError, leer_identidad, update_feature_meta
from .models import (
    Dimension,
    EvaluationClassification,
    FunctionalOutput,
    Mode,
    QualityOutput,
    SecurityOutput,
    Severity,
    SpecOnlyOutput,
)
from .preflight import Check, PreflightResult, run_preflight, skipped_preflight
from .refs import RefError, verify_refs
from .report import build_failure_report, build_report, validate_report, write_outputs
from .spec import extract_property_ids, extract_requirement_ids
from .verdict import GateInputs, ProcessFinding, evaluate

log = logging.getLogger(__name__)
_MAX_DETALLE = 500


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
    concurrency: int = 3
    quota_retries: int = 3
    preview_url: str | None = None
    commit: str | None = None
    # Archivos extra que el producto declara para el clean-room (solo en modo completo).
    extra_allow: tuple[str, ...] = ()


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
    feature_id: str,
    spec_rel: Path,
    reqs: list[str],
    props: list[str],
    preview: str | None,
    mode: Mode = Mode.FULL,
) -> str:
    if mode is Mode.SPEC_ONLY:
        alcance = [
            "- Modo spec-only: todavía no hay código ni tests y el clean-room solo trae el "
            "contrato y las políticas. Que no haya código no es un hallazgo.",
        ]
    else:
        alcance = ["- Código: `src/` · Tests: `tests/`."]
    return "\n".join(
        [
            f"Auditá en modo clean-room la Feature {feature_id}.",
            f"- Contrato: `{spec_rel}/requirements.md` y `{spec_rel}/design.md`.",
            "- Políticas: `.kiro/steering/`.",
            *alcance,
            f"- Cláusulas esperadas ({len(reqs)}): {', '.join(reqs) or '(ninguna)'}",
            f"- Propiedades esperadas ({len(props)}): {', '.join(props) or '(ninguna)'}",
            f"- URL de preview: {preview or 'no disponible'}",
            "Respondé solo con el JSON de tu rol.",
        ]
    )


def _detalle(exc: BaseException) -> str:
    """`Tipo: mensaje`, acotado: va al reporte y no debe llevar el traceback."""
    return f"{type(exc).__name__}: {exc}"[:_MAX_DETALLE]


async def _guarded[T](coro: Awaitable[T], name: str, errors: dict[str, str]) -> T | None:
    """Un auditor que falla por CUALQUIER motivo es un error de auditor, no una caída del Gate."""
    try:
        return await coro
    except Exception as exc:  # el SDK, la red o un timeout no pueden tumbar el Gate
        log.warning("el auditor %s falló: %s", name, _detalle(exc))
        errors[name] = _detalle(exc)
        return None


async def _limitado[T](sem: asyncio.Semaphore, coro: Awaitable[T]) -> T:
    """Acota cuántos auditores corren a la vez (límites de pedidos por minuto del proveedor)."""
    async with sem:
        return await coro


def _registrar_cobertura_incompleta(
    errors: dict[str, str],
    functional: FunctionalOutput | None,
    quality: QualityOutput | None,
    requirements: list[str],
    properties: list[str],
) -> None:
    """Marca como incidente la omisión de cobertura obligatoria de un auditor válido."""
    if functional is not None:
        informados = {item.req_id for item in functional.requirements_traceability}
        faltantes = sorted(set(requirements) - informados)
        if faltantes:
            errors["functional"] = "No informó cláusulas obligatorias: " + ", ".join(faltantes)
    if quality is not None:
        informadas = {item.prop_id for item in quality.pbt_properties}
        faltantes = sorted(set(properties) - informadas)
        if faltantes:
            errors["quality"] = "No informó propiedades obligatorias: " + ", ".join(faltantes)


def _problemas_de_identidad(identidad: Identidad) -> list[ProcessFinding]:
    return [
        ProcessFinding(
            "GK-META",
            "feature-meta.yaml",
            "feature-meta.yaml incompleto o inválido",
            problema,
            "Corregir feature-meta.yaml (mapa YAML con feature_id válido) y volver a ejecutar.",
        )
        for problema in identidad.problemas
    ]


def _reporte(
    cfg: GateConfig,
    inputs: GateInputs,
    identidad: Identidad,
    commit: str,
    preflight: PreflightResult | None,
    qa_markdown: str | None,
) -> dict[str, Any]:
    outcome = evaluate(inputs)
    report = build_report(
        outcome=outcome,
        feature_id=identidad.feature_id,
        spec_version=identidad.spec_version,
        commit=commit,
        mode=cfg.mode,
        preflight=preflight,
        engine=cfg.engine,
    )
    validate_report(report)
    write_outputs(report, cfg.output_dir, qa_markdown)
    return report


async def run_gate(cfg: GateConfig) -> GateResult:
    """Ejecuta el Gate. Falla cerrado: ante cualquier falla propia, el resultado es REJECTED.

    Antes, una excepción (un `feature-meta.yaml` incompleto, un chequeo que lanza, un auditor que
    revienta con algo que no es `AuditorError`) escapaba sin reporte o dejaba escrito un reporte
    APPROVED con código de salida 1.
    """
    identidad = leer_identidad(cfg.spec_dir.resolve())
    try:
        return await _ejecutar(cfg, identidad)
    except Exception as exc:
        log.exception("falla interna del Gatekeeper")
        report = build_failure_report(
            feature_id=identidad.feature_id,
            spec_version=identidad.spec_version,
            commit=cfg.commit or _git_commit(cfg.workspace),
            mode=cfg.mode,
            engine=cfg.engine,
            prefix="GK-INTERNAL",
            title="Falla interna del Gatekeeper",
            evidence=_detalle(exc),
            remediation="Es un defecto del Gatekeeper, no del código auditado: reportarlo. No "
            "consume un intento del constructor.",
        )
        validate_report(report)
        write_outputs(report, cfg.output_dir, None)
        return GateResult(report=report, exit_code=1, new_status=None)


async def _ejecutar(cfg: GateConfig, identidad: Identidad) -> GateResult:
    sem = asyncio.Semaphore(cfg.concurrency)
    workspace = cfg.workspace.resolve()
    spec_dir = cfg.spec_dir.resolve()
    meta_path = spec_dir / "feature-meta.yaml"
    requirements = (spec_dir / "requirements.md").read_text(encoding="utf-8")
    design_path = spec_dir / "design.md"
    design = design_path.read_text(encoding="utf-8") if design_path.is_file() else ""
    reqs = extract_requirement_ids(requirements)
    props = extract_property_ids(design)
    commit = cfg.commit or _git_commit(workspace)
    spec_rel = spec_dir.relative_to(workspace)
    task = _task(identidad.feature_id, spec_rel, reqs, props, cfg.preview_url, cfg.mode)
    errors: dict[str, str] = {}
    process = _problemas_de_identidad(identidad)

    preflight: PreflightResult | None = None
    inputs: GateInputs
    qa_markdown: str | None = None

    with tempfile.TemporaryDirectory(prefix="sfgf-cleanroom-") as tmp:
        if cfg.mode is Mode.SPEC_ONLY:
            try:
                room = build_cleanroom(workspace, spec_dir, Path(tmp), include_code=False)
            except CleanroomError as exc:
                inputs = GateInputs(
                    mode=cfg.mode,
                    expected_requirements=reqs,
                    expected_properties=props,
                    auditors_skipped=True,
                    skip_reason="No evaluado: no se pudo armar el clean-room.",
                    process_findings=[*process, _cleanroom(exc)],
                )
            else:
                antes = snapshot(room)
                spec_out = await _guarded(
                    _limitado(
                        sem,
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
                            quota_retries=cfg.quota_retries,
                        ),
                    ),
                    "spec_only",
                    errors,
                )
                if integridad := _integridad(room, antes):
                    process.append(integridad)
                inputs = GateInputs(
                    mode=cfg.mode,
                    expected_requirements=reqs,
                    expected_properties=props,
                    spec_only=spec_out,
                    auditor_errors=errors,
                    process_findings=process,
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
                    process_findings=process,
                )
            else:
                try:
                    room = build_cleanroom(
                        workspace, spec_dir, Path(tmp), extra_allow=cfg.extra_allow
                    )
                    for origen, rutas in (
                        ("declarados", cfg.extra_allow),
                        ("del mapa de impacto", design_declared_files(workspace, spec_dir)),
                    ):
                        if rutas:
                            log.info(
                                "clean-room con archivos extra %s: %s", origen, ", ".join(rutas)
                            )
                except CleanroomError as exc:
                    inputs = GateInputs(
                        mode=cfg.mode,
                        expected_requirements=reqs,
                        expected_properties=props,
                        preflight=preflight,
                        auditors_skipped=True,
                        skip_reason="No evaluado: no se pudo armar el clean-room.",
                        process_findings=[*process, _cleanroom(exc)],
                    )
                else:
                    antes = snapshot(room)

                    def req(dim: Dimension, name: str, prompt: str) -> AuditorRequest:
                        return AuditorRequest(dim, name, _prompt(prompt), task, room)

                    functional, quality, security = await asyncio.gather(
                        _guarded(
                            _limitado(
                                sem,
                                run_auditor(
                                    cfg.backend,
                                    req(
                                        Dimension.FUNCTIONAL_SPEC,
                                        "functional",
                                        "01_functional_spec_auditor.md",
                                    ),
                                    FunctionalOutput,
                                    quota_retries=cfg.quota_retries,
                                ),
                            ),
                            "functional",
                            errors,
                        ),
                        _guarded(
                            _limitado(
                                sem,
                                run_auditor(
                                    cfg.backend,
                                    req(
                                        Dimension.QUALITY_ARCH,
                                        "quality",
                                        "02_quality_arch_auditor.md",
                                    ),
                                    QualityOutput,
                                    quota_retries=cfg.quota_retries,
                                ),
                            ),
                            "quality",
                            errors,
                        ),
                        _guarded(
                            _limitado(
                                sem,
                                run_auditor(
                                    cfg.backend,
                                    req(
                                        Dimension.SECURITY,
                                        "security",
                                        "03_security_devsecops_auditor.md",
                                    ),
                                    SecurityOutput,
                                    quota_retries=cfg.quota_retries,
                                ),
                            ),
                            "security",
                            errors,
                        ),
                    )
                    qa_markdown = functional.qa_report_markdown if functional else None
                    _registrar_cobertura_incompleta(errors, functional, quality, reqs, props)
                    if integridad := _integridad(room, antes):
                        process.append(integridad)
                    if errores_refs := verify_refs(
                        room,
                        functional.requirements_traceability if functional else [],
                        quality.pbt_properties if quality else [],
                    ):
                        process.append(_referencias(errores_refs))
                    inputs = GateInputs(
                        mode=cfg.mode,
                        expected_requirements=reqs,
                        expected_properties=props,
                        preflight=preflight,
                        functional=functional,
                        quality=quality,
                        security=security,
                        auditor_errors=errors,
                        process_findings=process,
                    )

    report = _reporte(cfg, inputs, identidad, commit, preflight, qa_markdown)

    new_status: str | None = None
    # `identidad.legible` es falso si el meta no se pudo leer: ya figura como hallazgo y no se toca.
    if (
        cfg.update_meta
        and cfg.mode is Mode.FULL
        and meta_path.is_file()
        and identidad.legible
        and report["evaluation_classification"] == EvaluationClassification.FORMAL_EVALUATION
    ):
        try:
            new_status = update_feature_meta(
                meta_path,
                verdict=report["verdict"],
                commit=commit,
                report_path=_ruta_del_reporte(cfg, workspace),
                max_attempts=cfg.max_attempts,
            )
        except MetaError as exc:
            # El reporte ya está escrito: se corrige antes de salir para que no diga APPROVED
            # cuando el intento no pudo registrarse.
            inputs.process_findings.append(
                ProcessFinding(
                    "GK-META",
                    "feature-meta.yaml",
                    "No se pudo registrar el intento en feature-meta.yaml",
                    str(exc),
                    "Corregir feature-meta.yaml y volver a ejecutar; el intento no se contó.",
                )
            )
            report = _reporte(cfg, inputs, identidad, commit, preflight, qa_markdown)
            new_status = None
    elif (
        cfg.update_meta
        and report["evaluation_classification"] == EvaluationClassification.INFRASTRUCTURE_INCIDENT
    ):
        log.warning("incidente de infraestructura: no se registra ni consume un intento Gate 2")
    return GateResult(
        report=report, exit_code=0 if report["verdict"] == "APPROVED" else 1, new_status=new_status
    )


_MAX_NOMBRES = 8


def _lista(nombres: list[str]) -> str:
    visibles = ", ".join(nombres[:_MAX_NOMBRES])
    resto = len(nombres) - _MAX_NOMBRES
    return visibles + (f" (+{resto} más)" if resto > 0 else "")


def _integridad(room: Path, antes: dict[str, str]) -> ProcessFinding | None:
    """Compara el clean-room con la huella previa a los auditores; `None` si no cambió nada."""
    despues = snapshot(room)
    cambios = compare_snapshots(antes, despues)
    if not cambios:
        return None
    partes = [
        f"{len(lista)} {etiqueta}: {_lista(lista)}"
        for etiqueta, lista in (
            ("modificados", cambios.modificados),
            ("agregados", cambios.agregados),
            ("borrados", cambios.borrados),
        )
        if lista
    ]
    evidencia = (
        f"El clean-room cambió mientras corrían los auditores (sha256 antes {digest(antes)[:16]}, "
        f"después {digest(despues)[:16]}). " + "; ".join(partes)
    )
    return ProcessFinding(
        "GK-INTEGRITY",
        "cleanroom",
        "Un auditor modificó el clean-room",
        evidencia[:1400],
        "Ejecutar los auditores con un backend de solo lectura. El veredicto de una auditoría "
        "sobre un árbol que cambió durante la corrida no es confiable.",
    )


def _referencias(errores: list[RefError]) -> ProcessFinding:
    detalle = "; ".join(f"{e.donde}: {e.detalle}" for e in errores)
    return ProcessFinding(
        "GK-REFS",
        "referencias",
        "Referencias de los auditores que no existen en el clean-room",
        f"{len(errores)} con referencias inexistentes. {detalle}"[:1400],
        "Un veredicto sin evidencia verificable no es confiable: volver a ejecutar los auditores. "
        "Si el auditor cita archivos que existen, revisar que el clean-room los incluya.",
        severity=Severity.HIGH,
    )


def _cleanroom(exc: CleanroomError) -> ProcessFinding:
    return ProcessFinding(
        "GK-CLEANROOM",
        "cleanroom",
        "No se pudo armar el clean-room",
        str(exc)[:_MAX_DETALLE],
        "Quitar del workspace lo que el clean-room prohíbe (archivos de entorno, artefactos del "
        "constructor) o restituir el contrato faltante, y volver a ejecutar.",
    )


def _ruta_del_reporte(cfg: GateConfig, workspace: Path) -> str:
    destino = (cfg.output_dir / "validation-report.json").resolve()
    return (
        str(destino.relative_to(workspace))
        if destino.is_relative_to(workspace)
        else ("validation-report.json")
    )
