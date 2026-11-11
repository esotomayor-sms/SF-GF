"""Extracción determinista de los IDs del contrato (cláusulas EARS y propiedades PBT).

El Gatekeeper no confía en que el auditor informe qué requisitos existen:
los obtiene directamente de `requirements.md` y `design.md`.
"""

from __future__ import annotations

import re

# Línea de lista que define una cláusula: "- **`REQ-01.1` (Event-Driven)**: ..."
_REQ_DEFINITION = re.compile(r"^\s*[-*]\s+\*{0,2}`?(REQ-(?:[A-Z]+-)?\d{2}(?:\.\d+)?)`?", re.M)
_REQ_ANY = re.compile(r"\bREQ-(?:[A-Z]+-)?\d{2}(?:\.\d+)?\b")
# Fila de tabla que define una propiedad: "| **`PROP-01`** | ..."
_PROP_DEFINITION = re.compile(r"^\|\s*\*{0,2}`?(PROP-\d{2})`?", re.M)


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def extract_requirement_ids(requirements_md: str) -> list[str]:
    """Devuelve las cláusulas verificables, en orden de aparición.

    Se toman las líneas de lista que definen IDs; si no hay ninguna, cualquier
    mención. Los IDs padre (`REQ-01`) que tienen cláusulas hijas (`REQ-01.1`)
    se excluyen: lo verificable es cada cláusula.
    """
    ids = _unique(_REQ_DEFINITION.findall(requirements_md))
    if not ids:
        ids = _unique(_REQ_ANY.findall(requirements_md))
    return [rid for rid in ids if not any(other.startswith(rid + ".") for other in ids)]


def extract_property_ids(design_md: str) -> list[str]:
    """Devuelve las propiedades `PROP-XX` declaradas en tablas de `design.md`."""
    return _unique(_PROP_DEFINITION.findall(design_md))
