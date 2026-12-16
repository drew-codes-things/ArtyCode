import os
import re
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
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
RENAME_OR_COPY = ("R", "C")
GIT_FOLDER = ".git"
HIDDEN_TAG = "S"
NOT_COMMITTING = "Not committing: "
UNFINISHED_NOTE = NOT_COMMITTING + "a merge, rebase, cherry-pick or revert is in progress here."
NO_IDENTITY_NOTE = NOT_COMMITTING + "git has no user.name and user.email of yours set."
NO_GIT_NOTE = NOT_COMMITTING + "git was not found."
DETACHED_NOTE = NOT_COMMITTING + "git is on a detached HEAD, where a commit would be easy to lose."
HOME_REPOSITORY_NOTE = NOT_COMMITTING + "the repository is your home folder, not this project."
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


def shown_name(name: str) -> str:
    return CONTROL_CHARACTERS.sub("?", name)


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


def succeeded(found: subprocess.CompletedProcess | None) -> bool:
    return found is not None and found.returncode == 0


def repository_top(root: Path) -> Path | None:
    found = run_git(root, "rev-parse", "--show-toplevel")
    return Path(found.stdout.strip()) if succeeded(found) and found.stdout.strip() else None


def git_directory(top: Path) -> Path | None:
    found = run_git(top, "rev-parse", "--absolute-git-dir")
    return Path(found.stdout.strip()) if succeeded(found) and found.stdout.strip() else None


def has_unfinished_work(git_dir: Path) -> bool:
    return any((git_dir / marker).exists() for marker in UNFINISHED_MARKERS)


def is_detached(top: Path) -> bool:
    return run_git(top, "symbolic-ref", "-q", "HEAD").returncode != 0


def configured(top: Path, name: str) -> bool:
    found = run_git(top, "config", "--get", name)
    return succeeded(found) and bool(found.stdout.strip())


def has_own_identity(top: Path) -> bool:
    if all(os.environ.get(name) for name in IDENTITY_VARIABLES):
        return True
    return all(configured(top, name) for name in IDENTITY_SETTINGS)


def status_paths(listing: str) -> frozenset:
    fields = listing.split("\0")
    found, position = set(), 0
    while position < len(fields):
        entry = fields[position]
        position += 1
        if len(entry) <= 3:
            continue
        found.add(entry[3:])
        if entry[0] in RENAME_OR_COPY or entry[1] in RENAME_OR_COPY:
            if position < len(fields) and fields[position]:
                found.add(fields[position])
            position += 1
    return frozenset(found)


