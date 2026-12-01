import os
import re
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from arty_cli import admin, settings

MAX_KEPT_BYTES = 256 * 1024
MAX_FOLDER_ENTRIES = 5000
PUT_BACK_FOLDER = "put-back"
STAMP_FORMAT = "%Y%m%d-%H%M%S-"
FILE, LINK, FOLDER, OTHER = "file", "link", "folder", "other"
CREATED, CHANGED, REMOVED, REPLACED = "created", "changed", "removed", "replaced by something else"
GIT_SECTION = re.compile(r'^\[\s*([^\]\s"]+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\](.*)$')
GIT_COMMENT_MARKS = ("#", ";")
AFTER_COMMAND = "A command in the auto sandbox changed files that can run code later:"
WHILE_BACKGROUND = "While a background command ran in the auto sandbox, files that can run code later changed:"
QUESTION = "{lead}\n{changes}\nPut them back? (the changed versions are kept in {kept})"
PUT_BACK_NOTE = "\n[auto: {changes}; the user had them put back, the changed versions are in {kept}]"
PROBLEM_NOTE = "\n[auto: {changes}; putting them back failed for {problems}]"
KEPT_NOTE = "\n[auto: {changes}; the user kept the changes]"


@dataclass(frozen=True)
class Entry:
    kind: str
    target: str = ""
    identity: tuple = ()
    content: bytes | None = None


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


def small_content(path: Path) -> bytes | None:
    try:
        if path.stat().st_size > MAX_KEPT_BYTES:
            return None
        return path.read_bytes()
    except OSError:
        return None


def entry_of(path: Path, keeps_content: bool) -> Entry | None:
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
    return Entry(FILE, identity=identity, content=small_content(path) if keeps_content else None)


def entries_under(folder: Path) -> dict:
    found = {}
    for current, folders, files in os.walk(folder):
        for name in folders + files:
            path = Path(current) / name
            entry = entry_of(path, keeps_content=False)
            if entry is not None:
                found[str(path)] = entry
            if len(found) >= MAX_FOLDER_ENTRIES:
                return found
    return found


def entries_of(files, folders) -> dict:
    entries = {}
    for path in files:
        entry = entry_of(path, keeps_content=True)
        if entry is not None:
            entries[str(path)] = entry
    for folder in folders:
        entry = entry_of(folder, keeps_content=False)
        if entry is None:
            continue
        entries[str(folder)] = entry
        if entry.kind == FOLDER:
            entries.update(entries_under(folder))
    return entries


def taken(root: Path, home: Path | None = None, environ=os.environ) -> Snapshot:
    home = Path(home) if home else Path.home()
    git = admin.git_running_places(root)
    files = (*(home / name for name in admin.LATER_RUNNING_FILES), *admin.python_startup_files(home), *git[1:])
    folders = (*(home / name for name in admin.LATER_RUNNING_FOLDERS), *admin.home_path_folders(home, root, environ),
               *git[:1])
    return Snapshot(Path(root), home, files, folders, frozenset(map(str, git[1:])), entries_of(files, folders))


def taken_again(earlier: Snapshot) -> Snapshot:
    files = tuple(dict.fromkeys((*earlier.files, *admin.python_startup_files(earlier.home))))
    return Snapshot(earlier.root, earlier.home, files, earlier.folders, earlier.git_files,
                    entries_of(files, earlier.folders))


def running_settings(content: bytes | None) -> dict:
    section, found = "", {}
    for line in (content or b"").decode("utf-8", errors="replace").splitlines():
        text = line.strip()
        header = GIT_SECTION.match(text)
        if header:
            name, part, text = header.group(1), header.group(2), header.group(3).strip()
            section = name.lower() + (f".{part}" if part is not None else "")
        if not text or text.startswith(GIT_COMMENT_MARKS):
            continue
        key, _, value = text.partition("=")
        setting = f"{section}.{key.strip().lower()}"
        if admin.GIT_RUNNING_SETTINGS.match(setting):
            found.setdefault(setting, []).append(value.strip())
    return found


