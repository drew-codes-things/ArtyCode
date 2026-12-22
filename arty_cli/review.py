import contextlib
import difflib
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from arty_cli import admin, link_safety, permissions, safe_git, screen, settings, switches, worktrees
from arty_cli.conversation import NOTE_ACK

SWITCH = "sandboxReview"
DIFF, APPLY = "diff", "apply"
RESULTS = (DIFF, APPLY)
COMMANDS = ("/diff", "/apply", "/discard")
NAME_LEAD = "review"
KEY_CHARS = 16
SHORT_COMMIT = 12
RECORD_FILE = "base.json"
COPY_FOLDER = "copy"
RECORD_VERSION = 1
GIT_SECONDS = 60
CHUNK_BYTES = 1 << 20
SHOWN_BYTES = 2 << 20
BINARY_PROBE_BYTES = 8000
MAX_DEPTH = 200
MAX_ENTRIES = 1_000_000
FILE, LINK, FOLDER, OTHER = "file", "link", "folder", "other"
BLOCKED = "blocked"
RECORD_MODE = 0o600
NEW_FILE_MODE = 0o666
NEW_PROGRAM_MODE = 0o777
NEW_FOLDER_MODE = 0o777
READ_BITS_TO_EXECUTE_SHIFT = 2
EXECUTE_BITS = 0o111
READ_BITS = 0o444
PERMISSION_BITS = 0o7777
OPEN_FOLDER = link_safety.flags("O_RDONLY", "O_DIRECTORY", "O_CLOEXEC")
FOLDER_FLAGS = link_safety.flags("O_RDONLY", "O_DIRECTORY", "O_CLOEXEC", "O_NOFOLLOW")
READ_FLAGS = link_safety.flags("O_RDONLY", "O_NOFOLLOW", "O_NONBLOCK", "O_CLOEXEC")
WRITE_FLAGS = link_safety.flags("O_WRONLY", "O_CREAT", "O_EXCL", "O_NOFOLLOW", "O_CLOEXEC")
TEMP_LEAD = ".arty-apply-"
TEMP_TOKEN_BYTES = 6
HARDENING = ("-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false")
INHERITED_GIT = "GIT_"
NOT_A_WORKTREE = "is not a working tree"
HELD_NAMES = frozenset(name.casefold() for name in (
    ".git", ".arty", ".gitattributes", ".gitmodules", ".gitconfig", ".lfsconfig", ".githooks", ".husky",
    ".pre-commit-config.yaml", ".pre-commit-hooks.yaml", "lefthook.yml", "lefthook.yaml", ".lefthook.yml",
    ".lefthook.yaml", "lefthook-local.yml", "lefthook-local.yaml", ".lefthook-local.yml", ".lefthook-local.yaml",
    ".lefthook", ".lefthook-local", ".overcommit.yml"))
HELD_NAME_PATTERN = re.compile(r"\.lintstagedrc(\..+)?|lint-staged\.config\..+|\.?simple-git-hooks(\..+)?"
                               r"|commitlint\.config\..+|\.commitlintrc(\..+)?|\.huskyrc(\..+)?|husky\.config\..+"
                               r"|\.?lefthook(-local)?(\..+)?|\.pre-commit-config\.ya?ml", re.IGNORECASE)
PACKAGE_FILE = "package.json"
GIT_HOOK_NAMES = ("applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit",
                  "prepare-commit-msg", "commit-msg", "post-commit", "pre-rebase", "post-checkout", "post-merge",
                  "pre-push", "pre-receive", "update", "proc-receive", "post-receive", "post-update",
                  "reference-transaction", "push-to-checkout", "pre-auto-gc", "post-rewrite", "sendemail-validate",
                  "fsmonitor-watchman", "post-index-change")
PACKAGE_HOOK_KEYS = ("simple-git-hooks", "lint-staged", "husky", "commitlint", "gitHooks", "ghooks", "pre-git",
                     *GIT_HOOK_NAMES, *(name.replace("-", "") for name in GIT_HOOK_NAMES))
PACKAGE_HOOK_GROUPS = {"config": ("ghooks", "pre-git"),
                       "scripts": (*GIT_HOOK_NAMES, *(name.replace("-", "") for name in GIT_HOOK_NAMES))}
CONFIG_UNREADABLE = ("git couldn't read your git settings ({said}), so ArtyCode can't tell which files they name; "
                     "nothing was applied. Fix the settings, then try again.")
GIT_PARTS = frozenset({"HEAD", "config", "config.worktree", "commondir", "gitdir", "objects", "refs", "hooks", "info",
                       "worktrees", "modules", "packed-refs", "index", "logs", "reftable", "shallow", "FETCH_HEAD",
                       "ORIG_HEAD", "description", "branches"})
GIT_HEAD = "HEAD"
IGNORED_RANGES = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5),
                  (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164),
                  (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3),
                  (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))
FORMAT_CATEGORY = "Cf"
TRAILING_STRIPPED = ". "
SETTING_PATHS = re.compile(r"core\.hookspath|include\.path|includeif\..*\.path", re.IGNORECASE | re.DOTALL)
HOOKS_SETTING = "core.hookspath"
COMMAND_SCOPE = "command"
FILE_ORIGIN = "file:"
CONFIG_FIELDS = 3
TOOL_CACHES = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
SUMMARY_MARKS = {"added": "A", "changed": "M", "deleted": "D"}
MAX_SUMMARY_LINES = 40
NO_DEVICE = "/dev/null"
YES_NO = worktrees.YES_NO
APPLY_CHOICES = (("y", "Yes, apply them"), ("n", "No, keep them in the copy (Enter)"))
DISCARD_CHOICES = (("y", "Yes, throw them away"), ("n", "No, keep them (Enter)"))
APPLY_LEAD = "(I brought the copy's changes into the project folder with /apply:)"
DISCARD_LEAD = "(I threw away the copy's changes with /discard; the copy starts again from the project folder:)"
NOT_IN_COPY = ("This session isn't working in a copy of the project, so there is nothing to show or apply. Start "
               "ArtyCode with --sandbox (or --sandbox-review) to work in one.")
