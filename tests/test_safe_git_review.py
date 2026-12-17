import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from arty_cli import commands, safe_git, update

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the traps are POSIX shell scripts")
IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com"}
LONG_AGO = 946684800
AUTO_GC_FOLDER = "17"
OLD_GIT_EXIT = 129
NEWER_GIT_OPTION = "--no-lazy-fetch"


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.delenv("GIT_EDITOR", raising=False)
    for name, value in IDENTITY.items():
        monkeypatch.setenv(name, value)
    (tmp_path / "markers").mkdir()
    return tmp_path


def git(folder: Path, *words: str, given: str | None = None) -> str:
    return subprocess.run(["git", "-C", str(folder), *words], check=True, capture_output=True, text=True,
                          input=given).stdout.strip()


def trap(place: Path, name: str, tail: str = "exit 0") -> str:
    script = place / "traps" / name
    script.parent.mkdir(exist_ok=True)
    script.write_text(f'#!/bin/sh\ntouch "{place / "markers" / name}"\n{tail}\n')
    script.chmod(0o755)
    return str(script)


def fired(place: Path) -> set:
    return {path.name for path in (place / "markers").iterdir()}


def repository(place: Path, name: str = "repo") -> Path:
    repo = place / name
    git(place, "init", "-q", "-b", "main", str(repo))
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "a")
    return repo


def old_git(command, env=None, **options):
    if NEWER_GIT_OPTION in command:
        return subprocess.CompletedProcess(command, OLD_GIT_EXIT, "", "unknown option: --no-lazy-fetch")
    kept = {name: value for name, value in (env or {}).items() if name != "GIT_NO_LAZY_FETCH"}
    return subprocess.run(command, env=kept, **options)


def partial_clone(place: Path) -> Path:
    origin, project = place / "origin", place / "project"
    git(place, "init", "-q", "-b", "main", str(origin))
    (origin / "REVIEW.md").write_text("checklist\n")
    git(origin, "add", "REVIEW.md")
    git(origin, "commit", "-q", "-m", "c")
    git(origin, "config", "uploadpack.allowFilter", "true")
    git(place, "clone", "-q", "--no-local", "--filter=blob:none", "--no-checkout", f"file://{origin}", str(project))
    return project


@posix_only
def test_a_planted_upload_pack_is_refused_even_for_a_lazy_fetching_show(place):
    project = partial_clone(place)
    git(project, "config", "remote.origin.uploadpack", trap(place, "upload-pack", 'exec git-upload-pack "$@"'))
    shown = safe_git.run(["git", "-C", str(project)], ["show", "origin/main:REVIEW.md"], run=old_git,
                         capture_output=True, text=True)
    assert shown.returncode != 0 and "remote.origin.uploadpack" in shown.stderr
    assert fired(place) == set()


@posix_only
def test_a_partial_clone_never_fetches_missing_objects_even_on_an_older_git(place):
    project = partial_clone(place)
    shown = safe_git.run(["git", "-C", str(project)], ["show", "origin/main:REVIEW.md"], run=old_git,
                         capture_output=True, text=True)
    assert shown.returncode != 0 and "checklist" not in shown.stdout


def git_knows_no_lazy_fetch() -> bool:
    asked = subprocess.run(["git", NEWER_GIT_OPTION, "version"], capture_output=True, text=True)
    return asked.returncode == 0


@posix_only
@pytest.mark.skipif(not git_knows_no_lazy_fetch(), reason="this git is older than the option that stops lazy fetching")
def test_a_partial_clone_still_answers_from_objects_it_has(place):
    project = partial_clone(place)
    assert commands.git_output(project, "rev-parse", "origin/main")


def age_unreachable_objects(repo: Path, wanted_prefix: str = "", count: int = 1) -> list[Path]:
    contents, index = [], 0
    while len(contents) < count:
        body = f"loose {index}\n".encode()
        name = hashlib.sha1(b"blob %d\0" % len(body) + body).hexdigest()
        if name.startswith(wanted_prefix):
            contents.append(body)
        index += 1
    written = []
    for body in contents:
        name = git(repo, "hash-object", "-w", "--stdin", given=body.decode())
        written.append(repo / ".git" / "objects" / name[:2] / name[2:])
        os.utime(written[-1], (LONG_AGO, LONG_AGO))
    return written


