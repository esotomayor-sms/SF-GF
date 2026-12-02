"""La versión que lleva el reporte tiene que distinguir el código que lo emitió.

Antes, `__version__` era 0.1.0 fijo y todos los reportes del ciclo de prueba (schema 1.1) decían
0.1.0: un veredicto emitido sin la verificación de referencias, sin la integridad del clean-room y
sin falla cerrada era indistinguible de uno emitido con ellas.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from sfgf_gatekeeper import __version__
from sfgf_gatekeeper.report import SCHEMA_VERSION, load_schema

RAIZ = Path(__file__).parents[2]


def test_la_version_del_codigo_es_la_del_paquete() -> None:
    proyecto = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))
    assert proyecto["project"]["version"] == __version__


def test_la_version_sigue_semver() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_la_version_ya_no_es_la_que_emitieron_los_reportes_viejos() -> None:
    # 0.1.0 quedó reservada a lo emitido antes de la falla cerrada, la integridad y las referencias.
    assert __version__ != "0.1.0"


def test_el_reporte_lleva_la_version_y_el_schema_actuales() -> None:
    schema = load_schema()
    assert schema["properties"]["schema_version"]["const"] == SCHEMA_VERSION


def test_el_lock_registra_la_version_del_paquete() -> None:
    lock = tomllib.loads((RAIZ / "uv.lock").read_text(encoding="utf-8"))
    propio = next(p for p in lock["package"] if p["name"] == "sfgf-gatekeeper")
    assert propio["version"] == __version__


def test_el_changelog_menciona_la_version_actual() -> None:
    texto = (RAIZ / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## {__version__}" in texto