NO_CHANGES = "The copy has no changes yet."
NOTHING_TO_APPLY = "Nothing in the copy can be applied."
MADE_GIT = ("Working in a copy of {real} at {copy} (a git worktree on the branch {branch}, made from the last commit; "
            "uncommitted changes in your folder aren't in it). Commands and edits change only the copy; /diff shows "
            "what changed, /apply brings it into your folder and /discard throws it away.")
MADE_PLAIN = ("Working in a copy of {real} at {copy}. Commands and edits change only the copy; /diff shows what "
              "changed, /apply brings it into your folder and /discard throws it away.")
CARRYING_ON = ("Carrying on in the copy of {real} at {copy}: it still holds changes not applied to your folder yet "
               "(/diff shows them, /apply brings them in, /discard throws them away).")
LEFT_PENDING = ("The copy at {copy} still holds changes not applied to {real}; they stay there, and ArtyCode with "
                "the sandbox in that folder carries on with them (/diff, /apply, /discard).")
HOLDS_STATE = ("{real} holds ArtyCode's own state folder ({place}), so it can't be copied into it; the sandbox works "
               "directly in the folder instead.")
LEFT_WITHOUT_RECORD = ("A copy of this project is already at {copy}, but ArtyCode's record of where it started "
                       "({record}) is missing, so its changes can't be told apart. Look at it and remove it (for a git "
                       "worktree: git worktree remove --force {copy} and git branch -D {branch}), then start again.")
BRANCH_MOVED = ("The copy's branch {branch} has commits beyond where the copy started, so ArtyCode leaves it alone. "
                "Merge what you want from it, delete it (git branch -D {branch}), then start again.")
BROKEN_RECORD = "ArtyCode's record of the copy ({record}) can't be read ({reason}). Remove {copy} and {record}."
UNSAVED_GIT = ("Not applied: your folder has unsaved changes in {paths} (they differ from commit {base}, where the "
               "copy started). Commit them or put them back, then /apply again; nothing was changed.")
UNSAVED_PLAIN = ("Not applied: {paths} changed in your folder since the copy was made. Put them back or bring the "
                 "copy's version over by hand; nothing was changed.")
CHANGED_IN_COPY = ("{path} changed in the copy after the changes were read (a command still running?), so it was not "
                   "applied. Look again with /diff, then /apply.")
FOLDERS_LEFT_EMPTY = "the folders the deletions left empty"
STOPPED = "Stopped at {path}: {reason}. {done}The rest is still only in the copy."
DONE_BEFORE = "Applied before that: {paths}. "
TOO_DEEP = "{path} in the copy is nested deeper than {depth} folders, so the copy can't be read."
TOO_MANY = "The copy holds more than {count} files and folders, so it can't be read."
UNREADABLE = "{path} in the copy can't be read ({reason}), so its changes can't be worked out."
NO_GIT = "git isn't installed (or isn't on PATH), so the copy's changes can't be checked against the project."
GIT_FAILED = "git {word} failed in {folder}: {said}"
GIT_SLOW = "git {word} took longer than {seconds} s in {folder} and was stopped."
IGNORE_UNKNOWN = "git couldn't say which new files it ignores ({said}), so all of them are listed."
HELD_HEADING = ("Never applied (they can make programs run when git or ArtyCode is used; copy them by hand if you "
                "want them):")
REFUSED_HEADING = "Not applied:"
IGNORED_LINE = "{count} new file{s} git ignores (build output and the like) are left in the copy."
LINK_NEVER = "a link (links are never applied; make it yourself if you want it)"
COPY_MOVED = ("The copy changed after these changes were shown (a command still running?), so nothing was applied. "
              "Look again with /diff, then /apply.")
SHOWN_AGAIN = "The copy changed since /diff (or /diff wasn't run), so this is everything /apply would bring in:"
WRITE_IN_REAL = ("Error: {path} is in your project folder or its git folder ({place}). This session works in a copy "
                 "of the project, so change {suggested} instead; /apply brings the copy's changes into your folder "
                 "after you look at them with /diff.")
NOT_PLAIN = "not a plain file or link"
LINKED_ON_THE_WAY = "a folder on its way in your project is a link or a file"
FOLDER_IN_THE_WAY = "a folder is in the way in your project"
NOT_ASKED = "{question} Not asked: there is no terminal to answer in."


class ReviewError(Exception):
    pass


class CopyImpossible(ReviewError):
    pass


@dataclass(frozen=True)
class Entry:
    kind: str
    digest: str
    executable: bool
    stamp: tuple = ()

    def same(self, other) -> bool:
        return (isinstance(other, Entry) and (self.kind, self.digest, self.executable)
                == (other.kind, other.digest, other.executable))


@dataclass(frozen=True)
class Layout:
    top: Path
    copy: Path
    worktree: str


@dataclass
class Job:
    real: Path
    copy: Path
    top: Path
    worktree: str
    base: str
    entries: dict
    shown: tuple = ()
    guarded: tuple = ()

    @property
    def branch(self) -> str:
        return worktrees.branch_of(self.worktree) if self.worktree else ""

    @property
    def record(self) -> Path:
        return record_path(self.real)


@dataclass(frozen=True)
class Change:
    path: str
    before: Entry | None
    after: Entry | None

    @property
    def kind(self) -> str:
        return "added" if self.before is None else "deleted" if self.after is None else "changed"


@dataclass
class Review:
    changes: list
    held: list
    refused: list
    ignored: int
    notes: list

    def is_empty(self) -> bool:
        return not (self.changes or self.held or self.refused)


def possible() -> bool:
    return sys.platform.startswith("linux")


def wanted(personal_folder: Path, asked: bool) -> bool:
    return asked or switches.value_in(Path(personal_folder) / switches.SETTINGS_FILE, SWITCH) is not False


def record_path(real: Path) -> Path:
    return settings.review_dir(Path(real).resolve()) / RECORD_FILE


