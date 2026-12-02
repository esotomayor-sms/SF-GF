"""Lectura de la identidad de una Feature y actualización de `feature-meta.yaml` tras el Gate 2.

Lo ejecuta el Gatekeeper en CI, no un prompt del constructor. Preserva comentarios.

Falla cerrado, pero sin tumbar el reporte:
- `leer_identidad` nunca lanza: devuelve la Feature y los problemas que encontró, para que el
  veredicto los registre como hallazgos (antes, un meta incompleto o un `feature_id` inválido
  hacía fallar la validación del reporte contra su schema y no se escribía nada).
- `update_feature_meta` completa los bloques que faltan (`lifecycle`, el del Gate 2), se niega con
  `MetaError` ante un archivo que no puede modificar con seguridad (sin tocarlo) y lo escribe de
  forma atómica: un fallo a mitad de camino no deja el archivo truncado.
"""

from __future__ import annotations

import datetime as dt
import io
import os
import re
import shutil
import tempfile
from collections.abc import MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from . import __version__

_FEATURE_ID = re.compile(r"^(?:FEAT|BUG)-\d{3}$")
_DESDE_CARPETA = re.compile(r"^((?:FEAT|BUG)-\d{3})(?:-|$)")
DESCONOCIDA = "UNKNOWN"


class MetaError(Exception):
    """El `feature-meta.yaml` no se puede actualizar con seguridad."""


@dataclass(frozen=True)
class Identidad:
    feature_id: str
    spec_version: str
    legible: bool
    problemas: tuple[str, ...]


def _primera_linea(exc: BaseException) -> str:
    texto = str(exc).strip().splitlines()
    return f"{type(exc).__name__}: {texto[0] if texto else ''}".rstrip(": ")


def leer_identidad(spec_dir: Path) -> Identidad:
    """Feature y versión de contrato de una carpeta de spec. No lanza nunca."""
    meta_path = spec_dir / "feature-meta.yaml"
    problemas: list[str] = []
    datos: dict[str, Any] = {}
    legible = True
    if meta_path.is_file():
        try:
            cargado = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            legible = False
            problemas.append(f"feature-meta.yaml no se pudo leer ({_primera_linea(exc)})")
        else:
            if isinstance(cargado, dict):
                datos = cargado
            else:
                legible = False
                problemas.append(
                    "feature-meta.yaml está vacío"
                    if cargado is None
                    else "feature-meta.yaml no es un mapa YAML"
                )

    declarado = datos.get("feature_id")
    feature_id: str | None = None
    if isinstance(declarado, str) and _FEATURE_ID.match(declarado):
        feature_id = declarado
    elif declarado is not None:
        problemas.append(f"feature_id inválido en feature-meta.yaml: {declarado!r}")
    if feature_id is None:
        desde_carpeta = _DESDE_CARPETA.match(spec_dir.name)
        feature_id = desde_carpeta.group(1) if desde_carpeta else None
    if feature_id is None:
        problemas.append(
            "no se pudo determinar la Feature: ni feature_id válido ni una carpeta FEAT-NNN/BUG-NNN"
        )
        feature_id = DESCONOCIDA

    lifecycle = datos.get("lifecycle")
    version = lifecycle.get("spec_version") if isinstance(lifecycle, dict) else None
    return Identidad(feature_id, str(version) if version else "0.0.0", legible, tuple(problemas))


def _yaml() -> YAML:
    yml = YAML()
    yml.preserve_quotes = True
    yml.width = 120
    return yml


def _como_mapa(valor: Any, nombre: str) -> MutableMapping[str, Any]:
    if not isinstance(valor, MutableMapping):
        raise MetaError(f"'{nombre}' no es un mapa en feature-meta.yaml")
    return valor


def _escribir_atomico(destino: Path, contenido: str) -> None:
    descriptor, temporal = tempfile.mkstemp(dir=destino.parent, prefix=".tmp-feature-meta-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as fh:
            fh.write(contenido)
        shutil.copymode(destino, temporal)
        os.replace(temporal, destino)
    except BaseException:
        Path(temporal).unlink(missing_ok=True)
        raise


def update_feature_meta(
    meta_path: Path, *, verdict: str, commit: str, report_path: str, max_attempts: int
) -> str | None:
    """Registra el intento y devuelve el estado del ciclo de vida (`None` si no tiene)."""
    yml = _yaml()
    try:
        data = yml.load(meta_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, YAMLError) as exc:
        raise MetaError(f"no se pudo leer feature-meta.yaml ({_primera_linea(exc)})") from exc
    data = _como_mapa(data, "raíz")

    lifecycle = data.get("lifecycle")
    if lifecycle is None:
        lifecycle = data["lifecycle"] = {}
    lifecycle = _como_mapa(lifecycle, "lifecycle")
    gate = lifecycle.get("gate_2_antigravity_validation")
    if gate is None:
        gate = lifecycle["gate_2_antigravity_validation"] = {}
    gate = _como_mapa(gate, "lifecycle.gate_2_antigravity_validation")
    try:
        previos = int(gate.get("attempts") or 0)
    except (TypeError, ValueError) as exc:
        raise MetaError(f"'attempts' no es un entero: {gate.get('attempts')!r}") from exc
    telemetry = data.get("telemetry")
    if telemetry is None:
        telemetry = data["telemetry"] = {}
    telemetry = _como_mapa(telemetry, "telemetry")

    gate["attempts"] = previos + 1
    gate["verdict"] = verdict
    gate["last_evaluated_commit"] = commit
    gate["last_report_path"] = report_path
    gate["gatekeeper_version"] = __version__

    status = lifecycle.get("status")
    if status in {"AGENT_BUILDING", "INDEPENDENT_VALIDATION"}:
        if verdict == "APPROVED":
            status = "CLIENT_SHOWCASE"
            telemetry["completed_validation_at"] = dt.datetime.now(dt.UTC).isoformat(
                timespec="seconds"
            )
        elif gate["attempts"] >= max_attempts:
            status = "BLOCKED"
        else:
            status = "INDEPENDENT_VALIDATION"
        lifecycle["status"] = status

    buffer = io.StringIO()
    yml.dump(data, buffer)
    try:
        _escribir_atomico(meta_path, buffer.getvalue())
    except OSError as exc:
        raise MetaError(f"no se pudo escribir feature-meta.yaml ({_primera_linea(exc)})") from exc
    return str(status) if status is not None else None


__all__ = ["DESCONOCIDA", "Identidad", "MetaError", "leer_identidad", "update_feature_meta"]
