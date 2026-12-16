import subprocess
import sys
from pathlib import Path

import pytest

from arty_cli import commands, safe_git

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the traps are POSIX shell scripts")
IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com"}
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


@posix_only
def test_a_partial_clone_still_answers_from_objects_it_has(place):
    project = partial_clone(place)
    assert commands.git_output(project, "rev-parse", "origin/main")
