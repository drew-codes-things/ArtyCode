import hashlib
import json
import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path

MEMORY_FILE = "ARTY.md"
SHARED_AGENT_FILE = "AGENTS.md"
PROJECT_NOTE_FILES = (MEMORY_FILE, SHARED_AGENT_FILE)
NOTE_PREFIX = "- "
TRUST_FILE = "trusted-folders.json"
PRIVATE_FILE_MODE = 0o600
TRUSTED, CHANGED, UNKNOWN = "trusted", "changed", "unknown"
NOT_RECORDED = ""
SKIPPED_FOLDERS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv"})
MAX_SCANNED_FOLDERS = 5_000
VIRTUALENV_MARKER = "pyvenv.cfg"
OWN_REPOSITORY_MARKER = ".git"
NOT_READ = ""
FINGERPRINT_KEY = "fingerprint"
NOTES_KEY = "notes"


@dataclass(frozen=True)
class NestedScan:
    files: tuple[Path, ...]
    complete: bool

    @property
    def needs_asking(self) -> bool:
        return bool(self.files) or not self.complete


@dataclass(frozen=True)
class NoteRead:
    path: Path
    text: str
    digest: str
    problem: str


@dataclass(frozen=True)
class ScopedNotes:
    text: str
    loaded: tuple[Path, ...]


