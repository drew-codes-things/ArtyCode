import json
import os

import pytest

from arty_cli import admin, lint, tools
from tests.test_lint import edited, fake_program, stand_in_linters

pytestmark = stand_in_linters


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(admin, "temporary_folders", lambda: [])
    monkeypatch.setattr(admin, "user_can_change", lambda place: False)
    monkeypatch.setattr(admin, "own_program_folder", lambda projects: [])
    return root


def checker(project, **options):
    return lint.Checker(project, diagnostics=True, **options)


def test_pyflakes_findings_reach_the_note(project, tmp_path):
    fake_program(tmp_path / "bin", "pyflakes", "app.py:1:1: 'os' imported but unused")
    note = checker(project).problems(project / "app.py", "import os\n")
    assert "pyflakes" in note and "imported but unused" in note


def test_ruff_is_the_fallback_when_pyflakes_is_missing(project, tmp_path):
    fake_program(tmp_path / "bin", "ruff", "app.py:1:1: F401 unused import")
    note = checker(project).problems(project / "app.py", "import os\n")
    assert "Lint (ruff)" in note and "F401" in note


def test_diagnostics_are_off_unless_asked_for(project, tmp_path):
    fake_program(tmp_path / "bin", "pyflakes", "app.py:1:1: unused")
    assert lint.Checker(project).problems(project / "app.py", "import os\n") == ""


def test_a_configured_ruff_is_not_run_twice(project, tmp_path):
    fake_program(tmp_path / "bin", "pyflakes", "app.py:1:1: from pyflakes")
    (project / "ruff.toml").write_text("")
    assert "from pyflakes" not in checker(project).problems(project / "app.py", "import os\n")


def test_the_list_is_capped(project, tmp_path):
    many = "\\n".join(f"app.py:{number}:1: problem {number}" for number in range(40))
    fake_program(tmp_path / "bin", "pyflakes", many)
    note = checker(project).problems(project / "app.py", "x = 1\n")
    assert "problem 0" in note and "problem 39" not in note and "more" in note
    assert len(note.splitlines()) <= lint.MAX_DIAGNOSTIC_LINES + 3


def test_a_slow_checker_is_stopped_within_the_short_limit(project, tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    script = folder / "pyflakes"
    script.write_text("#!/bin/sh\nwhile :; do :; done\n")
    script.chmod(0o755)
    monkeypatch.setattr(lint, "DIAGNOSTICS_TIMEOUT_SECONDS", 0.3)
    note = checker(project).problems(project / "app.py", "x = 1\n")
    assert "took longer than" in note


def test_typescript_needs_a_tsconfig(project, tmp_path):
    fake_program(tmp_path / "bin", "tsc", "app.ts(1,1): error TS2304: Cannot find name")
    assert checker(project).problems(project / "app.ts", "x\n") == ""
    (project / "tsconfig.json").write_text("{}")
    note = checker(project).problems(project / "app.ts", "x\n")
    assert "TS2304" in note


def test_typescript_errors_in_other_files_are_left_out(project, tmp_path):
    fake_program(tmp_path / "bin", "tsc", "other.ts(1,1): error TS1000: elsewhere")
    (project / "tsconfig.json").write_text("{}")
    assert checker(project).problems(project / "app.ts", "x\n") == ""


def test_go_syntax_and_vet(project, tmp_path):
    fake_program(tmp_path / "bin", "gofmt", "main.go:3:1: expected declaration", 2)
    assert "expected declaration" in checker(project).problems(project / "main.go", "x\n")


def test_go_vet_runs_on_the_package_with_a_module(project, tmp_path):
    fake_program(tmp_path / "bin", "gofmt", "", 0)
    fake_program(tmp_path / "bin", "go", "pkg/util.go:4:2: unreachable code", 1)
    (project / "pkg").mkdir()
    assert checker(project).problems(project / "pkg" / "util.go", "package pkg\n") == ""
    (project / "go.mod").write_text("module x\n")
    note = checker(project).problems(project / "pkg" / "util.go", "package pkg\n")
    assert "unreachable code" in note and "./pkg" in note


def test_a_checker_inside_the_project_is_never_run(project, monkeypatch):
    fake_program(project / "bin", "pyflakes", "ran project code")
    monkeypatch.setenv("PATH", str(project / "bin") + os.pathsep + "/usr/bin" + os.pathsep + "/bin")
    assert "ran project code" not in checker(project).problems(project / "app.py", "x = 1\n")


def test_the_edit_result_carries_the_diagnostics(project, tmp_path):
    fake_program(tmp_path / "bin", "pyflakes", "app.py:1:1: undefined name 'y'")
    workspace = tools.Workspace(project)
    workspace.lint = checker(project)
    path = edited(workspace, "app.py", "x = 1\n")
    result = tools.edit_file(workspace, str(path), "x = 1", "x = y")
    assert "undefined name" in result


def test_the_confined_runner_is_used_when_given(project, tmp_path):
    fake_program(tmp_path / "bin", "pyflakes", "app.py:1:1: seen")
    asked = []

    def confine(arguments):
        asked.append(arguments[0])
        return None

    checker(project, confine=confine).problems(project / "app.py", "x = 1\n")
    assert asked[0] == "pyflakes"


def test_diagnostics_can_be_turned_off_in_settings(tmp_path):
    personal = tmp_path / "personal"
    personal.mkdir()
    project_folder = tmp_path / "project"
    (project_folder / ".arty").mkdir(parents=True)
    assert lint.diagnostics_wanted(personal, project_folder, include_project=True)
    (personal / "settings.json").write_text(json.dumps({"diagnosticsAfterEdits": False}))
    assert not lint.diagnostics_wanted(personal, project_folder, include_project=True)