def real_of(workspace) -> Path | None:
    job = getattr(workspace, "review", None)
    return job.real if job is not None else None


def scrubbed_environment(environ=os.environ) -> dict:
    return {name: value for name, value in environ.items() if not name.upper().startswith(INHERITED_GIT)}


def git(folder: Path, *words: str, given: str | None = None) -> subprocess.CompletedProcess:
    program = admin.system_program(admin.GIT_PROGRAM, Path(folder))
    if not program:
        raise ReviewError(NO_GIT)
    options = {"input": given} if given is not None else {}
    try:
        return safe_git.run([program, *HARDENING], list(words), environ=scrubbed_environment(), cwd=str(folder),
                            capture_output=True, text=True, errors="surrogateescape", timeout=GIT_SECONDS, **options)
    except subprocess.TimeoutExpired:
        raise ReviewError(GIT_SLOW.format(word=words[0], seconds=GIT_SECONDS, folder=folder)) from None
    except OSError as error:
        raise ReviewError(GIT_FAILED.format(word=words[0], folder=folder, said=error)) from None


def checked_git(folder: Path, *words: str) -> str:
    finished = git(folder, *words)
    if finished.returncode != 0:
        said = (finished.stderr or finished.stdout or "").strip() or f"exit code {finished.returncode}"
        raise ReviewError(GIT_FAILED.format(word=words[0], folder=folder, said=said))
    return finished.stdout or ""


def has_commits(real: Path) -> bool:
    if not admin.system_program(admin.GIT_PROGRAM, real):
        return False
    inside = git(real, "rev-parse", "--show-toplevel")
    if inside.returncode != 0 or not (inside.stdout or "").strip():
        return False
    return git(real, "rev-parse", "--verify", "--quiet", "HEAD").returncode == 0


def project_key(real: Path) -> str:
    return hashlib.sha256(str(real).encode("utf-8", "surrogateescape")).hexdigest()[:KEY_CHARS]


def planned(real: Path) -> Layout:
    place = settings.review_dir(real)
    if has_commits(real):
        try:
            repo = worktrees.repository(real)
        except worktrees.WorktreeError:
            repo = None
        if repo is not None:
            name = f"{NAME_LEAD}-{project_key(real)}"
            top = repo.folder / name
            return Layout(top, top / repo.subfolder, name)
    return Layout(place / COPY_FOLDER, place / COPY_FOLDER, "")


def opened(real: Path) -> tuple[Job, str]:
    real = Path(real).resolve()
    place = settings.review_dir(real)
    if Path(os.path.realpath(place)).is_relative_to(real):
        raise CopyImpossible(HOLDS_STATE.format(real=real, place=place))
    layout = planned(real)
    record = place / RECORD_FILE
    if record.exists():
        job = loaded(record, real, layout)
        if os.path.isdir(layout.copy) and not reviewed(job).is_empty():
            return job, CARRYING_ON.format(real=real, copy=job.copy)
        dropped(job)
    elif is_left_over(real, layout):
        raise ReviewError(LEFT_WITHOUT_RECORD.format(copy=layout.top, record=record,
                                                     branch=worktrees.branch_of(layout.worktree or NAME_LEAD)))
    job = made(real, layout)
    said = MADE_GIT if job.worktree else MADE_PLAIN
    return job, said.format(real=real, copy=job.copy, branch=job.branch)


def is_left_over(real: Path, layout: Layout) -> bool:
    if os.path.lexists(layout.top):
        return True
    return bool(layout.worktree) and worktrees.branch_exists(real, worktrees.branch_of(layout.worktree))


def made(real: Path, layout: Layout) -> Job:
    settings.review_dir(real).mkdir(parents=True, exist_ok=True)
    job = Job(real, layout.copy, layout.top, layout.worktree, "", {})
    try:
        if layout.worktree:
            created = worktrees.create(real, layout.worktree)
        else:
            copied(real, layout.copy)
    except (ReviewError, worktrees.WorktreeError, OSError, shutil.Error) as error:
        raise ReviewError(f"Couldn't make the copy of {real} at {layout.copy}: {error}") from None
    try:
        if layout.worktree:
            job.base = checked_git(real, "rev-parse", f"{worktrees.BRANCH_REFS}{created.branch}").strip()
            layout.copy.mkdir(parents=True, exist_ok=True)
        job.entries = files_only(scanned(job.copy, {}))
        saved(job)
    except (ReviewError, OSError) as error:
        dropped(job)
        raise ReviewError(f"Couldn't record the copy of {real} at {layout.copy}: {error}") from None
    return job


def special_names(folder: str, names: list[str]) -> list[str]:
    found = []
    for name in names:
        mode = os.lstat(os.path.join(folder, name)).st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
            found.append(name)
    return found


def copied(real: Path, copy: Path) -> None:
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(real, copy, symlinks=True, ignore=special_names)


def discarded(job: Job) -> Job:
    dropped(job)
    return made(job.real, planned(job.real))


def removed_tree(top: Path) -> None:
    def opened_up(_function, path, _error):
        parent = os.path.dirname(path)
        os.chmod(parent, stat.S_IRWXU)
        if os.path.isdir(path) and not os.path.islink(path):
            os.chmod(path, stat.S_IRWXU)
            shutil.rmtree(path)
        else:
            os.unlink(path)

    if os.path.lexists(top):
        handler = {"onexc": opened_up} if sys.version_info >= (3, 12) else {"onerror": opened_up}
        shutil.rmtree(top, **handler)


def dropped(job: Job) -> None:
    tip = None
    if job.worktree:
        tip = git(job.real, "rev-parse", "--verify", "--quiet", f"{worktrees.BRANCH_REFS}{job.branch}")
        if tip.returncode == 0 and (tip.stdout or "").strip() != job.base:
            raise ReviewError(BRANCH_MOVED.format(branch=job.branch))
    removed_tree(job.top)
    if job.worktree:
        finished = git(job.real, "worktree", "remove", "--force", str(job.top))
        if finished.returncode != 0 and NOT_A_WORKTREE not in (finished.stderr or ""):
            raise ReviewError(GIT_FAILED.format(word="worktree", folder=job.real, said=(finished.stderr or "").strip()))
        if tip.returncode == 0:
            checked_git(job.real, "branch", "-D", job.branch)
    with contextlib.suppress(FileNotFoundError):
        job.record.unlink()


