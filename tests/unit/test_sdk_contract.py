"""Contrato con el SDK de Antigravity: lo que usa el backend existe en la versión instalada.

El README decía "firmas verificadas con google-antigravity 0.1.24", pero era una verificación manual
de la que no quedó ninguna prueba, y el `uv.lock` fijaba la 0.1.23. Cuando cambia el SDK, nada
avisaba si desaparecía un campo o una herramienta de las que el backend necesita.

Se omiten si el SDK no está instalado (es un extra opcional); en CI corren con `--extra
antigravity`. Comprueban EXISTENCIA y nombres, no el comportamiento del agente: eso solo se ve con
una corrida real.
"""

from __future__ import annotations

import importlib.metadata as md
import inspect
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("google.antigravity")

from google.antigravity import Agent, CapabilitiesConfig, LocalAgentConfig
from google.antigravity.hooks import policy
from google.antigravity.types import BudgetConfig, BuiltinTools

RAIZ = Path(__file__).parents[2]
# Lo que construye AntigravityBackend.run (src/sfgf_gatekeeper/backends.py).
CAMPOS_LOCAL_AGENT = {
    "system_instructions",
    "capabilities",
    "policies",
    "workspaces",
    "model",
    "budget_config",
}
CAMPOS_CAPABILITIES = {"enabled_tools", "enable_subagents"}
HERRAMIENTAS = {"VIEW_FILE", "LIST_DIR", "FIND_FILE", "SEARCH_DIR", "RUN_COMMAND", "FINISH"}
# Nombres de herramienta de las políticas (`policy.allow("...")`).
NOMBRES_DE_POLITICA = {
    "view_file",
    "list_directory",
    "find_file",
    "search_directory",
    "finish",
    "run_command",
}


def _campos(clase: Any) -> set[str]:
    try:
        return set(clase.model_fields)
    except AttributeError:
        return set(inspect.signature(clase).parameters)


def test_local_agent_config_acepta_los_campos_que_usa_el_backend() -> None:
    assert _campos(LocalAgentConfig) >= CAMPOS_LOCAL_AGENT


def test_capabilities_config_acepta_los_campos_que_usa_el_backend() -> None:
    assert _campos(CapabilitiesConfig) >= CAMPOS_CAPABILITIES


@pytest.mark.parametrize("nombre", sorted(HERRAMIENTAS))
def test_existen_las_herramientas_integradas_que_habilita_el_backend(nombre: str) -> None:
    assert hasattr(BuiltinTools, nombre), f"BuiltinTools.{nombre} desapareció del SDK"


@pytest.mark.parametrize("nombre", ["deny_all", "allow", "workspace_only"])
def test_existen_las_politicas_que_usa_el_backend(nombre: str) -> None:
    assert callable(getattr(policy, nombre))


def test_allow_acepta_la_condicion_when_con_la_que_se_restringe_run_command() -> None:
    assert "when" in inspect.signature(policy.allow).parameters


def test_workspace_only_recibe_una_lista_de_directorios() -> None:
    assert list(inspect.signature(policy.workspace_only).parameters) == ["workspaces"]


def test_el_agente_es_un_contexto_asincrono_con_chat() -> None:
    assert hasattr(Agent, "__aenter__") and hasattr(Agent, "__aexit__")
    assert "prompt" in inspect.signature(Agent.chat).parameters


def test_las_politicas_se_construyen_como_las_arma_el_backend(tmp_path: Path) -> None:
    from sfgf_gatekeeper.backends import is_allowed_command

    politicas = [
        policy.deny_all(),
        *[policy.allow(n) for n in sorted(NOMBRES_DE_POLITICA - {"run_command"})],
        policy.allow(
            "run_command", when=lambda args: is_allowed_command(str(args.get("CommandLine", "")))
        ),
        *policy.workspace_only([str(tmp_path)]),
    ]
    assert len(politicas) >= 8


# --- consistencia entre lo declarado, lo bloqueado y lo que dice el README ------------------------


def _version_del_lock() -> str:
    lock = tomllib.loads((RAIZ / "uv.lock").read_text(encoding="utf-8"))
    return next(p["version"] for p in lock["package"] if p["name"] == "google-antigravity")


def test_el_sdk_instalado_es_el_que_fija_el_lock() -> None:
    assert md.version("google-antigravity") == _version_del_lock()


def test_el_readme_dice_la_version_del_lock() -> None:
    # "Con `google-antigravity` **0.1.24** instalado ..." (README, sección del SDK)
    readme = (RAIZ / "README.md").read_text(encoding="utf-8")
    mencionadas = set(re.findall(r"google-antigravity`? \*{0,2}(\d+\.\d+\.\d+)", readme))
    assert mencionadas == {_version_del_lock()}, (
        f"el README verifica {mencionadas} y el lock fija {_version_del_lock()}"
    )


def test_pyproject_acota_la_version_del_sdk() -> None:
    # Sin límite superior, un `uv lock --upgrade` puede traer una versión que nadie verificó.
    proyecto = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))
    declaradas = proyecto["project"]["optional-dependencies"]["antigravity"]
    assert any(re.fullmatch(r"google-antigravity\s*[~<>=!].*", d) for d in declaradas), declaradas
    assert any("<" in d or "~=" in d or "==" in d for d in declaradas), (
        "la dependencia no tiene tope: " + ", ".join(declaradas)
    )


def test_budget_config_expone_los_limites_que_pasa_el_backend() -> None:
    assert _campos(BudgetConfig) >= {"max_input_tokens", "max_model_calls"}


def test_local_agent_config_no_expone_thinking_level() -> None:
    assert "thinking_level" not in _campos(LocalAgentConfig)
