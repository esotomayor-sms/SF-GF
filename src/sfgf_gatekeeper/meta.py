"""Actualización determinista de `feature-meta.yaml` tras el Gate 2 (corrige B6).

Lo ejecuta el Gatekeeper en CI, no un prompt del constructor. Preserva comentarios.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

from . import __version__


def _yaml() -> YAML:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 120
    return yaml


def update_feature_meta(
    meta_path: Path, *, verdict: str, commit: str, report_path: str, max_attempts: int
) -> str:
    """Registra el intento y devuelve el nuevo estado del ciclo de vida."""
    yaml = _yaml()
    data: Any = yaml.load(meta_path.read_text(encoding="utf-8"))
    lifecycle = data["lifecycle"]
    gate = lifecycle["gate_2_antigravity_validation"]
    gate["attempts"] = int(gate.get("attempts") or 0) + 1
    gate["verdict"] = verdict
    gate["last_evaluated_commit"] = commit
    gate["last_report_path"] = report_path
    gate["gatekeeper_version"] = __version__

    status = str(lifecycle["status"])
    if status in {"AGENT_BUILDING", "INDEPENDENT_VALIDATION"}:
        if verdict == "APPROVED":
            status = "CLIENT_SHOWCASE"
            data.setdefault("telemetry", {})["completed_validation_at"] = dt.datetime.now(
                dt.UTC
            ).isoformat(timespec="seconds")
        elif gate["attempts"] >= max_attempts:
            status = "BLOCKED"
        else:
            status = "INDEPENDENT_VALIDATION"
        lifecycle["status"] = status

    with meta_path.open("w", encoding="utf-8") as fh:
        yaml.dump(data, fh)
    return status
