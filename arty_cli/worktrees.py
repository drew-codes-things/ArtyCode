import re
import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path

from arty_cli import admin, lint, permissions, safe_git, sandbox, screen, tools

GIT_SECONDS = 60
BRANCH_PREFIX = sandbox.WORKTREE_BRANCH_PREFIX
BRANCH_REFS = "refs/heads/"
FOLDER_SUFFIX = sandbox.WORKTREES_FOLDER_SUFFIX
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
LOCK_SUFFIX = ".lock"
NAME_TOKEN_BYTES = 3
TASK_LEAD, HELPER_LEAD = "task", "helper"
WORKTREE_FIELD, BRANCH_FIELD, HEAD_FIELD = "worktree ", "branch ", "HEAD "
RESERVED_NAMES = frozenset({"con", "prn", "aux", "nul", *(f"{device}{number}" for device in ("com", "lpt")
                                                          for number in range(1, 10))})
GIT_HEAD_NAME = "head"
BASE_SETTING = sandbox.WORKTREE_BASE_SETTING
MAX_LISTED_COMMITS = 20
NAME_RULE = ("Worktree names are 1 to 40 letters, digits, '.', '_' or '-', starting with a letter or digit, without "
             "'..' and not ending in '.lock' or '.'. HEAD and Windows device names (con, nul, com1, lpt1 and the "
             "like) aren't allowed.")
USAGE = ("Use /worktree to list them, /worktree new [name] to start one, /worktree open <name> to work in one, or "
         "/worktree finish [name] to merge one back or leave its branch.")
MERGE, KEEP, NOT_NOW = "merge", "keep", "not now"
YES_NO = {"y": permissions.YES, "yes": permissions.YES, "n": permissions.NO, "no": permissions.NO,
          "": permissions.NO}
FINISH_ANSWERS = {"m": MERGE, "merge": MERGE, "k": KEEP, "keep": KEEP, "n": NOT_NOW, "no": NOT_NOW, "": NOT_NOW}
REMOVE_CHOICES = (("y", "Yes, remove it"), ("n", "No, keep the folder (Enter)"))
HELPER_NOTE = ("The helper worked in its own git worktree, {path}, on branch {branch}, started from this folder's "
               "last commit (uncommitted edits here were not in it). Its changes are there, not in this folder. Look "
               "at them with git -C {path} status and git -C {path} diff; once they are committed there, /worktree "
               "finish {name} merges them into this folder's branch by fast-forward.")
HELPER_UNCHANGED = "The helper changed nothing in its worktree, so the worktree and its branch were removed."
HELPER_KEPT_IGNORED = ("The helper changed no tracked files and committed nothing, but its worktree {path} holds files "
                       "git ignores ({files}), so ArtyCode kept it rather than delete them. Once you have looked at "
                       "them, remove it with git worktree remove {path} and git branch -d {branch}.")
IGNORED_MARK = "!! "
MAX_IGNORED_SHOWN = 5
HELPER_IN_COPY = ("Error: a helper can't work in its own worktree while this session works in a copy of the project "
                  "(its changes would skip /diff and /apply). Hand it the job without worktree.")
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
    subfolder: Path = Path(".")

    @property
    def folder(self) -> Path:
        return self.main.parent / f"{self.main.name}{FOLDER_SUFFIX}"

    def inside(self, top: Path) -> Path:
        found = top / self.subfolder
        return found if found.is_dir() else top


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


def is_reserved_name(name: str) -> bool:
    return name.split(".")[0].lower() in RESERVED_NAMES or name.lower() == GIT_HEAD_NAME


def is_good_name(name: str) -> bool:
    return (bool(NAME_PATTERN.fullmatch(name)) and ".." not in name and not name.endswith(LOCK_SUFFIX)
            and not name.endswith(".") and not is_reserved_name(name))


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


def subfolder_of(root: Path, top: Path) -> Path:
    start = Path(root).resolve()
    return start.relative_to(top) if start.is_relative_to(top) else Path(".")


def repository(root: Path) -> Repository:
    here = checked(root, "rev-parse", "--show-toplevel").strip()
    if not here:
        raise WorktreeError(f"{root} isn't in a git repository, so it can't have worktrees.")
    entries = listed_entries(checked(root, "worktree", "list", "--porcelain"))
    if not entries or entries[0].get("bare"):
        raise WorktreeError("This repository has no main working folder (it is bare), so ArtyCode won't add "
                            "worktrees to it.")
    top = Path(here).resolve()
    return Repository(Path(entries[0]["path"]).resolve(), top, subfolder_of(root, top))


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


