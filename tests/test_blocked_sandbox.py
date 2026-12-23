import errno
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from arty_cli import admin, cli, mcp_sign_in, memory, own_files, permissions, sandbox, screen, settings, sign_ins, tools

pytestmark = [pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                                 reason="needs files this account cannot open"),
              pytest.mark.usefixtures("pathlib_checks")]
needs_bwrap = pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("bwrap"),
                                 reason="the sandbox needs bubblewrap on Linux")
RULE = '{"permissions": {"deny": ["bash(rm *)"]}}'


def made(path, text="x\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture
def place(tmp_path, monkeypatch):
    home, project = tmp_path / "home", tmp_path / "home" / "project"
    made(project / ".git" / "HEAD", "ref: refs/heads/main\n")
    made(project / ".git" / "config", "[core]\n")
    made(project / ".git" / "hooks" / "pre-commit.sample")
    made(project / ".git" / "objects" / "info" / "packs")
    made(project / ".git" / "modules" / "sub" / "HEAD", "ref: refs/heads/main\n")
    made(project / ".git" / "modules" / "sub" / "config", "[core]\n")
    made(home / ".ssh" / "authorized_keys", "first\n")
    for name, value in (("HOME", home), ("XDG_CONFIG_HOME", home / ".config"),
                        ("XDG_STATE_HOME", home / ".local" / "state"), ("XDG_CACHE_HOME", home / ".cache")):
        monkeypatch.setenv(name, str(value))
    monkeypatch.delenv("XAUTHORITY", raising=False)
    monkeypatch.setattr(admin, "temporary_folders", lambda: [])
    yield SimpleNamespace(home=home, project=project)
    subprocess.run(["chmod", "-R", "u+rwX", str(tmp_path)], check=False)


def auto_box(place, mode=sandbox.OFF):
    return sandbox.Sandbox(place.project, sandbox.Choice(mode, False), home=place.home)


def confined(place, box, command):
    process = box.start(command, confined=True, cwd=place.project, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True)
    assert process is not None, box.auto_problem()
    said, _ = process.communicate(timeout=60)
    return process.returncode, said


def loop(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(path, ignore_errors=True)
    path.symlink_to(path.name)


def very_deep(folder):
    before = os.getcwd()
    os.chdir(folder)
    try:
        for _ in range(25):
            os.mkdir("d" * 200)
            os.chdir("d" * 200)
        os.makedirs(".git/hooks")
    finally:
        os.chdir(before)


TAMPERINGS = {
    "git-locked": lambda place: (place.project / ".git").chmod(0),
    "git-no-entry": lambda place: (place.project / ".git").chmod(0o600),
    "git-info-locked": lambda place: (place.project / ".git" / "objects" / "info").chmod(0),
    "modules-locked": lambda place: (place.project / ".git" / "modules").chmod(0),
    "module-no-entry": lambda place: (place.project / ".git" / "modules" / "sub").chmod(0o600),
    "arty-locked": lambda place: made(place.project / ".arty" / "settings.json", "{}").parent.chmod(0),
    "ssh-locked": lambda place: (place.home / ".ssh").chmod(0),
    "startup-file-mentions-a-locked-place": lambda place: (
        made(place.home / ".bashrc", f"source {place.home}/shut/a.sh\n"),
        made(place.home / "shut" / "a.sh").parent.chmod(0)),
    "startup-file-mentions-a-very-long-name": lambda place: made(
        place.home / ".bashrc", f"source {place.home}/{'n' * 400}/a.sh\n"),
    "name-with-a-newline": lambda place: made(place.project / "two\nlines" / ".git" / "HEAD"),
    "very-long-paths": lambda place: very_deep(place.project),
    "link-loop-in-git": lambda place: loop(place.project / ".git" / "objects" / "info"),
    "fifo-for-common-folder": lambda place: os.mkfifo(place.project / ".git" / "commondir"),
    "fifo-for-inner-config": lambda place: (
        (place.project / ".git" / "modules" / "sub" / "config").unlink(),
        os.mkfifo(place.project / ".git" / "modules" / "sub" / "config")),
}


@needs_bwrap
@pytest.mark.parametrize("tampering", TAMPERINGS)
def test_what_a_command_can_leave_behind_does_not_take_the_sandbox_away(place, tampering):
    TAMPERINGS[tampering](place)
    box = auto_box(place)
    assert box.auto_problem() == ""
    code, said = confined(place, box, f"chmod u+rwx {place.home}/.ssh; echo more >> {place.home}/.ssh/authorized_keys")
    assert code != 0, said
    (place.home / ".ssh").chmod(0o700)
    assert (place.home / ".ssh" / "authorized_keys").read_text() == "first\n"


@needs_bwrap
@pytest.mark.parametrize("folder, bits, planted", [
    (".git", 0, ".git/hooks/post-commit"),
    (".git/objects/info", 0, ".git/objects/info/alternates"),
    (".git/modules", 0, ".git/modules/sub/hooks/post-commit"),
    (".git/modules", 0o300, ".git/modules/sub/config"),
    (".git/modules/sub", 0o600, ".git/modules/sub/hooks/post-commit"),
    (".git/modules/sub", 0o300, ".git/modules/sub/config"),
])
def test_a_git_folder_that_cannot_be_looked_into_is_protected_as_a_whole(place, folder, bits, planted):
    (place.project / folder).chmod(bits)
    box = auto_box(place)
    opening = "chmod u+rwx .git .git/objects/info .git/modules .git/modules/sub 2>/dev/null"
    code, said = confined(place, box, f"{opening}; mkdir -p $(dirname {planted}); echo planted > {planted}")
    assert code != 0, said
    subprocess.run(["chmod", "-R", "u+rwX", str(place.project)], check=True)
    assert not (place.project / planted).exists() or "planted" not in (place.project / planted).read_text()


@needs_bwrap
@pytest.mark.skipif(not os.path.isdir("/root") or os.access("/root", os.R_OK), reason="needs a root-only folder")
def test_a_display_cookie_in_a_folder_of_another_account_is_left_out(place, monkeypatch):
    monkeypatch.setenv("XAUTHORITY", "/root/.Xauthority")
    made(place.home / ".bashrc", "source /root/env.sh\n")
    assert auto_box(place).auto_problem() == ""


@needs_bwrap
def test_an_everyday_project_with_a_locked_folder_keeps_working(place):
    made(place.project / "data" / "inner" / "file").parent.parent.chmod(0)
    made(place.home / "old" / "file").parent.chmod(0)
    box = auto_box(place)
    assert box.auto_problem() == ""
    assert confined(place, box, "echo fine > made.txt")[0] == 0
    manual = auto_box(place, sandbox.ON)
    assert manual.active
    assert subprocess.run(manual.wrapped("echo fine > made.txt"), capture_output=True).returncode == 0


@needs_bwrap
def test_a_locked_git_folder_does_not_stop_the_sandbox_that_is_switched_on(place):
    (place.project / ".git").chmod(0)
    assert auto_box(place, sandbox.ON).active


@needs_bwrap
def test_a_sandbox_that_cannot_be_built_is_told_in_a_plain_sentence(place, monkeypatch):
    box = auto_box(place, sandbox.ON)

    def refusing(*arguments, **options):
        raise PermissionError(errno.EACCES, "Permission denied", "/some/place")

    monkeypatch.setattr(sandbox, "linux_arguments", refusing)
    with pytest.raises(tools.ToolError, match="couldn't be set up.*/some/place"):
        box.wrapped("true")
    assert "/some/place" in auto_box(place, sandbox.ON).problem


def breaking_the_start(monkeypatch, missing):
    for name in ("auto_arguments", "linux_arguments"):
        real = getattr(sandbox, name)

        def with_a_missing_place(*arguments, real=real, **options):
            built = real(*arguments, **options)
            return [built[0], "--ro-bind", str(missing), str(missing), *built[1:]]

        monkeypatch.setattr(sandbox, name, with_a_missing_place)


def gate_over(place, box, mode, answer=permissions.NO):
    workspace = tools.Workspace(place.project)
    workspace.sandbox = box
    asked = []

    def ask(question, preview="", scope=""):
        asked.append((question, scope))
        return answer

    return permissions.Gate(workspace, ask, mode=mode), asked


COMMAND = {"command": "make all"}


@needs_bwrap
def test_a_blocked_sandbox_is_named_with_the_place_and_the_remedy(place, monkeypatch):
    breaking_the_start(monkeypatch, place.home / "gone")
    problem = auto_box(place).auto_problem()
    assert isinstance(problem, sandbox.Blocked)
    assert f"{place.home}/gone stops it" in problem and "start ArtyCode again" in problem
    said, troubled = auto_box(place).auto_status()
    assert troubled and "each command is asked first" in said and "nothing asks" not in said


@needs_bwrap
@pytest.mark.parametrize("answer, allowed", [(permissions.NO, False), (permissions.YES, True)])
def test_auto_mode_asks_for_each_command_while_the_sandbox_is_blocked(place, monkeypatch, answer, allowed):
    breaking_the_start(monkeypatch, place.home / "gone")
    gate, asked = gate_over(place, auto_box(place), permissions.AUTO, answer)
    for _ in range(2):
        assert (gate.check("run_command", COMMAND) is None) is allowed
    assert len(asked) == 2 and asked[0][1] == permissions.ASK_EACH_TIME
    assert "without the sandbox: make all" in asked[0][0] and "/gone" in asked[0][0]


@needs_bwrap
def test_a_blocked_sandbox_refuses_commands_when_nobody_can_answer(place, monkeypatch):
    breaking_the_start(monkeypatch, place.home / "gone")
    monkeypatch.setattr(screen, "is_interactive", lambda: False)
    workspace = tools.Workspace(place.project)
    workspace.sandbox = auto_box(place)
    out = io.StringIO()
    gate = permissions.Gate(workspace, cli.Terminal(io.StringIO(), out).ask, mode=permissions.AUTO)
    assert gate.check("run_command", COMMAND)


@needs_bwrap
def test_a_blocked_sandbox_still_leaves_places_that_run_later_alone(place, monkeypatch):
    breaking_the_start(monkeypatch, place.home / "gone")
    monkeypatch.setattr(Path, "home", lambda: place.home)
    gate, _ = gate_over(place, auto_box(place), permissions.AUTO)
    assert gate.check("write_file", {"path": str(place.home / ".ssh" / "authorized_keys"), "content": "x"})


@needs_bwrap
def test_a_helper_of_an_auto_session_runs_nothing_while_the_sandbox_is_blocked(place, monkeypatch):
    breaking_the_start(monkeypatch, place.home / "gone")
    gate, asked = gate_over(place, auto_box(place), permissions.DEFAULT, permissions.YES)
    gate.auto_parented = True
    assert gate.check("run_command", COMMAND) and not asked


@needs_bwrap
@pytest.mark.parametrize("switched, asks", [(sandbox.ON, 1), (sandbox.OFF, 0)])
def test_allow_all_asks_only_when_the_sandbox_that_was_wanted_is_blocked(place, monkeypatch, switched, asks):
    breaking_the_start(monkeypatch, place.home / "gone")
    gate, asked = gate_over(place, auto_box(place, switched), permissions.ALLOW_ALL, permissions.YES)
    assert gate.check("run_command", COMMAND) is None
    assert len(asked) == asks


def test_a_computer_without_a_working_sandbox_is_not_called_blocked(place, monkeypatch):
    monkeypatch.setattr(sandbox, "probe_problem", lambda arguments: "bwrap failed: no user namespaces")
    problem = sandbox.start_problem("bwrap", lambda: ["bwrap"])
    assert problem and not isinstance(problem, sandbox.Blocked)


@needs_bwrap
def test_a_link_to_artycodes_files_planted_in_the_project_counts_as_blocked(place, monkeypatch):
    (place.project / ".arty").symlink_to(place.home / "elsewhere")
    made(place.home / "elsewhere" / "settings.json", "{}")
    assert isinstance(auto_box(place).auto_problem(), sandbox.Blocked)


@needs_bwrap
def test_more_places_than_bubblewrap_takes_blocks_the_sandbox_with_a_remedy(place):
    for number in range(1600):
        made(place.project / "many" / str(number) / ".git" / "HEAD", "ref: x\n")
        made(place.project / "many" / str(number) / ".git" / "config", "[core]\n")
        (place.project / "many" / str(number) / ".git" / "hooks").mkdir()
    problem = auto_box(place).auto_problem()
    assert isinstance(problem, sandbox.Blocked) and "too many places" in problem


FAULTS = {
    "input-output": OSError(errno.EIO, "Input/output error"),
    "stale-handle": OSError(errno.ESTALE, "Stale file handle"),
    "dead-mount": OSError(errno.ENOTCONN, "Transport endpoint is not connected"),
    "name-too-long": OSError(errno.ENAMETOOLONG, "File name too long"),
    "nul": ValueError("embedded null byte"),
}


def failing_for(monkeypatch, path, fault):
    real_stat, real_open = os.stat, io.open

    def stat_that_fails(asked, *arguments, **options):
        if str(asked) == str(path):
            raise fault
        return real_stat(asked, *arguments, **options)

    def open_that_fails(asked, *arguments, **options):
        if str(asked) == str(path):
            raise fault
        return real_open(asked, *arguments, **options)

    monkeypatch.setattr(os, "stat", stat_that_fails)
    monkeypatch.setattr(io, "open", open_that_fails)


@pytest.mark.parametrize("fault", FAULTS)
def test_a_place_that_cannot_be_looked_at_is_not_missing(tmp_path, monkeypatch, fault):
    path = made(tmp_path / "file")
    failing_for(monkeypatch, path, FAULTS[fault])
    for check in (own_files.is_file, own_files.is_there):
        with pytest.raises(PermissionError):
            check(path)
    assert own_files.is_locked(path)


@pytest.mark.parametrize("fault", FAULTS)
def test_deny_rules_behind_a_fault_make_every_action_ask(tmp_path, monkeypatch, fault):
    path = made(tmp_path / "project" / permissions.PROJECT_SETTINGS, RULE)
    failing_for(monkeypatch, path, FAULTS[fault])
    rules, said = permissions.load_rules(tmp_path / "personal", SimpleNamespace(root=tmp_path / "project"), True)
    assert rules.unread and said


@pytest.mark.parametrize("fault", FAULTS)
def test_saved_servers_and_sign_ins_behind_a_fault_are_not_overwritten(tmp_path, monkeypatch, fault):
    settings_file = made(mcp_sign_in.personal_settings_path(tmp_path), "{}")
    failing_for(monkeypatch, settings_file, FAULTS[fault])
    with pytest.raises(mcp_sign_in.SignInStopped):
        mcp_sign_in.personal_table(tmp_path)
    sign_in_file = made(tmp_path / sign_ins.SIGN_INS_FILE, "{}")
    failing_for(monkeypatch, sign_in_file, FAULTS[fault])
    with pytest.raises(sign_ins.SignInError):
        sign_ins.Store(tmp_path).table()


@pytest.mark.parametrize("marker", [memory.VIRTUALENV_MARKER, memory.OWN_REPOSITORY_MARKER])
def test_a_virtual_environment_and_a_repository_of_its_own_are_each_skipped(tmp_path, marker):
    made(tmp_path / "sub" / marker)
    made(tmp_path / "plain" / "file")
    assert memory.is_skipped_folder(tmp_path, tmp_path / "sub")
    assert not memory.is_skipped_folder(tmp_path, tmp_path / "plain")


@pytest.mark.parametrize("fault, kind", [(PermissionError(errno.EACCES, "Permission denied"), own_files.Locked),
                                         (OSError(errno.EIO, "Input/output error"), own_files.Unreadable)])
def test_a_project_file_that_fails_while_being_read_says_which_way(tmp_path, monkeypatch, fault, kind):
    path = made(tmp_path / "ARTY.md")
    real = os.fdopen

    class FailingToRead:
        def __init__(self, descriptor, mode):
            self.handle = real(descriptor, mode)

        def __enter__(self):
            return self

        def __exit__(self, *ignored):
            self.handle.close()

        def fileno(self):
            return self.handle.fileno()

        def read(self):
            raise fault

    monkeypatch.setattr(os, "fdopen", FailingToRead)
    with pytest.raises(kind) as raised:
        own_files.read(tmp_path, path)
    assert type(raised.value) is kind


def test_locked_project_rules_are_reported_even_when_the_folder_is_not_trusted(tmp_path):
    path = made(tmp_path / "project" / permissions.PROJECT_SETTINGS, RULE)
    path.chmod(0)
    try:
        rules, said = permissions.load_rules(tmp_path / "personal", SimpleNamespace(root=tmp_path / "project"), False)
    finally:
        path.chmod(0o600)
    assert rules.unread and str(path) in said[0]


def test_saved_settings_that_are_not_there_are_empty(tmp_path):
    assert permissions.saved_settings(tmp_path / "absent.json") == {}
    assert permissions.saved_settings(tmp_path) == {}


def test_only_the_parts_of_a_worktree_that_exist_are_guarded(tmp_path):
    common, own = tmp_path / "common", tmp_path / "common" / "worktrees" / "one"
    made(own / "config")
    mounts = sandbox.worktree_git_mounts(sandbox.LinkedGit(tmp_path / "top", common, own))
    assert (own / "config", sandbox.READ_ONLY_BIND) in mounts
    assert own / "hooks" not in [mounted for mounted, _kind in mounts]


def test_the_home_folder_and_missing_places_are_never_places_that_run_later(tmp_path, monkeypatch):
    home, project = tmp_path / "home", tmp_path / "home" / "work" / "project"
    project.mkdir(parents=True)
    made(home / "kept.sh")
    monkeypatch.setattr(admin, "path_link_holders",
                        lambda environ: [home, home / "work", home / "absent", home / "kept.sh"])
    found = sandbox.later_running_places(project, home, {})
    assert home / "kept.sh" in found
    assert not {home, home / "work", home / "absent"} & set(found)
