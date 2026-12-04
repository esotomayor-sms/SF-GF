"""Los auditores solo pueden pasarle a `pytest` las banderas que no cambian qué se ejecuta ni dónde.

Antes cualquier prefijo `uv run pytest ...` valía: con `-c otra.ini`, `-p <plugin>` o `--rootdir` un
auditor podía cargar configuración o código de otro lugar del runner, o redirigir la ejecución
fuera del clean-room. Se aceptan solo banderas de selección y de reporte, y rutas relativas dentro
del clean-room.
"""

from __future__ import annotations

import pytest

from sfgf_gatekeeper.backends import is_allowed_command

RAIZ = ["uv run pytest", "uv run python -m pytest"]


@pytest.mark.parametrize("raiz", RAIZ)
@pytest.mark.parametrize(
    "args",
    [
        "",
        "-q",
        "-qq tests/unit",
        "-v -x tests/unit/test_a.py",
        "tests/unit/test_a.py::test_uno",
        "tests/unit/test_a.py::TestClase::test_dos",
        "tests",
        "-k prop_01",
        "-k 'prop_01 or prop_02'",
        "-m 'not slow'",
        "--tb=short tests",
        "--tb=no",
        "-ra",
        "-rfE",
        "--no-header",
        "--collect-only -q",
        "--maxfail=1",
        "--durations=5",
        "--hypothesis-profile=gate",
        "--hypothesis-seed=42",
        "--cov=src --cov-report=term-missing --cov-fail-under=85",
        "-p no:cacheprovider",
        "-pno:cacheprovider",
        "-p no:cacheprovider -q tests/unit",
    ],
)
def test_banderas_y_rutas_permitidas(raiz: str, args: str) -> None:
    assert is_allowed_command(f"{raiz} {args}".strip()), args


@pytest.mark.parametrize("raiz", RAIZ)
@pytest.mark.parametrize(
    "args",
    [
        "-c /etc/otra.ini",
        "-cotra.ini",
        "--config-file=otra.ini",
        "--config-file otra.ini",
        "-p mi_plugin",
        "-pmi_plugin",
        "-p os",
        "--rootdir=/",
        "--rootdir /tmp",
        "--confcutdir=/",
        "-o addopts=''",
        "-oaddopts=",
        "--override-ini=addopts=",
        "--import-mode=importlib",
        "--pyargs os",
        "--basetemp=/tmp/x",
        "--junitxml=/tmp/r.xml",
        "--junit-xml=/tmp/r.xml",
        "--cache-clear",
        "--co-bandera-inventada",
        "--unknown",
        "-W error",
        "../afuera/test.py",
        "tests/../../afuera",
        "/etc/passwd",
        "/tmp/test_x.py",  # noqa: S108
        "~/test_x.py",
        "tests/unit -c otra.ini",
        "--cov=/",
        "--cov=../x",
        "--hypothesis-profile=",
        "--hypothesis-profile=a;b",
        "--tb=raro",
        "-k",
        "-m",
        "-p",
    ],
)
def test_banderas_y_rutas_rechazadas(raiz: str, args: str) -> None:
    assert not is_allowed_command(f"{raiz} {args}"), args


def test_agent_browser_no_cambia() -> None:
    assert is_allowed_command("agent-browser snapshot -i --json")
    assert not is_allowed_command("uv run pytest ; rm -rf /")


def test_sigue_rechazando_lo_que_no_es_pytest() -> None:
    for comando in ("uv run pip install x", "uv run python script.py", "uv run python -c 'x'"):
        assert not is_allowed_command(comando), comando
