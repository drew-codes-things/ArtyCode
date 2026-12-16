import re
import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path

from arty_cli import admin, permissions, safe_git, sandbox, screen, tools

GIT_SECONDS = 60
BRANCH_PREFIX = "arty/"
BRANCH_REFS = "refs/heads/"
FOLDER_SUFFIX = ".worktrees"
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
LOCK_SUFFIX = ".lock"
NAME_TOKEN_BYTES = 3
TASK_LEAD, HELPER_LEAD = "task", "helper"
WORKTREE_FIELD, BRANCH_FIELD, HEAD_FIELD = "worktree ", "branch ", "HEAD "
NAME_RULE = ("Worktree names are 1 to 40 letters, digits, '.', '_' or '-', starting with a letter or digit, without "
             "'..' and not ending in '.lock' or '.'.")
USAGE = ("Use /worktree to list them, /worktree new [name] to start one, /worktree open <name> to work in one, or "
         "/worktree finish [name] to merge one back or leave its branch.")
MERGE, KEEP, NOT_NOW = "merge", "keep", "not now"
YES_NO = {"y": permissions.YES, "yes": permissions.YES, "n": permissions.NO, "no": permissions.NO,
          "": permissions.NO}
FINISH_ANSWERS = {"m": MERGE, "merge": MERGE, "k": KEEP, "keep": KEEP, "n": NOT_NOW, "no": NOT_NOW, "": NOT_NOW}
REMOVE_CHOICES = (("y", "Yes, remove it"), ("n", "No, keep the folder (Enter)"))
HELPER_NOTE = ("The helper worked in its own git worktree, {path}, on branch {branch}, started from this folder's "
               "last commit. Its changes are there, not in this folder, and are not committed. Look at them with "
               "git -C {path} status and git -C {path} diff; once they are committed there, /worktree finish {name} "
               "merges them back by fast-forward.")
HELPER_IN_AUTO = ("Error: a helper can't work in its own worktree in auto mode (auto's checks of what commands "
                  "changed cover this folder only). Hand it the job without worktree.")


class WorktreeError(Exception):
    pass


@dataclass(frozen=True)
class Worktree:
    name: str
    path: Path
    branch: str


@dataclass(frozen=True)
class Repository:
    main: Path
    here: Path

    @property
    def folder(self) -> Path:
        return self.main.parent / f"{self.main.name}{FOLDER_SUFFIX}"


def git(root: Path, *words: str) -> subprocess.CompletedProcess:
    program = admin.system_program(admin.GIT_PROGRAM, Path(root))
    if not program:
        raise WorktreeError("git isn't installed (or isn't on PATH), so worktrees can't be used.")
    try:
        return safe_git.run([program], list(words), cwd=str(root), capture_output=True, text=True, errors="replace",
                            timeout=GIT_SECONDS)
    except subprocess.TimeoutExpired:
        raise WorktreeError(f"git {words[0]} took longer than {GIT_SECONDS} s and was stopped.") from None
    except OSError as error:
        raise WorktreeError(f"git {words[0]} couldn't run: {error}") from None


def checked(root: Path, *words: str) -> str:
    finished = git(root, *words)
    if finished.returncode != 0:
        said = (finished.stderr or finished.stdout or "").strip() or f"exit code {finished.returncode}"
        raise WorktreeError(f"git {words[0]} failed: {said}")
    return finished.stdout or ""


def is_good_name(name: str) -> bool:
    return (bool(NAME_PATTERN.fullmatch(name)) and ".." not in name and not name.endswith(LOCK_SUFFIX)
            and not name.endswith("."))


def new_name(lead: str = TASK_LEAD) -> str:
    return f"{lead}-{secrets.token_hex(NAME_TOKEN_BYTES)}"


def branch_of(name: str) -> str:
    return f"{BRANCH_PREFIX}{name}"


def listed_entries(porcelain: str) -> list[dict]:
    entries, current = [], {}
    for line in porcelain.splitlines():
        if not line.strip():
            if current:
                entries.append(current)
            current = {}
        elif line.startswith(WORKTREE_FIELD):
            current = {"path": line[len(WORKTREE_FIELD):]}
        elif line.startswith(BRANCH_FIELD):
            current["branch"] = line[len(BRANCH_FIELD):].removeprefix(BRANCH_REFS)
        elif line == "bare":
            current["bare"] = True
    if current:
        entries.append(current)
    return entries


def repository(root: Path) -> Repository:
    here = checked(root, "rev-parse", "--show-toplevel").strip()
    if not here:
        raise WorktreeError(f"{root} isn't in a git repository, so it can't have worktrees.")
    entries = listed_entries(checked(root, "worktree", "list", "--porcelain"))
    if not entries or entries[0].get("bare"):
        raise WorktreeError("This repository has no main working folder (it is bare), so ArtyCode won't add "
                            "worktrees to it.")
    return Repository(Path(entries[0]["path"]).resolve(), Path(here).resolve())