def stamp_of(info: os.stat_result) -> tuple:
    return (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_dev)


def saved(job: Job) -> None:
    entries = {path: [entry.kind, entry.digest, entry.executable, list(entry.stamp)]
               for path, entry in job.entries.items()}
    text = json.dumps({"version": RECORD_VERSION, "worktree": job.worktree, "base": job.base, "entries": entries})
    record = job.record
    temporary = record.with_name(f"{record.name}.{secrets.token_hex(TEMP_TOKEN_BYTES)}")
    descriptor = os.open(temporary, WRITE_FLAGS, RECORD_MODE)
    with os.fdopen(descriptor, "w", encoding="utf-8", errors="surrogateescape") as handle:
        handle.write(text)
    os.replace(temporary, record)


def entry_from_record(value) -> Entry:
    kind, digest, executable, stamp = value
    if kind not in (FILE, LINK, OTHER) or not isinstance(digest, str) or not isinstance(stamp, list):
        raise ValueError("an entry has the wrong shape")
    return Entry(kind, digest, bool(executable), tuple(stamp))


def loaded(record: Path, real: Path, layout: Layout) -> Job:
    try:
        table = json.loads(record.read_text(encoding="utf-8", errors="surrogateescape"))
        if table.get("version") != RECORD_VERSION:
            raise ValueError("it was written by another version")
        entries = {str(path): entry_from_record(value) for path, value in table["entries"].items()}
        worktree, base = str(table.get("worktree") or ""), str(table.get("base") or "")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ReviewError(BROKEN_RECORD.format(record=record, reason=error, copy=layout.top)) from None
    if worktree != layout.worktree:
        raise ReviewError(BROKEN_RECORD.format(record=record, copy=layout.top,
                                               reason="it was made for a different kind of copy"))
    return Job(real, layout.copy, layout.top, worktree, base, entries)


def opened_folder(root: Path, parts) -> int:
    descriptor = os.open(root, OPEN_FOLDER)
    try:
        for part in parts:
            inner = os.open(part, FOLDER_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = inner
    except OSError:
        os.close(descriptor)
        raise
    return descriptor


def made_folder(root: Path, parts) -> int:
    descriptor = os.open(root, OPEN_FOLDER)
    try:
        for part in parts:
            try:
                inner = os.open(part, FOLDER_FLAGS, dir_fd=descriptor)
            except FileNotFoundError:
                os.mkdir(part, NEW_FOLDER_MODE, dir_fd=descriptor)
                inner = os.open(part, FOLDER_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = inner
    except OSError:
        os.close(descriptor)
        raise
    return descriptor


def split(path: str) -> tuple[list[str], str]:
    parts = path.split("/")
    return parts[:-1], parts[-1]


def write_all(descriptor: int, data) -> None:
    left = memoryview(data)
    while left:
        left = left[os.write(descriptor, left):]


def digest_of_open(descriptor: int) -> str:
    digest = hashlib.sha256()
    while chunk := os.read(descriptor, CHUNK_BYTES):
        digest.update(chunk)
    return digest.hexdigest()


def opened_regular(folder: int, name: str, info: os.stat_result | None = None) -> int:
    descriptor = os.open(name, READ_FLAGS, dir_fd=folder)
    now = os.fstat(descriptor)
    if not stat.S_ISREG(now.st_mode) or (info is not None and now.st_ino != info.st_ino):
        os.close(descriptor)
        raise ReviewError(UNREADABLE.format(path=name, reason="it changed while it was read"))
    return descriptor


def entry_from(folder: int, name: str, info: os.stat_result, known: Entry | None) -> Entry:
    stamp = stamp_of(info)
    if stat.S_ISLNK(info.st_mode):
        return Entry(LINK, os.readlink(name, dir_fd=folder), False, stamp)
    if stat.S_ISDIR(info.st_mode):
        return Entry(FOLDER, "", False, stamp)
    if not stat.S_ISREG(info.st_mode):
        return Entry(OTHER, "", False, stamp)
    executable = bool(info.st_mode & stat.S_IXUSR)
    if known is not None and known.kind == FILE and known.stamp == stamp and known.executable == executable:
        return known
    descriptor = opened_regular(folder, name, info)
    try:
        return Entry(FILE, digest_of_open(descriptor), executable, stamp)
    finally:
        os.close(descriptor)


def scanned(root: Path, known: dict) -> dict:
    found = {}
    try:
        descriptor = os.open(root, OPEN_FOLDER)
    except OSError as error:
        raise ReviewError(UNREADABLE.format(path=root, reason=error.strerror)) from None
    try:
        scan_folder(descriptor, "", known, found, 0)
    finally:
        os.close(descriptor)
    return found


def scan_folder(descriptor: int, prefix: str, known: dict, found: dict, depth: int) -> None:
    if depth > MAX_DEPTH:
        raise ReviewError(TOO_DEEP.format(path=prefix.rstrip("/"), depth=MAX_DEPTH))
    try:
        names = sorted(os.listdir(descriptor))
    except OSError as error:
        raise ReviewError(UNREADABLE.format(path=prefix.rstrip("/") or ".", reason=error.strerror)) from None
    for name in names:
        path = f"{prefix}{name}"
        if len(found) >= MAX_ENTRIES:
            raise ReviewError(TOO_MANY.format(count=MAX_ENTRIES))
        try:
            info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            found[path] = entry_from(descriptor, name, info, known.get(path))
            if found[path].kind == FOLDER:
                scan_child(descriptor, name, path, known, found, depth)
        except FileNotFoundError:
            continue
        except OSError as error:
            raise ReviewError(UNREADABLE.format(path=path, reason=error.strerror)) from None


def scan_child(descriptor: int, name: str, path: str, known: dict, found: dict, depth: int) -> None:
    child = os.open(name, FOLDER_FLAGS, dir_fd=descriptor)
    try:
        scan_folder(child, f"{path}/", known, found, depth + 1)
    finally:
        os.close(child)


def files_only(found: dict) -> dict:
    return {path: entry for path, entry in found.items() if entry.kind != FOLDER}


def state_at(root: Path, path: str):
    folders, name = split(path)
    try:
        folder = opened_folder(root, folders)
    except FileNotFoundError:
        return None
    except OSError:
        return BLOCKED
    try:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        return entry_from(folder, name, info, None)
    except FileNotFoundError:
        return None
    finally:
        os.close(folder)


def matches(state, before: Entry | None) -> bool:
    if state == BLOCKED:
        return False
    if before is None:
        return state is None
    return isinstance(state, Entry) and state.same(before)


def blocked_on_the_way(root: Path, path: str) -> bool:
    folders, _name = split(path)
    try:
        os.close(opened_folder(root, folders))
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def is_ignored_character(character: str) -> bool:
    point = ord(character)
    return (unicodedata.category(character) == FORMAT_CATEGORY
            or any(low <= point <= high for low, high in IGNORED_RANGES))


def matching_name(name: str) -> str:
    if name.isascii():
        return name.rstrip(TRAILING_STRIPPED).casefold()
    kept = "".join(character for character in unicodedata.normalize("NFKC", name)
                   if not is_ignored_character(character))
    return kept.rstrip(TRAILING_STRIPPED).casefold()


def matching_path(path: str) -> str:
    return "/".join(matching_name(part) for part in path.split("/")) if path else ""


FOLDED_GIT_PARTS = frozenset(matching_name(part) for part in GIT_PARTS)
FOLDED_HEAD = matching_name(GIT_HEAD)
FOLDED_PACKAGE = matching_name(PACKAGE_FILE)


def held_root(path: str, named: list[str], git_like: set[str]) -> str:
    parts = path.split("/")
    names = [matching_name(part) for part in parts]
    for at, name in enumerate(names):
        if name in HELD_NAMES or HELD_NAME_PATTERN.fullmatch(name):
            return "/".join(parts[:at + 1])
    folded = "/".join(names)
    for prefix in (matching_path(place) for place in named):
        if folded == prefix or folded.startswith(f"{prefix}/"):
            return "/".join(parts[:prefix.count("/") + 1])
        if prefix.startswith(f"{folded}/"):
            return path
    for at in range(len(parts) - 1, -1, -1):
        if "/".join(names[:at]) in git_like and names[at] in FOLDED_GIT_PARTS:
            return "/".join(parts[:at + 1])
    return ""


def folders_above(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:end]) for end in range(len(parts))]


