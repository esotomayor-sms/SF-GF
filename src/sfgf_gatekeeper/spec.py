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


# --- Mapa de impacto del diseño (design.md §2) ---------------------------------------------------
# El diseño aprobado en el Gate 1 lista los archivos de la Feature. El clean-room usa esa lista para
# incluir lo que el contrato dice que existe (p. ej. un documento operativo que un test lee).
_SECCION_MAPA = re.compile(r"^#{2,3}\s+.*(?:archivos\s+afectados|mapa\s+de\s+impacto)", re.I)
_FIN_SECCION = re.compile(r"^#{1,2}\s")
_ENCABEZADO_RUTA = re.compile(r"\b(?:ruta|path)\b", re.I)
_CODIGO = re.compile(r"`([^`]+)`")
_RUTA_VALIDA = re.compile(r"[\w@+.\-/]+")


def extract_design_files(design_md: str) -> list[str]:
    """Rutas de la columna «Ruta del Archivo» de la tabla de impacto, en orden y sin repetir.

    Devuelve `[]` si el diseño no tiene esa sección o esa columna: en ese caso el clean-room queda
    como antes. Solo se toman fragmentos entre acentos graves que parezcan una ruta de archivo.
    """
    lineas = design_md.splitlines()
    inicio = next((i for i, linea in enumerate(lineas) if _SECCION_MAPA.match(linea)), None)
    if inicio is None:
        return []
    columna: int | None = None
    rutas: list[str] = []
    for linea in lineas[inicio + 1 :]:
        if _FIN_SECCION.match(linea):
            break
        if not linea.lstrip().startswith("|"):
            continue
        celdas = [c.strip() for c in linea.strip().strip("|").split("|")]
        encabezado = [
            i for i, c in enumerate(celdas) if "`" not in c and _ENCABEZADO_RUTA.search(c)
        ]
        if encabezado:
            columna = encabezado[0]
            continue
        if columna is None or columna >= len(celdas) or set(celdas[columna]) <= set(":- "):
            continue
        for token in _CODIGO.findall(celdas[columna]):
            token = token.strip()
            parece_ruta = (
                _RUTA_VALIDA.fullmatch(token)
                and not token.endswith("/")
                and ("/" in token or "." in token)
            )
            if parece_ruta and token not in rutas:
                rutas.append(token)
    return rutas
