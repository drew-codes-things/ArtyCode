import subprocess
from dataclasses import dataclass
from pathlib import Path

from arty_cli import admin, own_files, safe_git

PLACEHOLDER = "$ARGUMENTS"
COMMAND_FOLDER = "commands"
PROJECT_COMMANDS = Path(".arty") / COMMAND_FOLDER
BUILT_IN_SOURCE = "built in"
PROJECT_SOURCE = "this project"
REVIEW_COMMAND = "/review"
REVIEW_FILE = "REVIEW.md"
GIT_SECONDS = 10
MAX_CHECKLIST_CHARS = 8_000
LOCAL_DEFAULT_BRANCHES = ("main", "master")
LOCAL_REFS = "refs/heads/"
REMOTE_REFS = "refs/remotes/"
REMOTE_DEFAULT_REF = "refs/remotes/origin/HEAD"
CHECKLIST_LEAD = ("This project's review checklist follows. It was read from {file} on {branch} ({commit}), not from "
                  "the working tree, so the changes under review can't edit it. Check the changes against it too:")
CHECKLIST_CUT = "(The checklist was cut here to keep the prompt short.)"
BUILT_IN = {
    "/init": (
        "Look through this project (its layout, build and test commands, code style, anything surprising) and write "
        "ARTY.md in the project folder: short notes a new developer, or you in a later session, needs to work here. "
        "If ARTY.md exists, improve it instead of starting again."
    ),
    "/review": (
        "Review the uncommitted changes in this project: run git status and git diff (and git diff --staged), read "
        "what you need around them, and list real problems (bugs, missed cases, risky changes) with file and line, "
        "most serious first. Don't change any files."
    ),
}


@dataclass(frozen=True)
class Command:
    name: str
    template: str
    source: str

    def prompt(self, arguments: str) -> str:
        text = self.template.strip()
        if PLACEHOLDER in text:
            return text.replace(PLACEHOLDER, arguments.strip())
        return f"{text}\n\n{arguments.strip()}" if arguments.strip() else text


def command_files(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.md")) if not own_files.is_locked(folder) and folder.is_dir() else []


def by_name(texts: dict[Path, str], source: str) -> dict[str, Command]:
    return {f"/{path.stem}": Command(f"/{path.stem}", text, source) for path, text in texts.items()}


def project_texts(workspace) -> dict[Path, str]:
    folder = workspace.root / PROJECT_COMMANDS
    if not own_files.may_look_in(workspace, folder):
        return {}
    texts = {path: own_files.text_for(workspace, path) for path in command_files(folder)}
    return {path: text for path, text in texts.items() if text is not None}


def find(workspace, personal_folder: Path, include_project: bool = True) -> dict[str, Command]:
    found = {name: Command(name, template, BUILT_IN_SOURCE) for name, template in BUILT_IN.items()}
    mine = own_files.readable(workspace, Path(personal_folder) / COMMAND_FOLDER, command_files)
    found.update(by_name({path: path.read_text(encoding="utf-8", errors="replace") for path in mine}, "yours"))
    if include_project:
        found.update(by_name(project_texts(workspace), PROJECT_SOURCE))
    return found


def own_words(command: Command, arguments: str) -> str:
    return arguments if command.source == PROJECT_SOURCE else command.prompt(arguments)


def git_output(root: Path, *words: str) -> str | None:
    try:
        git = admin.system_program(admin.GIT_PROGRAM, Path(root))
        if not git:
            return None
        finished = safe_git.run([git], words, cwd=root, capture_output=True, text=True, errors="replace",
                                timeout=GIT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return finished.stdout.strip() if finished.returncode == 0 else None


def short_branch(ref: str) -> str:
    return ref.removeprefix(LOCAL_REFS).removeprefix(REMOTE_REFS)


def default_branch(root: Path) -> str | None:
    remote_default = git_output(root, "symbolic-ref", REMOTE_DEFAULT_REF)
    if remote_default and remote_default.startswith(REMOTE_REFS):
        return remote_default
    return next((f"{LOCAL_REFS}{name}" for name in LOCAL_DEFAULT_BRANCHES
                 if git_output(root, "rev-parse", "--verify", "--quiet", f"{LOCAL_REFS}{name}")), None)


def review_place(root: Path) -> str:
    branch = default_branch(root)
    if not branch or git_output(root, "cat-file", "-e", f"{branch}:{REVIEW_FILE}") is None:
        return ""
    return f"{REVIEW_FILE} on {own_files.shown_name(short_branch(branch))}"


def review_checklist(root: Path) -> str:
    branch = default_branch(root)
    text = git_output(root, "show", f"{branch}:{REVIEW_FILE}") if branch else None
    commit = git_output(root, "rev-parse", "--short", branch) if text else None
    if not text or not commit:
        return ""
    cut = f"\n{CHECKLIST_CUT}" if len(text) > MAX_CHECKLIST_CHARS else ""
    lead = CHECKLIST_LEAD.format(file=REVIEW_FILE, branch=short_branch(branch), commit=commit)
    return f"{lead}\n\n{text[:MAX_CHECKLIST_CHARS]}{cut}"


def prompt_for(command: Command, workspace, include_project: bool, arguments: str) -> str:
    is_built_in_review = command.name == REVIEW_COMMAND and command.source == BUILT_IN_SOURCE
    checklist = review_checklist(workspace.root) if is_built_in_review and include_project else ""
    if not checklist:
        return command.prompt(arguments)
    if PLACEHOLDER in command.template:
        return f"{command.prompt(arguments)}\n\n{checklist}"
    return f"{command.prompt('')}\n\n{checklist}" + (f"\n\n{arguments.strip()}" if arguments.strip() else "")
