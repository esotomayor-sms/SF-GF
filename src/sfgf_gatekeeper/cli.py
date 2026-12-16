"""CLI del Gatekeeper.

Códigos de salida: 0 = APPROVED, 1 = REJECTED, 2 = error de configuración o de uso.

El Gatekeeper falla cerrado: una falla propia (clean-room que no se arma, `feature-meta.yaml`
ilegible, error interno) termina en un reporte REJECTED y código 1, no en un traceback. Si ni
siquiera se puede escribir el reporte, sale con 1 y un mensaje en stderr.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

from . import __version__
from .backends import AntigravityBackend, AuditorBackend, FixtureBackend
from .check_cleanroom import check_cleanroom
from .cleanroom import CleanroomError, normalize_extra_allow
from .models import Mode
from .orchestrator import GateConfig, run_gate
from .preflight import PROFILES


def _entero(minimo: int) -> Callable[[str], int]:
    def convertir(texto: str) -> int:
        try:
            valor = int(texto)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"{texto!r} no es un entero") from exc
        if valor < minimo:
            raise argparse.ArgumentTypeError(f"debe ser {minimo} o más")
        return valor

    return convertir


_MODEL_ID = re.compile(r"^gemini-[a-z0-9]+(?:-[a-z0-9]+)*$")


def _model_id(value: str) -> str:
    if not _MODEL_ID.fullmatch(value):
        raise argparse.ArgumentTypeError(
            "modelo inválido; se espera un ID gemini-... en minúsculas"
        )
    return value


def _add_extra_allow(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--extra-allow",
        action="append",
        default=[],
        metavar="RUTA[,RUTA...]",
        help="Archivo o carpeta del proyecto que se suma al clean-room (repetible; también "
        "GATEKEEPER_EXTRA_ALLOW). Para un archivo que el mapa de impacto de design.md no lista. "
        "No admite rutas absolutas, '..', symlinks ni las carpetas del constructor",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sfgf-gatekeeper", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Ejecuta el Gate 2 sobre una Feature")
    run.add_argument("--workspace", type=Path, default=Path("."))
    run.add_argument("--spec", type=Path, required=True, help="Carpeta .kiro/specs/FEAT-XXX-<slug>")
    run.add_argument("--mode", choices=[m.value for m in Mode], default=Mode.FULL.value)
    run.add_argument("--backend", choices=["antigravity", "fixtures"], default="antigravity")
    run.add_argument("--fixtures-dir", type=Path, help="Requerido con --backend fixtures")
    run.add_argument(
        "--model",
        type=_model_id,
        default=os.environ.get("GATEKEEPER_MODEL"),
        help="Modelo Gemini; por defecto GATEKEEPER_MODEL si está definido",
    )
    run.add_argument(
        "--max-input-tokens", type=_entero(1), help="Máximo de tokens de entrada por auditor (SDK)"
    )
    run.add_argument(
        "--max-model-calls", type=_entero(1), help="Máximas llamadas al modelo por auditor (SDK)"
    )
    run.add_argument("--profile", choices=sorted(PROFILES), default="python-uv")
    run.add_argument("--output-dir", type=Path, help="Por defecto, la carpeta de la Spec")
    run.add_argument(
        "--update-meta", action="store_true", help="Registrar el intento en feature-meta.yaml"
    )
    run.add_argument("--max-attempts", type=int, default=3)
    run.add_argument(
        "--concurrency",
        type=_entero(1),
        default=3,
        help="Auditores simultáneos (1 = de a uno; útil con límites de pedidos por minuto)",
    )
    run.add_argument(
        "--quota-retries",
        type=_entero(0),
        default=3,
        help="Reintentos con espera creciente ante cuota agotada (429) o alta demanda (503)",
    )
    _add_extra_allow(run)
    run.add_argument("--preview-url")
    run.add_argument("--commit", help="SHA evaluado (por defecto, git rev-parse HEAD)")
    run.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Solo para ensayos: registra un hallazgo CRITICAL y el veredicto nunca es APPROVED",
    )
    check = sub.add_parser(
        "check-cleanroom",
        help="Arma el clean-room y corre ahí los tests, sin modelos: detecta antes del Gate 2 "
        "un archivo que los tests leen y que el auditor no vería",
    )
    check.add_argument("--workspace", type=Path, default=Path("."))
    check.add_argument(
        "--spec", type=Path, required=True, help="Carpeta .kiro/specs/FEAT-XXX-<slug>"
    )
    check.add_argument("--profile", choices=sorted(PROFILES), default="python-uv")
    _add_extra_allow(check)
    return parser


def _extra_allow(args: argparse.Namespace) -> list[str]:
    """Rutas extra del clean-room: la opción y la variable de entorno se suman."""
    valores = [*args.extra_allow, os.environ.get("GATEKEEPER_EXTRA_ALLOW", "")]
    return [r.strip() for v in valores for r in re.split(r"[,\n]", v) if r.strip()]


def _check_cleanroom(args: argparse.Namespace) -> int:
    workspace: Path = args.workspace.resolve()
    spec_dir: Path = (workspace / args.spec).resolve()
    if not spec_dir.is_relative_to(workspace) or not (spec_dir / "design.md").is_file():
        print(
            f"error: {spec_dir} no es una carpeta de Spec del workspace (falta design.md)",
            file=sys.stderr,
        )
        return 2
    try:
        resultado = check_cleanroom(
            workspace, spec_dir, tuple(_extra_allow(args)), profile=args.profile
        )
    except CleanroomError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    extras = [
        f"{origen}: {', '.join(rutas)}"
        for origen, rutas in (
            ("del mapa de impacto", resultado.del_mapa),
            ("declarados", resultado.declarados),
        )
        if rutas
    ]
    print(
        f"clean-room armado: {resultado.files} archivos"
        + (f" · {' · '.join(extras)}" if extras else "")
    )
    if resultado.passed:
        print(f"tests en el clean-room: PASS ({resultado.duration_s:.0f} s)")
        return 0
    print(f"tests en el clean-room: FAIL (código {resultado.exit_code})", file=sys.stderr)
    print(resultado.cola, file=sys.stderr)
    for pista in resultado.hints:
        print(f"pista: {pista}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "check-cleanroom":
        return _check_cleanroom(args)
    workspace: Path = args.workspace.resolve()
    spec_dir: Path = (workspace / args.spec).resolve()
    if not spec_dir.is_relative_to(workspace):
        print(
            f"error: la spec {spec_dir} debe estar dentro del workspace {workspace}",
            file=sys.stderr,
        )
        return 2
    if not (spec_dir / "requirements.md").is_file():
        print(f"error: no existe {spec_dir / 'requirements.md'}", file=sys.stderr)
        return 2
    try:
        extra_allow = normalize_extra_allow(workspace, _extra_allow(args))
    except CleanroomError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    backend: AuditorBackend
    if args.backend == "fixtures":
        if not args.fixtures_dir:
            print("error: --backend fixtures requiere --fixtures-dir", file=sys.stderr)
            return 2
        backend, engine = FixtureBackend(args.fixtures_dir.resolve()), "fixtures"
    else:
        backend, engine = (
            AntigravityBackend(
                model=args.model,
                max_input_tokens=args.max_input_tokens,
                max_model_calls=args.max_model_calls,
            ),
            "google-antigravity-sdk",
        )

    cfg = GateConfig(
        workspace=workspace,
        spec_dir=spec_dir,
        output_dir=(args.output_dir or spec_dir).resolve(),
        backend=backend,
        engine=engine,
        mode=Mode(args.mode),
        checks=PROFILES[args.profile],
        skip_preflight=args.skip_preflight,
        update_meta=args.update_meta,
        max_attempts=args.max_attempts,
        concurrency=args.concurrency,
        quota_retries=args.quota_retries,
        preview_url=args.preview_url,
        commit=args.commit,
        extra_allow=extra_allow,
    )
    try:
        result = asyncio.run(run_gate(cfg))
    except Exception as exc:  # ni siquiera se pudo escribir el reporte de una falla
        print(
            f"error: el Gate falló y no pudo producir el reporte ({type(exc).__name__}: {exc}). "
            "Se trata como REJECTED.",
            file=sys.stderr,
        )
        return 1
    summary = result.report["summary"]
    print(
        f"{result.report['feature_id']}: {result.report['verdict']} · "
        f"EARS {summary['ears_requirements_verified']}/{summary['ears_requirements_total']} · "
        f"PROP {summary['pbt_properties_verified']}/{summary['pbt_properties_total']} · "
        f"CRITICAL {summary['critical_count']} · HIGH {summary['high_count']}"
        + (f" · estado: {result.new_status}" if result.new_status else "")
    )
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
