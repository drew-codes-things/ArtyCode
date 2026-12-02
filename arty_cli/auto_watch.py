import errno
import os
import shutil
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from arty_cli import admin, settings

MAX_KEPT_BYTES = 256 * 1024
MAX_FOLDER_ENTRIES = 5000
MAX_WATCHED_FILES = 5000
MAX_TOTAL_KEPT_BYTES = 32 * 1024 * 1024
KEPT_STAMPS = 20
MAX_LISTED = 20
MORE_CHANGES = "and {count} more"
GIT_LIST_SECONDS = 5
GIT_LISTING = ("config", "--file", "-", "--list", "--null")
HOOK_SAMPLE = ".sample"
PUT_BACK_FOLDER = "put-back"
STAMP_FORMAT = "%Y%m%d-%H%M%S-"
FILE, LINK, FOLDER, OTHER = "file", "link", "folder", "other"
CREATED, CHANGED, REMOVED, REPLACED = "created", "changed", "removed", "replaced by something else"
TOO_BIG = "changed (too big to compare)"
TOO_MANY = "more than the watch can compare"
READING = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
FOLDER_OPENING = os.O_RDONLY | os.O_DIRECTORY
WRITING_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
LINKED_ERRORS = (errno.ELOOP, errno.ENOTDIR)
AFTER_COMMAND = "A command in the auto sandbox changed files that can run code later:"
WHILE_BACKGROUND = "While a background command ran in the auto sandbox, files that can run code later changed:"
QUESTION = ("{lead}\n{changes}\nKeep this change? (y/N: no or Enter puts it back; the changed versions are kept in "
            "{kept})")
PUT_BACK_NOTE = "\n[auto: {changes}; it was put back, the changed versions are in {kept}]"
PROBLEM_NOTE = "\n[auto: {changes}; putting it back failed for {problems}, so it will be asked about again]"
FAILED_NOTICE = "Putting a change back failed, so it will be asked about again: {problems}"
KEPT_NOTE = "\n[auto: {changes}; the user kept the change]"
LINKED_FOLDER = "a folder on the way is now a link, so it was left alone"
FOLDER_MOVED = "a folder on the way was swapped, so it was left alone"
NOT_KEPT = "the earlier {kind} was not kept, so it can't be made again"
NOT_COMPARED = "there were too many files to compare, so check it by hand"


@dataclass(frozen=True)
class Entry:
    kind: str
    target: str = ""
    identity: tuple = ()
    content: bytes | None = None
    settings: tuple | None = None


@dataclass(frozen=True)
class Change:
    path: Path
    what: str


@dataclass(frozen=True)
class Snapshot:
    root: Path
    home: Path
    files: tuple[Path, ...]
    folders: tuple[Path, ...]
    git_files: frozenset[str]
    entries: dict
    overflow: frozenset[str] = frozenset()
    folder_identities: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Review:
    note: str
    baseline: Snapshot
    failed: str = ""


@dataclass
class Budget:
    bytes_left: int
    overflow: set = field(default_factory=set)


def read_regular_file(path: Path, budget: Budget) -> bytes | None:
    try:
        handle = os.open(path, READING)
    except OSError:
        return None
    with os.fdopen(handle, "rb") as opened:
        found = os.fstat(opened.fileno())
        if not stat.S_ISREG(found.st_mode) or found.st_size > MAX_KEPT_BYTES:
            return None
        if found.st_size > budget.bytes_left:
            budget.overflow.add(str(path))
            return None
        content = opened.read(MAX_KEPT_BYTES + 1)
    budget.bytes_left -= len(content)
    return content if len(content) <= MAX_KEPT_BYTES else None


def git_settings(content: bytes | None) -> tuple | None:
    git = admin.system_program(admin.GIT_PROGRAM)
    if not git:
        return ()
    if content is None:
        return None
    try:
        listed = subprocess.run([git, *GIT_LISTING], input=content, capture_output=True, timeout=GIT_LIST_SECONDS,
                                env=admin.git_environment())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if listed.returncode != 0:
        return None
    records = (record.decode("utf-8", errors="replace").partition("\n") for record in listed.stdout.split(b"\0"))
    return tuple((key, value) for key, _, value in records if key and admin.GIT_RUNNING_SETTINGS.match(key))


