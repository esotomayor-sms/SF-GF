"""CLI del Gatekeeper.

Códigos de salida: 0 = APPROVED, 1 = REJECTED, 2 = error de configuración o de uso.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from . import __version__
from .backends import AntigravityBackend, AuditorBackend, FixtureBackend
from .cleanroom import CleanroomError
from .models import Mode
from .orchestrator import GateConfig, run_gate
from .preflight import PROFILES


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
    run.add_argument("--model", help="Modelo para los auditores de Antigravity (opcional)")
    run.add_argument("--profile", choices=sorted(PROFILES), default="python-uv")
    run.add_argument("--output-dir", type=Path, help="Por defecto, la carpeta de la Spec")
    run.add_argument(
        "--update-meta", action="store_true", help="Registrar el intento en feature-meta.yaml"
    )
    run.add_argument("--max-attempts", type=int, default=3)
    run.add_argument("--preview-url")
    run.add_argument("--commit", help="SHA evaluado (por defecto, git rev-parse HEAD)")
    run.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Solo para ensayos: registra un hallazgo CRITICAL y el veredicto nunca es APPROVED",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    workspace: Path = args.workspace.resolve()
    spec_dir: Path = (workspace / args.spec).resolve() if not args.spec.is_absolute() else args.spec
    if not (spec_dir / "requirements.md").is_file():
        print(f"error: no existe {spec_dir / 'requirements.md'}", file=sys.stderr)
        return 2

    backend: AuditorBackend
    if args.backend == "fixtures":
        if not args.fixtures_dir:
            print("error: --backend fixtures requiere --fixtures-dir", file=sys.stderr)
            return 2
        backend, engine = FixtureBackend(args.fixtures_dir.resolve()), "fixtures"
    else:
        backend, engine = AntigravityBackend(model=args.model), "google-antigravity-sdk"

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
        preview_url=args.preview_url,
        commit=args.commit,
    )
    try:
        result = asyncio.run(run_gate(cfg))
    except CleanroomError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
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
