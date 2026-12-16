import subprocess
import sys
from pathlib import Path

import pytest

from arty_cli import commands, permissions, update

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the traps are POSIX shell scripts")
IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com"}
HOOKS = ("pre-commit", "commit-msg", "post-commit", "post-checkout", "post-merge", "pre-auto-gc",
         "reference-transaction", "post-index-change", "pre-merge-commit", "prepare-commit-msg")
RAW_TRAPS = {"fsmonitor", "textconv", "diff-command", "clean", "smudge", "merge-driver", "editor", "ext",
             "upload-pack", "ssh", "tar", "hook-pre-commit", "hook-post-checkout", "hook-post-merge",
             "hook-reference-transaction"}
LONE_TRAPS = [
    ({"filter.proc.process": "{trap}", "filter.proc.required": "true"}, "*.dat filter=proc\n", ("add", "b.dat")),
    ({"commit.gpgSign": "true", "gpg.program": "{trap}"}, "", ("commit", "-q", "--allow-empty", "-m", "signed")),
    ({"log.showSignature": "true", "gpg.program": "{trap}"}, "", ("log", "-1")),
    ({"diff.external": "{trap}"}, "", ("diff", "HEAD~1")),
]


def git(folder: Path, *words: str) -> None:
    subprocess.run(["git", "-C", str(folder), *words], check=True, capture_output=True)


def trap(folder: Path, markers: Path, name: str, passes_input: bool = False, marker: str = "") -> str:
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / name
    tail = 'exec cat "$@"\n' if passes_input else "exit 0\n"
    script.write_text(f'#!/bin/sh\ntouch "{markers / (marker or name)}"\n{tail}')
    script.chmod(0o755)
    return str(script)