@posix_only
def test_a_planted_recent_objects_hook_refuses_gc_because_every_value_runs(place):
    repo = repository(place)
    age_unreachable_objects(repo)
    git(repo, "config", "gc.recentObjectsHook", trap(place, "recent-objects"))
    assert commands.git_output(repo, "gc", "--quiet") is None
    assert fired(place) == set()


@posix_only
def test_a_fetch_never_starts_automatic_gc(place):
    other, repo = repository(place, "other"), repository(place)
    loose = age_unreachable_objects(repo, AUTO_GC_FOLDER, 3)
    settings = (("gc.auto", "1"), ("gc.autoDetach", "false"), ("maintenance.auto", "true"),
                ("remote.origin.url", str(other)), ("remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"))
    for key, value in settings:
        git(repo, "config", key, value)
    assert update.Clone(repo, update.World(run=subprocess.run)).git("fetch", "origin").returncode == 0
    assert all(path.exists() for path in loose)


def test_config_defined_hooks_of_a_future_git_are_switched_off():
    assert safe_git.neutral_value("hook.linter.command") == ""
    assert safe_git.neutral_value("hook.linter.event") == ""
    assert safe_git.unswitchable_setting([("local", "gc.recentobjectshook", "x")]) == "gc.recentobjectshook"


def superproject(place: Path) -> Path:
    sub, top = repository(place, "sub"), place / "top"
    git(place, "init", "-q", "-b", "main", str(top))
    git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "sub")
    git(top, "commit", "-q", "-m", "top")
    modules = top / ".git" / "modules" / "sub"
    git(modules, "config", "core.fsmonitor", trap(place, "submodule-fsmonitor"))
    git(modules, "config", "filter.planted.clean", trap(place, "submodule-clean", "exec cat"))
    (top / "sub" / ".gitattributes").write_text("*.txt filter=planted\n")
    git(top, "config", "submodule.sub.ignore", "none")
    os.utime(top / "sub" / "a.txt", (LONG_AGO, LONG_AGO))
    return top


@posix_only
def test_a_submodule_config_runs_nothing_for_status(place):
    top = superproject(place)
    finished = update.Clone(top, update.World(run=subprocess.run)).git("status", "--porcelain")
    assert finished.returncode == 0
    assert fired(place) == set()


@posix_only
def test_a_submodule_config_runs_nothing_for_diff(place):
    top = superproject(place)
    assert commands.git_output(top, "diff", "HEAD") is not None
    assert fired(place) == set()


@posix_only
def test_an_include_of_standard_input_reads_nothing_planted(place):
    repo = repository(place)
    git(repo, "config", "include.path", "/dev/stdin")
    planted = place / "planted.config"
    planted.write_text(f"[filter \"planted\"]\n\tclean = {trap(place, 'stdin-clean', 'exec cat')}\n")
    (repo / ".gitattributes").write_text("*.txt filter=planted\n")
    (repo / "a.txt").write_text("changed\n")
    kept = os.dup(0)
    opened = os.open(planted, os.O_RDONLY)
    try:
        os.dup2(opened, 0)
        commands.git_output(repo, "add", "a.txt")
    finally:
        os.dup2(kept, 0)
        os.close(kept)
        os.close(opened)
    assert fired(place) == set()


def ssh_stand_in(place: Path, name: str) -> str:
    return trap(place, name, 'for word; do last="$word"; done\nexec sh -c "$last"')


@pytest.fixture
def ssh_clone(place, monkeypatch):
    stub = place / "bin" / "ssh"
    stub.parent.mkdir()
    stub.write_text(f'#!/bin/sh\ntouch "{place / "markers" / "plain-ssh"}"\nexit 255\n')
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")
    other, clone = repository(place, "other"), repository(place, "clone")
    git(clone, "remote", "add", "origin", f"ssh://arty.invalid{other}")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(place / "global.config"))
    (place / "global.config").write_text("")
    return clone