def listed(root: Path) -> list[Worktree]:
    repo = repository(root)
    folder = repo.folder.resolve()
    found = []
    for entry in listed_entries(checked(root, "worktree", "list", "--porcelain"))[1:]:
        path = Path(entry["path"]).resolve()
        branch = entry.get("branch", "")
        if path.parent == folder and branch == branch_of(path.name):
            found.append(Worktree(path.name, path, branch))
    return found


def find(root: Path, name: str) -> Worktree | None:
    return next((worktree for worktree in listed(root) if worktree.name == name), None)


def branch_exists(root: Path, branch: str) -> bool:
    return git(root, "rev-parse", "--verify", "--quiet", f"{BRANCH_REFS}{branch}").returncode == 0


def create(root: Path, name: str = "") -> Worktree:
    name = name or new_name()
    if not is_good_name(name):
        raise WorktreeError(NAME_RULE)
    repo = repository(root)
    branch = branch_of(name)
    if branch_exists(repo.here, branch):
        raise WorktreeError(f"The branch {branch} already exists. /worktree open {name} works in its worktree if "
                            "it has one; otherwise pick another name.")
    path = repo.folder / name
    if path.exists():
        raise WorktreeError(f"{path} already exists, so nothing was made there. Pick another name.")
    try:
        repo.folder.mkdir(exist_ok=True)
    except OSError as error:
        raise WorktreeError(f"Couldn't make the worktrees folder {repo.folder}: {error}") from None
    checked(repo.here, "worktree", "add", "-b", branch, str(path), "HEAD")
    return Worktree(name, path.resolve(), branch)


def changes_in(worktree: Worktree) -> list[str]:
    return [line for line in checked(worktree.path, "status", "--porcelain", "--untracked-files=normal").splitlines()
            if line.strip()]


def current_branch(root: Path) -> str:
    finished = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    return (finished.stdout or "").strip() if finished.returncode == 0 else ""


def commits_ahead(root: Path, base: str, branch: str) -> int:
    counted = checked(root, "rev-list", "--count", f"{BRANCH_REFS}{base}..{BRANCH_REFS}{branch}").strip()
    return int(counted) if counted.isdigit() else 0


def fast_forward(root: Path, worktree: Worktree) -> str:
    repo = repository(root)
    target = current_branch(repo.main)
    if not target:
        raise WorktreeError(f"The main folder {repo.main} isn't on a branch, so there is nothing to merge into.")
    if commits_ahead(repo.main, target, worktree.branch) == 0:
        return f"{worktree.branch} has no commits that {target} lacks, so there was nothing to merge."
    checked(repo.main, "merge", "--ff-only", "--no-edit", worktree.branch)
    return f"Merged {worktree.branch} into {target} by fast-forward in {repo.main}."


def is_merged(root: Path, worktree: Worktree) -> bool:
    repo = repository(root)
    target = current_branch(repo.main)
    return bool(target) and commits_ahead(repo.main, target, worktree.branch) == 0


def remove(root: Path, worktree: Worktree, drop_branch: bool) -> str:
    repo = repository(root)
    checked(repo.main, "worktree", "remove", str(worktree.path))
    said = f"Removed the worktree folder {worktree.path}."
    if drop_branch:
        checked(repo.main, "branch", "-d", worktree.branch)
        said += f" Deleted the merged branch {worktree.branch}."
    if repo.folder.is_dir() and not any(repo.folder.iterdir()):
        repo.folder.rmdir()
    return said


def opened_for_flag(root: Path, name: str) -> tuple[Worktree, bool]:
    if name:
        found = find(root, name)
        if found is not None:
            return found, False
    return create(root, name), True


def helper_workspace(parent, root: Path):
    found = tools.Workspace(root)
    found.max_command_seconds = parent.max_command_seconds
    found.result_chars = parent.result_chars
    box = getattr(parent, "sandbox", None)
    if box is not None:
        found.sandbox = sandbox.Sandbox(found.root, box.choice, home=box.home, secret_paths=box.secret_paths)
    return found


def helper_worktree(parent, helper_name: str) -> tuple[Worktree, object]:
    worktree = create(parent.root, new_name(f"{HELPER_LEAD}-{helper_name}"[:30]))
    return worktree, helper_workspace(parent, worktree.path)


def helper_note(worktree: Worktree) -> str:
    return HELPER_NOTE.format(path=worktree.path, branch=worktree.branch, name=worktree.name)


def shown_line(worktree: Worktree, here: Path, changes: list[str] | None) -> str:
    state = "can't read its state" if changes is None else (
        "clean" if not changes else f"{len(changes)} uncommitted change{'' if len(changes) == 1 else 's'}")
    marker = "  (this session)" if worktree.path == here else ""
    return f"{worktree.name}  {worktree.branch}  {state}  {worktree.path}{marker}"