@pytest.fixture
def plain_git(monkeypatch):
    monkeypatch.delenv("GIT_EDITOR", raising=False)
    for name, value in IDENTITY.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def trapped(tmp_path, plain_git):
    repo, traps, markers, hooks, other = (tmp_path / name for name in ("repo", "traps", "markers", "hooks", "other"))
    for folder in (traps, markers, hooks):
        folder.mkdir()
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    git(tmp_path, "init", "-q", "-b", "main", str(other))
    git(other, "commit", "-q", "--allow-empty", "-m", "other")
    (repo / ".gitattributes").write_text("*.txt filter=evil diff=evil merge=evil\n")
    (repo / "a.txt").write_text("one\ntwo\nthree\n")
    (repo / "b.dat").write_text("data\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "first")
    git(repo, "checkout", "-q", "-b", "side")
    for hook in HOOKS:
        trap(hooks, markers, hook, marker=f"hook-{hook}")
    included = tmp_path / "included.config"
    included.write_text(f"[core]\n\thooksPath = {hooks}\n[pager]\n\tshow = {trap(traps, markers, 'pager')}\n")
    settings = {
        "include.path": str(included),
        "core.fsmonitor": trap(traps, markers, "fsmonitor"),
        "core.editor": trap(traps, markers, "editor"),
        "core.pager": trap(traps, markers, "core-pager"),
        "core.sshCommand": trap(traps, markers, "ssh"),
        "core.askPass": trap(traps, markers, "askpass"),
        "diff.external": trap(traps, markers, "diff-external"),
        "diff.evil.textconv": trap(traps, markers, "textconv", passes_input=True),
        "diff.evil.command": trap(traps, markers, "diff-command"),
        "filter.evil.clean": trap(traps, markers, "clean", passes_input=True),
        "filter.evil.smudge": trap(traps, markers, "smudge", passes_input=True),
        "merge.evil.driver": trap(traps, markers, "merge-driver"),
        "credential.helper": trap(traps, markers, "credential"),
        "protocol.ext.allow": "always",
        "remote.extra.url": f"ext::{trap(traps, markers, 'ext')}",
        "remote.near.url": str(other),
        "remote.near.uploadpack": trap(traps, markers, "upload-pack"),
        "remote.sshy.url": "ssh://127.0.0.1:1/nothing",
        "tar.tgz.command": trap(traps, markers, "tar"),
    }
    for key, value in settings.items():
        git(repo, "config", key, value)
    return repo, markers, tmp_path


def exercise(run, place: Path) -> dict:
    (place / "repo" / "a.txt").write_text("zero\none\ntwo\nthree\n")
    steps = [("status",), ("diff",), ("log", "-p", "-1"), ("show", "HEAD"), ("blame", "a.txt"), ("add", "a.txt"),
             ("commit", "-q", "-m", "side"), ("checkout", "-q", "main"), ("checkout", "--", "a.txt", "b.dat")]
    results = {words: run(*words) for words in steps}
    (place / "repo" / "a.txt").write_text("one\ntwo\nthree\nfour\n")
    later = [("commit", "-q", "-a", "-m", "main"), ("merge", "-q", "--no-edit", "side"),
             ("commit", "-q", "--allow-empty", "-e", "-m", "edited"), ("fetch", "-q", "extra"),
             ("fetch", "-q", "near"), ("fetch", "-q", "sshy"), ("archive", "--format=tgz", "HEAD"),
             ("worktree", "add", "-q", str(place / "tree"), "side"), ("show", "HEAD:a.txt")]
    results.update({words: run(*words) for words in later})
    return results


def fired(markers: Path) -> set:
    return {path.name for path in markers.iterdir()}


@posix_only
def test_the_traps_fire_when_git_is_run_plainly(trapped):
    repo, markers, place = trapped
    exercise(lambda *words: subprocess.run(["git", *words], cwd=repo, capture_output=True, stdin=subprocess.DEVNULL),
             place)
    assert RAW_TRAPS <= fired(markers)


@posix_only
def test_arty_git_runs_no_program_a_project_planted(trapped):
    repo, markers, place = trapped
    results = exercise(lambda *words: commands.git_output(repo, *words), place)
    assert fired(markers) == set()
    assert results[("show", "HEAD:a.txt")].splitlines()[-1] == "four"
    assert results[("merge", "-q", "--no-edit", "side")] is None
    assert "zero" in results[("diff",)] and "a.txt" in results[("status",)]
    for words in (("log", "-p", "-1"), ("show", "HEAD"), ("blame", "a.txt"), ("add", "a.txt"), ("worktree", "add",
                  "-q", str(place / "tree"), "side")):
        assert results[words] is not None, words
    assert (place / "tree" / "a.txt").is_file()
    assert results[("fetch", "-q", "near")] is None


@posix_only
def test_fetching_from_an_ordinary_remote_still_works(tmp_path, plain_git):
    repo, other = tmp_path / "repo", tmp_path / "other"
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    git(tmp_path, "init", "-q", "-b", "main", str(other))
    git(other, "commit", "-q", "--allow-empty", "-m", "other")
    git(repo, "remote", "add", "near", str(other))
    assert commands.git_output(repo, "fetch", "-q", "near") is not None
    assert commands.git_output(repo, "rev-parse", "near/main")


SIGNATURE = "gpgsig -----BEGIN PGP SIGNATURE-----\n x\n -----END PGP SIGNATURE-----\n"


def output(repo: Path, *words: str, given: str | None = None) -> str:
    return subprocess.run(["git", *words], cwd=repo, input=given, capture_output=True, text=True,
                          check=True).stdout.strip()


def sign_head(repo: Path) -> None:
    commit = output(repo, "cat-file", "commit", "HEAD")
    header, _, message = commit.partition("\n\n")
    signed = output(repo, "hash-object", "-t", "commit", "-w", "--stdin", given=f"{header}\n{SIGNATURE}\n{message}\n")
    git(repo, "reset", "-q", signed)


def lone_trap(place: Path, settings: dict, attributes: str) -> tuple[Path, Path]:
    repo, markers = place / "repo", place / "markers"
    markers.mkdir()
    git(place, "init", "-q", "-b", "main", str(repo))
    for version in ("1", "2"):
        (repo / "c.txt").write_text(version)
        git(repo, "add", "c.txt")
        git(repo, "commit", "-q", "-m", version)
    sign_head(repo)
    (repo / ".gitattributes").write_text(attributes)
    (repo / "b.dat").write_text("data\n")
    planted = trap(place / "traps", markers, "lone")
    for key, value in settings.items():
        git(repo, "config", key, value.format(trap=planted))
    return repo, markers


@posix_only
@pytest.mark.parametrize("settings, attributes, words", LONE_TRAPS)
def test_a_lone_trap_fires_when_git_is_run_plainly(tmp_path, plain_git, settings, attributes, words):
    repo, markers = lone_trap(tmp_path, settings, attributes)
    subprocess.run(["git", *words], cwd=repo, capture_output=True, stdin=subprocess.DEVNULL)
    assert fired(markers) == {"lone"}


@posix_only
@pytest.mark.parametrize("settings, attributes, words", LONE_TRAPS)
def test_a_lone_trap_does_not_fire_for_arty(tmp_path, plain_git, settings, attributes, words):
    repo, markers = lone_trap(tmp_path, settings, attributes)
    assert commands.git_output(repo, *words) is not None
    assert fired(markers) == set()


@posix_only
def test_hooks_in_the_git_folder_do_not_run(tmp_path, plain_git):
    repo, markers = tmp_path / "repo", tmp_path / "markers"
    markers.mkdir()
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    for hook in HOOKS:
        trap(repo / ".git" / "hooks", markers, hook)
    (repo / "a.txt").write_text("a\n")
    assert commands.git_output(repo, "add", "a.txt") is not None
    assert commands.git_output(repo, "commit", "-q", "-m", "first") is not None
    assert commands.git_output(repo, "checkout", "-q", "-b", "next") is not None
    assert fired(markers) == set()


@posix_only
def test_git_settings_from_the_environment_cannot_run_programs(tmp_path, plain_git, monkeypatch):
    repo, markers, traps = tmp_path / "repo", tmp_path / "markers", tmp_path / "traps"
    markers.mkdir()
    traps.mkdir()
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "first")
    (repo / "a.txt").write_text("b\n")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", trap(traps, markers, "external"))
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", f"'core.fsmonitor'='{trap(traps, markers, 'fsmonitor')}'")
    assert "+b" in commands.git_output(repo, "diff")
    assert commands.git_output(repo, "status") is not None
    assert fired(markers) == set()


@posix_only
def test_the_updater_runs_no_program_its_clone_planted(trapped):
    repo, markers, _ = trapped
    (repo / "a.txt").write_text("changed\n")
    clone = update.Clone(repo, update.World(run=subprocess.run))
    assert "a.txt" in clone.answer("status", "--porcelain")
    assert clone.answer("rev-parse", "--abbrev-ref", "HEAD") == "side"
    assert fired(markers) == set()


@posix_only
def test_a_git_dir_in_the_environment_does_not_hide_the_project_settings(tmp_path, monkeypatch):
    project, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    git(tmp_path, "init", "-q", str(project))
    git(tmp_path, "init", "-q", str(elsewhere))
    git(project, "config", "core.fsmonitor", "./x.sh")
    monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))
    assert permissions.git_settings_run_programs(project)
