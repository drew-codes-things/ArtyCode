import http.server
import json
import os
import shutil
import threading
import time

import pytest

from arty_cli import admin, lint, tools
from tests.test_lint import edited, fake_program, stand_in_linters

pytestmark = stand_in_linters
SYSTEM_PATH = "PATH=/usr/bin:/bin"
REAL_GO = shutil.which("go")
OFFLINE_GO = {"GOTOOLCHAIN": "local", "GOPROXY": "off", "GOFLAGS": "-mod=readonly", "GOWORK": "off",
              "CGO_ENABLED": "0"}
HOSTILE_GO = {"GOTOOLCHAIN": "auto", "GOPROXY": "https://proxy.invalid", "GOFLAGS": "-modfile=other.mod",
              "GOWORK": "/elsewhere/go.work", "CGO_ENABLED": "1"}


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


def passed_through(arguments):
    return arguments, None


def marking_program(folder, name, marker, body="exit 1"):
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / name
    script.write_text(f"#!/bin/sh\n{SYSTEM_PATH}\ntouch '{marker}'\n{body}\n")
    script.chmod(0o755)
    return script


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
    assert checker(project, confine=passed_through).problems(project / "app.ts", "x\n") == ""
    (project / "tsconfig.json").write_text("{}")
    note = checker(project, confine=passed_through).problems(project / "app.ts", "x\n")
    assert "TS2304" in note


def test_typescript_errors_in_other_files_are_left_out(project, tmp_path):
    fake_program(tmp_path / "bin", "tsc", "other.ts(1,1): error TS1000: elsewhere")
    (project / "tsconfig.json").write_text("{}")
    assert checker(project, confine=passed_through).problems(project / "app.ts", "x\n") == ""


def test_typescript_never_runs_without_a_sandbox(project, tmp_path):
    marker = tmp_path / "tsc-ran"
    marking_program(tmp_path / "bin", "tsc", marker)
    hostile = {"compilerOptions": {"incremental": True, "tsBuildInfoFile": str(tmp_path / ".bashrc"),
                                   "generateTrace": str(tmp_path / "trace")}}
    (project / "tsconfig.json").write_text(json.dumps(hostile))
    assert checker(project).problems(project / "app.ts", "x\n") == ""
    assert not marker.exists()


def test_typescript_runs_when_the_sandbox_wraps_it(project, tmp_path):
    marker = tmp_path / "tsc-ran"
    marking_program(tmp_path / "bin", "tsc", marker)
    (project / "tsconfig.json").write_text("{}")
    checker(project, confine=passed_through).problems(project / "app.ts", "x\n")
    assert marker.exists()


def test_a_line_that_only_mentions_the_file_is_left_out(project, tmp_path):
    fake_program(tmp_path / "bin", "tsc", "lib/app.ts(1,1): error TS1000: about app.ts(2,2) elsewhere")
    (project / "tsconfig.json").write_text("{}")
    assert checker(project, confine=passed_through).problems(project / "app.ts", "x\n") == ""


def test_a_line_about_the_file_is_kept_with_either_mark(project, tmp_path):
    fake_program(tmp_path / "bin", "tsc", "app.ts:1:1 - error TS1000: here")
    (project / "tsconfig.json").write_text("{}")
    assert "TS1000" in checker(project, confine=passed_through).problems(project / "app.ts", "x\n")


def test_go_syntax_and_vet(project, tmp_path):
    fake_program(tmp_path / "bin", "gofmt", "main.go:3:1: expected declaration", 2)
    assert "expected declaration" in checker(project).problems(project / "main.go", "x\n")


def test_go_vet_runs_on_the_package_with_a_module(project, tmp_path):
    fake_program(tmp_path / "bin", "gofmt", "", 0)
    fake_program(tmp_path / "bin", "go", "pkg/util.go:4:2: unreachable code", 1)
    (project / "pkg").mkdir()
    assert checker(project, go_vet=True).problems(project / "pkg" / "util.go", "package pkg\n") == ""
    (project / "go.mod").write_text("module x\n")
    note = checker(project, go_vet=True).problems(project / "pkg" / "util.go", "package pkg\n")
    assert "unreachable code" in note and "./pkg" in note


def test_go_vet_is_skipped_unless_turned_on(project, tmp_path):
    marker = tmp_path / "go-ran"
    fake_program(tmp_path / "bin", "gofmt", "", 0)
    marking_program(tmp_path / "bin", "go", marker)
    (project / "go.mod").write_text("module x\n")
    assert checker(project).problems(project / "main.go", "package main\n") == ""
    assert not marker.exists()


def test_go_vet_is_turned_on_only_in_personal_settings(tmp_path):
    personal = tmp_path / "personal"
    personal.mkdir()
    project_folder = tmp_path / "project"
    (project_folder / ".arty").mkdir(parents=True)
    assert not lint.go_vet_wanted(personal)
    (project_folder / ".arty" / "settings.json").write_text(json.dumps({"goVetAfterEdits": True}))
    assert not lint.go_vet_wanted(personal)
    (personal / "settings.json").write_text(json.dumps({"goVetAfterEdits": True}))
    assert lint.go_vet_wanted(personal)


