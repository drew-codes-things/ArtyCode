import re
from dataclasses import dataclass
from pathlib import Path

from arty_cli import own_files, permissions, skills, tools

HELPERS_FOLDER = "helpers"
PROJECT_HELPERS = Path(".arty") / HELPERS_FOLDER
HELPER_FILE_SUFFIX = ".md"
LOOKING_TOOLS = ("read_file", "list_files", "search", "web_fetch", "run_command")
ALLOWED_TOOLS = tuple(name for name in tools.HANDLERS if name != tools.TRANSCRIPT_TOOL) + (permissions.WEB_SEARCH,)
SAFE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
MAX_DESCRIPTION_CHARS = 300


@dataclass(frozen=True)
class Helper:
    name: str
    description: str
    prompt: str
    tools: tuple
    source: str

    def changes_things(self) -> bool:
        return any(name in tools.CHANGING_TOOLS for name in self.tools)


def listed_tools(text: str) -> tuple:
    return tuple(name.strip() for name in text.split(",") if name.strip())


def helper_in(path: Path, source: str, text: str) -> tuple[Helper | None, str]:
    fields, body = skills.front_matter(text)
    name = fields.get("name") or path.stem
    if not SAFE_NAME.match(name):
        return None, f"Skipped the helper {path}: its name should be letters, digits, - or _ (up to 40)"
    prompt = body.strip()
    if not prompt:
        return None, f"Skipped the helper {name} in {path}: it has no instructions after the front matter"
    wanted = listed_tools(fields["tools"]) if fields.get("tools") else LOOKING_TOOLS
    unknown = [tool for tool in wanted if tool not in ALLOWED_TOOLS]
    if unknown:
        return None, (f"Skipped the helper {name} in {path}: it can't use {', '.join(unknown)}; "
                      f"helpers can use {', '.join(ALLOWED_TOOLS)}")
    description = (fields.get("description") or skills.first_line(prompt))[:MAX_DESCRIPTION_CHARS]
    return Helper(name, description, prompt, wanted, source), ""


def helper_files(folder: Path) -> list[Path]:
    if own_files.is_locked(folder) or not folder.is_dir():
        return []
    return sorted(folder.glob(f"*{HELPER_FILE_SUFFIX}"))


def project_texts(workspace) -> dict[Path, str]:
    folder = workspace.root / PROJECT_HELPERS
    if not own_files.may_look_in(workspace, folder):
        return {}
    texts = {path: own_files.text_for(workspace, path, watch_contents=True) for path in helper_files(folder)}
    return {path: text for path, text in texts.items() if text is not None}


def by_name(texts: dict[Path, str], source: str) -> tuple[dict[str, Helper], list[str]]:
    found, problems = {}, []
    for path, text in texts.items():
        helper, problem = helper_in(path, source, text)
        if helper:
            found[helper.name] = helper
        else:
            problems.append(problem)
    return found, problems


def find(personal_folder: Path, workspace, include_project: bool) -> tuple[dict[str, Helper], list[str]]:
    mine = own_files.readable(workspace, Path(personal_folder) / HELPERS_FOLDER, helper_files)
    found, problems = by_name({path: path.read_text(encoding="utf-8", errors="replace") for path in mine}, "yours")
    if include_project:
        project, trouble = by_name(project_texts(workspace), "this project")
        found.update(project)
        problems += trouble
    return found, problems
