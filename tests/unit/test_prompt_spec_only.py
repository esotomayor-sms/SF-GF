"""El prompt del auditor spec-only obliga a un recorrido completo, no a una lectura general.

Medido con la misma spec y el mismo modelo: el prompt anterior detectó 4 de 5 defectos sembrados en
una spec chica (se le escapó la idempotencia de un POST) y ninguno en una de 24 cláusulas. Un
auditor que lee «en general» se queda con lo evidente: el recorrido uno por uno y las preguntas
transversales explícitas sostienen la profundidad cuando el contrato crece.
"""

from __future__ import annotations

import re
from importlib import resources

import pytest


def _prompt() -> str:
    ruta = resources.files("sfgf_gatekeeper.prompts") / "04_spec_only_auditor.md"
    return " ".join(ruta.read_text(encoding="utf-8").split())


def test_obliga_a_recorrer_cada_clausula_una_por_una() -> None:
    texto = _prompt().lower()
    assert "una por una" in texto
    assert "no te detengas" in texto  # el primer hallazgo no cierra la revisión
    assert "todas las cláusulas" in texto


@pytest.mark.parametrize(
    "pregunta",
    [
        "atómica",  # una condición y un resultado
        "adjetivos vagos",
        "contradice",
        "mismo disparador",  # dos cláusulas con la misma condición y respuestas distintas
        "idempotencia",
        "sin clave",
        "recurso ajeno",  # control de acceso por objeto
        "tabla de precedencia",
        "ejemplo",  # una propiedad que es un caso y no una invariante
        "estrategia",  # más estrecha que el dominio declarado
        "fuera de alcance",  # un hueco se cierra con una exclusión, no se deja sin decir
        "refleja",  # errores que devuelven lo recibido
    ],
)
def test_incluye_la_pregunta_transversal(pregunta: str) -> None:
    assert pregunta in _prompt().lower(), pregunta


def test_pide_un_hallazgo_por_problema_citando_la_clausula() -> None:
    texto = _prompt().lower()
    assert "un hallazgo por cada" in texto
    assert "cita la cláusula" in texto or "citá la cláusula" in texto


def test_aclara_que_no_hay_codigo_y_que_eso_no_es_un_hallazgo() -> None:
    texto = _prompt().lower()
    assert "no hay código" in texto and "no es un hallazgo" in texto


def test_conserva_el_contrato_de_salida() -> None:
    texto = _prompt()
    assert '"findings"' in texto
    assert re.search(r"AGY-SPEC", texto)
    assert "FUNCTIONAL_SPEC" in texto and "SECURITY" in texto
