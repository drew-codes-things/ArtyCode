import json
from pathlib import Path

from arty_cli import own_files

SETTINGS_FILE = "settings.json"
PROJECT_SETTINGS = Path(".arty") / SETTINGS_FILE


def value_in(path: Path, name: str, root: Path | None = None):
    try:
        table = json.loads(own_files.settings_text(path, root))
    except (OSError, ValueError):
        return None
    return table.get(name) if isinstance(table, dict) else None


def project_value(project_root: Path, name: str):
    return value_in(Path(project_root) / PROJECT_SETTINGS, name, project_root)


def consulted(personal_folder: Path, project_root: Path, include_project: bool) -> list[Path]:
    project = [Path(project_root) / PROJECT_SETTINGS] if include_project else []
    return [Path(personal_folder) / SETTINGS_FILE, *project]


def is_on(personal_folder: Path, project_root: Path, include_project: bool, name: str) -> bool:
    if any(map(own_files.is_locked, consulted(personal_folder, project_root, include_project))):
        return False
    values = [value_in(Path(personal_folder) / SETTINGS_FILE, name)]
    if include_project:
        values.append(project_value(project_root, name))
    return all(value is not False for value in values)
