import os
import re
import subprocess
from dataclasses import dataclass, field, replace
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
LITERAL_PATHSPECS = "--literal-pathspecs"
TEXT_ENCODING = "utf-8"
HIDDEN_TAG = "S"
NOT_COMMITTING = "Not committing: "
UNFINISHED_NOTE = NOT_COMMITTING + "a merge, rebase, cherry-pick or revert is in progress here."
NO_IDENTITY_NOTE = NOT_COMMITTING + "git has no user.name and user.email of yours set."
NO_GIT_NOTE = NOT_COMMITTING + "git was not found."
EMPTY_BLOB = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
TROUBLE_NOTE = NOT_COMMITTING + "git or a file name gave trouble ({reason}), so this request is not committed."
RESTORE_FAILED_NOTE = "ArtyCode could not put your git index back exactly as it was; check git status."
IGNORE_CHECK_FAILED_NOTE = "Left out of the commit because git could not say whether they are ignored: {names}"
UNMERGED_NOTE = "Left out of the commit because they have unresolved merge entries: {names}"
SNAPSHOT_FAILED_NOTE = NOT_COMMITTING + "git would not say which files you had already changed, so this request is not committed."
DETACHED_NOTE = NOT_COMMITTING + "git is on a detached HEAD, where a commit would be easy to lose."
HOME_REPOSITORY_NOTE = NOT_COMMITTING + "the repository is your home folder, not this project."
FAILED_NOTE = "The commit did not go through: {reason}"
LEFT_OUT_NOTE = "Left out of the commit because you had uncommitted changes in them: {names}"
MISSING_NOTE = "Left out of the commit because they are no longer there: {names}"
CHANGED_SINCE_NOTE = "Left out of the commit because they changed since ArtyCode wrote them: {names}"
COMMITTED_NOTE = "Committed {names} ({short})."


@dataclass
class Snapshot:
    dirty: frozenset = frozenset()
    usable: bool = False
    problem: str = ""


@dataclass(frozen=True)
class Change:
    path: Path
    created: bool
    after: str
    was_dirty: bool


@dataclass
class Outcome:
    notes: list = field(default_factory=list)
    committed: bool = False


def shown_name(name: str) -> str:
    return CONTROL_CHARACTERS.sub("?", name.encode("utf-8", "replace").decode("utf-8"))


def git_program(root: Path) -> str:
    return admin.system_program(admin.GIT_PROGRAM, Path(root))


def run_git(root: Path, *words: str, text_input: str | None = None, literal: bool = True) -> subprocess.CompletedProcess | None:
    program = git_program(root)
    if not program:
        return None
    options = {"input": text_input} if text_input is not None else {}
    try:
        return safe_git.run([program, *([LITERAL_PATHSPECS] if literal else [])], words, cwd=root, capture_output=True,
                            encoding=TEXT_ENCODING, errors="surrogateescape", timeout=GIT_SECONDS, **options)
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


def ignores_case(top: Path) -> bool:
    found = run_git(top, "config", "--type=bool", "--get", "core.ignorecase")
    return succeeded(found) and found.stdout.strip() == "true"


def is_dirty(relative: str, dirty: frozenset, fold=str) -> bool:
    name = fold(relative)
    return any(name == fold(entry) or (entry.endswith("/") and name.startswith(fold(entry))) for entry in dirty)


def is_home_folder(top: Path) -> bool:
    return top.resolve() == Path.home().resolve()


def snapshot_before(root: Path) -> Snapshot:
    top = repository_top(root)
    if top is None:
        return Snapshot()
    if is_home_folder(top):
        return Snapshot(problem=HOME_REPOSITORY_NOTE)
    dirty = dirty_entries(top)
    if dirty is None:
        return Snapshot(problem=SNAPSHOT_FAILED_NOTE)
    return Snapshot(dirty, True)


def merge_changes(root: Path, checkpoints: list, before: Snapshot, carried: dict) -> dict:
    merged = dict(carried)
    top = repository_top(root) if before.usable else None
    fold = str.casefold if top is not None and ignores_case(top) else str
    for kept in checkpoints:
        if kept.path in merged:
            merged[kept.path] = replace(merged[kept.path], after=kept.after)
            continue
        relative = inside_workspace(top, root, [kept.path]) if top is not None else []
        was_dirty = not relative or is_dirty(relative[0], before.dirty, fold)
        merged[kept.path] = Change(kept.path, kept.before is None, kept.after, was_dirty)
    return merged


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


