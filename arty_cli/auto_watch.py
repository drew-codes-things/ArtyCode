import errno
import fnmatch
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from arty_cli import admin, elevation, safe_git, settings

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
QUESTION = ("{lead}\n{changes}\nPutting it back:\n{moves}\nKeep this change? (y/N: no or Enter puts it back; the "
            "changed versions are kept in {kept})")
WILL_MOVE = "will move {path} aside"
ONLY_MAKES_AGAIN = "moves nothing aside, it only makes the earlier versions again"
PUT_BACK_NOTE = "\n[auto: {changes}; it was put back, the changed versions are in {kept}]"
PROBLEM_NOTE = "\n[auto: {changes}; putting it back failed for {problems}, so it will be asked about again]"
FAILED_NOTICE = "Putting a change back failed, so it will be asked about again: {problems}"
STILL_THERE = ("Still not put back: {paths}. Move it away by hand to clear this, or answer y when it is asked about "
               "again at the next request to keep it.")
PROTECTED = ("it holds the project, the home folder, the current folder or ArtyCode's settings, so it was left "
             "alone")
PRUNED_NOTICE = "Removed {count} older put-back copies; only the last {kept} are kept."
KEPT_NOTE = "\n[auto: {changes}; kept]"
LINKED_FOLDER = "a folder on the way is now a link, so it was left alone"
FOLDER_MOVED = "a folder on the way was swapped, so it was left alone"
NOT_KEPT = "the earlier {kind} was not kept, so it can't be made again"
NOT_COMPARED = "there were too many files to compare, so check it by hand"
ELEVATING_LEAD = "Asks even in auto: this change {reason}."
RUNS_LATER = "touches {path}, which runs code later outside the sandbox"
PATH_PROGRAM_CHANGED = "touches {path}, a program on PATH"
PYTHON_ALWAYS_RUN = ("*.pth", "sitecustomize.py", "usercustomize.py")
PATH_PROGRAM_SHADOWS = "puts a program named {name} in front of {shadowed} on PATH"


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
    repositories: admin.RepositorySearch | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Review:
    note: str
    baseline: Snapshot
    failed: str = ""
    unsettled: frozenset = frozenset()
    repeated: bool = False
    pruned: str = ""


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
                                env=admin.git_environment(safe_git.environment()))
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


def identity_of(place: Path) -> tuple | None:
    try:
        seen = os.stat(place)
    except OSError:
        return None if not os.path.lexists(place) else ()
    return seen.st_dev, seen.st_ino


def folder_identities(places) -> dict:
    found = {}
    for place in places:
        for folder in (Path(place), *Path(place).parents):
            if str(folder) in found:
                break
            found[str(folder)] = identity_of(folder)
    return found


def expected_places(home: Path) -> list[Path]:
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    return [Path(home) / ".local" / "lib" / version / "site-packages"]


def snapshot_of(root: Path, home: Path, files, folders, git_files: frozenset[str], budget: Budget,
                repositories: admin.RepositorySearch | None = None) -> Snapshot:
    files, folders = tuple(dict.fromkeys(files)), tuple(dict.fromkeys(folders))
    presence = folder_identities((*files, *folders, *expected_places(home)))
    entries = entries_of(files, folders, git_files, budget)
    return Snapshot(Path(root), Path(home), files, folders, git_files, entries, frozenset(budget.overflow),
                    presence, repositories)


def config_files(places: list[Path]) -> frozenset[str]:
    return frozenset(str(place) for place in places if place.name in (admin.GIT_CONFIG, admin.GIT_WORKTREE_CONFIG))


def current_git_places(root: Path, repositories: admin.RepositorySearch | None) -> tuple[list[Path], list[Path]]:
    if repositories is not None:
        admin.refreshed(repositories)
    return admin.git_places(root, repositories)


def taken(root: Path, home: Path | None = None, environ=os.environ,
          repositories: admin.RepositorySearch | None = None) -> Snapshot:
    home = Path(home) if home else Path.home()
    budget = Budget(MAX_TOTAL_KEPT_BYTES)
    hooks, git_files = current_git_places(root, repositories)
    reading = admin.read_start_files(home)
    files = (*(home / name for name in admin.LATER_RUNNING_FILES), *reading.files,
             *capped_python_files(home, budget), *git_files)
    folders = (*(home / name for name in admin.LATER_RUNNING_FOLDERS), *admin.home_path_folders(home, root, environ),
               *(folder for folder in reading.folders if folder != home), *hooks)
    return snapshot_of(root, home, files, folders, config_files(git_files), budget, repositories)


