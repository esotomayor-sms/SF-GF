"""`check-cleanroom`: los tests se corren en el clean-room, sin modelos, antes del Gate 2."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from sfgf_gatekeeper.check_cleanroom import check_cleanroom
from sfgf_gatekeeper.cleanroom import CleanroomError
from sfgf_gatekeeper.cli import main
from sfgf_gatekeeper.preflight import CommandCheck

SPEC = ".kiro/specs/FEAT-001-demo"
PYTEST = CommandCheck(
    "tests", "tests", (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")
)
TABLA = (
    "## 2. Componentes y Archivos Afectados (Mapa de Impacto)\n"
    "| Capa | Ruta del Archivo | Acción | Responsabilidad |\n"
    "| :--- | :--- | :---: | :--- |\n"
    "| **Shared** | `docs/operacion.md` | `MOD` | Comando de arranque |\n"
)


@pytest.fixture
def producto(workspace: Path) -> Path:
    """Producto de prueba con un test que lee un documento fuera de la lista blanca."""
    (workspace / "docs").mkdir()
    (workspace / "docs" / "operacion.md").write_text("comando de arranque", encoding="utf-8")
    (workspace / "tests" / "test_lee_documento.py").write_text(
        "from pathlib import Path\n\n\n"
        "def test_documento_absoluto() -> None:\n"
        "    raiz = Path(__file__).resolve().parents[1]\n"
        '    assert (raiz / "docs" / "operacion.md").read_text(encoding="utf-8")\n',
        encoding="utf-8",
    )
    return workspace


def _con_mapa(producto: Path) -> Path:
    spec = producto / SPEC
    design = (spec / "design.md").read_text(encoding="utf-8")
    (spec / "design.md").write_text(design + "\n" + TABLA, encoding="utf-8")
    return spec


def test_pasa_cuando_el_mapa_de_impacto_lista_el_documento(producto: Path) -> None:
    resultado = check_cleanroom(producto, _con_mapa(producto), command=PYTEST)
    assert resultado.passed
    assert resultado.del_mapa == ("docs/operacion.md",)
    assert resultado.hints == []


def test_falla_y_nombra_el_archivo_cuando_el_clean_room_no_lo_trae(producto: Path) -> None:
    resultado = check_cleanroom(producto, producto / SPEC, command=PYTEST)
    assert not resultado.passed
    assert resultado.exit_code == 1
    assert any("docs/operacion.md" in pista for pista in resultado.hints)
    assert "design.md" in resultado.hints[0]


def test_la_pista_tambien_sirve_con_una_ruta_relativa(producto: Path) -> None:
    (producto / "tests" / "test_lee_documento.py").write_text(
        'def test_documento_relativo() -> None:\n    open("docs/operacion.md").read()\n',
        encoding="utf-8",
    )
    resultado = check_cleanroom(producto, producto / SPEC, command=PYTEST)
    assert not resultado.passed
    assert any("docs/operacion.md" in pista for pista in resultado.hints)


def test_no_da_pista_si_el_archivo_tampoco_existe_en_el_proyecto(producto: Path) -> None:
    (producto / "tests" / "test_lee_documento.py").write_text(
        'def test_inexistente() -> None:\n    open("docs/no-existe.md").read()\n',
        encoding="utf-8",
    )
    resultado = check_cleanroom(producto, producto / SPEC, command=PYTEST)
    assert not resultado.passed
    assert resultado.hints == []


def test_la_pista_tambien_cubre_un_modulo_que_no_entra_al_clean_room(producto: Path) -> None:
    (producto / "utilidades").mkdir()
    (producto / "utilidades" / "__init__.py").write_text("VALOR = 1\n", encoding="utf-8")
    (producto / "tests" / "test_lee_documento.py").write_text(
        "from utilidades import VALOR\n\n\ndef test_importa() -> None:\n    assert VALOR == 1\n",
        encoding="utf-8",
    )
    resultado = check_cleanroom(producto, producto / SPEC, command=PYTEST)
    assert not resultado.passed
    assert any(
        "módulo `utilidades`" in p and "--extra-allow utilidades" in p for p in resultado.hints
    )
    # Declarada la carpeta, el clean-room la trae y los tests pasan.
    arreglado = check_cleanroom(
        producto, producto / SPEC, extra_allow=("utilidades",), command=PYTEST
    )
    assert arreglado.passed


def test_una_ruta_declarada_resuelve_el_fallo(producto: Path) -> None:
    resultado = check_cleanroom(
        producto, producto / SPEC, extra_allow=("docs/operacion.md",), command=PYTEST
    )
    assert resultado.passed
    assert resultado.declarados == ("docs/operacion.md",)
    assert resultado.del_mapa == ()


def test_una_ruta_declarada_peligrosa_no_arma_el_clean_room(producto: Path) -> None:
    with pytest.raises(CleanroomError):
        check_cleanroom(producto, producto / SPEC, extra_allow=(".kiro/progress",), command=PYTEST)


def test_no_deja_archivos_temporales_ni_toca_el_proyecto(producto: Path) -> None:
    antes = sorted(p.relative_to(producto).as_posix() for p in producto.rglob("*"))
    check_cleanroom(producto, _con_mapa(producto), command=PYTEST)
    despues = sorted(p.relative_to(producto).as_posix() for p in producto.rglob("*"))
    assert despues == antes


# --- CLI ------------------------------------------------------------------------------------------


@pytest.fixture
def perfil_de_prueba(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sfgf_gatekeeper.check_cleanroom.PROFILES", {"python-uv": (PYTEST,)})


def _argv(producto: Path, *extra: str) -> list[str]:
    return ["check-cleanroom", "--workspace", str(producto), "--spec", SPEC, *extra]


@pytest.mark.usefixtures("perfil_de_prueba")
def test_cli_sale_0_si_pasa(producto: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _con_mapa(producto)
    assert main(_argv(producto)) == 0
    salida = capsys.readouterr().out
    assert "del mapa de impacto: docs/operacion.md" in salida
    assert "tests en el clean-room: PASS" in salida


@pytest.mark.usefixtures("perfil_de_prueba")
def test_cli_sale_1_y_da_la_pista_si_falla(
    producto: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_argv(producto)) == 1
    err = capsys.readouterr().err
    assert "FAIL" in err
    assert "pista:" in err and "docs/operacion.md" in err


@pytest.mark.usefixtures("perfil_de_prueba")
def test_cli_sale_0_con_la_ruta_declarada_por_opcion(producto: Path) -> None:
    assert main(_argv(producto, "--extra-allow", "docs/operacion.md")) == 0


@pytest.mark.usefixtures("perfil_de_prueba")
def test_cli_sale_2_con_una_ruta_peligrosa(
    producto: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_argv(producto, "--extra-allow", ".git/config")) == 2
    assert "no permitida" in capsys.readouterr().err


def test_cli_sale_2_sin_design_md(tmp_path: Path) -> None:
    assert main(["check-cleanroom", "--workspace", str(tmp_path), "--spec", "nada"]) == 2