def tracked_files(top: Path, relatives: list[str]) -> tuple[set[str], set[str]] | None:
    found = run_git(top, "ls-files", "-v", "-z", "--", *relatives)
    if not succeeded(found):
        return None
    tracked, hidden = set(), set()
    for entry in found.stdout.split("\0"):
        if len(entry) > 2:
            tracked.add(entry[2:])
            if entry[0].islower() or entry[0] == HIDDEN_TAG:
                hidden.add(entry[2:])
    return tracked, hidden


def ignored_among(top: Path, relatives: list[str]) -> set[str] | None:
    found = run_git(top, "check-ignore", "-z", "--stdin", text_input="\0".join(f"./{name}" for name in relatives)
                    + "\0", literal=False)
    if found is None or found.returncode not in (0, 1):
        return None
    return {entry.removeprefix("./") for entry in found.stdout.split("\0") if entry}


def unmerged_among(top: Path, relatives: list[str]) -> set[str]:
    found = run_git(top, "ls-files", "-u", "-z", "--", *relatives)
    if not succeeded(found):
        return set(relatives)
    return {entry.partition("\t")[2] for entry in found.stdout.split("\0") if entry}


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


def index_entries(top: Path, relatives: list[str]) -> str:
    found = run_git(top, "ls-files", "-s", "-z", "--", *relatives)
    return found.stdout if succeeded(found) else ""


def intent_to_add_among(top: Path, relatives: list[str], entries: str) -> list[str]:
    empty = {entry.partition("\t")[2] for entry in entries.split("\0") if f" {EMPTY_BLOB} " in entry}
    found = run_git(top, "diff", "--name-only", "-z", "--diff-filter=A", "--", *relatives)
    added = {name for name in found.stdout.split("\0") if name} if succeeded(found) else set()
    return sorted(empty & added)


def restore_index(top: Path, relatives: list[str], entries: str, intent_to_add: list[str]) -> bool:
    recorded = {entry.partition("\t")[2] for entry in entries.split("\0") if entry}
    untracked = [relative for relative in relatives if relative not in recorded]
    steps = []
    if entries:
        steps.append(run_git(top, "update-index", "-z", "--index-info", text_input=entries))
    if untracked:
        steps.append(run_git(top, "update-index", "--force-remove", "--", *untracked))
    if intent_to_add:
        steps.append(run_git(top, "update-index", "--force-remove", "--", *intent_to_add))
        steps.append(run_git(top, "add", "-N", "--", *intent_to_add))
    return all(succeeded(step) for step in steps)


def head_of(top: Path) -> str:
    found = run_git(top, "rev-parse", "-q", "--verify", "HEAD")
    return found.stdout.strip() if succeeded(found) else ""


def committed_outcome(top: Path, relatives: list[str]) -> Outcome:
    names = ", ".join(shown_name(relative) for relative in relatives)
    return Outcome([COMMITTED_NOTE.format(names=names, short=short_commit(top))], True)


def failed_outcome(top: Path, relatives: list[str], entries: str, intent_to_add: list[str], reason: str) -> Outcome:
    notes = [FAILED_NOTE.format(reason=reason)]
    if not restore_index(top, relatives, entries, intent_to_add):
        notes.append(RESTORE_FAILED_NOTE)
    return Outcome(notes)


def commit_files(top: Path, relatives: list[str]) -> Outcome:
    entries = index_entries(top, relatives)
    intent_to_add = intent_to_add_among(top, relatives, entries)
    head = head_of(top)
    try:
        staged = run_git(top, "add", "--", *relatives)
        if not succeeded(staged):
            return failed_outcome(top, relatives, entries, intent_to_add, failure_reason(staged))
        if has_nothing_staged(top, relatives):
            return Outcome()
        made = run_git(top, "commit", "--only", "-m", commit_message(relatives), "--", *relatives)
        if not succeeded(made):
            return failed_outcome(top, relatives, entries, intent_to_add, failure_reason(made))
    except KeyboardInterrupt:
        if head_of(top) != head:
            return committed_outcome(top, relatives)
        restore_index(top, relatives, entries, intent_to_add)
        raise
    return committed_outcome(top, relatives)