def git_like_folders(job: Job, current: dict, changes: list) -> set[str]:
    found = {matching_path("/".join(split(path)[0])) for path in current
             if matching_name(split(path)[1]) == FOLDED_HEAD}
    asked = {folder for change in changes for folder in folders_above(change.path)}
    for folder in asked:
        if matching_path(folder) not in found and real_holds_head(job, folder):
            found.add(matching_path(folder))
    return found


def real_holds_head(job: Job, folder: str) -> bool:
    try:
        descriptor = opened_folder(job.real, folder.split("/") if folder else [])
    except OSError:
        return False
    try:
        return any(matching_name(name) == FOLDED_HEAD for name in os.listdir(descriptor))
    finally:
        os.close(descriptor)


def change_problem(job: Job, change: Change) -> str:
    after = change.after
    if after is not None and after.kind == OTHER:
        return NOT_PLAIN
    if after is not None and after.kind == LINK:
        return LINK_NEVER
    return LINKED_ON_THE_WAY if blocked_on_the_way(job.real, change.path) else ""


def work_top(job: Job) -> Path:
    found = git(job.real, "rev-parse", "--path-format=absolute", "--show-toplevel")
    top = (found.stdout or "").strip() if found.returncode == 0 else ""
    if job.worktree and not top:
        raise ReviewError(GIT_FAILED.format(word="rev-parse", folder=job.real, said=(found.stderr or "").strip()))
    return Path(top) if top else job.real


def config_records(job: Job) -> list[tuple[str, str, str, str]]:
    if not admin.system_program(admin.GIT_PROGRAM, job.real):
        return []
    listed = git(job.real, "config", "--list", "--show-scope", "--show-origin", "--null")
    if listed.returncode != 0:
        said = (listed.stderr or "").strip() or f"exit code {listed.returncode}"
        raise ReviewError(CONFIG_UNREADABLE.format(said=said))
    fields = (listed.stdout or "").split("\0")
    records = []
    for at in range(0, len(fields) - CONFIG_FIELDS + 1, CONFIG_FIELDS):
        scope, origin, pair = fields[at:at + CONFIG_FIELDS]
        name, _, value = pair.partition("\n")
        records.append((scope, origin, name, value))
    return records


def named_place(top: Path, origin: str, name: str, value: str) -> Path | None:
    if not value or not SETTING_PATHS.fullmatch(name):
        return None
    if name.lower() == HOOKS_SETTING:
        base = top
    elif origin.startswith(FILE_ORIGIN):
        base = (top / os.path.expanduser(origin[len(FILE_ORIGIN):])).parent
    else:
        return None
    return Path(os.path.normpath(base / os.path.expanduser(value)))


def setting_named_paths(job: Job) -> list[str]:
    records = config_records(job)
    top = work_top(job) if records else job.real
    found = []
    for scope, origin, name, value in records:
        place = None if scope == COMMAND_SCOPE else named_place(top, origin, name, value)
        if place is None:
            continue
        for seen in (place, Path(os.path.realpath(place))):
            if seen == job.real and name.lower() == HOOKS_SETTING:
                found.extend(GIT_HOOK_NAMES)
            elif seen.is_relative_to(job.real) and seen != job.real:
                found.append(seen.relative_to(job.real).as_posix())
    return list(dict.fromkeys(found))