def stored_records(personal_folder: Path) -> dict[str, dict]:
    try:
        stored = json.loads((Path(personal_folder) / TRUST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(stored, list):
        return {str(folder): {FINGERPRINT_KEY: NOT_RECORDED} for folder in stored}
    if not isinstance(stored, dict):
        return {}
    return {str(folder): record if isinstance(record, dict) else {FINGERPRINT_KEY: str(record)}
            for folder, record in stored.items()}


def trusted_folders(personal_folder: Path) -> dict[str, str]:
    return {folder: str(record.get(FINGERPRINT_KEY) or NOT_RECORDED)
            for folder, record in stored_records(personal_folder).items()}


def approved_notes(personal_folder: Path, project: Path) -> dict[str, str]:
    record = stored_records(personal_folder).get(str(Path(project).resolve()), {})
    notes = record.get(NOTES_KEY)
    if not isinstance(notes, dict):
        return {}
    return {str(path): str(digest) for path, digest in notes.items() if digest}


def trust_state(personal_folder: Path, project: Path, fingerprint: str = NOT_RECORDED) -> str:
    folders = trusted_folders(personal_folder)
    folder = str(Path(project).resolve())
    if folder not in folders:
        return UNKNOWN
    recorded = folders[folder]
    return TRUSTED if NOT_RECORDED in (recorded, fingerprint) or recorded == fingerprint else CHANGED


def is_trusted(personal_folder: Path, project: Path, fingerprint: str = NOT_RECORDED) -> bool:
    return trust_state(personal_folder, project, fingerprint) == TRUSTED


def trust(personal_folder: Path, project: Path, fingerprint: str = NOT_RECORDED, notes: dict | None = None) -> None:
    records = stored_records(personal_folder)
    folder = str(Path(project).resolve())
    kept = approved_notes(personal_folder, project) if notes is None else dict(notes)
    record = {FINGERPRINT_KEY: fingerprint, **({NOTES_KEY: kept} if kept else {})}
    if records.get(folder) == record:
        return
    target = Path(personal_folder) / TRUST_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, PRIVATE_FILE_MODE)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump({**records, folder: record}, handle, indent=2)


def project_note_files(root: Path) -> list[Path]:
    return [Path(root) / name for name in PROJECT_NOTE_FILES if (Path(root) / name).is_file()]


def unique_files(paths) -> list[Path]:
    found = {}
    for path in paths:
        found.setdefault(Path(path).resolve(), Path(path))
    return list(found.values())


def memory_files(workspace, personal_folder: Path, include_project: bool = True) -> list[Path]:
    personal = [Path(personal_folder) / MEMORY_FILE]
    project = project_note_files(workspace.root) if include_project else []
    return unique_files(path for path in personal + project if path.is_file())


def folders_below(root: Path, folder: Path) -> list[Path]:
    return [place for place in reversed(folder.parents) if place != root and place.is_relative_to(root)] + [folder]


def working_folder(place: Path) -> Path:
    return place if place.is_dir() else place.parent


def is_inside(root: Path, path: Path) -> bool:
    try:
        return Path(path).resolve().is_relative_to(Path(root).resolve())
    except (OSError, ValueError):
        return False


def is_skipped_folder(root: Path, folder: Path) -> bool:
    folder = Path(folder)
    if folder == Path(root):
        return False
    return (folder.name in SKIPPED_FOLDERS or folder.name.startswith(".")
            or (folder / VIRTUALENV_MARKER).is_file() or (folder / OWN_REPOSITORY_MARKER).exists())


def reachable_folders(root: Path, folders: list[Path]) -> list[Path]:
    reachable = []
    for folder in folders:
        if is_skipped_folder(root, folder):
            break
        reachable.append(folder)
    return reachable


def scoped_note_files(root: Path, touched) -> list[Path]:
    root = Path(root).resolve()
    folders = set()
    for place in touched:
        folder = working_folder(Path(place).resolve())
        if folder != root and folder.is_relative_to(root):
            folders.update(reachable_folders(root, folders_below(root, folder)))
    ordered = sorted(folders, key=lambda folder: (len(folder.parts), str(folder)))
    found = [path for folder in ordered for path in project_note_files(folder) if is_inside(root, path)]
    return unique_files(found)


def subfolders(folder: Path) -> list[Path]:
    try:
        with os.scandir(folder) as entries:
            return sorted(Path(entry.path) for entry in entries if entry.is_dir(follow_symlinks=False))
    except OSError:
        return []


def scan_nested_notes(root: Path) -> NestedScan:
    root = Path(root)
    found, scanned, waiting = [], 0, deque([root])
    while waiting:
        folder = waiting.popleft()
        scanned += 1
        if scanned > MAX_SCANNED_FOLDERS:
            return NestedScan(tuple(found), False)
        if folder != root:
            found.extend(project_note_files(folder))
        waiting.extend(child for child in subfolders(folder) if not is_skipped_folder(root, child))
    return NestedScan(tuple(found), True)


def note_digest(path: Path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return NOT_READ


def digests_of(files) -> dict[str, str]:
    found = {str(Path(path).resolve()): note_digest(path) for path in files}
    return {path: digest for path, digest in found.items() if digest}


def note_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").strip()


def instructions(workspace, personal_folder: Path, include_project: bool = True) -> str:
    parts = []
    for path in memory_files(workspace, personal_folder, include_project):
        text = note_text(path)
        if text:
            parts.append(f"Notes from {path} (follow them):\n{text}")
    return "\n\n".join(parts)


def read_note(path: Path) -> NoteRead:
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        reason = error.strerror or type(error).__name__
        return NoteRead(path, "", NOT_READ, f"Couldn't read {path}: {reason}. Its rules were left out.")
    return NoteRead(path, data.decode("utf-8", errors="replace").strip(), hashlib.sha256(data).hexdigest(), "")


def scoped_instructions(workspace, reads: list[NoteRead]) -> ScopedNotes:
    parts, loaded = [], []
    for found in (read for read in reads if read.text):
        folder = Path(found.path).parent.relative_to(workspace.root).as_posix()
        parts.append(f"Notes from {found.path} (follow them for files under {folder}/):\n{found.text}")
        loaded.append(found.path)
    return ScopedNotes("\n\n".join(parts), tuple(loaded))


def add_note(workspace, note: str) -> Path:
    path = workspace.root / MEMORY_FILE
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    separator = "" if not existing or existing.endswith("\n") else "\n"
    path.write_text(f"{existing}{separator}{NOTE_PREFIX}{note.strip()}\n", encoding="utf-8")
    return path