def base_setting(branch: str) -> str:
    return f"branch.{branch}.{BASE_SETTING}"


def record_base(root: Path, branch: str, base: str) -> None:
    if base:
        checked(root, "config", "--local", base_setting(branch), base)


def base_of(root: Path, branch: str) -> str:
    finished = git(root, "config", "--local", "--get", base_setting(branch))
    return (finished.stdout or "").strip() if finished.returncode == 0 else ""


def free_folder(repo: Repository, name: str) -> Path:
    path = repo.folder / name
    if path.exists():
        raise WorktreeError(f"{path} already exists, so nothing was made there. Pick another name.")
    try:
        repo.folder.mkdir(exist_ok=True)
    except OSError as error:
        raise WorktreeError(f"Couldn't make the worktrees folder {repo.folder}: {error}") from None
    return path


def create(root: Path, name: str = "") -> Worktree:
    name = name or new_name()
    if not is_good_name(name):
        raise WorktreeError(NAME_RULE)
    repo = repository(root)
    branch = branch_of(name)
    if branch_exists(repo.here, branch):
        raise WorktreeError(f"The branch {branch} already exists. /worktree open {name} works in it (and makes its "
                            "folder again when ArtyCode kept the branch); otherwise pick another name.")
    path = free_folder(repo, name)
    checked(repo.here, "worktree", "add", "-b", branch, str(path), "HEAD")
    record_base(repo.here, branch, current_branch(repo.here))
    return Worktree(name, path.resolve(), branch)


def reopened(root: Path, name: str) -> Worktree | None:
    if not is_good_name(name):
        return None
    repo = repository(root)
    branch = branch_of(name)
    if not branch_exists(repo.here, branch) or not base_of(repo.here, branch):
        return None
    path = free_folder(repo, name)
    checked(repo.here, "worktree", "add", str(path), branch)
    return Worktree(name, path.resolve(), branch)


def opened_worktree(root: Path, name: str) -> Worktree:
    found = find(root, name) or reopened(root, name)
    if found is None:
        raise WorktreeError(f"No ArtyCode worktree or kept branch called {name}; /worktree lists them.")
    return found


def ignored_in(worktree: Worktree) -> list[str]:
    lines = checked(worktree.path, "status", "--porcelain", "--ignored", "--untracked-files=normal").splitlines()
    return [line[len(IGNORED_MARK):] for line in lines if line.startswith(IGNORED_MARK)]


def kept_for_ignored_note(worktree: Worktree, ignored: list[str]) -> str:
    shown = ", ".join(ignored[:MAX_IGNORED_SHOWN])
    more = len(ignored) - MAX_IGNORED_SHOWN
    files = f"{shown} and {more} more" if more > 0 else shown
    return HELPER_KEPT_IGNORED.format(path=worktree.path, files=files, branch=worktree.branch)


def changes_in(worktree: Worktree) -> list[str]:
    return [line for line in checked(worktree.path, "status", "--porcelain", "--untracked-files=normal").splitlines()
            if line.strip()]


def current_branch(root: Path) -> str:
    finished = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    return (finished.stdout or "").strip() if finished.returncode == 0 else ""


def commits_ahead(root: Path, base: str, branch: str) -> int:
    counted = checked(root, "rev-list", "--count", f"{BRANCH_REFS}{base}..{BRANCH_REFS}{branch}").strip()
    return int(counted) if counted.isdigit() else 0


def folder_on(root: Path, branch: str) -> Path | None:
    entries = listed_entries(checked(root, "worktree", "list", "--porcelain"))
    return next((Path(entry["path"]).resolve() for entry in entries if entry.get("branch") == branch), None)


def merge_target(root: Path, worktree: Worktree) -> tuple[str, Path]:
    base = base_of(root, worktree.branch)
    if not base:
        raise WorktreeError(f"It isn't recorded which branch {worktree.branch} was made from, so ArtyCode won't "
                            f"merge it. Merge it yourself with git merge --ff-only {worktree.branch} on the branch "
                            "you want.")
    folder = folder_on(root, base)
    if folder is None:
        raise WorktreeError(f"{worktree.branch} was made from {base}, which isn't checked out in any folder, so "
                            f"there is nothing to fast-forward. Check {base} out, then finish again.")
    return base, folder


def commits_to_merge(root: Path, base: str, branch: str) -> list[str]:
    return [line for line in checked(root, "log", "--format=%h %s",
                                     f"{BRANCH_REFS}{base}..{BRANCH_REFS}{branch}").splitlines() if line.strip()]