def package_hooks(root: Path, path: str, entry) -> object:
    if not isinstance(entry, Entry) or entry.kind != FILE:
        return None
    try:
        table = json.loads(read_limited(root, path, SHOWN_BYTES))
    except (OSError, ReviewError, ValueError):
        return None
    if not isinstance(table, dict):
        return None
    found = {key: table.get(key) for key in PACKAGE_HOOK_KEYS}
    for group, keys in PACKAGE_HOOK_GROUPS.items():
        inner = table.get(group)
        found[group] = {key: inner.get(key) for key in keys} if isinstance(inner, dict) else None
    return found


def hooks_in_package_changed(job: Job, change: Change) -> bool:
    if matching_name(split(change.path)[1]) != FOLDED_PACKAGE or change.after is None:
        return False
    before = package_hooks(job.real, change.path, state_at(job.real, change.path))
    return package_hooks(job.copy, change.path, change.after) != before


def ignored_paths(job: Job, paths: list[str], notes: list[str]) -> set[str]:
    if not job.worktree:
        return {path for path in paths if any(part in TOOL_CACHES for part in path.split("/"))}
    asked = [path for path in paths if not blocked_on_the_way(job.real, path)]
    if not asked:
        return set()
    finished = git(job.real, "check-ignore", "-z", "--stdin", given="\0".join(asked) + "\0")
    if finished.returncode not in (0, 1):
        notes.append(IGNORE_UNKNOWN.format(said=(finished.stderr or "").strip() or finished.returncode))
        return set()
    return {path for path in (finished.stdout or "").split("\0") if path}


def changes_between(base: dict, current: dict) -> list[Change]:
    files = files_only(current)
    found = []
    for path in sorted(set(base) | set(files)):
        before, after = base.get(path), files.get(path)
        if before is None or after is None or not before.same(after):
            found.append(Change(path, before, after))
    return found


def reviewed(job: Job) -> Review:
    current = scanned(job.copy, job.entries)
    named = setting_named_paths(job)
    changes = changes_between(job.entries, current)
    git_like = git_like_folders(job, current, changes)
    notes, held, refused, kept = [], [], [], []
    for change in changes:
        root = held_root(change.path, named, git_like)
        if not root and hooks_in_package_changed(job, change):
            root = change.path
        problem = "" if root else change_problem(job, change)
        if root:
            held.append((root, change))
        elif problem:
            refused.append((change.path, problem))
        else:
            kept.append(change)
    ignored = ignored_paths(job, [change.path for change in kept if change.before is None]
                            + [root for root, change in held if change.before is None], notes)
    kept = [change for change in kept if change.path not in ignored]
    shown_held = list(dict.fromkeys(root for root, change in held if root not in ignored))
    return Review(kept, shown_held, refused, len(ignored), notes)


def renames(changes: list[Change]) -> dict[str, str]:
    added = {}
    for change in changes:
        if change.before is None and change.after.kind == FILE:
            added.setdefault(change.after.digest, change.path)
    found = {}
    for change in changes:
        if change.after is None and change.before.kind == FILE and change.before.digest in added:
            found[change.path] = added.pop(change.before.digest)
    return found


def read_limited(root: Path, path: str, limit: int) -> bytes:
    folders, name = split(path)
    folder = opened_folder(root, folders)
    try:
        descriptor = opened_regular(folder, name)
    finally:
        os.close(folder)
    try:
        return os.read(descriptor, limit + 1)
    finally:
        os.close(descriptor)


def shown_text(data: bytes) -> list[str] | None:
    if b"\0" in data[:BINARY_PROBE_BYTES] or len(data) > SHOWN_BYTES:
        return None
    try:
        return data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return None


def side(root: Path, change: Change, entry: Entry | None) -> bytes | None:
    if entry is None or entry.kind != FILE:
        return b""
    try:
        return read_limited(root, change.path, SHOWN_BYTES)
    except (OSError, ReviewError):
        return None


def is_not_what_was_scanned(data: bytes, entry: Entry | None) -> bool:
    return entry is not None and len(data) <= SHOWN_BYTES and hashlib.sha256(data).hexdigest() != entry.digest


def file_diff(job: Job, change: Change) -> list[str]:
    path = change.path
    before = side(job.real, change, change.before)
    after = side(job.copy, change, change.after)
    if before is None or after is None:
        return [f"{path}: can't be read to show it ({change.kind})"]
    if is_not_what_was_scanned(after, change.after):
        raise ReviewError(CHANGED_IN_COPY.format(path=path))
    old_lines, new_lines = shown_text(before), shown_text(after)
    if old_lines is None or new_lines is None:
        both = change.before is not None and change.after is not None
        sizes = f"{len(before)} -> {len(after)} bytes" if both else f"{len(before or after)} bytes"
        return [f"Binary file {path} {change.kind} ({sizes})"]
    old_name = f"a/{path}" if change.before is not None else NO_DEVICE
    new_name = f"b/{path}" if change.after is not None else NO_DEVICE
    lines = list(difflib.unified_diff(old_lines, new_lines, old_name, new_name, lineterm=""))
    return lines or [f"{path}: only whether it can be run changed"]


def change_lines(job: Job, change: Change) -> list[str]:
    before, after = change.before, change.after
    if (after and after.kind == LINK) or (before and before.kind == LINK and after is None):
        return [f"{change.path}: link to {after.digest}" if after else f"{change.path}: link removed"]
    lines = file_diff(job, change)
    if before and after and before.executable != after.executable:
        lines.append(f"{change.path}: {'can now be run' if after.executable else 'can no longer be run'}")
    if not matches(state_at(job.real, change.path), before):
        lines.insert(0, f"({change.path} differs in your folder from where the copy started, so /apply refuses it)")
    return lines