def entry_of(path: Path, keeps_content: bool, budget: Budget, is_git_config: bool = False) -> Entry | None:
    try:
        found = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(found.st_mode):
        return Entry(LINK, os.readlink(path))
    if stat.S_ISDIR(found.st_mode):
        return Entry(FOLDER)
    identity = (found.st_ino, found.st_mtime_ns, found.st_size, found.st_mode)
    if not stat.S_ISREG(found.st_mode):
        return Entry(OTHER, identity=identity)
    content = read_regular_file(path, budget) if keeps_content else None
    return Entry(FILE, identity=identity, content=content, settings=git_settings(content) if is_git_config else None)


def is_hook_sample(folder: Path, name: str) -> bool:
    return folder.name == admin.GIT_HOOKS and name.endswith(HOOK_SAMPLE)


def entries_under(folder: Path, budget: Budget) -> dict:
    found = {}
    for current, folders, files in os.walk(folder):
        for name in folders + files:
            if is_hook_sample(folder, name):
                continue
            path = Path(current) / name
            entry = entry_of(path, keeps_content=False, budget=budget)
            if entry is not None:
                found[str(path)] = entry
            if len(found) >= MAX_FOLDER_ENTRIES:
                budget.overflow.add(str(folder))
                return found
    return found


def entries_of(files, folders, git_files: frozenset[str], budget: Budget) -> dict:
    entries = {}
    for path in files:
        entry = entry_of(path, keeps_content=True, budget=budget, is_git_config=str(path) in git_files)
        if entry is not None:
            entries[str(path)] = entry
    for folder in folders:
        entry = entry_of(folder, keeps_content=False, budget=budget)
        if entry is None:
            continue
        entries[str(folder)] = entry
        if entry.kind == FOLDER:
            entries.update(entries_under(folder, budget))
    return entries


def python_places(home: Path) -> list[Path]:
    packages = admin.python_packages(home)
    return [*admin.python_startup_files(home), *packages, *(folder / admin.PYTHON_PACKAGE_START for folder in packages)]


def capped_python_files(home: Path, budget: Budget) -> list[Path]:
    found = python_places(home)
    if len(found) > MAX_WATCHED_FILES:
        budget.overflow.update(str(site) for site in admin.python_user_sites(home))
    return found[:MAX_WATCHED_FILES]


def folder_identities(places) -> dict:
    found = {}
    for place in places:
        for folder in Path(place).parents:
            if str(folder) in found:
                break
            try:
                seen = os.stat(folder)
            except OSError:
                continue
            found[str(folder)] = (seen.st_dev, seen.st_ino)
    return found


def snapshot_of(root: Path, home: Path, files, folders, git_files: frozenset[str], budget: Budget) -> Snapshot:
    files, folders = tuple(dict.fromkeys(files)), tuple(dict.fromkeys(folders))
    entries = entries_of(files, folders, git_files, budget)
    return Snapshot(Path(root), Path(home), files, folders, git_files, entries, frozenset(budget.overflow),
                    folder_identities((*files, *folders)))


def config_files(places: list[Path]) -> frozenset[str]:
    return frozenset(str(place) for place in places if place.name in (admin.GIT_CONFIG, admin.GIT_WORKTREE_CONFIG))


def taken(root: Path, home: Path | None = None, environ=os.environ) -> Snapshot:
    home = Path(home) if home else Path.home()
    budget = Budget(MAX_TOTAL_KEPT_BYTES)
    hooks, git_files = admin.git_places(root)
    files = (*(home / name for name in admin.LATER_RUNNING_FILES), *capped_python_files(home, budget), *git_files)
    folders = (*(home / name for name in admin.LATER_RUNNING_FOLDERS), *admin.home_path_folders(home, root, environ),
               *hooks)
    return snapshot_of(root, home, files, folders, config_files(git_files), budget)


def taken_again(earlier: Snapshot) -> Snapshot:
    budget = Budget(MAX_TOTAL_KEPT_BYTES)
    hooks, git_files = admin.git_places(earlier.root)
    files = (*earlier.files, *capped_python_files(earlier.home, budget), *git_files)
    folders = (*earlier.folders, *hooks)
    return snapshot_of(earlier.root, earlier.home, files, folders, earlier.git_files | config_files(git_files), budget)


def changed_settings(old: Entry | None, new: Entry | None) -> list[str]:
    before, after = {}, {}
    for found, settings_seen in ((before, old.settings if old else ()), (after, new.settings if new else ())):
        for key, value in settings_seen:
            found.setdefault(key, []).append(value)
    return sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))


def is_readable_config(entry: Entry | None) -> bool:
    return entry is None or (entry.kind == FILE and entry.settings is not None)


def git_config_change(old: Entry | None, new: Entry | None) -> str:
    if is_readable_config(old) and is_readable_config(new):
        named = changed_settings(old, new)
        return f"{CHANGED} {', '.join(named)}" if named else ""
    if old is None or new is None or old.kind != new.kind:
        return CREATED if old is None else REMOVED if new is None else REPLACED
    return TOO_BIG