def fast_forward(root: Path, worktree: Worktree) -> str:
    base, folder = merge_target(root, worktree)
    if commits_ahead(folder, base, worktree.branch) == 0:
        return f"{worktree.branch} has no commits that {base} lacks, so there was nothing to merge."
    checked(folder, "merge", "--ff-only", "--no-edit", worktree.branch)
    return f"Merged {worktree.branch} into {base} by fast-forward in {folder}."


def is_merged(root: Path, worktree: Worktree) -> bool:
    base = base_of(root, worktree.branch)
    return bool(base) and commits_ahead(root, base, worktree.branch) == 0


def remove(root: Path, worktree: Worktree, delete_in: Path | None) -> str:
    repo = repository(root)
    checked(repo.main, "worktree", "remove", str(worktree.path))
    said = f"Removed the worktree folder {worktree.path}."
    if delete_in is not None:
        checked(delete_in, "branch", "-d", worktree.branch)
        said += f" Deleted the merged branch {worktree.branch}."
    if repo.folder.is_dir() and not any(repo.folder.iterdir()):
        repo.folder.rmdir()
    return said


def opened_for_flag(root: Path, name: str) -> tuple[Worktree, bool]:
    if name:
        found = find(root, name) or reopened(root, name)
        if found is not None:
            return found, False
    return create(root, name), True


def linted_like(checker, root: Path, box):
    if checker is None:
        return None
    return lint.Checker(root, timeout_seconds=checker.timeout_seconds,
                        confine=box.confined_program if box is not None else None,
                        diagnostics=checker.diagnostics, go_vet=checker.go_vet)


def helper_workspace(parent, root: Path):
    found = tools.Workspace(root)
    found.max_command_seconds = parent.max_command_seconds
    found.result_chars = parent.result_chars
    box = getattr(parent, "sandbox", None)
    if box is not None:
        found.sandbox = sandbox.Sandbox(found.root, box.choice, home=box.home, secret_paths=box.secret_paths)
    found.lint = linted_like(parent.lint, found.root, found.sandbox)
    found.rules, found.receipts, found.finishing = parent.rules, parent.receipts, parent.finishing
    for shared in ("finish_check", "claim_check"):
        if hasattr(parent, shared):
            setattr(found, shared, getattr(parent, shared))
    return found


@dataclass(frozen=True)
class HelperPlace:
    worktree: Worktree
    workspace: object
    start: str
    session_folder: Path


def helper_worktree(parent, helper_name: str) -> HelperPlace:
    repo = repository(parent.root)
    worktree = create(parent.root, new_name(f"{HELPER_LEAD}-{helper_name}"[:30]))
    workspace = helper_workspace(parent, repo.inside(worktree.path))
    parent.helper_workspaces.append(workspace)
    start = checked(worktree.path, "rev-parse", "HEAD").strip()
    return HelperPlace(worktree, workspace, start, repo.here)


def is_unchanged(place: HelperPlace) -> bool:
    return not changes_in(place.worktree) and checked(place.worktree.path, "rev-parse", "HEAD").strip() == place.start


def helper_finished(parent, place: HelperPlace) -> str:
    place.workspace.stop_jobs()
    if place.workspace in parent.helper_workspaces:
        parent.helper_workspaces.remove(place.workspace)
    try:
        if is_unchanged(place):
            ignored = ignored_in(place.worktree)
            if ignored:
                return kept_for_ignored_note(place.worktree, ignored)
            remove(place.session_folder, place.worktree, place.session_folder)
            return HELPER_UNCHANGED
    except WorktreeError as error:
        return f"{helper_note(place.worktree)} (It changed nothing, but its worktree couldn't be removed: {error})"
    return helper_note(place.worktree)


def helper_note(worktree: Worktree) -> str:
    return HELPER_NOTE.format(path=worktree.path, branch=worktree.branch, name=worktree.name)


def is_here(worktree: Worktree, here: Path) -> bool:
    return Path(here).is_relative_to(worktree.path)