def refusal_for(top: Path) -> str:
    if is_home_folder(top):
        return HOME_REPOSITORY_NOTE
    git_dir = git_directory(top)
    if git_dir is None:
        return NO_GIT_NOTE
    if has_unfinished_work(git_dir):
        return UNFINISHED_NOTE
    if is_detached(top):
        return DETACHED_NOTE
    return "" if has_own_identity(top) else NO_IDENTITY_NOTE


def normalised(text: str) -> str:
    return text.removeprefix("\ufeff").replace("\r\n", "\n")


def differs_from_written(change: Change) -> bool:
    try:
        current = change.path.read_text(encoding=TEXT_ENCODING, errors="surrogateescape")
    except (OSError, ValueError):
        return True
    return normalised(current) != normalised(change.after)


def refreshed_carried(carried: dict) -> dict:
    return {path: change if not change.was_dirty and not differs_from_written(change)
            else replace(change, was_dirty=True) for path, change in carried.items()}


@dataclass
class Sorted:
    wanted: list = field(default_factory=list)
    mixed: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    unmerged: list = field(default_factory=list)
    unchecked: list = field(default_factory=list)


def in_workspace_and_plain(top: Path, root: Path, changes: list[Change]) -> dict[str, Change]:
    found = {}
    for change in changes:
        for relative in inside_workspace(top, root, [change.path]):
            if not is_in_git_folder(relative) and not is_in_nested_repository(top, relative):
                found[relative] = change
    return found


def wanted_among(top: Path, root: Path, changes: list[Change]) -> Sorted:
    sorted_out = Sorted()
    candidates = in_workspace_and_plain(top, root, changes)
    if not candidates:
        return sorted_out
    named = list(candidates)
    state = tracked_files(top, named)
    if state is None:
        return sorted_out
    tracked, hidden = state
    fold = str.casefold if ignores_case(top) else str
    tracked_names, hidden_names = {fold(name) for name in tracked}, {fold(name) for name in hidden}
    ignored = ignored_among(top, named)
    unmerged = {fold(name) for name in unmerged_among(top, named)}
    ignored_names = {fold(name) for name in ignored or ()}
    for relative, change in candidates.items():
        name = fold(relative)
        if ignored is None:
            sorted_out.unchecked.append(relative)
        elif name in ignored_names or name in hidden_names:
            continue
        elif name in unmerged:
            sorted_out.unmerged.append(relative)
        elif name not in tracked_names and (not change.created or not change.path.exists()):
            continue
        elif change.was_dirty:
            sorted_out.mixed.append(relative)
        elif name in tracked_names and not change.path.exists():
            sorted_out.missing.append(relative)
        elif change.path.exists() and differs_from_written(change):
            sorted_out.changed.append(relative)
        else:
            sorted_out.wanted.append(relative)
    return sorted_out


def commit_changes(root: Path, changes: list[Change], before: Snapshot) -> Outcome:
    if not changes:
        return Outcome()
    if before.problem:
        return Outcome([before.problem])
    top = repository_top(root)
    if top is None or not before.usable:
        return Outcome()
    refusal = refusal_for(top)
    if refusal:
        return Outcome([refusal])
    sorted_out = wanted_among(top, Path(root), changes)
    labels = ((sorted_out.mixed, LEFT_OUT_NOTE), (sorted_out.changed, CHANGED_SINCE_NOTE),
              (sorted_out.missing, MISSING_NOTE), (sorted_out.unmerged, UNMERGED_NOTE),
              (sorted_out.unchecked, IGNORE_CHECK_FAILED_NOTE))
    notes = [template.format(names=", ".join(shown_name(name) for name in names)) for names, template in labels if names]
    if not sorted_out.wanted:
        return Outcome(notes)
    outcome = commit_files(top, sorted_out.wanted)
    return Outcome(notes + outcome.notes, outcome.committed)