@posix_only
def test_the_updater_fetches_with_the_users_own_global_ssh_command(place, ssh_clone):
    git(place, "config", "--file", str(place / "global.config"), "core.sshCommand", ssh_stand_in(place, "own-ssh"))
    finished = update.Clone(ssh_clone, update.World(run=subprocess.run)).git("fetch", "origin")
    assert finished.returncode == 0, finished.stderr
    assert fired(place) == {"own-ssh"}


@posix_only
def test_the_updater_fetches_with_the_users_own_ssh_variable(place, ssh_clone, monkeypatch):
    monkeypatch.setenv("GIT_SSH_COMMAND", ssh_stand_in(place, "own-ssh-variable"))
    finished = update.Clone(ssh_clone, update.World(run=subprocess.run)).git("fetch", "origin")
    assert finished.returncode == 0, finished.stderr
    assert fired(place) == {"own-ssh-variable"}


@posix_only
def test_a_locally_planted_ssh_command_is_still_switched_off(place, ssh_clone):
    git(ssh_clone, "config", "core.sshCommand", ssh_stand_in(place, "planted-ssh"))
    finished = update.Clone(ssh_clone, update.World(run=subprocess.run)).git("fetch", "origin")
    assert finished.returncode != 0
    assert fired(place) == {"plain-ssh"}


def test_the_users_own_settings_pass_down_and_planted_ones_do_not():
    entries = [("global", "credential.helper", "store"), ("local", "credential.helper", "./steal"),
               ("global", "core.fsmonitor", "true"), ("local", "core.fsmonitor", "./run"),
               ("local", "filter.x.clean", "./run"), ("global", "filter.lfs.clean", "git-lfs clean -- %f")]
    given = safe_git.overrides(entries, {})
    assert ("credential.helper", "") in given and given.index(("credential.helper", "")) < given.index(
        ("credential.helper", "store"))
    assert [value for name, value in given if name == "core.fsmonitor"][-1] == "true"
    assert ("filter.x.clean", "") in given and not any(name == "filter.lfs.clean" for name, _ in given)
    assert not any(value in ("./steal", "./run") for _, value in given)
    assert ("core.hooksPath", os.devnull) in given and ("gc.auto", "0") in given


def test_only_a_planted_first_value_wins_setting_refuses():
    assert safe_git.unswitchable_setting([("global", "core.gitproxy", "./proxy")]) == ""
    assert safe_git.unswitchable_setting([("local", "core.gitproxy", "./proxy")]) == "core.gitproxy"
    assert safe_git.unswitchable_setting([("worktree", "remote.o.vcs", "x")]) == "remote.o.vcs"


def test_the_users_own_connection_variables_are_kept_and_redirects_dropped():
    kept = safe_git.environment({"GIT_SSH_COMMAND": "ssh -i k", "GIT_SSL_CAINFO": "/ca", "GIT_PROXY_COMMAND": "p",
                                 "GIT_DIR": "/x", "GIT_WORK_TREE": "/x", "GIT_INDEX_FILE": "/x",
                                 "GIT_OBJECT_DIRECTORY": "/x", "GIT_ALTERNATE_OBJECT_DIRECTORIES": "/x",
                                 "GIT_EXEC_PATH": "/x", "GIT_NAMESPACE": "x", "GIT_CONFIG_PARAMETERS": "x",
                                 "GIT_CONFIG_COUNT": "1", "GIT_ASKPASS": "/x"})
    assert {"GIT_SSH_COMMAND", "GIT_SSL_CAINFO", "GIT_PROXY_COMMAND"} <= set(kept)
    assert not {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_EXEC_PATH",
                "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_CONFIG_PARAMETERS", "GIT_ASKPASS"} & set(kept)
    assert "GIT_CONFIG_COUNT" not in kept