def changed_settings(old: Entry | None, new: Entry | None) -> list[str]:
    before = running_settings(old.content if old else b"")
    after = running_settings(new.content if new else b"")
    return sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))


def change_of(old: Entry | None, new: Entry | None, is_git_config: bool) -> str:
    if old == new:
        return ""
    if is_git_config and (old is None or old.kind == FILE) and (new is None or new.kind == FILE):
        named = changed_settings(old, new)
        return f"{CHANGED} {', '.join(named)}" if named else ""
    if old is None:
        return CREATED
    if new is None:
        return REMOVED
    if old.kind != new.kind or old.target != new.target:
        return REPLACED
    return "" if old.kind == FOLDER else CHANGED


def changes_since(earlier: Snapshot) -> tuple[list[Change], Snapshot]:
    now = taken_again(earlier)
    found = []
    for key in sorted(set(earlier.entries) | set(now.entries)):
        what = change_of(earlier.entries.get(key), now.entries.get(key), key in earlier.git_files)
        if what:
            found.append(Change(Path(key), what))
    return found, now


def shown(path: Path, root: Path, home: Path) -> str:
    if path.is_relative_to(root):
        return str(path.relative_to(root))
    if path.is_relative_to(home):
        return "~" + os.sep + str(path.relative_to(home))
    return str(path)


def listed(found: list[Change], root: Path, home: Path) -> str:
    return "\n".join(f"  {shown(change.path, root, home)}: {change.what}" for change in found)


def summary(found: list[Change], root: Path, home: Path) -> str:
    return "changed files that can run code later (" + ", ".join(
        f"{shown(change.path, root, home)} {change.what}" for change in found) + ")"


def moved_aside(path: Path, kept: Path) -> None:
    if not os.path.lexists(path):
        return
    destination = kept / path.relative_to(path.anchor)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(destination))


def restored(path: Path, entry: Entry | None) -> None:
    if entry is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if entry.kind == LINK:
        os.symlink(entry.target, path)
    elif entry.kind == FOLDER:
        path.mkdir(exist_ok=True)
    elif entry.kind == FILE and entry.content is not None:
        path.write_bytes(entry.content)
        os.chmod(path, stat.S_IMODE(entry.identity[3]))
    else:
        raise OSError(f"the earlier {entry.kind} was not kept, so it can't be made again")


def put_back(found: list[Change], earlier: Snapshot, kept: Path) -> list[str]:
    problems, handled = [], []
    for change in sorted(found, key=lambda change: len(change.path.parts)):
        if any(change.path.is_relative_to(done) for done in handled):
            continue
        handled.append(change.path)
        try:
            moved_aside(change.path, kept)
            restored(change.path, earlier.entries.get(str(change.path)))
        except OSError as error:
            problems.append(f"{shown(change.path, earlier.root, earlier.home)} ({error})")
    return problems


def put_back_folder() -> Path:
    base = settings.config_dir() / PUT_BACK_FOLDER
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=time.strftime(STAMP_FORMAT), dir=base))


def reviewed(earlier: Snapshot, confirm, lead: str = AFTER_COMMAND) -> tuple[str, Snapshot]:
    found, now = changes_since(earlier)
    if not found:
        return "", now
    said = summary(found, earlier.root, earlier.home)
    base = settings.config_dir() / PUT_BACK_FOLDER
    question = QUESTION.format(lead=lead, changes=listed(found, earlier.root, earlier.home), kept=base)
    if not confirm(question):
        return KEPT_NOTE.format(changes=said), now
    kept = put_back_folder()
    problems = put_back(found, earlier, kept)
    if problems:
        return PROBLEM_NOTE.format(changes=said, problems="; ".join(problems)), taken_again(earlier)
    return PUT_BACK_NOTE.format(changes=said, kept=kept), taken_again(earlier)