def taken_again(earlier: Snapshot) -> Snapshot:
    budget = Budget(MAX_TOTAL_KEPT_BYTES)
    hooks, git_files = current_git_places(earlier.root, earlier.repositories)
    files = (*earlier.files, *capped_python_files(earlier.home, budget), *git_files)
    folders = (*earlier.folders, *hooks)
    return snapshot_of(earlier.root, earlier.home, files, folders, earlier.git_files | config_files(git_files), budget,
                       earlier.repositories)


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


def is_recorded_absent(place: Path, earlier: Snapshot) -> bool:
    return str(place) in earlier.folder_identities and earlier.folder_identities[str(place)] is None


def may_move_whole(place: Path, earlier: Snapshot) -> bool:
    return os.path.islink(place) or (place in earlier.folders and is_recorded_absent(place, earlier))


def protected_places(earlier: Snapshot) -> list[Path]:
    places = [earlier.root, earlier.home, settings.config_dir()]
    try:
        places.append(Path.cwd())
    except OSError:
        pass
    return places


def is_protected(piece: Path, earlier: Snapshot) -> bool:
    spellings = (piece, Path(os.path.realpath(piece.parent)) / piece.name)
    return any(place.is_relative_to(spelling) for place in protected_places(earlier) for spelling in spellings)


def first_new_piece(change: Change, earlier: Snapshot) -> Path | None:
    for folder in (*reversed(change.path.parents), change.path):
        if is_recorded_absent(folder, earlier) and os.path.lexists(folder) and may_move_whole(folder, earlier):
            return folder
    return None


def piece_moved(change: Change, earlier: Snapshot) -> Path | None:
    piece = first_new_piece(change, earlier)
    if piece is not None or change.what == TOO_MANY:
        return piece
    return change.path if os.path.lexists(change.path) else None


def moved_whole(piece: Path, earlier: Snapshot, kept: Path) -> None:
    if is_protected(piece, earlier):
        raise OSError(PROTECTED)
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
    if is_protected(change.path, earlier):
        raise OSError(PROTECTED)
    folder = opened_folder(change.path.parent, earlier)
    try:
        moved_aside(change.path.name, folder, change.path, kept)
        restored(change.path.name, folder, before)
    finally:
        os.close(folder)
    return change.path if before is None or before.kind != FOLDER else None


def is_inside_replaced(change: Change, replaced: list[Path]) -> bool:
    return any(change.path.is_relative_to(place) for place in replaced)


def by_depth(found: list[Change]) -> list[Change]:
    return sorted(found, key=lambda change: len(change.path.parts))


def put_back(found: list[Change], earlier: Snapshot, kept: Path) -> list[Change]:
    failed, replaced = [], []
    for change in by_depth(found):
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


def planned_moves(found: list[Change], earlier: Snapshot) -> list[Path]:
    planned = []
    for change in by_depth(found):
        piece = None if is_inside_replaced(change, planned) else piece_moved(change, earlier)
        if piece is not None and piece not in planned:
            planned.append(piece)
    return planned


def moves_listed(found: list[Change], earlier: Snapshot) -> str:
    planned = planned_moves(found, earlier)
    lines = [WILL_MOVE.format(path=shown(piece, earlier.root, earlier.home)) for piece in planned[:MAX_LISTED]]
    lines += [MORE_CHANGES.format(count=len(planned) - MAX_LISTED)] if len(planned) > MAX_LISTED else []
    return "\n".join(f"  {line}" for line in lines or [ONLY_MAKES_AGAIN])


def pruned(base: Path) -> int:
    stamps = sorted(entry for entry in base.iterdir() if entry.is_dir() and not entry.is_symlink())
    for old in stamps[:-KEPT_STAMPS]:
        shutil.rmtree(old)
    return len(stamps[:-KEPT_STAMPS])


def put_back_folder() -> tuple[Path, int]:
    base = settings.config_dir() / PUT_BACK_FOLDER
    base.mkdir(parents=True, exist_ok=True)
    made = Path(tempfile.mkdtemp(prefix=time.strftime(STAMP_FORMAT), dir=base))
    return made, pruned(base)


def pruned_notice(removed: int) -> str:
    return PRUNED_NOTICE.format(count=removed, kept=KEPT_STAMPS) if removed else ""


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


def still_there(found: list[Change], earlier: Snapshot) -> str:
    return STILL_THERE.format(paths=", ".join(shown(change.path, earlier.root, earlier.home) for change in found))