def change_of(old: Entry | None, new: Entry | None, is_git_config: bool, is_named: bool = False) -> str:
    if old == new:
        return ""
    if is_git_config:
        return git_config_change(old, new)
    if old is None:
        return CREATED if is_named or new.kind != FOLDER else ""
    if new is None:
        return REMOVED
    if old.kind != new.kind or old.target != new.target:
        return REPLACED
    if old.kind == FOLDER:
        return ""
    return CHANGED if old.content is not None and new.content is not None else TOO_BIG


def changes_since(earlier: Snapshot) -> tuple[list[Change], Snapshot]:
    now = taken_again(earlier)
    found = [Change(Path(place), TOO_MANY) for place in sorted(now.overflow)]
    named = {str(place) for place in now.files}
    for key in sorted(set(earlier.entries) | set(now.entries)):
        what = change_of(earlier.entries.get(key), now.entries.get(key), key in now.git_files, key in named)
        if what:
            found.append(Change(Path(key), what))
    return found, now


def shown(path: Path, root: Path, home: Path) -> str:
    if path.is_relative_to(root):
        return str(path.relative_to(root))
    if path.is_relative_to(home):
        return "~" + os.sep + str(path.relative_to(home))
    return str(path)


def more_line(found: list[Change]) -> list[str]:
    return [MORE_CHANGES.format(count=len(found) - MAX_LISTED)] if len(found) > MAX_LISTED else []


def listed(found: list[Change], root: Path, home: Path) -> str:
    lines = [f"  {shown(change.path, root, home)}: {change.what}" for change in found[:MAX_LISTED]]
    return "\n".join(lines + [f"  {line}" for line in more_line(found)])


def summary(found: list[Change], root: Path, home: Path) -> str:
    parts = [f"{shown(change.path, root, home)} {change.what}" for change in found[:MAX_LISTED]]
    return "changed files that can run code later (" + ", ".join(parts + more_line(found)) + ")"


def opened_folder(folder: Path, earlier: Snapshot) -> int:
    known = earlier.folder_identities.get(str(folder))
    if known is None and folder.parent != folder:
        parent = opened_folder(folder.parent, earlier)
        try:
            return os.open(folder.name, FOLDER_OPENING | os.O_NOFOLLOW, dir_fd=parent)
        except OSError as error:
            raise OSError(LINKED_FOLDER) if error.errno in LINKED_ERRORS else error
        finally:
            os.close(parent)
    handle = os.open(folder, FOLDER_OPENING)
    seen = os.fstat(handle)
    if known is not None and (seen.st_dev, seen.st_ino) != known:
        os.close(handle)
        raise OSError(FOLDER_MOVED)
    return handle


def copied_aside(name: str, folder: int, destination: Path) -> None:
    found = os.lstat(name, dir_fd=folder)
    if stat.S_ISLNK(found.st_mode):
        os.symlink(os.readlink(name, dir_fd=folder), destination)
        os.unlink(name, dir_fd=folder)
        return
    if stat.S_ISDIR(found.st_mode):
        shutil.copytree(f"/proc/self/fd/{folder}/{name}", destination, symlinks=True)
        shutil.rmtree(name, dir_fd=folder)
        return
    with os.fdopen(os.open(name, READING, dir_fd=folder), "rb") as source, open(destination, "xb") as copy:
        shutil.copyfileobj(source, copy)
    os.unlink(name, dir_fd=folder)


def moved_aside(name: str, folder: int, path: Path, kept: Path) -> None:
    try:
        os.lstat(name, dir_fd=folder)
    except FileNotFoundError:
        return
    destination = kept / path.relative_to(path.anchor)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(name, destination, src_dir_fd=folder)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        copied_aside(name, folder, destination)


def can_be_made_again(entry: Entry | None) -> bool:
    return entry is None or entry.kind in (LINK, FOLDER) or (entry.kind == FILE and entry.content is not None)


def restored(name: str, folder: int, entry: Entry | None) -> None:
    if entry is None:
        return
    if entry.kind == LINK:
        os.symlink(entry.target, name, dir_fd=folder)
    elif entry.kind == FOLDER:
        os.mkdir(name, dir_fd=folder)
    else:
        mode = stat.S_IMODE(entry.identity[3])
        with os.fdopen(os.open(name, WRITING_NEW, mode, dir_fd=folder), "wb") as written:
            written.write(entry.content)
            os.fchmod(written.fileno(), mode)