def state_of(worktree: Worktree) -> list[str] | None:
    try:
        return changes_in(worktree)
    except WorktreeError:
        return None


class Commands:
    def __init__(self, session):
        self.session = session
        self.terminal = session.terminal
        self.root = session.workspace.root

    def run(self, rest: str) -> bool:
        word, _, wanted = rest.partition(" ")
        wanted = wanted.strip()
        try:
            if word in ("", "list"):
                self.show_list()
            elif word == "new":
                return self.started(wanted)
            elif word == "open" and wanted:
                return self.opened(wanted)
            elif word == "finish":
                return self.finished(wanted)
            else:
                self.terminal.note(USAGE, "error")
        except WorktreeError as error:
            self.terminal.note(str(error), "error")
        return True

    def show_list(self) -> None:
        found = listed(self.root)
        if not found:
            self.terminal.note(f"No ArtyCode worktrees for this repository yet. /worktree new [name] starts one in "
                               f"{repository(self.root).folder}.")
            return
        for worktree in found:
            self.terminal.note(shown_line(worktree, self.root, state_of(worktree)))
        self.terminal.note(USAGE)

    def move_to(self, path: Path, line: str) -> bool:
        self.terminal.note(line, "green")
        self.session.moving_to = path
        return False

    def started(self, name: str) -> bool:
        worktree = create(self.root, name)
        return self.move_to(worktree.path, f"Made the worktree {worktree.name} at {worktree.path} on the new branch "
                                           f"{worktree.branch} (from this folder's last commit; uncommitted changes "
                                           "here are not in it). Carrying on there in a fresh conversation.")

    def opened(self, name: str) -> bool:
        worktree = find(self.root, name)
        if worktree is None:
            raise WorktreeError(f"No ArtyCode worktree called {name}; /worktree lists them.")
        if worktree.path == self.root:
            self.terminal.note("This session is already working there.")
            return True
        return self.move_to(worktree.path, f"Working in the worktree {worktree.name} ({worktree.branch}) at "
                                           f"{worktree.path} in a fresh conversation.")

    def chosen_worktree(self, name: str) -> Worktree:
        if name:
            found = find(self.root, name)
            if found is None:
                raise WorktreeError(f"No ArtyCode worktree called {name}; /worktree lists them.")
            return found
        here = next((worktree for worktree in listed(self.root) if worktree.path == self.root), None)
        if here is None:
            raise WorktreeError("Name the worktree to finish (/worktree finish <name>); this session isn't in one.")
        return here

    def finished(self, name: str) -> bool:
        worktree = self.chosen_worktree(name)
        main = repository(self.root).main
        changes = changes_in(worktree)
        if changes:
            raise WorktreeError(f"{worktree.name} has {len(changes)} uncommitted change"
                                f"{'' if len(changes) == 1 else 's'} in {worktree.path}. Commit them there (or put "
                                "them back) first; nothing was merged or removed.")
        choice = self.asked_choice(f"Finish {worktree.name} ({worktree.branch})?",
                                   (("m", "Merge it into the main folder's branch by fast-forward"),
                                    ("k", "Keep the branch unmerged for later"), ("n", "Not now (Enter)")),
                                   FINISH_ANSWERS)
        if choice == NOT_NOW:
            self.terminal.note("Left the worktree as it is.")
            return True
        merged = False
        if choice == MERGE:
            self.terminal.note(fast_forward(self.root, worktree), "green")
            merged = is_merged(self.root, worktree)
        self.offer_removal(worktree, merged, main)
        return self.after_finish(worktree, main)

    def offer_removal(self, worktree: Worktree, merged: bool, main: Path) -> None:
        if state_of(worktree) != []:
            self.terminal.note(f"Kept the folder {worktree.path}: it isn't clean.")
            return
        branch_part = f" and delete the merged branch {worktree.branch}" if merged else ""
        question = (f"Remove the folder {worktree.path}{branch_part}? Ignored files in it (build output and the "
                    "like) go with it." + ("" if merged else f" The branch {worktree.branch} is kept."))
        if self.asked_choice(question, REMOVE_CHOICES, YES_NO) != permissions.YES:
            self.terminal.note(f"Kept the folder {worktree.path}.")
            return
        self.terminal.note(remove(main, worktree, merged), "green")

    def after_finish(self, worktree: Worktree, main: Path) -> bool:
        if worktree.path != self.root:
            return True
        return self.move_to(main, f"Back in the main folder {main} in a fresh conversation.")

    def asked_choice(self, question: str, choices: tuple, answers: dict) -> str:
        if not self.terminal.console and not self.terminal.remote and not screen.is_interactive():
            self.terminal.note(f"{question} Not asked: there is no terminal to answer in.", "error")
            return answers[""]
        prompt = self.terminal.show_choices(question, choices)
        return self.terminal.answer(prompt, answers, question)[0]