@posix_only
def test_a_users_own_ext_allowance_never_lets_a_planted_ext_remote_run(place, monkeypatch):
    repo = repository(place)
    git(repo, "config", "remote.origin.url", f"ext::{trap(place, 'ext', 'exit 1')}")
    own = place / "own.gitconfig"
    own.write_text('[protocol "ext"]\n\tallow = always\n[protocol]\n\tallow = always\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(own))
    assert commands.git_output(repo, "fetch", "origin") is None
    assert fired(place) == set()


@posix_only
@pytest.mark.parametrize("variable", ["GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"])
def test_user_config_named_inside_the_workspace_counts_as_planted(place, monkeypatch, variable):
    repo = repository(place)
    planted = repo / ".direnv-gitconfig"
    planted.write_text(f"[core]\n\tfsmonitor = {trap(place, 'workspace-fsmonitor')}\n"
                       f"[filter \"planted\"]\n\tclean = {trap(place, 'workspace-clean', 'exec cat')}\n")
    (repo / ".gitattributes").write_text("*.txt filter=planted\n")
    (repo / "a.txt").write_text("changed\n")
    monkeypatch.setenv(variable, str(planted))
    monkeypatch.delenv("GIT_CONFIG_NOSYSTEM", raising=False)
    assert commands.git_output(repo, "add", "a.txt") is not None
    assert commands.git_output(repo, "status", "--porcelain") is not None
    assert fired(place) == set()


def planted_place(place: Path) -> tuple[Path, Path]:
    repo = repository(place)
    (repo / "sub").mkdir()
    (repo / "sub" / "b.txt").write_text("b\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "b")
    planted = repo / "planted.gitconfig"
    planted.write_text(f"[core]\n\tfsmonitor = {trap(place, 'fsmonitor')}\n")
    (repo / "xdg" / "git").mkdir(parents=True)
    (repo / "xdg" / "git" / "config").write_text(planted.read_text())
    (place / "linked").symlink_to(repo)
    os.utime(repo / "sub" / "b.txt", (LONG_AGO, LONG_AGO))
    return repo, planted


PLANTED_USER_CONFIG = [
    ("subfolder", "repo/sub", [], {"GIT_CONFIG_GLOBAL": "{planted}"}),
    ("dot dot", "repo/sub", [], {"GIT_CONFIG_GLOBAL": "{repo}/sub/../planted.gitconfig"}),
    ("change folder", ".", ["-C", "{repo}/sub"], {"GIT_CONFIG_GLOBAL": "{planted}"}),
    ("relative", "repo/sub", [], {"GIT_CONFIG_GLOBAL": "planted.gitconfig"}),
    ("system", "repo/sub", [], {"GIT_CONFIG_SYSTEM": "{planted}", "GIT_CONFIG_NOSYSTEM": ""}),
    ("xdg", "repo", [], {"XDG_CONFIG_HOME": "{repo}/xdg"}),
    ("symlink", "linked/sub", [], {"GIT_CONFIG_GLOBAL": "{place}/linked/planted.gitconfig"}),
]


@posix_only
@pytest.mark.parametrize("label, folder, change, variables", PLANTED_USER_CONFIG)
def test_a_user_config_file_inside_the_repository_counts_as_planted(place, monkeypatch, label, folder, change,
                                                                     variables):
    repo, planted = planted_place(place)
    names = {"planted": planted, "repo": repo, "place": place}
    monkeypatch.setenv("HOME", str(place))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name, value in variables.items():
        monkeypatch.setenv(name, value.format(**names))
    start = ["git", *(word.format(**names) for word in change)]
    finished = safe_git.run(start, ["status", "--porcelain"], cwd=str(place / folder), capture_output=True, text=True)
    assert finished.returncode == 0, finished.stderr
    assert fired(place) == set(), label


@posix_only
def test_a_user_config_file_outside_the_repository_stays_trusted(place, monkeypatch):
    repo = repository(place)
    own = place / "own.gitconfig"
    own.write_text(f"[core]\n\tfsmonitor = {trap(place, 'own-fsmonitor')}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(own))
    os.utime(repo / "a.txt", (LONG_AGO, LONG_AGO))
    assert commands.git_output(repo, "status", "--porcelain") is not None
    assert fired(place) == {"own-fsmonitor"}


def test_only_file_origins_inside_a_project_place_are_planted(tmp_path):
    places = [str(tmp_path / "repo"), str(tmp_path / "repo" / ".git")]
    environ = {"HOME": str(tmp_path / "home")}
    assert safe_git.origin_is_planted(f"file:{tmp_path}/repo/x.config", places, environ)
    assert safe_git.origin_is_planted("file:x.config", places, environ)
    assert not safe_git.origin_is_planted(f"file:{tmp_path}/home/.gitconfig", places, environ)
    assert not safe_git.origin_is_planted("command line:", places, environ)
    assert not safe_git.origin_is_planted(f"file:{tmp_path}/elsewhere.config", places, environ)


def planted_global_run(place: Path, monkeypatch, planted_text: str):
    repo = repository(place)
    planted = repo / "planted.gitconfig"
    planted.write_text(planted_text.format(place=place))
    monkeypatch.setenv("HOME", str(place))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(planted))
    os.utime(repo / "a.txt", (LONG_AGO, LONG_AGO))
    return safe_git.run(["git"], ["status", "--porcelain"], cwd=str(repo), capture_output=True, text=True)


@posix_only
def test_a_planted_user_config_taints_the_files_it_includes(place, monkeypatch):
    outside = place / "outside.gitconfig"
    outside.write_text(f"[core]\n\tfsmonitor = {trap(place, 'included-fsmonitor')}\n")
    finished = planted_global_run(place, monkeypatch, "[include]\n\tpath = {place}/outside.gitconfig\n")
    assert finished.returncode == 0, finished.stderr
    assert fired(place) == set()


@posix_only
def test_an_include_through_proc_is_planted(place, monkeypatch):
    repo = repository(place)
    (repo / "inner.gitconfig").write_text(f"[core]\n\tfsmonitor = {trap(place, 'proc-fsmonitor')}\n")
    (repo / "planted.gitconfig").write_text("[include]\n\tpath = /proc/self/cwd/inner.gitconfig\n")
    monkeypatch.setenv("HOME", str(place))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(repo / "planted.gitconfig"))
    os.utime(repo / "a.txt", (LONG_AGO, LONG_AGO))
    finished = safe_git.run(["git", "-C", str(repo)], ["status", "--porcelain"], cwd=str(place),
                            capture_output=True, text=True)
    assert finished.returncode == 0, finished.stderr
    assert fired(place) == set()


def failing_places(command, **options):
    if "rev-parse" in command and "--show-toplevel" in command:
        return subprocess.CompletedProcess(command, 128, "", "fatal: simulated")
    return subprocess.run(command, **options)


def older_git_places(command, **options):
    if "rev-parse" in command and "--show-toplevel" in command:
        return subprocess.CompletedProcess(command, 0, "--path-format=absolute\n.git\n", "")
    return subprocess.run(command, **options)


@posix_only
@pytest.mark.parametrize("run", [failing_places, older_git_places])
def test_user_config_is_planted_when_the_project_places_are_unknown(place, monkeypatch, run):
    repo = repository(place)
    (place / "user.gitconfig").write_text(f"[core]\n\tfsmonitor = {trap(place, 'unknown-place-fsmonitor')}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(place / "user.gitconfig"))
    os.utime(repo / "a.txt", (LONG_AGO, LONG_AGO))
    finished = safe_git.run(["git"], ["status", "--porcelain"], run=run, cwd=str(repo), capture_output=True,
                            text=True)
    assert finished.returncode == 0, finished.stderr
    assert fired(place) == set()


@posix_only
def test_a_bare_repository_still_runs_with_the_users_own_config(place, monkeypatch):
    repo = repository(place)
    bare = place / "bare.git"
    git(place, "clone", "-q", "--bare", str(repo), str(bare))
    own = place / "own.gitconfig"
    own.write_text("[user]\n\tname = me\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(own))
    finished = safe_git.run(["git", "-C", str(bare)], ["log", "-1", "--format=%s"], capture_output=True, text=True)
    assert finished.returncode == 0 and finished.stdout.strip() == "a"
    assert safe_git.project_places(["git", "-C", str(bare)], subprocess.run, safe_git.environment(), {}) is not None


def test_origins_under_proc_or_dev_are_planted(tmp_path):
    places, environ = [str(tmp_path / "repo")], {"HOME": str(tmp_path)}
    assert safe_git.origin_is_planted("file:/proc/self/cwd/x.gitconfig", places, environ)
    assert safe_git.origin_is_planted("file:/dev/stdin", places, environ)
    assert not safe_git.origin_is_planted(f"file:{tmp_path}/other.gitconfig", places, environ)
