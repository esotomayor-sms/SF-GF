"""Verificación determinista de las referencias que citan los auditores.

Cada cláusula y cada propiedad que un auditor da por VERIFIED cita su evidencia:
`implementation_refs` (`ruta:líneas`) y `test_refs` (`ruta::test`). Son la prueba de que revisó
algo real. Hasta ahora ninguna pieza las comprobaba: un auditor que inventaba una ruta pasaba sin
que nadie lo notara.

Se verifican contra el CLEAN-ROOM, que es lo único que el auditor vio: citar un archivo que existe
en el workspace pero no en el clean-room (por ejemplo, la prosa del constructor) también es un
error. Es una comprobación de EXISTENCIA, no de que la referencia pruebe lo que el auditor dice:
eso sigue siendo juicio del auditor.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

from .models import PropertyItem, TraceItem

_IMPLEMENTACION = re.compile(r"^(?P<ruta>.+):(?P<ini>\d+)(?:-(?P<fin>\d+))?$")
_ARCHIVO_DE_TEST = re.compile(r"^(test_.*|.*_test)\.py$")
_ID_PARAMETRIZADO = re.compile(r"\[.*\]$")


@dataclass(frozen=True)
class RefError:
    donde: str  # REQ-XX.Y o PROP-XX
    detalle: str


def _resolver(room: Path, ruta: str) -> tuple[Path | None, str | None]:
    """Ruta dentro del clean-room, o el motivo por el que no se puede usar."""
    if not ruta.strip():
        return None, "formato inválido: ruta vacía"
    candidata = Path(ruta)
    if candidata.is_absolute():
        return None, f"{ruta} está fuera del clean-room"
    destino = (room / candidata).resolve()
    if not destino.is_relative_to(room.resolve()):
        return None, f"{ruta} está fuera del clean-room"
    return destino, None


def check_implementation_ref(room: Path, ref: str) -> str | None:
    """`ruta:líneas` (`a.py:12` o `a.py:12-30`). Devuelve el motivo del error o `None`."""
    coincidencia = _IMPLEMENTACION.match(ref.strip())
    if not coincidencia:
        return f"{ref!r}: formato inválido (se espera ruta:línea o ruta:inicio-fin)"
    ruta = coincidencia["ruta"]
    inicio = int(coincidencia["ini"])
    fin = int(coincidencia["fin"] or inicio)
    destino, error = _resolver(room, ruta)
    if error or destino is None:
        return f"{ref!r}: {error}"
    if not destino.exists():
        return f"{ref!r}: {ruta} no existe en el clean-room"
    if not destino.is_file():
        return f"{ref!r}: {ruta} no es un archivo"
    if fin < inicio:
        return f"{ref!r}: rango invertido ({inicio}-{fin})"
    try:
        total = len(destino.read_text(encoding="utf-8").splitlines())
    except (OSError, UnicodeDecodeError) as exc:
        return f"{ref!r}: no se pudo leer {ruta} ({type(exc).__name__})"
    # Los auditores cuentan líneas sobre vistas que a veces incluyen un salto final: un rango puede
    # terminar justo después del EOF real. Solo ese EOF inmediato se normaliza; el inicio sigue
    # teniendo que existir y los rangos inventados se rechazan.
    if inicio < 1 or inicio > total or fin > total + 1:
        return f"{ref!r}: fuera de rango ({ruta} tiene {total} líneas)"
    return None


def _buscar(cuerpo: list[ast.stmt], nombres: list[str]) -> bool:
    """¿Define la cadena `Clase::método` (o una función suelta) en este cuerpo de código?"""
    primero, resto = nombres[0], nombres[1:]
    for nodo in cuerpo:
        if isinstance(nodo, ast.ClassDef) and nodo.name == primero:
            return not resto or _buscar(nodo.body, resto)
        if (
            isinstance(nodo, ast.FunctionDef | ast.AsyncFunctionDef)
            and nodo.name == primero
            and nodo.name.startswith("test_")
            and not resto
        ):
            return True
    return False


def check_test_ref(room: Path, ref: str) -> str | None:
    """`ruta::test` o `ruta::Clase::test`. El id parametrizado entre corchetes no se verifica."""
    ruta, separador, resto = ref.strip().partition("::")
    if not ruta.strip():
        return f"{ref!r}: formato inválido: ruta vacía"
    nombres = [_ID_PARAMETRIZADO.sub("", n) for n in resto.split("::")] if separador else []
    if separador and (not resto or any(not n for n in nombres)):
        return f"{ref!r}: formato inválido (se espera ruta::test o ruta::Clase::test)"
    destino, error = _resolver(room, ruta)
    if error or destino is None:
        return f"{ref!r}: {error}"
    if not destino.exists():
        return f"{ref!r}: {ruta} no existe en el clean-room"
    if not destino.is_file() or not _ARCHIVO_DE_TEST.match(destino.name):
        return f"{ref!r}: {ruta} no es un test (se espera test_*.py o *_test.py)"
    if not nombres:
        return None
    try:
        arbol = ast.parse(destino.read_text(encoding="utf-8"), filename=ruta)
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        return f"{ref!r}: no se pudo analizar {ruta} ({type(exc).__name__})"
    if not nombres[-1].startswith("test_"):
        return f"{ref!r}: el método pytest debe llamarse test_*"
    if not _buscar(arbol.body, nombres):
        return f"{ref!r}: {ruta} no define {'::'.join(nombres)}"
    return None


def _errores_de(
    donde: str,
    verificada: bool,
    implementacion: list[str],
    tests: list[str],
    room: Path,
) -> RefError | None:
    problemas = [m for r in implementacion if (m := check_implementation_ref(room, r))]
    problemas += [m for r in tests if (m := check_test_ref(room, r))]
    if verificada and not implementacion and not tests:
        problemas.append("figura VERIFIED pero no cita ninguna referencia")
    return RefError(donde, "; ".join(problemas)) if problemas else None


def verify_refs(
    room: Path, trazabilidad: list[TraceItem], propiedades: list[PropertyItem]
) -> list[RefError]:
    """Una entrada por cláusula o propiedad con referencias inexistentes, en orden."""
    errores: list[RefError] = []
    for item in trazabilidad:
        error = _errores_de(
            item.req_id,
            item.status.value == "VERIFIED",
            item.implementation_refs,
            item.test_refs,
            room,
        )
        if error:
            errores.append(error)
    for prop in propiedades:
        error = _errores_de(prop.prop_id, prop.status == "VERIFIED", [], prop.test_refs, room)
        if error:
            errores.append(error)
    return errores
