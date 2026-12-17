import os
import subprocess
import sys
from pathlib import Path

import pytest

from arty_cli import checks, commands, pullrequests, review, safe_git, tools, update, worktrees

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the traps are POSIX shell scripts")
IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid"}
HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "post-checkout", "post-merge",
         "pre-push", "pre-rebase", "post-rewrite", "reference-transaction", "post-index-change", "pre-auto-gc",
         "push-to-checkout", "fsmonitor-watchman")
FILTER_TRAPS = ("clean", "smudge", "process", "textconv", "sub-clean", "sub-smudge")
PLAIN_FIRES = {"fsmonitor", "sub-clean", "diff-external"}
LATER_SECONDS = 5


def git(folder: Path, *words: str) -> str:
    return subprocess.run(["git", "-C", str(folder), *words], check=True, capture_output=True,
                          text=True).stdout


def trap(folder: Path, markers: Path, name: str) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / name
    tail = "exec cat\n" if name in FILTER_TRAPS else "exit 0\n"
    script.write_text(f'#!/bin/sh\ntouch "{markers / name}"\n{tail}')
    script.chmod(0o755)
    return str(script)


def plant_hooks(folder: Path, markers: Path, prefix: str) -> None:
    for hook in HOOKS:
        script = folder / hook
        folder.mkdir(parents=True, exist_ok=True)
        script.write_text(f'#!/bin/sh\ntouch "{markers / (prefix + hook)}"\nexit 0\n')
        script.chmod(0o755)


def plant_project_settings(repo: Path, traps: Path, markers: Path, hooks: Path) -> None:
    settings = {
        "core.hooksPath": str(hooks),
        "core.fsmonitor": trap(traps, markers, "fsmonitor"),
        "core.pager": trap(traps, markers, "core-pager"),
        "pager.log": trap(traps, markers, "log-pager"),
        "core.sshCommand": trap(traps, markers, "ssh"),
        "core.askPass": trap(traps, markers, "askpass"),
        "core.editor": trap(traps, markers, "editor"),
        "sequence.editor": trap(traps, markers, "sequence-editor"),
        "core.alternateRefsCommand": trap(traps, markers, "alternate-refs"),
        "diff.external": trap(traps, markers, "diff-external"),
        "diff.evil.textconv": trap(traps, markers, "textconv"),
        "diff.evil.command": trap(traps, markers, "diff-command"),
        "filter.evil.clean": trap(traps, markers, "clean"),
        "filter.evil.smudge": trap(traps, markers, "smudge"),
        "filter.proc.process": trap(traps, markers, "process"),
        "filter.proc.required": "true",
        "merge.evil.driver": trap(traps, markers, "merge-driver"),
        "credential.helper": trap(traps, markers, "credential"),
        "gpg.program": trap(traps, markers, "gpg"),
        "commit.gpgSign": "true",
        "log.showSignature": "true",
        "interactive.diffFilter": trap(traps, markers, "diff-filter"),
        "tar.tgz.command": trap(traps, markers, "tar"),
    }
    for key, value in settings.items():
        git(repo, "config", key, value)


def plant_submodule_settings(repo: Path, traps: Path, markers: Path) -> None:
    config = repo / ".git" / "modules" / "sub" / "config"
    for key, value in {"filter.subevil.clean": trap(traps, markers, "sub-clean"),
                       "filter.subevil.smudge": trap(traps, markers, "sub-smudge"),
                       "core.fsmonitor": trap(traps, markers, "sub-fsmonitor")}.items():
        subprocess.run(["git", "config", "--file", str(config), key, value], check=True, capture_output=True)
    plant_hooks(repo / ".git" / "modules" / "sub" / "hooks", markers, "sub-hook-")


def touch_later(path: Path) -> None:
    found = path.stat()
    os.utime(path, ns=(found.st_atime_ns, found.st_mtime_ns + LATER_SECONDS * 1_000_000_000))


def make_dirty(repo: Path) -> None:
    (repo / "a.txt").write_text("one\ntwo\nthree\nfour\n")
    (repo / "sub" / "f.txt").write_text("y\n")
    touch_later(repo / "sub" / "f.txt")


