import hashlib
import json
import os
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


@dataclass(frozen=True)
class NestedScan:
    files: tuple[Path, ...]
    complete: bool

    @property
    def needs_asking(self) -> bool:
        return bool(self.files) or not self.complete


@dataclass(frozen=True)
class ScopedNotes:
    text: str
    loaded: tuple[Path, ...]
    problems: tuple[str, ...]


def trusted_folders(personal_folder: Path) -> dict[str, str]:
    try:
        stored = json.loads((Path(personal_folder) / TRUST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(stored, list):
        return {str(folder): NOT_RECORDED for folder in stored}
    if isinstance(stored, dict):
        return {str(folder): str(fingerprint) for folder, fingerprint in stored.items()}
    return {}


def trust_state(personal_folder: Path, project: Path, fingerprint: str = NOT_RECORDED) -> str:
    folders = trusted_folders(personal_folder)
    folder = str(Path(project).resolve())
    if folder not in folders:
        return UNKNOWN
    recorded = folders[folder]
    return TRUSTED if NOT_RECORDED in (recorded, fingerprint) or recorded == fingerprint else CHANGED


def is_trusted(personal_folder: Path, project: Path, fingerprint: str = NOT_RECORDED) -> bool:
    return trust_state(personal_folder, project, fingerprint) == TRUSTED


def trust(personal_folder: Path, project: Path, fingerprint: str = NOT_RECORDED) -> None:
    folders = trusted_folders(personal_folder)
    folder = str(Path(project).resolve())
    if folders.get(folder) == fingerprint:
        return
    target = Path(personal_folder) / TRUST_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, PRIVATE_FILE_MODE)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump({**folders, folder: fingerprint}, handle, indent=2)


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
    return Path(path).resolve().is_relative_to(Path(root).resolve())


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


def scan_nested_notes(root: Path) -> NestedScan:
    root = Path(root)
    found, scanned = [], 0
    for folder, names, _files in os.walk(root):
        scanned += 1
        if scanned > MAX_SCANNED_FOLDERS:
            return NestedScan(tuple(found), False)
        here = Path(folder)
        names[:] = [name for name in names if not is_skipped_folder(root, here / name)]
        if here != root:
            found.extend(project_note_files(here))
    return NestedScan(tuple(found), True)


def note_digest(path: Path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return NOT_READ


def note_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").strip()


def instructions(workspace, personal_folder: Path, include_project: bool = True) -> str:
    parts = []
    for path in memory_files(workspace, personal_folder, include_project):
        text = note_text(path)
        if text:
            parts.append(f"Notes from {path} (follow them):\n{text}")
    return "\n\n".join(parts)


def read_note(path: Path) -> tuple[str, str]:
    try:
        return note_text(path), ""
    except OSError as error:
        return "", f"Couldn't read {path}: {error.strerror or type(error).__name__}. Its rules were left out."


def scoped_instructions(workspace, files: list[Path]) -> ScopedNotes:
    parts, loaded, problems = [], [], []
    for path in files:
        text, problem = read_note(path)
        if problem:
            problems.append(problem)
        if text:
            folder = Path(path).parent.relative_to(workspace.root).as_posix()
            parts.append(f"Notes from {path} (follow them for files under {folder}/):\n{text}")
            loaded.append(path)
    return ScopedNotes("\n\n".join(parts), tuple(loaded), tuple(problems))


def add_note(workspace, note: str) -> Path:
    path = workspace.root / MEMORY_FILE
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    separator = "" if not existing or existing.endswith("\n") else "\n"
    path.write_text(f"{existing}{separator}{NOTE_PREFIX}{note.strip()}\n", encoding="utf-8")
    return path