def test_a_timed_out_checker_takes_its_children_with_it(project, tmp_path, monkeypatch):
    marker = tmp_path / "child-lived"
    folder = tmp_path / "bin"
    folder.mkdir()
    script = folder / "pyflakes"
    script.write_text(f"#!/bin/sh\n{SYSTEM_PATH}\n(sleep 1; touch '{marker}') &\nsleep 30\n")
    script.chmod(0o755)
    monkeypatch.setattr(lint, "DIAGNOSTICS_TIMEOUT_SECONDS", 0.3)
    started = time.monotonic()
    note = checker(project).problems(project / "app.py", "x = 1\n")
    assert "took longer than" in note and time.monotonic() - started < 5
    time.sleep(1.5)
    assert not marker.exists()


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


def environment_dumping_program(folder, name, dump):
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / name
    script.write_text(f"#!/bin/sh\n{SYSTEM_PATH}\nenv >> '{dump}'\nexit 0\n")
    script.chmod(0o755)


def environment_in(dump):
    return [line for line in dump.read_text().splitlines() if "=" in line]


@pytest.mark.parametrize("confined", [False, True])
def test_go_and_gofmt_run_offline_with_the_local_toolchain(project, tmp_path, monkeypatch, confined):
    dump = tmp_path / "environment"
    environment_dumping_program(tmp_path / "bin", "gofmt", dump)
    environment_dumping_program(tmp_path / "bin", "go", dump)
    (project / "go.mod").write_text("module x\n")
    for name, value in HOSTILE_GO.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("KEPT_FROM_HOME", "yes")

    def confine(arguments):
        return arguments, {"PATH": os.environ["PATH"], "KEPT_FROM_SANDBOX": "yes", **HOSTILE_GO}

    options = {"confine": confine} if confined else {}
    checker(project, go_vet=True, **options).problems(project / "main.go", "package main\n")
    seen = environment_in(dump)
    for name, value in OFFLINE_GO.items():
        assert seen.count(f"{name}={value}") == 2
        assert not [line for line in seen if line.startswith(f"{name}=") and line != f"{name}={value}"]
    assert seen.count("KEPT_FROM_SANDBOX=yes" if confined else "KEPT_FROM_HOME=yes") == 2


class LoggedProxy(http.server.BaseHTTPRequestHandler):
    asked: list = []

    def do_GET(self):
        LoggedProxy.asked.append(self.path)
        self.send_response(404)
        self.end_headers()

    def log_message(self, *arguments):
        return


@pytest.fixture
def loopback_proxy(monkeypatch):
    LoggedProxy.asked = []
    server = http.server.HTTPServer(("127.0.0.1", 0), LoggedProxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GOPROXY", f"http://127.0.0.1:{server.server_address[1]}")
    yield LoggedProxy.asked
    server.shutdown()
    server.server_close()


@pytest.fixture
def real_go(project, tmp_path, monkeypatch, loopback_proxy):
    fake_program(tmp_path / "bin", "gofmt", "", 0)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "bin"), os.path.dirname(REAL_GO)]))
    for name, value in {"GOTOOLCHAIN": "auto", "GOFLAGS": "-mod=mod", "GOSUMDB": "off", "GOWORK": "",
                        "GOMODCACHE": str(tmp_path / "modules"), "GOCACHE": str(tmp_path / "build")}.items():
        monkeypatch.setenv(name, value)
    return loopback_proxy


@pytest.mark.skipif(REAL_GO is None, reason="needs go")
def test_go_vet_never_fetches_modules(project, real_go):
    (project / "go.mod").write_text("module example.com/m\n\ngo 1.24\n\nrequire example.com/dep v1.0.0\n")
    (project / "main.go").write_text('package main\n\nimport "example.com/dep"\n\nfunc main() { dep.X() }\n')
    note = checker(project, go_vet=True).problems(project / "main.go", "")
    assert real_go == []
    assert "module lookup disabled" not in note


@pytest.mark.skipif(REAL_GO is None, reason="needs go")
def test_go_vet_never_runs_another_toolchain(project, tmp_path, real_go):
    marker = tmp_path / "toolchain-ran"
    marking_program(tmp_path / "bin", "go1.99.0", marker)
    (project / "go.mod").write_text("module example.com/m\n\ngo 1.99.0\n")
    (project / "main.go").write_text("package main\n\nfunc main() {}\n")
    checker(project, go_vet=True).problems(project / "main.go", "")
    assert not marker.exists()
    assert real_go == []


def test_an_interrupted_checker_takes_its_children_with_it(project, tmp_path, monkeypatch):
    marker = tmp_path / "child-lived"
    folder = tmp_path / "bin"
    folder.mkdir()
    script = folder / "pyflakes"
    script.write_text(f"#!/bin/sh\n{SYSTEM_PATH}\n(sleep 1; touch '{marker}') &\nsleep 30\n")
    script.chmod(0o755)

    def interrupted(process, timeout=None):
        time.sleep(0.3)
        raise KeyboardInterrupt

    monkeypatch.setattr(lint.subprocess.Popen, "communicate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        checker(project).problems(project / "app.py", "x = 1\n")
    monkeypatch.undo()
    time.sleep(1.5)
    assert not marker.exists()