def tail_lines(found: Review) -> list[str]:
    lines = []
    if found.held:
        lines += ["", HELD_HEADING, *(f"  {path}" for path in found.held)]
    if found.refused:
        lines += ["", REFUSED_HEADING, *(f"  {path}: {reason}" for path, reason in found.refused)]
    if found.ignored:
        lines += ["", IGNORED_LINE.format(count=found.ignored, s="" if found.ignored == 1 else "s")]
    return lines + [*("" for _ in found.notes[:1]), *found.notes]


def diff_text(job: Job, found: Review) -> str:
    moved = renames(found.changes)
    arrivals = set(moved.values())
    lines = []
    for change in found.changes:
        if change.path in arrivals:
            continue
        if change.path in moved:
            lines.append(f"renamed {change.path} -> {moved[change.path]}")
            continue
        lines += change_lines(job, change)
    return "\n".join([*lines, *tail_lines(found)]).strip("\n")


def summary_lines(found: Review) -> list[str]:
    moved = renames(found.changes)
    arrivals = set(moved.values())
    lines = []
    for change in found.changes:
        if change.path in arrivals:
            continue
        if change.path in moved:
            lines.append(f"R {change.path} -> {moved[change.path]}")
        else:
            lines.append(f"{SUMMARY_MARKS[change.kind]} {change.path}")
    if len(lines) > MAX_SUMMARY_LINES:
        lines = [*lines[:MAX_SUMMARY_LINES], f"and {len(lines) - MAX_SUMMARY_LINES} more"]
    return lines


def unsaved(job: Job, found: Review) -> list[str]:
    return [change.path for change in found.changes if not matches(state_at(job.real, change.path), change.before)]


def written_mode(folder: int, name: str, after: Entry) -> tuple[int, int | None]:
    try:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return (NEW_PROGRAM_MODE if after.executable else NEW_FILE_MODE), None
    mode = info.st_mode & PERMISSION_BITS
    if after.executable:
        return NEW_FILE_MODE, mode | ((mode & READ_BITS) >> READ_BITS_TO_EXECUTE_SHIFT)
    return NEW_FILE_MODE, mode & ~EXECUTE_BITS


def copied_into(source: int, folder: int, name: str, change: Change) -> None:
    created, final = written_mode(folder, name, change.after)
    temporary = f"{TEMP_LEAD}{secrets.token_hex(TEMP_TOKEN_BYTES)}"
    target = os.open(temporary, WRITE_FLAGS, created, dir_fd=folder)
    digest = hashlib.sha256()
    try:
        while chunk := os.read(source, CHUNK_BYTES):
            digest.update(chunk)
            write_all(target, chunk)
        if final is not None:
            os.fchmod(target, final)
    finally:
        os.close(target)
    if digest.hexdigest() != change.after.digest:
        os.unlink(temporary, dir_fd=folder)
        raise ReviewError(CHANGED_IN_COPY.format(path=change.path))
    os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)


def copy_source(job: Job, change: Change) -> int:
    folders, name = split(change.path)
    try:
        folder = opened_folder(job.copy, folders)
    except OSError:
        raise ReviewError(CHANGED_IN_COPY.format(path=change.path)) from None
    try:
        return opened_regular(folder, name)
    except (OSError, ReviewError):
        raise ReviewError(CHANGED_IN_COPY.format(path=change.path)) from None
    finally:
        os.close(folder)


def written(job: Job, change: Change) -> None:
    folders, name = split(change.path)
    source = copy_source(job, change)
    try:
        folder = made_folder(job.real, folders)
        try:
            copied_into(source, folder, name, change)
        finally:
            os.close(folder)
    finally:
        os.close(source)


def deleted(job: Job, change: Change) -> None:
    folders, name = split(change.path)
    folder = opened_folder(job.real, folders)
    try:
        os.unlink(name, dir_fd=folder)
    finally:
        os.close(folder)


def has_folder(root: Path, path: str) -> bool:
    try:
        os.close(opened_folder(root, path.split("/")))
    except OSError:
        return False
    return True


def removed_empty_folders(job: Job, paths: list[str]) -> None:
    folders = {"/".join(path.split("/")[:end]) for path in paths for end in range(1, len(path.split("/")))}
    for folder in sorted(folders, key=lambda found: found.count("/"), reverse=True):
        if has_folder(job.copy, folder):
            continue
        parents, name = split(folder)
        try:
            parent = opened_folder(job.real, parents)
        except OSError:
            continue
        try:
            os.rmdir(name, dir_fd=parent)
        except OSError as error:
            if error.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT, errno.ENOTDIR):
                raise
        finally:
            os.close(parent)


def remembered(job: Job, done: list[Change]) -> None:
    for change in done:
        if change.after is None:
            job.entries.pop(change.path, None)
        else:
            job.entries[change.path] = change.after
    saved(job)


def snapshot_of(found: Review) -> tuple:
    def key(entry):
        return None if entry is None else (entry.kind, entry.digest, entry.executable)

    changes = tuple((change.path, key(change.before), key(change.after)) for change in found.changes)
    return changes, tuple(found.held), tuple(found.refused)


def applied(job: Job, found: Review) -> list[str]:
    if snapshot_of(reviewed(job)) != snapshot_of(found):
        raise ReviewError(COPY_MOVED)
    conflicts = unsaved(job, found)
    if conflicts:
        template = UNSAVED_GIT if job.worktree else UNSAVED_PLAIN
        raise ReviewError(template.format(paths=", ".join(conflicts), base=job.base[:SHORT_COMMIT]))
    removals = sorted((change for change in found.changes if change.after is None),
                      key=lambda change: change.path.count("/"), reverse=True)
    writes = [change for change in found.changes if change.after is not None]
    done = []
    try:
        for change in removals:
            deleted(job, change)
            done.append(change)
        removed_empty_folders(job, [change.path for change in removals])
        for change in writes:
            written(job, change)
            done.append(change)
    except (OSError, ReviewError) as error:
        remembered(job, done)
        stopped_at = next((change.path for change in found.changes if change not in done), FOLDERS_LEFT_EMPTY)
        before = DONE_BEFORE.format(paths=", ".join(change.path for change in done)) if done else ""
        reason = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
        raise ReviewError(STOPPED.format(path=stopped_at, reason=reason, done=before)) from None
    remembered(job, done)
    return summary_lines(found)