@pytest.fixture
def plain_identity(monkeypatch):
    monkeypatch.delenv("GIT_EDITOR", raising=False)
    for name, value in IDENTITY.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def hostile(tmp_path, plain_identity, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    repo, source, traps, markers = (tmp_path / name for name in ("project", "source", "traps", "markers"))
    markers.mkdir()
    git(tmp_path, "init", "-q", "-b", "main", str(source))
    (source / ".gitattributes").write_text("*.txt filter=subevil\n")
    (source / "f.txt").write_text("x\n")
    git(source, "add", "-A")
    git(source, "commit", "-q", "-m", "sub")
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    (repo / ".gitattributes").write_text("*.txt filter=evil diff=evil merge=evil\n*.dat filter=proc\n")
    (repo / "a.txt").write_text("one\ntwo\nthree\n")
    (repo / "b.dat").write_text("data\n")
    git(repo, "add", "-A")
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "sub")
    git(repo, "commit", "-q", "-m", "first")
    plant_hooks(repo / ".git" / "hooks", markers, "hook-")
    plant_hooks(tmp_path / "hooks", markers, "hooks-path-")
    plant_project_settings(repo, traps, markers, tmp_path / "hooks")
    plant_submodule_settings(repo, traps, markers)
    make_dirty(repo)
    return repo, markers


def fired(markers: Path) -> set:
    return {path.name for path in markers.iterdir()}


@posix_only
def test_the_hostile_project_runs_its_traps_under_plain_git(hostile):
    repo, markers = hostile
    for words in (("status", "--porcelain"), ("diff",)):
        subprocess.run(["git", "-c", "filter.proc.required=false", *words], cwd=repo, capture_output=True,
                       stdin=subprocess.DEVNULL)
    assert PLAIN_FIRES <= fired(markers)


@posix_only
def test_change_checks_run_nothing_the_project_or_its_submodule_planted(hostile):
    repo, markers = hostile
    before, found = checks.workspace_snapshot(repo, True)
    (repo / "a.txt").write_text("one\ntwo\nthree\nfive\n")
    after, listing = checks.workspace_snapshot(repo, True, before=False)
    assert before is not None and after is not None
    assert checks.content_changed(repo, found, listing)
    assert checks.workspace_snapshot(repo, False)[0][0] == "git"
    assert fired(markers) == set()


@posix_only
def test_dirty_listing_with_a_leading_git_option_runs_no_planted_program(hostile):
    repo, markers = hostile
    listed = checks.git_output(repo, checks.GIT_DIRTY_WORDS)
    assert listed is not None and b"a.txt" in listed
    assert commands.git_output(repo, "--no-optional-locks", "diff") is not None
    assert fired(markers) == set()


@posix_only
def test_reading_commands_run_nothing_the_project_planted(hostile):
    repo, markers = hostile
    for words in (("status", "--porcelain"), ("diff",), ("diff", "HEAD"), ("log", "-p", "-1"), ("show", "HEAD"),
                  ("blame", "a.txt"), ("ls-files", "-z", "-s"), ("check-ignore", "-v", "a.txt"),
                  ("diff-index", "HEAD"), ("diff-files",), ("archive", "--format=tgz", "HEAD")):
        commands.git_output(repo, *words)
    assert fired(markers) == set()


@posix_only
def test_a_task_worktree_is_made_and_removed_without_running_planted_programs(hostile):
    repo, markers = hostile
    made = worktrees.create(repo, "planted")
    assert (made.path / "a.txt").read_text() == "one\ntwo\nthree\n"
    assert worktrees.changes_in(made) == []
    worktrees.remove(repo, made, repo)
    assert fired(markers) == set()


@posix_only
def test_an_own_repository_commit_runs_no_planted_hook_filter_or_signer(hostile):
    repo, markers = hostile
    said = pullrequests.committed_own_work(tools.Workspace(repo), lambda *asked: "", {"title": "Change a"})
    assert fired(markers) == set()
    assert said.startswith("Committed 1 file(s) on main")
    assert git(repo, "cat-file", "commit", "HEAD").rstrip().endswith("Change a")


@posix_only
def test_a_copy_session_is_made_reviewed_applied_and_dropped_without_planted_programs(hostile):
    repo, markers = hostile
    job, _said = review.opened(repo)
    (job.copy / "new.txt").write_text("new\n")
    found = review.reviewed(job)
    review.applied(job, found)
    review.dropped(job)
    assert (repo / "new.txt").read_text() == "new\n"
    assert fired(markers) == set()


@posix_only
def test_the_updater_reads_its_clone_without_running_planted_programs(hostile):
    repo, markers = hostile
    clone = update.Clone(repo, update.World(run=subprocess.run))
    assert "a.txt" in clone.answer("status", "--porcelain")
    assert fired(markers) == set()