def shown_line(worktree: Worktree, here: Path, changes: list[str] | None) -> str:
    state = "can't read its state" if changes is None else (
        "clean" if not changes else f"{len(changes)} uncommitted change{'' if len(changes) == 1 else 's'}")
    marker = "  (this session)" if is_here(worktree, here) else ""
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
        folder = repository(self.root).inside(worktree.path)
        return self.move_to(folder, f"Made the worktree {worktree.name} at {worktree.path} on the new branch "
                                    f"{worktree.branch} (from this folder's last commit; uncommitted changes here "
                                    "are not in it). Carrying on there in a fresh conversation.")

    def opened(self, name: str) -> bool:
        worktree = opened_worktree(self.root, name)
        if is_here(worktree, self.root):
            self.terminal.note("This session is already working there.")
            return True
        folder = repository(self.root).inside(worktree.path)
        return self.move_to(folder, f"Working in the worktree {worktree.name} ({worktree.branch}) at "
                                    f"{worktree.path} in a fresh conversation.")

    def chosen_worktree(self, name: str) -> Worktree:
        if name:
            found = find(self.root, name)
            if found is None:
                raise WorktreeError(f"No ArtyCode worktree called {name}; /worktree lists them.")
            return found
        here = next((worktree for worktree in listed(self.root) if is_here(worktree, self.root)), None)
        if here is None:
            raise WorktreeError("Name the worktree to finish (/worktree finish <name>); this session isn't in one.")
        return here

    def finished(self, name: str) -> bool:
        worktree = self.chosen_worktree(name)
        repo = repository(self.root)
        changes = changes_in(worktree)
        if changes:
            raise WorktreeError(f"{worktree.name} has {len(changes)} uncommitted change"
                                f"{'' if len(changes) == 1 else 's'} in {worktree.path}. Commit them there (or put "
                                "them back) first; nothing was merged or removed.")
        target = self.shown_merge(worktree)
        merging = (("m", f"Merge it into {target[0]} by fast-forward"),) if target else ()
        answers = FINISH_ANSWERS if target else {key: value for key, value in FINISH_ANSWERS.items() if value != MERGE}
        choice = self.asked_choice(f"Finish {worktree.name} ({worktree.branch})?",
                                   (*merging, ("k", "Keep the branch unmerged for later"), ("n", "Not now (Enter)")),
                                   answers)
        if choice == NOT_NOW:
            self.terminal.note("Left the worktree as it is.")
            return True
        merged = False
        if choice == MERGE:
            self.terminal.note(fast_forward(self.root, worktree), "green")
            merged = is_merged(self.root, worktree)
        self.offer_removal(worktree, target[1] if merged and target else None, repo.main)
        return self.after_finish(worktree, repo, target[1] if target else repo.main)

    def shown_merge(self, worktree: Worktree) -> tuple[str, Path] | None:
        try:
            base, folder = merge_target(self.root, worktree)
        except WorktreeError as error:
            self.terminal.note(str(error), "error")
            return None
        commits = commits_to_merge(folder, base, worktree.branch)
        if not commits:
            self.terminal.note(f"{worktree.branch} has no commits that {base} lacks.")
            return base, folder
        count = f"{len(commits)} commit{'' if len(commits) == 1 else 's'}"
        self.terminal.note(f"Merging would fast-forward {base} in {folder} by {count}:")
        for line in commits[:MAX_LISTED_COMMITS]:
            self.terminal.note(f"  {line}")
        if len(commits) > MAX_LISTED_COMMITS:
            self.terminal.note(f"  and {len(commits) - MAX_LISTED_COMMITS} more")
        return base, folder

    def offer_removal(self, worktree: Worktree, delete_in: Path | None, main: Path) -> None:
        if state_of(worktree) != []:
            self.terminal.note(f"Kept the folder {worktree.path}: it isn't clean.")
            return
        branch_part = f" and delete the merged branch {worktree.branch}" if delete_in else ""
        question = (f"Remove the folder {worktree.path}{branch_part}? Ignored files in it (build output and the "
                    "like) go with it." + ("" if delete_in else f" The branch {worktree.branch} is kept."))
        if self.asked_choice(question, REMOVE_CHOICES, YES_NO) != permissions.YES:
            self.terminal.note(f"Kept the folder {worktree.path}.")
            return
        self.terminal.note(remove(main, worktree, delete_in), "green")

    def after_finish(self, worktree: Worktree, repo: Repository, back_to: Path) -> bool:
        if not is_here(worktree, self.root):
            return True
        folder = repo.inside(back_to)
        return self.move_to(folder, f"Back in {folder} in a fresh conversation.")

    def asked_choice(self, question: str, choices: tuple, answers: dict) -> str:
        if not self.terminal.console and not self.terminal.remote and not screen.is_interactive():
            self.terminal.note(f"{question} Not asked: there is no terminal to answer in.", "error")
            return answers[""]
        prompt = self.terminal.show_choices(question, choices)
        return self.terminal.answer(prompt, answers, question)[0]