def existed_before(place: Path, earlier: Snapshot) -> bool:
    return str(place) in earlier.folder_identities or earlier.entries.get(str(place)) is not None


def holds_own_settings(place: Path) -> bool:
    return settings.config_dir().is_relative_to(place)


def first_new_piece(change: Change, earlier: Snapshot) -> Path | None:
    for folder in reversed(change.path.parents):
        if not existed_before(folder, earlier) and os.path.lexists(folder) and not holds_own_settings(folder):
            return folder
    if change.what == TOO_MANY and not existed_before(change.path, earlier) and os.path.lexists(change.path):
        return change.path
    return None


def moved_whole(piece: Path, earlier: Snapshot, kept: Path) -> None:
    folder = opened_folder(piece.parent, earlier)
    try:
        moved_aside(piece.name, folder, piece, kept)
    finally:
        os.close(folder)


def put_back_one(change: Change, earlier: Snapshot, kept: Path) -> Path | None:
    piece = first_new_piece(change, earlier)
    if piece is not None:
        moved_whole(piece, earlier, kept)
        return piece
    before = earlier.entries.get(str(change.path))
    if change.what == TOO_MANY:
        raise OSError(NOT_COMPARED)
    if not can_be_made_again(before):
        raise OSError(NOT_KEPT.format(kind=before.kind))
    folder = opened_folder(change.path.parent, earlier)
    try:
        moved_aside(change.path.name, folder, change.path, kept)
        restored(change.path.name, folder, before)
    finally:
        os.close(folder)
    return change.path if before is None or before.kind != FOLDER else None


def is_inside_replaced(change: Change, replaced: list[Path]) -> bool:
    return any(change.path.is_relative_to(place) for place in replaced)


def put_back(found: list[Change], earlier: Snapshot, kept: Path) -> list[Change]:
    failed, replaced = [], []
    for change in sorted(found, key=lambda change: len(change.path.parts)):
        if is_inside_replaced(change, replaced):
            continue
        try:
            handled = put_back_one(change, earlier, kept)
        except OSError as error:
            failed.append(Change(change.path, str(error.strerror or error)))
            continue
        if handled is not None:
            replaced.append(handled)
    return failed


def pruned(base: Path) -> None:
    stamps = sorted(entry for entry in base.iterdir() if entry.is_dir() and not entry.is_symlink())
    for old in stamps[:-KEPT_STAMPS]:
        shutil.rmtree(old)


def put_back_folder() -> Path:
    base = settings.config_dir() / PUT_BACK_FOLDER
    base.mkdir(parents=True, exist_ok=True)
    made = Path(tempfile.mkdtemp(prefix=time.strftime(STAMP_FORMAT), dir=base))
    pruned(base)
    return made


def is_under(key: str, places: list[Path]) -> bool:
    return any(Path(key).is_relative_to(place) for place in places)


def is_taken_in(key: str, entry: Entry | None, places: list[Path]) -> bool:
    return is_under(key, places) and (entry is None or entry.kind != LINK)


def with_entries_from(earlier: Snapshot, now: Snapshot, places: list[Path]) -> Snapshot:
    keys = set(earlier.entries) | set(now.entries)
    entries = {key: earlier.entries[key] for key in keys
               if key in earlier.entries and not is_taken_in(key, now.entries.get(key), places)}
    entries.update({key: now.entries[key] for key in keys
                    if key in now.entries and is_taken_in(key, now.entries[key], places)})
    return replace(earlier, entries=entries)


def with_taken_in(earlier: Snapshot, places: list[Path]) -> Snapshot:
    return with_entries_from(earlier, taken_again(earlier), places) if places else earlier


def reviewed(earlier: Snapshot, confirm, lead: str = AFTER_COMMAND) -> Review:
    found, now = changes_since(earlier)
    if not found:
        return Review("", earlier)
    said = summary(found, earlier.root, earlier.home)
    base = settings.config_dir() / PUT_BACK_FOLDER
    question = QUESTION.format(lead=lead, changes=listed(found, earlier.root, earlier.home), kept=base)
    if confirm(question):
        return Review(KEPT_NOTE.format(changes=said), now)
    kept = put_back_folder()
    failed = put_back(found, earlier, kept)
    if failed:
        problems = "; ".join(f"{shown(change.path, earlier.root, earlier.home)} ({change.what})" for change in failed)
        return Review(PROBLEM_NOTE.format(changes=said, problems=problems), earlier,
                      FAILED_NOTICE.format(problems=problems))
    return Review(PUT_BACK_NOTE.format(changes=said, kept=kept), earlier)