def mirrored(job: Job, path: str) -> None:
    folders, name = split(path)
    source_folder = opened_folder(job.real, folders)
    try:
        source = opened_regular(source_folder, name)
    finally:
        os.close(source_folder)
    try:
        data = b"".join(iter(lambda: os.read(source, CHUNK_BYTES), b""))
    finally:
        os.close(source)
    folder = made_folder(job.copy, folders)
    try:
        temporary = f"{TEMP_LEAD}{secrets.token_hex(TEMP_TOKEN_BYTES)}"
        target = os.open(temporary, WRITE_FLAGS, NEW_FILE_MODE, dir_fd=folder)
        try:
            write_all(target, data)
        finally:
            os.close(target)
        os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        job.entries[path] = entry_from(folder, name, info, None)
    finally:
        os.close(folder)
    saved(job)


def asked(terminal, question: str, choices: tuple) -> str:
    if not terminal.console and not terminal.remote and not screen.is_interactive():
        terminal.note(NOT_ASKED.format(question=question), "error")
        return permissions.NO
    prompt = terminal.show_choices(question, choices)
    return terminal.answer(prompt, YES_NO, question)[0]


def headless_end(workspace, wanted_result: str, answered: bool) -> tuple[str, bool]:
    job = workspace.review
    workspace.stop_jobs()
    try:
        found = reviewed(job)
        if wanted_result == DIFF:
            return diff_text(job, found) or NO_CHANGES, True
        if not answered:
            return f"Not applied: the answer didn't finish. The changes stay in the copy at {job.copy}.", False
        if not found.changes:
            return "\n".join([NOTHING_TO_APPLY, *tail_lines(found)]).strip(), True
        lines = applied(job, found)
    except ReviewError as error:
        return str(error), False
    return "\n".join([f"Applied to {job.real}:", *lines, *tail_lines(found)]), True


def guarded_places(job: Job) -> tuple:
    if not job.guarded:
        places = [job.real]
        if job.worktree:
            common = git(job.real, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir",
                         "--git-common-dir")
            places += [Path(line) for line in (common.stdout or "").splitlines() if line]
        job.guarded = tuple(dict.fromkeys(Path(os.path.realpath(place)) for place in places))
    return job.guarded


def write_refusal(workspace, path: str) -> str:
    job = getattr(workspace, "review", None)
    if job is None or not path:
        return ""
    written_path = workspace.as_written(path)
    seen = (written_path, Path(os.path.realpath(written_path)))
    if all(place.is_relative_to(job.top) for place in seen):
        return ""
    for guarded in guarded_places(job):
        if any(place.is_relative_to(guarded) for place in seen):
            inside = next((place for place in seen if place.is_relative_to(job.real)), None)
            suggested = job.copy / inside.relative_to(job.real) if inside is not None else job.copy
            return WRITE_IN_REAL.format(path=written_path, place=guarded, suggested=suggested)
    return ""


def left_note(job: Job) -> str:
    try:
        return "" if reviewed(job).is_empty() else LEFT_PENDING.format(copy=job.copy, real=job.real)
    except ReviewError as error:
        return str(error)


class Commands:
    def __init__(self, session):
        self.session = session
        self.terminal = session.terminal
        self.workspace = session.workspace

    def run(self, name: str, rest: str = "") -> bool:
        job = getattr(self.workspace, "review", None)
        if job is None:
            self.terminal.note(NOT_IN_COPY, "error")
            return True
        actions = {"/diff": self.show_diff, "/apply": self.apply, "/discard": self.discard}
        try:
            actions[name](job)
        except (ReviewError, worktrees.WorktreeError) as error:
            self.terminal.note(str(error), "error")
        return True

    def show_diff(self, job: Job) -> None:
        self.workspace.stop_jobs()
        found = reviewed(job)
        if found.is_empty():
            self.terminal.note(NO_CHANGES)
            return
        text = diff_text(job, found)
        job.shown = snapshot_of(found)
        self.terminal.show_output(text + "\n")

    def apply(self, job: Job) -> None:
        self.workspace.stop_jobs()
        found = reviewed(job)
        if not found.changes:
            self.terminal.note("\n".join([NOTHING_TO_APPLY, *tail_lines(found)]).strip())
            return
        if snapshot_of(found) != job.shown:
            text = diff_text(job, found)
            self.terminal.note(SHOWN_AGAIN)
            self.terminal.show_output(text + "\n")
            job.shown = snapshot_of(found)
        else:
            for line in summary_lines(found):
                self.terminal.note(f"  {line}")
        count = len(found.changes)
        question = f"Apply these {count} change{'' if count == 1 else 's'} to {job.real}?"
        if asked(self.terminal, question, APPLY_CHOICES) != permissions.YES:
            self.terminal.note("Kept them in the copy.")
            return
        lines = applied(job, found)
        self.terminal.note(f"Applied to {job.real}.", "green")
        for line in tail_lines(found):
            self.terminal.note(line)
        self.aside(APPLY_LEAD, "\n".join(lines))

    def discard(self, job: Job) -> None:
        question = f"Throw away every change in the copy at {job.copy} and start it again from {job.real}?"
        if asked(self.terminal, question, DISCARD_CHOICES) != permissions.YES:
            self.terminal.note("Kept the copy as it is.")
            return
        self.workspace.stop_jobs()
        self.workspace.review = discarded(job)
        self.workspace.seen.clear()
        self.workspace.checkpoints.clear()
        self.workspace.undone.clear()
        self.terminal.note(f"Started the copy again from {job.real}.", "green")
        self.aside(DISCARD_LEAD, f"The copy at {job.copy} now matches {job.real}; read files again before changing "
                                 "them.")

    def aside(self, lead: str, text: str) -> None:
        self.session.messages.append({"role": "user", "content": f"{lead}\n{text}"})
        self.session.messages.append({"role": "assistant", "content": NOTE_ACK})
        self.session.remember()
