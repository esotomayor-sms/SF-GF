from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from hypothesis import settings

settings.register_profile("dev", max_examples=50)
settings.register_profile("ci", max_examples=200)
settings.register_profile("gate", max_examples=500, deadline=None)
settings.load_profile(os.getenv("HYPOTHESIS_PROFILE", "dev"))

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """Producto mínimo con una Spec, código, tests y artefactos del constructor a excluir."""
    root = tmp_path / "producto"
    spec = root / ".kiro" / "specs" / "FEAT-001-demo"
    spec.mkdir(parents=True)
    for name in ("requirements.md", "design.md", "feature-meta.yaml"):
        shutil.copy(FIXTURES / "spec" / name, spec / name)
    (spec / "code-summary.md").write_text("resumen del constructor", encoding="utf-8")
    (root / ".kiro" / "steering").mkdir(parents=True)
    (root / ".kiro" / "steering" / "tech.md").write_text("# tech", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "uvicorn-command.md").write_text(
        "# Ejecución\nuvicorn app:app --no-access-log\n", encoding="utf-8"
    )
    (root / "docs" / "nota-interna.md").write_text("no auditar", encoding="utf-8")
    (root / ".kiro" / "progress").mkdir(parents=True)
    (root / ".kiro" / "progress" / "FEAT-001.md").write_text(
        "prosa del constructor", encoding="utf-8"
    )
    domain = root / "src" / "app" / "modules" / "demo" / "domain"
    domain.mkdir(parents=True)
    (domain / "__init__.py").write_text("", encoding="utf-8")
    (domain / "services.py").write_text(
        "def total(xs: list[int]) -> int:\n    return sum(xs)\n", encoding="utf-8"
    )
    (root / "tests").mkdir()
    (root / "tests" / "test_demo.py").write_text(
        "def test_ok() -> None:\n    assert True\n", encoding="utf-8"
    )
    # Lo que citan los auditores grabados (`quality.json`) tiene que existir: ahora se verifica.
    (root / "tests" / "properties").mkdir()
    (root / "tests" / "properties" / "test_demo_pbt.py").write_text(
        "def test_prop_01() -> None:\n    assert True\n\n\n"
        "def test_prop_02() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    return root
