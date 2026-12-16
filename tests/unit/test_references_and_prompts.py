"""Referencias verificables y prompts que no prometen controles que no existen.

La regla 7 de `_contract.md` decía "antes de aceptar un veredicto, el proceso las verifica por
script: una referencia inexistente invalida el reporte". No había código que lo hiciera (ninguno
leía `test_refs` ni `implementation_refs`). Un auditor que inventa una ruta pasaba sin que nadie lo
notara, y esas referencias son la evidencia del veredicto.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
from importlib import resources
from pathlib import Path

import pytest

from sfgf_gatekeeper.backends import (
    ALLOWED_COMMAND_PREFIXES,
    AuditorBackend,
    AuditorRequest,
    FixtureBackend,
    is_allowed_command,
)
from sfgf_gatekeeper.cleanroom import build_cleanroom
from sfgf_gatekeeper.models import PropertyItem, TraceItem, TraceStatus
from sfgf_gatekeeper.orchestrator import GateConfig, GateResult, run_gate
from sfgf_gatekeeper.preflight import PROFILES, CommandCheck
from sfgf_gatekeeper.refs import RefError, check_implementation_ref, check_test_ref, verify_refs

FIXTURES = Path(__file__).parents[1] / "fixtures"
OK_CHECKS = (CommandCheck("ok", "OK", (sys.executable, "-c", "pass")),)
SPEC = ".kiro/specs/FEAT-001-demo"
PROMPTS = resources.files("sfgf_gatekeeper").joinpath("prompts")


@pytest.fixture
def room(tmp_path: Path) -> Path:
    root = tmp_path / "room"
    (root / "src" / "app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "app" / "mod.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    (root / "tests" / "test_mod.py").write_text(
        "def test_ok() -> None:\n    pass\n\n\nasync def test_async() -> None:\n    pass\n\n\n"
        "class TestGrupo:\n    def test_en_clase(self) -> None:\n        pass\n",
        encoding="utf-8",
    )
    return root


# --- referencias a implementación (`ruta:líneas`) ---------------------------------------------


@pytest.mark.parametrize("ref", ["src/app/mod.py:1", "src/app/mod.py:1-3", "src/app/mod.py:2-2"])
def test_una_referencia_de_implementacion_valida_pasa(room: Path, ref: str) -> None:
    assert check_implementation_ref(room, ref) is None


@pytest.mark.parametrize(
    ("ref", "motivo"),
    [
        ("src/app/no_existe.py:1-2", "no existe"),
        ("src/app/mod.py:1-99", "fuera de rango"),
        ("src/app/mod.py:0", "fuera de rango"),
        ("src/app/mod.py:5-2", "rango invertido"),
        ("src/app/mod.py:abc", "formato"),
        ("src/app/mod.py", "formato"),
        ("../afuera.py:1", "fuera del clean-room"),
        ("/etc/passwd:1", "fuera del clean-room"),
        ("src/app:1", "no es un archivo"),
        ("", "formato"),
    ],
)
def test_una_referencia_de_implementacion_invalida_se_rechaza(
    room: Path, ref: str, motivo: str
) -> None:
    error = check_implementation_ref(room, ref)
    assert error is not None
    assert motivo in error


# --- referencias a tests (`ruta::nombre`) -----------------------------------------------------


@pytest.mark.parametrize(
    "ref",
    [
        "tests/test_mod.py::test_ok",
        "tests/test_mod.py::test_async",
        "tests/test_mod.py::TestGrupo::test_en_clase",
        "tests/test_mod.py::test_ok[caso1]",  # parametrizado: el id entre corchetes no se verifica
        "tests/test_mod.py",  # el archivo completo es una referencia aceptable
    ],
)
def test_una_referencia_de_test_valida_pasa(room: Path, ref: str) -> None:
    assert check_test_ref(room, ref) is None


@pytest.mark.parametrize(
    ("ref", "motivo"),
    [
        ("tests/test_mod.py::test_inventado", "no define"),
        ("tests/no_existe.py::test_ok", "no existe"),
        ("tests/test_mod.py::TestOtra::test_en_clase", "no define"),
        ("tests/test_mod.py::", "formato"),
        ("../x.py::test_ok", "fuera del clean-room"),
        ("src/app/mod.py::test_ok", "no es un test"),
        ("", "formato"),
    ],
)
def test_una_referencia_de_test_invalida_se_rechaza(room: Path, ref: str, motivo: str) -> None:
    error = check_test_ref(room, ref)
    assert error is not None
    assert motivo in error


def test_un_test_con_error_de_sintaxis_no_tumba_la_verificacion(room: Path) -> None:
    (room / "tests" / "test_roto.py").write_text("def (:\n", encoding="utf-8")
    error = check_test_ref(room, "tests/test_roto.py::test_x")
    assert error is not None
    assert "no se pudo analizar" in error


# --- verificación del conjunto ----------------------------------------------------------------


def test_verify_refs_junta_los_errores_de_trazabilidad_y_propiedades(room: Path) -> None:
    traza = [
        TraceItem(
            req_id="REQ-01.1",
            status=TraceStatus.VERIFIED,
            implementation_refs=["src/app/mod.py:1-2", "src/app/falsa.py:1"],
            test_refs=["tests/test_mod.py::test_ok"],
        )
    ]
    props = [PropertyItem(prop_id="PROP-01", status="VERIFIED", test_refs=["tests/x.py::test_y"])]
    errores = verify_refs(room, traza, props)
    assert [e.donde for e in errores] == ["REQ-01.1", "PROP-01"]
    assert all(isinstance(e, RefError) for e in errores)
    assert "falsa.py" in errores[0].detalle
    assert "tests/x.py" in errores[1].detalle


def test_verify_refs_sin_errores_devuelve_una_lista_vacia(room: Path) -> None:
    traza = [
        TraceItem(
            req_id="REQ-01.1",
            status=TraceStatus.VERIFIED,
            implementation_refs=["src/app/mod.py:1"],
            test_refs=["tests/test_mod.py::test_ok"],
        )
    ]
    assert verify_refs(room, traza, []) == []


def test_una_clausula_que_no_esta_verificada_no_necesita_referencias(room: Path) -> None:
    # Una cláusula MISSING ya genera su propio hallazgo; las referencias vacías no son un error.
    traza = [TraceItem(req_id="REQ-01.1", status=TraceStatus.MISSING)]
    assert verify_refs(room, traza, []) == []


def test_una_clausula_verified_sin_ninguna_referencia_es_un_error(room: Path) -> None:
    # Un auditor que da una cláusula por VERIFIED sin citar evidencia no demostró haber mirado nada.
    traza = [TraceItem(req_id="REQ-01.1", status=TraceStatus.VERIFIED)]
    errores = verify_refs(room, traza, [])
    assert [e.donde for e in errores] == ["REQ-01.1"]
    assert "no cita ninguna referencia" in errores[0].detalle


def test_una_propiedad_verified_sin_tests_es_un_error(room: Path) -> None:
    errores = verify_refs(room, [], [PropertyItem(prop_id="PROP-01", status="VERIFIED")])
    assert [e.donde for e in errores] == ["PROP-01"]


def test_una_propiedad_debil_sin_tests_no_agrega_un_error_de_referencias(room: Path) -> None:
    # WEAK y MISSING ya generan su propio hallazgo GK-PROP.
    assert verify_refs(room, [], [PropertyItem(prop_id="PROP-01", status="WEAK")]) == []


# --- integrado con el Gate --------------------------------------------------------------------


class _ConRefs:
    """Backend grabado que cambia las referencias de un auditor por otras."""

    def __init__(self, tmp: Path, archivo: str, edita: object) -> None:
        self._dir = tmp / "aud"
        shutil.copytree(FIXTURES / "auditors_ok", self._dir)
        ruta = self._dir / archivo
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        edita(datos)  # type: ignore[operator]
        ruta.write_text(json.dumps(datos), encoding="utf-8")
        self._real: AuditorBackend = FixtureBackend(self._dir)

    async def run(self, request: AuditorRequest) -> str:
        return await self._real.run(request)


def _gate(workspace: Path, backend: AuditorBackend) -> GateResult:
    spec = workspace / SPEC
    return asyncio.run(
        run_gate(
            GateConfig(
                workspace=workspace,
                spec_dir=spec,
                output_dir=spec,
                backend=backend,
                engine="fixtures",
                checks=OK_CHECKS,
                commit="abc1234",
            )
        )
    )


def test_con_referencias_reales_el_gate_aprueba(workspace: Path) -> None:
    resultado = _gate(workspace, FixtureBackend(FIXTURES / "auditors_ok"))
    assert resultado.exit_code == 0, resultado.report["findings"]


def test_un_auditor_que_inventa_una_ruta_invalida_el_veredicto(
    workspace: Path, tmp_path: Path
) -> None:

    def inventar(datos: dict[str, object]) -> None:
        datos["requirements_traceability"][0]["implementation_refs"] = ["src/inventado.py:1-9"]  # type: ignore[index]

    resultado = _gate(workspace, _ConRefs(tmp_path, "functional.json", inventar))
    assert resultado.exit_code == 1
    ids = [f["id"] for f in resultado.report["findings"]]
    assert "GK-REFS-001" in ids
    hallazgo = next(f for f in resultado.report["findings"] if f["id"] == "GK-REFS-001")
    assert hallazgo["severity"] == "HIGH"
    assert "REQ-01.1" in hallazgo["evidence"]
    assert "inventado.py" in hallazgo["evidence"]


def test_un_test_inventado_en_una_propiedad_tambien_invalida_el_veredicto(
    workspace: Path, tmp_path: Path
) -> None:

    def inventar(datos: dict[str, object]) -> None:
        datos["pbt_properties"][0]["test_refs"] = [
            "tests/properties/test_demo_pbt.py::test_ficticio"
        ]  # type: ignore[index]

    resultado = _gate(workspace, _ConRefs(tmp_path, "quality.json", inventar))
    assert resultado.exit_code == 1
    hallazgo = next(f for f in resultado.report["findings"] if f["id"] == "GK-REFS-001")
    assert "PROP-01" in hallazgo["evidence"]
    assert "test_ficticio" in hallazgo["evidence"]


def test_las_referencias_se_verifican_contra_el_cleanroom_no_contra_el_workspace(
    workspace: Path, tmp_path: Path
) -> None:
    # El auditor solo vio el clean-room: lo que cita tiene que existir ahí, aunque exista afuera.
    (workspace / ".kiro/progress").mkdir(parents=True, exist_ok=True)
    (workspace / ".kiro/progress/FEAT-001.md").write_text("prosa del constructor", encoding="utf-8")

    def citar_lo_excluido(datos: dict[str, object]) -> None:
        datos["requirements_traceability"][0]["implementation_refs"] = [
            ".kiro/progress/FEAT-001.md:1"
        ]  # type: ignore[index]

    resultado = _gate(workspace, _ConRefs(tmp_path, "functional.json", citar_lo_excluido))
    assert resultado.exit_code == 1
    assert "GK-REFS-001" in [f["id"] for f in resultado.report["findings"]]


def test_la_evidencia_de_las_referencias_se_acota(workspace: Path, tmp_path: Path) -> None:

    def inventar_muchas(datos: dict[str, object]) -> None:
        for item in datos["requirements_traceability"]:  # type: ignore[attr-defined]
            item["implementation_refs"] = [f"src/falsa_{n}.py:1" for n in range(30)]

    resultado = _gate(workspace, _ConRefs(tmp_path, "functional.json", inventar_muchas))
    hallazgo = next(f for f in resultado.report["findings"] if f["id"] == "GK-REFS-001")
    assert len(hallazgo["evidence"]) < 1500


# --- los prompts no prometen controles que no existen -----------------------------------------


def test_rango_que_solo_sobrepasa_eof_se_normaliza(tmp_path: Path) -> None:
    room = tmp_path / "room"
    room.mkdir()
    (room / "modulo.py").write_text("uno\ndos\n", encoding="utf-8")
    assert check_implementation_ref(room, "modulo.py:2-3") is None


@pytest.mark.parametrize(
    ("ref", "motivo"),
    [
        ("modulo.py:3-3", "fuera de rango"),  # el inicio no puede ser el EOF normalizado
        ("modulo.py:2-4", "fuera de rango"),  # solo se permite terminar exactamente en EOF + 1
        ("modulo.py:3-2", "rango invertido"),  # un rango invertido no se normaliza
    ],
)
def test_normalizacion_eof_no_acepta_referencias_inventadas(
    tmp_path: Path, ref: str, motivo: str
) -> None:
    room = tmp_path / "room"
    room.mkdir()
    (room / "modulo.py").write_text("uno\ndos\n", encoding="utf-8")
    assert motivo in (check_implementation_ref(room, ref) or "")


def test_el_contrato_declara_las_rutas_versionadas_del_clean_room_completo() -> None:
    texto = _prompt("_contract.md")
    assert "`scripts/sfgf`" in texto
    assert "uvicorn-command" not in texto  # el Gatekeeper no nombra documentos de un producto


def _prompt(nombre: str) -> str:
    return PROMPTS.joinpath(nombre).read_text(encoding="utf-8")


def test_el_prompt_de_seguridad_dice_donde_corren_los_escaneres_y_que_el_gate_no_los_verifica() -> (
    None
):
    texto = " ".join(_prompt("03_security_devsecops_auditor.md").split())
    pre_flight = {c.key for c in PROFILES["python-uv"]}
    # semgrep y gitleaks NO están en el pre-flight del Gatekeeper
    assert "semgrep" not in pre_flight and "gitleaks" not in pre_flight
    assert "job `security` del CI" in texto
    assert "no verifica" in texto
    assert "corren aparte" not in texto


def test_el_prompt_de_seguridad_nombra_solo_escaneres_que_alguien_ejecuta() -> None:
    texto = _prompt("03_security_devsecops_auditor.md")
    corren_en_el_gate = {c.key for c in PROFILES["python-uv"]}
    corren_en_ci = {"bandit", "pip-audit", "gitleaks", "semgrep"}  # job `security` de ci.yml
    for herramienta in ("bandit", "semgrep", "pip-audit", "gitleaks"):
        if herramienta in texto:
            assert herramienta in corren_en_ci | corren_en_el_gate


def test_la_regla_de_referencias_describe_lo_que_el_codigo_hace_de_verdad() -> None:
    texto = " ".join(_prompt("_contract.md").split())
    assert "el proceso las verifica por script" not in texto
    assert "Gatekeeper verifica" in texto
    assert "Clase::test_metodo" in texto
    assert "hallazgo `GK-REFS`" in texto


def test_el_contrato_no_promete_git_en_un_clean_room_sin_historial() -> None:
    texto = _prompt("_contract.md")
    assert "git log/diff/show" not in texto
    assert "no tiene `.git`" in " ".join(texto.split())


def test_ningun_prompt_dice_que_se_puede_verificar_el_diff_de_una_remediacion() -> None:
    # El auditor no recibe el reporte anterior ni el historial: no puede verificar un diff.
    texto = " ".join(_prompt("_contract.md").split())
    assert "verificá el diff de la remediación" not in texto


@pytest.mark.parametrize(
    "nombre",
    [
        "01_functional_spec_auditor.md",
        "02_quality_arch_auditor.md",
        "03_security_devsecops_auditor.md",
    ],
)
def test_los_prompts_de_auditoria_no_mencionan_git(nombre: str) -> None:
    assert "git log" not in _prompt(nombre) and "git diff" not in _prompt(nombre)


def test_el_prompt_spec_only_pide_la_tabla_de_precedencias() -> None:
    texto = " ".join(_prompt("04_spec_only_auditor.md").split())
    assert "regla → código → orden" in texto
    assert "contradiga" in texto
    assert "precedencia" in texto.lower()


# --- comandos permitidos ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "comando",
    [
        "git diff --no-index /dev/null ~/.ssh/id_rsa",
        "git diff --no-index /dev/null /etc/passwd",
        "git log --all -p",
        "git show HEAD:src/a.py",
        "git diff HEAD~1",
    ],
)
def test_git_ya_no_esta_permitido_en_el_cleanroom(comando: str) -> None:
    # No hay `.git` en el clean-room: `git log/show` no devuelven nada útil, y `git diff
    # --no-index` lee cualquier archivo del runner (verificado ejecutándolo).
    assert not is_allowed_command(comando)


def test_los_prefijos_permitidos_no_incluyen_git() -> None:
    assert all(prefijo[0] != "git" for prefijo in ALLOWED_COMMAND_PREFIXES)


def test_lo_que_el_prompt_dice_que_se_puede_ejecutar_esta_permitido() -> None:
    texto = _prompt("_contract.md")
    linea = next(linea for linea in texto.splitlines() if "Solo lectura" in linea)
    for comando in re.findall(r"`([^`]+)`", linea):
        ejemplo = comando.replace("...", "tests -q").replace("pytest ", "pytest ")
        assert is_allowed_command(ejemplo), f"el prompt promete `{comando}` y la política lo niega"


def test_el_cleanroom_real_no_trae_git(workspace: Path, tmp_path: Path) -> None:
    (workspace / ".git").mkdir()
    (workspace / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    sala = build_cleanroom(workspace, workspace / SPEC, tmp_path / "sala")
    assert not (sala / ".git").exists()


def test_una_referencia_a_metodo_de_clase_pytest_se_resuelve(room: Path) -> None:
    assert check_test_ref(room, "tests/test_mod.py::TestGrupo::test_en_clase") is None
    assert check_test_ref(room, "tests/test_mod.py::TestGrupo::metodo") is not None