def test_added_words_follow_leading_git_options():
    assert safe_git.without_programs(["--no-optional-locks", "diff", "--name-only"]) == [
        "--no-optional-locks", "diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all", "--name-only"]
    assert safe_git.without_programs(["--literal-pathspecs", "reset", "-q"]) == [
        "--literal-pathspecs", "reset", "--no-recurse-submodules", "-q"]
    assert safe_git.without_programs(["-c", "a.b=c", "--git-dir", "x", "status"]) == [
        "-c", "a.b=c", "--git-dir", "x", "status", "--ignore-submodules=all"]
    assert safe_git.without_programs(["--no-optional-locks"]) == ["--no-optional-locks"]
    assert safe_git.without_programs([]) == []


def test_plumbing_diffs_of_the_work_tree_never_look_inside_submodules():
    assert safe_git.without_programs(["diff-index", "HEAD"]) == ["diff-index", "--ignore-submodules=all", "HEAD"]
    assert safe_git.without_programs(["diff-files"]) == ["diff-files", "--ignore-submodules=all"]


def test_a_refusal_names_the_subcommand_after_leading_options():
    def listing(arguments, **options):
        return subprocess.CompletedProcess(arguments, 0, "local\0file:.git/config\0core.gitproxy\n./x\0", "")
    refused = safe_git.run(["git"], ["--literal-pathspecs", "add", "a"], run=listing, environ={})
    assert refused.returncode == 1 and "git add:" in refused.stderr


@pytest.mark.parametrize("name", ["browser.firefox.path", "man.viewer.cmd", "man.viewer.path", "guitool.lint.cmd",
                                  "sendemail.tocmd", "sendemail.cccmd", "sendemail.headercmd",
                                  "sendemail.work.tocmd", "sendemail.work.sendmailcmd"])
def test_every_documented_program_setting_has_a_harmless_value(name):
    assert safe_git.neutral_value(name) == ""


def test_a_shallow_file_value_is_not_taken_for_the_subcommand():
    assert safe_git.subcommand_of(["--shallow-file", "diff", "log"]) == "log"
    assert safe_git.without_programs(["--shallow-file", "diff", "show"]) == [
        "--shallow-file", "diff", "show", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all"]


REFUSED_LEADING_WORDS = [
    ["--frobnicate", "status"], ["-x", "log"], ["--exec-path=/elsewhere", "status"], ["--exec-path", "status"],
    ["-c", "core.hooksPath=/elsewhere", "status"], ["--no-optional-locks", "-c", "core.pager=x", "log"],
    ["--config-env", "core.pager=PATH", "log"], ["--config-env=core.pager=PATH", "log"], ["-C", "elsewhere", "log"],
    ["--git-dir=elsewhere", "log"], ["--git-dir", "elsewhere", "log"], ["--bare", "log"], ["--help", "log"], ["-h"],
]


@pytest.mark.parametrize("words", REFUSED_LEADING_WORDS)
def test_run_refuses_leading_options_it_does_not_let_through(words):
    ran = []

    def recording(arguments, **options):
        ran.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, "", "")
    refused = safe_git.run(["git"], words, run=recording, environ={})
    assert refused.returncode == 1 and ran == [] and refused.stderr.startswith("ArtyCode did not run git")


HARMLESS_LEADING_WORDS = [["--no-optional-locks", "status"], ["--literal-pathspecs", "add", "a"],
                          ["--work-tree=.", "status"], ["--namespace", "n", "log"], ["--shallow-file", "s", "log"]]


@pytest.mark.parametrize("words", HARMLESS_LEADING_WORDS)
def test_run_lets_known_harmless_leading_options_through(words):
    ran = []

    def recording(arguments, **options):
        ran.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, "", "")
    assert safe_git.run(["git"], words, run=recording, environ={}).returncode == 0
    assert set(words) <= set(ran[-1])


@posix_only
def test_a_config_option_in_the_words_cannot_put_the_hooks_back(hostile, tmp_path):
    repo, markers = hostile
    words = ["-c", f"core.hooksPath={tmp_path / 'hooks'}", "commit", "--allow-empty", "-q", "-m", "x"]
    finished = safe_git.run(["git"], words, cwd=str(repo), capture_output=True, text=True)
    assert fired(markers) == set()
    assert finished.returncode == 1 and "-c" in finished.stderr


@posix_only
def test_starting_words_with_config_pairs_and_a_folder_still_work(hostile):
    repo, markers = hostile
    start = ["git", *review.HARDENING, "-C", str(repo)]
    finished = safe_git.run(start, ["--no-optional-locks", "status", "--porcelain"], capture_output=True, text=True)
    assert finished.returncode == 0 and "a.txt" in finished.stdout
    assert fired(markers) == set()
