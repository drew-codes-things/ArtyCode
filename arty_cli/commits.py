import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from arty_cli import admin, safe_git

GIT_SECONDS = 20
UNFINISHED_MARKERS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")
NAMED_IN_MESSAGE = 3
MAX_MESSAGE_CHARS = 72
IDENTITY_SETTINGS = ("user.name", "user.email")
IDENTITY_VARIABLES = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL")
UNFINISHED_NOTE = "Not committing: a merge, rebase, cherry-pick or revert is in progress here."
NO_IDENTITY_NOTE = "Not committing: git has no user.name and user.email of yours set."
NO_GIT_NOTE = "Not committing: git was not found."
FAILED_NOTE = "The commit did not go through: {reason}"
LEFT_OUT_NOTE = "Left out of the commit because you had uncommitted changes in them: {names}"
COMMITTED_NOTE = "Committed {names} ({short})."


@dataclass
class Snapshot:
    dirty: frozenset = frozenset()
    usable: bool = False


@dataclass
class Outcome:
    notes: list = field(default_factory=list)
    committed: bool = False


def git_program(root: Path) -> str:
    return admin.system_program(admin.GIT_PROGRAM, Path(root))


def run_git(root: Path, *words: str, text_input: str | None = None) -> subprocess.CompletedProcess | None:
    program = git_program(root)
    if not program:
        return None
    options = {"input": text_input} if text_input is not None else {}
    try:
        return safe_git.run([program], words, cwd=root, capture_output=True, text=True, errors="replace",
                            timeout=GIT_SECONDS, **options)
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess([program, *words], 1, "", f"git did not finish ({type(error).__name__})")


def repository_top(root: Path) -> Path | None:
    found = run_git(root, "rev-parse", "--show-toplevel")
    if found is None or found.returncode != 0 or not found.stdout.strip():
        return None
    return Path(found.stdout.strip())


def git_directory(top: Path) -> Path | None:
    found = run_git(top, "rev-parse", "--absolute-git-dir")
    if found is None or found.returncode != 0 or not found.stdout.strip():
        return None
    return Path(found.stdout.strip())


def has_unfinished_work(git_dir: Path) -> bool:
    return any((git_dir / marker).exists() for marker in UNFINISHED_MARKERS)


def configured(top: Path, name: str) -> bool:
    found = run_git(top, "config", "--get", name)
    return found is not None and found.returncode == 0 and bool(found.stdout.strip())


def has_own_identity(top: Path) -> bool:
    if all(os.environ.get(name) for name in IDENTITY_VARIABLES):
        return True
    return all(configured(top, name) for name in IDENTITY_SETTINGS)


def dirty_entries(top: Path) -> frozenset | None:
    found = run_git(top, "status", "--porcelain=v1", "-z")
    if found is None or found.returncode != 0:
        return None
    entries = [entry for entry in found.stdout.split("\0") if len(entry) > 3]
    return frozenset(entry[3:] for entry in entries)


def is_dirty(relative: str, dirty: frozenset) -> bool:
    return relative in dirty or any(entry.endswith("/") and relative.startswith(entry) for entry in dirty)


def snapshot_before(root: Path) -> Snapshot:
    top = repository_top(root)
    dirty = dirty_entries(top) if top else None
    return Snapshot(dirty or frozenset(), dirty is not None)


def inside_repository(top: Path, paths: list[Path]) -> list[str]:
    found = []
    for path in paths:
        try:
            found.append(Path(path).resolve().relative_to(top.resolve()).as_posix())
        except ValueError:
            continue
    return list(dict.fromkeys(found))


def ignored_among(top: Path, relatives: list[str]) -> set[str]:
    found = run_git(top, "check-ignore", "-z", "--stdin", text_input="\0".join(relatives) + "\0")
    if found is None or found.returncode not in (0, 1):
        return set()
    return {entry for entry in found.stdout.split("\0") if entry}


def commit_message(relatives: list[str]) -> str:
    names = [Path(relative).name for relative in relatives]
    if len(names) <= NAMED_IN_MESSAGE:
        return f"Update {', '.join(names)}"[:MAX_MESSAGE_CHARS]
    return f"Update {', '.join(names[:NAMED_IN_MESSAGE - 1])} and {len(names) - NAMED_IN_MESSAGE + 1} more files"[
        :MAX_MESSAGE_CHARS]


def short_commit(top: Path) -> str:
    found = run_git(top, "rev-parse", "--short", "HEAD")
    return found.stdout.strip() if found is not None and found.returncode == 0 else ""


def failure_reason(found: subprocess.CompletedProcess | None) -> str:
    if found is None:
        return NO_GIT_NOTE
    return (found.stderr or found.stdout or f"git exited with {found.returncode}").strip().splitlines()[0]


def commit_files(top: Path, relatives: list[str]) -> Outcome:
    staged = run_git(top, "add", "--", *relatives)
    if staged is None or staged.returncode != 0:
        return Outcome([FAILED_NOTE.format(reason=failure_reason(staged))])
    made = run_git(top, "commit", "--only", "-m", commit_message(relatives), "--", *relatives)
    if made is None or made.returncode != 0:
        return Outcome([FAILED_NOTE.format(reason=failure_reason(made))])
    return Outcome([COMMITTED_NOTE.format(names=", ".join(relatives), short=short_commit(top))], True)


def commit_changes(root: Path, changed: list[Path], before: Snapshot) -> Outcome:
    if not changed:
        return Outcome()
    top = repository_top(root)
    if top is None or not before.usable:
        return Outcome()
    git_dir = git_directory(top)
    if git_dir is None:
        return Outcome([NO_GIT_NOTE])
    if has_unfinished_work(git_dir):
        return Outcome([UNFINISHED_NOTE])
    if not has_own_identity(top):
        return Outcome([NO_IDENTITY_NOTE])
    relatives = inside_repository(top, changed)
    ignored = ignored_among(top, relatives)
    wanted = [relative for relative in relatives if relative not in ignored]
    mixed = [relative for relative in wanted if is_dirty(relative, before.dirty)]
    wanted = [relative for relative in wanted if relative not in mixed]
    notes = [LEFT_OUT_NOTE.format(names=", ".join(mixed))] if mixed else []
    if not wanted:
        return Outcome(notes)
    outcome = commit_files(top, wanted)
    return Outcome(notes + outcome.notes, outcome.committed)