def text_of(entry: Entry | None) -> str:
    return entry.content.decode("utf-8", errors="replace") if entry is not None and entry.content else ""


def new_shim_definitions(change: Change, earlier: Snapshot, now: Snapshot) -> set[str]:
    before = text_of(earlier.entries.get(str(change.path)))
    after = text_of(now.entries.get(str(change.path)))
    return set(elevation.SHIM_DEFINITION.findall(after)) - set(elevation.SHIM_DEFINITION.findall(before))


def path_entries(environ=os.environ) -> list[Path]:
    return [admin.real_place(entry) for entry in environ.get("PATH", "").split(os.pathsep) if os.path.isabs(entry)]


def shadowed_program(path: Path, folder: Path) -> str:
    entries = path_entries()
    later = entries[entries.index(folder) + 1:] if folder in entries else entries
    return admin.program_in(path.name, [str(entry) for entry in later if entry != folder])


def path_program_reason(change: Change, folder: Path, earlier: Snapshot) -> str:
    if change.what != CREATED:
        return PATH_PROGRAM_CHANGED.format(path=shown(change.path, earlier.root, earlier.home))
    shadowed = shadowed_program(change.path, folder)
    return PATH_PROGRAM_SHADOWS.format(name=change.path.name, shadowed=shadowed) if shadowed else ""


def later_running_reason(change: Change, earlier: Snapshot) -> str:
    folders = admin.home_path_folders(earlier.home, earlier.root)
    parent = admin.real_place(str(change.path.parent))
    holder = next((folder for folder in folders if parent == folder), None)
    if holder is not None:
        return path_program_reason(change, holder, earlier)
    if any(change.path.is_relative_to(folder) for folder in folders):
        return ""
    sites = admin.python_user_sites(earlier.home)
    if any(change.path.is_relative_to(site) for site in sites):
        runs_at_start = change.path.parent in sites and any(fnmatch.fnmatch(change.path.name, pattern)
                                                            for pattern in PYTHON_ALWAYS_RUN)
        return RUNS_LATER.format(path=shown(change.path, earlier.root, earlier.home)) if runs_at_start else ""
    return RUNS_LATER.format(path=shown(change.path, earlier.root, earlier.home))


def elevating_reason(found: list[Change], earlier: Snapshot, now: Snapshot) -> str:
    folders = elevation.program_folders(earlier.home)
    later = ""
    for change in found:
        if change.what == REMOVED:
            continue
        if elevation.is_shim(change.path, folders):
            return elevation.SHIM_PLANTED.format(name=change.path.name)
        defined = new_shim_definitions(change, earlier, now)
        if defined:
            name = next(name for found_names in sorted(defined) for name in found_names if name)
            return elevation.SHIM_DEFINED.format(name=name)
        later = later or later_running_reason(change, earlier)
    return later


def asked(confirm, question: str, elevating: str) -> bool:
    if not elevating:
        return confirm(question)
    return confirm(ELEVATING_LEAD.format(reason=elevating) + "\n" + question, True)


def reviewed(earlier: Snapshot, confirm, lead: str = AFTER_COMMAND, asked_already: frozenset = frozenset()) -> Review:
    found, now = changes_since(earlier)
    if not found:
        return Review("", earlier)
    if frozenset(found) <= asked_already:
        return Review("", earlier, still_there(found, earlier), frozenset(asked_already), True)
    said = summary(found, earlier.root, earlier.home)
    base = settings.config_dir() / PUT_BACK_FOLDER
    question = QUESTION.format(lead=lead, changes=listed(found, earlier.root, earlier.home),
                               moves=moves_listed(found, earlier), kept=base)
    if asked(confirm, question, elevating_reason(found, earlier, now)):
        return Review(KEPT_NOTE.format(changes=said), now)
    kept, removed = put_back_folder()
    failed = put_back(found, earlier, kept)
    if not failed:
        return Review(PUT_BACK_NOTE.format(changes=said, kept=kept), earlier, pruned=pruned_notice(removed))
    problems = "; ".join(f"{shown(change.path, earlier.root, earlier.home)} ({change.what})" for change in failed)
    failed_paths = {change.path for change in failed}
    unsettled = frozenset(change for change in found if change.path in failed_paths or any(
        change.path.is_relative_to(path) for path in failed_paths))
    return Review(PROBLEM_NOTE.format(changes=said, problems=problems), earlier, FAILED_NOTICE.format(problems=problems),
                  unsettled, pruned=pruned_notice(removed))