def dirty_entries(top: Path) -> frozenset | None:
    found = run_git(top, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none")
    return status_paths(found.stdout) if succeeded(found) else None


def is_dirty(relative: str, dirty: frozenset) -> bool:
    return relative in dirty or any(entry.endswith("/") and relative.startswith(entry) for entry in dirty)


def snapshot_before(root: Path) -> Snapshot:
    top = repository_top(root)
    dirty = dirty_entries(top) if top else None
    return Snapshot(dirty or frozenset(), dirty is not None)


def inside_workspace(top: Path, root: Path, paths: list[Path]) -> list[str]:
    found = []
    workspace = Path(root).resolve()
    for path in paths:
        resolved = Path(path).resolve()
        try:
            resolved.relative_to(workspace)
            relative = resolved.relative_to(top.resolve()).as_posix()
        except ValueError:
            continue
        found.append(relative)
    return list(dict.fromkeys(found))


def is_in_git_folder(relative: str) -> bool:
    return GIT_FOLDER in Path(relative).parts


def is_in_nested_repository(top: Path, relative: str) -> bool:
    parents = list(Path(relative).parents)[:-1]
    return any((top / parent / GIT_FOLDER).exists() for parent in parents)


def hidden_from_git(top: Path, relatives: list[str]) -> set[str]:
    found = run_git(top, "ls-files", "-v", "-z", "--", *relatives)
    if not succeeded(found):
        return set()
    hidden = set()
    for entry in found.stdout.split("\0"):
        if len(entry) > 2 and (entry[0].islower() or entry[0] == HIDDEN_TAG):
            hidden.add(entry[2:])
    return hidden


def ignored_among(top: Path, relatives: list[str]) -> set[str]:
    found = run_git(top, "check-ignore", "-z", "--stdin", text_input="\0".join(relatives) + "\0")
    if found is None or found.returncode not in (0, 1):
        return set()
    return {entry for entry in found.stdout.split("\0") if entry}


def commit_message(relatives: list[str]) -> str:
    names = [shown_name(Path(relative).name) for relative in relatives]
    if len(names) <= NAMED_IN_MESSAGE:
        return f"Update {', '.join(names)}"[:MAX_MESSAGE_CHARS]
    return f"Update {', '.join(names[:NAMED_IN_MESSAGE - 1])} and {len(names) - NAMED_IN_MESSAGE + 1} more files"[
        :MAX_MESSAGE_CHARS]


def short_commit(top: Path) -> str:
    found = run_git(top, "rev-parse", "--short", "HEAD")
    return found.stdout.strip() if succeeded(found) else ""


def failure_reason(found: subprocess.CompletedProcess | None) -> str:
    if found is None:
        return NO_GIT_NOTE
    lines = (found.stderr or found.stdout or f"git exited with {found.returncode}").strip().splitlines()
    return shown_name(lines[0]) if lines else f"git exited with {found.returncode}"


def has_nothing_staged(top: Path, relatives: list[str]) -> bool:
    return succeeded(run_git(top, "diff", "--cached", "--quiet", "--", *relatives))


def unstaged(top: Path, relatives: list[str]) -> None:
    run_git(top, "reset", "-q", "--", *relatives)


def commit_files(top: Path, relatives: list[str]) -> Outcome:
    staged = run_git(top, "add", "--", *relatives)
    if not succeeded(staged):
        unstaged(top, relatives)
        return Outcome([FAILED_NOTE.format(reason=failure_reason(staged))])
    if has_nothing_staged(top, relatives):
        return Outcome()
    made = run_git(top, "commit", "--only", "-m", commit_message(relatives), "--", *relatives)
    if not succeeded(made):
        unstaged(top, relatives)
        return Outcome([FAILED_NOTE.format(reason=failure_reason(made))])
    names = ", ".join(shown_name(relative) for relative in relatives)
    return Outcome([COMMITTED_NOTE.format(names=names, short=short_commit(top))], True)


def refusal_for(top: Path) -> str:
    if top.resolve() == Path.home().resolve():
        return HOME_REPOSITORY_NOTE
    git_dir = git_directory(top)
    if git_dir is None:
        return NO_GIT_NOTE
    if has_unfinished_work(git_dir):
        return UNFINISHED_NOTE
    if is_detached(top):
        return DETACHED_NOTE
    return "" if has_own_identity(top) else NO_IDENTITY_NOTE


def commitable(top: Path, root: Path, changed: list[Path]) -> list[str]:
    relatives = [relative for relative in inside_workspace(top, root, changed)
                 if not is_in_git_folder(relative) and not is_in_nested_repository(top, relative)]
    if not relatives:
        return []
    skipped = ignored_among(top, relatives) | hidden_from_git(top, relatives)
    return [relative for relative in relatives if relative not in skipped]


def commit_changes(root: Path, changed: list[Path], before: Snapshot, earlier: list[Path] = ()) -> Outcome:
    if not changed:
        return Outcome()
    top = repository_top(root)
    if top is None or not before.usable:
        return Outcome()
    refusal = refusal_for(top)
    if refusal:
        return Outcome([refusal])
    ours = set(inside_workspace(top, root, list(earlier)))
    wanted = commitable(top, root, changed)
    mixed = [relative for relative in wanted if relative not in ours and is_dirty(relative, before.dirty)]
    wanted = [relative for relative in wanted if relative not in mixed]
    notes = [LEFT_OUT_NOTE.format(names=", ".join(shown_name(name) for name in mixed))] if mixed else []
    if not wanted:
        return Outcome(notes)
    outcome = commit_files(top, wanted)
    return Outcome(notes + outcome.notes, outcome.committed)
