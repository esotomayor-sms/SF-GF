from __future__ import annotations

from pathlib import Path

import pytest

from sfgf_gatekeeper.cleanroom import DEFAULT_ALLOWLIST, CleanroomError, build_cleanroom
from sfgf_gatekeeper.spec import extract_property_ids, extract_requirement_ids

FIXTURES = Path(__file__).parents[1] / "fixtures" / "spec"


def test_extracts_clauses_excluding_parents_and_non_definition_lines() -> None:
    ids = extract_requirement_ids((FIXTURES / "requirements.md").read_text(encoding="utf-8"))
    assert ids == ["REQ-01.1", "REQ-01.2", "REQ-02.1", "REQ-SEC-01.1"]


def test_falls_back_to_any_mention_when_there_are_no_definition_lines() -> None:
    assert extract_requirement_ids("Ver REQ-03 y REQ-04.2 en el texto.") == ["REQ-03", "REQ-04.2"]


def test_parent_without_children_counts_as_clause() -> None:
    text = "- **`REQ-PERF-01`**: WHEN ... SHALL ...\n- **`REQ-01.1`**: WHEN ... SHALL ...\n"
    assert extract_requirement_ids(text) == ["REQ-PERF-01", "REQ-01.1"]


def test_extracts_properties_from_tables_only() -> None:
    design = (FIXTURES / "design.md").read_text(
        encoding="utf-8"
    ) + "\nTexto que menciona PROP-09.\n"
    assert extract_property_ids(design) == ["PROP-01", "PROP-02"]


def test_cleanroom_excludes_builder_artifacts(workspace: Path, tmp_path: Path) -> None:
    spec = workspace / ".kiro" / "specs" / "FEAT-001-demo"
    room = build_cleanroom(workspace, spec, tmp_path / "room")
    files = {p.relative_to(room).as_posix() for p in room.rglob("*") if p.is_file()}
    assert ".kiro/specs/FEAT-001-demo/requirements.md" in files
    assert ".kiro/specs/FEAT-001-demo/design.md" in files
    assert "src/app/modules/demo/domain/services.py" in files
    assert ".kiro/steering/tech.md" in files
    assert not any("progress" in f or "code-summary" in f or "feature-meta" in f for f in files)


def test_cleanroom_skips_symlinks(workspace: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secreto.txt"
    secret.write_text("token", encoding="utf-8")
    (workspace / "src" / "enlace.txt").symlink_to(secret)
    room = build_cleanroom(workspace, workspace / ".kiro/specs/FEAT-001-demo", tmp_path / "room")
    assert not (room / "src" / "enlace.txt").exists()


def test_cleanroom_fails_closed_on_env_files(workspace: Path, tmp_path: Path) -> None:
    (workspace / "src" / ".env").write_text("API_KEY=x", encoding="utf-8")
    with pytest.raises(CleanroomError):
        build_cleanroom(workspace, workspace / ".kiro/specs/FEAT-001-demo", tmp_path / "room")


def test_cleanroom_requires_contract_files(workspace: Path, tmp_path: Path) -> None:
    (workspace / ".kiro/specs/FEAT-001-demo/design.md").unlink()
    with pytest.raises(CleanroomError):
        build_cleanroom(workspace, workspace / ".kiro/specs/FEAT-001-demo", tmp_path / "room")


def test_spec_only_cleanroom_has_no_code(workspace: Path, tmp_path: Path) -> None:
    room = build_cleanroom(
        workspace, workspace / ".kiro/specs/FEAT-001-demo", tmp_path / "room", include_code=False
    )
    assert not (room / "src").exists()
    assert not (room / "scripts").exists()
    assert not (room / "docs").exists()
    assert (room / ".kiro/steering/tech.md").is_file()


def test_cleanroom_copia_el_readme_que_declara_pyproject(workspace: Path, tmp_path: Path) -> None:
    """Sin el `readme` declarado, `uv run` no puede construir el proyecto en el clean-room."""
    (workspace / "pyproject.toml").write_text(
        "[project]\nname='demo'\nreadme = 'LEEME.md'\n", encoding="utf-8"
    )
    (workspace / "LEEME.md").write_text("# demo", encoding="utf-8")
    (workspace / "OTRO.md").write_text("prosa del constructor", encoding="utf-8")
    spec = workspace / ".kiro" / "specs" / "FEAT-001-demo"
    room = build_cleanroom(workspace, spec, tmp_path / "room")
    assert (room / "LEEME.md").is_file()
    assert not (room / "OTRO.md").exists()


def test_cleanroom_ignora_readme_fuera_del_workspace(workspace: Path, tmp_path: Path) -> None:
    (workspace / "pyproject.toml").write_text(
        "[project]\nname='demo'\nreadme = '../secreto.md'\n", encoding="utf-8"
    )
    (tmp_path / "secreto.md").write_text("no copiar", encoding="utf-8")
    spec = workspace / ".kiro" / "specs" / "FEAT-001-demo"
    room = build_cleanroom(workspace, spec, tmp_path / "room")
    assert not any(p.name == "secreto.md" for p in room.rglob("*"))


def test_cleanroom_incluye_solo_las_rutas_operativas_versionadas(
    workspace: Path, tmp_path: Path
) -> None:
    assert "scripts/sfgf" in DEFAULT_ALLOWLIST
    assert "docs/uvicorn-command.md" in DEFAULT_ALLOWLIST
    scripts = workspace / "scripts/sfgf"
    scripts.mkdir(parents=True)
    (scripts / "herramienta.py").write_text("pass\n", encoding="utf-8")
    docs = workspace / "docs"
    docs.mkdir()
    (docs / "uvicorn-command.md").write_text("uv run uvicorn app:app\n", encoding="utf-8")
    (docs / "notas-constructor.md").write_text("no copiar\n", encoding="utf-8")
    spec = workspace / ".kiro/specs/FEAT-001-demo"
    room = build_cleanroom(workspace, spec, tmp_path / "room")
    assert (room / "scripts/sfgf/herramienta.py").is_file()
    assert (room / "docs/uvicorn-command.md").is_file()
    assert not (room / "docs/notas-constructor.md").exists()

    spec_only = build_cleanroom(workspace, spec, tmp_path / "spec-only", include_code=False)
    assert not (spec_only / "scripts/sfgf/herramienta.py").exists()
    assert not (spec_only / "docs/uvicorn-command.md").exists()


def test_el_readme_publicado_declara_las_rutas_operativas_versionadas() -> None:
    readme = (Path(__file__).parents[2] / "README.md").read_text(encoding="utf-8")
    assert "`scripts/sfgf`" in readme
    assert "`docs/uvicorn-command.md`" in readme
    assert "No copia el resto de `docs/`" in readme
