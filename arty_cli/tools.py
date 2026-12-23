import collections
import contextlib
import contextvars
import difflib
import errno
import fnmatch
import hashlib
import json
import math
import os
import queue
import re
import shlex
import signal
import stat
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from arty_cli import admin, asked_call, docked, held_windows, link_safety, own_files, settings, wake, webfetch

DEFAULT_RESULT_CHARS = 16_000
TRANSCRIPT_TOOL = "search_transcripts"
AVERAGE_LINE_CHARS = 40
DEFAULT_READ_LINES = 250
MAX_OUTLINE_ENTRIES = 60
MAX_OUTLINE_LINE_CHARS = 90
OUTLINE_LEAD = "Outline (line: definition; read from one with offset):"
DEFINITION_LINE = re.compile(r"^ {0,4}(?:export\s+(?:default\s+)?)?(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?"
                             r"(?:def|class|function\*?|func|fn|struct|enum|trait|interface|impl|module)\s+[A-Za-z_$]")
MAX_LINE_CHARS = 2000
MAX_LISTED_FILES = 500
MAX_SEARCH_MATCHES = 200
MAX_SEARCHED_FILE_BYTES = 2_000_000
OUTPUT_HEAD_SHARE = 0.4
DEFAULT_COMMAND_SECONDS = 120
WINDOWS_INTERRUPT_POLL_SECONDS = 0.25
MAX_COMMAND_SECONDS = 1800
DEFAULT_OUTPUT_WAIT_SECONDS = 5
JOB_POLL_SECONDS = 0.1
STILL_RUNNING = "still running"
NO_WAKE = (False, "", None)
WAKE_NEEDS_BACKGROUND = "wake_on_exit, wake_on_match and wake_when_quiet need background: true"
STOPPED_OUTPUT_SECONDS = 3
STRAY_OUTPUT_NOTE = "\n[a process it started is still running and holding the output, so the rest wasn't read]"
MAX_JOB_OUTPUT_CHARS = 200_000
GLOB_CHARACTERS = set("*?[")
ANY_FOLDERS = "**"
WINDOWS_LINE_END = "\r\n"
UNIX_LINE_END = "\n"
SKIPPED_FOLDERS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
                   ".pytest_cache", ".gradle", "build", "dist"}
NOT_TEXT_COMMAND = "command must be text"
WRONG_TYPE_ECHO_CHARS = 80
NUMBER_TEXT = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
FRACTIONAL_NUMBERS = ("wait_seconds",)
COMMAND_TOOLS = ("run_command", docked.START_TOOL)
CHANGING_TOOLS = ("write_file", "edit_file", "multi_edit", "notebook_edit")
NOTEBOOK_SUFFIX = ".ipynb"
CELL_TYPES = ("code", "markdown", "raw")
EDIT_MODES = ("replace", "insert", "delete")
CELL_IDS_FROM_MINOR = 5
CELL_ID_CHARS = 8
TEXT_OUTPUT = "text/plain"
TODO_MARKS = {"pending": "[ ]", "in_progress": "[~]", "done": "[x]"}
EXISTING_FILE_REFUSAL = ("{path} already exists, so write_file left it alone. Change it with edit_file: read it, "
                         "copy the exact lines to change with 2 or 3 lines around them as old_text. Set "
                         "overwrite to true only to replace the whole file.")
NOTHING_TO_UNDO = "There is nothing to undo."
NOTHING_TO_REDO = "There is nothing to redo."
MAX_CHECKPOINTS = 100
NEW_FILE_MODE = 0o666
POWERSHELL_EXIT_CODE = "\nif (-not $?) { if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }"
OWN_HIDDEN_CONSOLE = 0x08000000
POWERSHELL_UTF8_OUTPUT = "try { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) } catch { }; "
TEMPORARY_FILE_FLAGS = link_safety.flags("O_WRONLY", "O_CREAT", "O_EXCL", "O_NOFOLLOW")
TRUE_WORDS = ("true", "yes", "1")
JSON_TYPES = {"array": list, "object": dict}
CLOSEST_CONTEXT_LINES = 2
CLOSEST_CANDIDATES = 20
MIN_CLOSENESS = 0.5
ECHO_CONTEXT_LINES = 3
MAX_ECHO_LINES = 30
NOT_FOUND = "old_text was not found"
BARE_MISS = f"{NOT_FOUND}; read the file again and copy the text exactly"
LINKED_PLACE = "{place} is a link (to {target}), so ArtyCode doesn't write through it"
LINKED_WHILE_WRITING = ("a folder on the way to {place} is a link or changed while ArtyCode was writing, so nothing was "
                        "written")
CHANGED_SINCE_SHOWN = ("{path} changed after this edit was shown, so nothing was written. Read the file, then send the edit "
                       "again")
NOT_SHOWN = ("{path} could not be changed this way when the user was asked ({reason}), so the edit was not shown and "
             "nothing was written. Read the file, then send the edit again")
FOLDER_CHANGED = ("the folder {place} was moved or replaced after this command was shown, so the command was not run. "
                  "Look at the folder, then send the command again")
FOLDER_CLOSED = "ArtyCode has no permission to enter the folder {place}, so the command was not run"
NAME_END = "."
POWERSHELL_QUOTE = re.compile("['\u2018-\u201b]")
HELD_FOLDER_FLAGS = link_safety.flags("O_RDONLY", "O_DIRECTORY")
COMMAND_FOLDER_FLAGS = HELD_FOLDER_FLAGS | getattr(os, "O_PATH", 0)
MAC_PATH_BYTES = 1024
NO_LINK_FOLDER_FLAGS = link_safety.flags("O_RDONLY", "O_DIRECTORY", "O_NOFOLLOW")
LINK_ERRORS = (errno.ELOOP, errno.ENOTDIR)
WRITES_BENEATH = sys.platform != "win32" and os.open in os.supports_dir_fd
MAX_LINK_HOPS = 40
OPEN_FOLDER_LINKS = Path("/proc/self/fd")
LINK_IN_REACH = ("{place} goes through a link in a folder that sandboxed commands can change, so nothing was written; "
                 "use the real path {real}")
ALREADY_MADE_LEAD = "new_text is already in the file"
ALREADY_MADE = (f"{NOT_FOUND}, but {ALREADY_MADE_LEAD} at lines {{first}}-{{last}}, so this change is already made. "
                "Don't send it again: run the tests or make the next change. Those lines now:\n{numbered}\n")
NOTHING_CHANGED = "new_text is the same as old_text, so nothing changed"
NO_CHANGE = (NOTHING_CHANGED + ". If that code is already what you want, the change is already made: run the "
             "tests or make the next change; otherwise put the new code in new_text")
SAME_TEXT_TOOLS = ("edit_file", "multi_edit")
DROPPED_MARK = "characters dropped to save room"
HIDDEN_MARK = "[Hidden to save room"
PLACEHOLDERS = re.compile(rf"\(\d+ {DROPPED_MARK}\)|^\.\.\. \d+ characters cut \.\.\.$|{re.escape(HIDDEN_MARK)}"
                          r"|^\.\.\. \d+ more lines; read on with offset=\d+$"
                          r"|^\[[^\n\]]+: lines \d+-\d+ of \d+; \d+ above, \d+ below\]$|^\.\.\. \(diff cut\)$", re.M)
PLACEHOLDER_REFUSAL = ("the new text has ArtyCode's placeholder \"{placeholder}\" in it. That marks text hidden from "
                       "an earlier step, not code, so nothing was changed: write the real lines out in full")
KEY_ALIASES = {"file_path": "path", "filepath": "path", "file": "path", "filename": "path", "file_name": "path",
               "old_string": "old_text", "old_str": "old_text", "new_string": "new_text", "new_str": "new_text",
               "cmd": "command", "todos": "items", "content": "text", "task": "text", "title": "text",
               "timeout": "timeout_seconds", "glob_pattern": "glob", "regex": "pattern", "query": "pattern",
               "working_directory": "cwd", "workdir": "cwd", "working_dir": "cwd"}
VALUE_ALIASES = {"completed": "done", "complete": "done", "finished": "done", "in-progress": "in_progress",
                 "in progress": "in_progress", "inprogress": "in_progress", "active": "in_progress",
                 "todo": "pending", "to do": "pending", "not_started": "pending", "open": "pending"}
FALSE_WORDS = ("false", "no", "0")


class ToolError(Exception):
    pass


@dataclass(frozen=True)
class Checkpoint:
    path: Path
    before: str | None
    after: str


def digest_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()


def change_key(checkpoint: Checkpoint) -> tuple:
    before = None if checkpoint.before is None else digest_of(checkpoint.before)
    return checkpoint.path, before, digest_of(checkpoint.after)


class Job:
    def __init__(self, command: str, process: subprocess.Popen, cwd: str = "", watching: "wake.Wake | None" = None):
        self.command = command
        self.process = process
        self.cwd = cwd
        self.wake = watching
        self.output = collections.deque()
        self.kept_chars = 0
        self.read_upto = 0
        self.missed = 0
        self.lock = threading.Lock()
        self.collector = threading.Thread(target=self.collect, daemon=True)
        self.collector.start()

    def collect(self) -> None:
        for line in self.process.stdout:
            with self.lock:
                self.keep(line)
            if self.wake is not None:
                self.wake.saw_line(line)

    def tail(self, count: int) -> list[str]:
        with self.lock:
            return list(self.output)[-count:]

    def keep(self, line: str) -> None:
        self.output.append(line)
        self.kept_chars += len(line)
        while self.kept_chars > MAX_JOB_OUTPUT_CHARS and self.output:
            self.kept_chars -= len(self.output.popleft())
            if self.read_upto:
                self.read_upto -= 1
            else:
                self.missed += 1

    def unread(self) -> str:
        with self.lock:
            fresh = "".join(list(self.output)[self.read_upto:])
            self.read_upto = len(self.output)
            missed, self.missed = self.missed, 0
        return f"... {missed} earlier lines dropped ...\n{fresh}" if missed else fresh

    def state(self) -> str:
        code = self.process.poll()
        return STILL_RUNNING if code is None else f"finished with exit code {code}"

    def wait_for_end(self, seconds: float) -> None:
        try:
            self.process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            return
        self.collector.join(STOPPED_OUTPUT_SECONDS)


def nothing_waits(_what: str):
    return contextlib.nullcontext()


class Workspace:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.todos = []
        self.max_command_seconds = MAX_COMMAND_SECONDS
        self.jobs = {}
        self.terminals = docked.Terminals(end_terminal_process)
        self.seen = {}
        self.checkpoints = []
        self.evicted = {}
        self.undone = []
        self.auto_revert = True
        self.lint = None
        self.repo_map = None
        self.learner = None
        self.code_map = None
        self.ignore_rules = {}
        self.ignore_lock = threading.Lock()
        self.change_lock = threading.Lock()
        self.sandbox = None
        self.rules = None
        self.receipts = None
        self.result_chars = DEFAULT_RESULT_CHARS
        self.watched = None
        self.unsettled = frozenset()
        self.watch_wording = None
        self.helper_workspaces = []
        self.tool_repair = None
        self.transcripts = None
        self.review = None
        self.plan = None
        self.approved_setup = None
        self.left_out = {}
        self.finishing = nothing_waits

    def lint_note(self, path: Path, text: str) -> str:
        if self.lint is None:
            return ""
        try:
            found = self.lint.problems(path, text)
        except ToolError as error:
            return f"\n{error}"
        return f"\n{found}" if found else ""

    def note_seen(self, path: Path, text: str) -> None:
        self.seen[path] = digest_of(text)

    def check_fresh(self, path: Path, current: str) -> None:
        if path not in self.seen:
            raise ToolError(f"read {self.shown(path)} with read_file before changing it")
        if self.seen[path] != digest_of(current):
            raise ToolError(f"{self.shown(path)} changed on disk since you last read it; read it again first")

    def keep_checkpoints(self, listed: list) -> None:
        for evicted in listed[:-MAX_CHECKPOINTS]:
            self.evicted[change_key(evicted)] = None
        self.checkpoints = listed[-MAX_CHECKPOINTS:]

    def record_change(self, path: Path, before: str | None, after: str) -> None:
        self.keep_checkpoints(self.checkpoints + [Checkpoint(path, before, after)])
        self.undone = []
        self.note_seen(path, after)

    def undo_last(self) -> str:
        if not self.checkpoints:
            return NOTHING_TO_UNDO
        last = self.checkpoints[-1]
        shown = self.shown(last.path)
        current = read_text(last.path) if last.path.is_file() else None
        if current != last.after:
            return f"Didn't undo the change to {shown}: it changed again after Arty changed it."
        try:
            self.put_back(last)
        except (OSError, ToolError) as error:
            return f"Didn't undo the change to {shown}: {error}"
        self.checkpoints.pop()
        self.undone = (self.undone + [last])[-MAX_CHECKPOINTS:]
        if last.before is None:
            return f"Undid the creation of {shown} (removed it)."
        return f"Undid the last change to {shown}."

    def put_back(self, change: Checkpoint) -> None:
        if change.before is None:
            remove_beneath(change.path, self.root)
            self.seen.pop(change.path, None)
            return
        write_text_beneath(change.path, change.before, self.root)
        self.note_seen(change.path, change.before)

    def next_redo(self) -> Checkpoint | None:
        return self.undone[-1] if self.undone else None

    def redo_last(self) -> str:
        if not self.undone:
            return NOTHING_TO_REDO
        last = self.undone[-1]
        shown = self.shown(last.path)
        current = read_text(last.path) if last.path.is_file() else None
        if current != last.before:
            return f"Didn't redo the change to {shown}: it changed again after it was undone."
        try:
            write_text_beneath(last.path, last.after, self.root)
        except (OSError, ToolError) as error:
            return f"Didn't redo the change to {shown}: {error}"
        self.undone.pop()
        self.keep_checkpoints(self.checkpoints + [last])
        self.note_seen(last.path, last.after)
        return f"Redid the {'creation of' if last.before is None else 'change to'} {shown}."

    def resolve(self, path: str) -> Path:
        return self.as_written(path).resolve()

    def as_written(self, path: str) -> Path:
        if not path:
            raise ToolError("a path is needed")
        given = Path(os.path.expanduser(path))
        return Path(os.path.normpath(given if given.is_absolute() else self.root / given))

    def contains(self, path: str) -> bool:
        return self.resolve(path).is_relative_to(self.root)

    def shown(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix() if path.is_relative_to(self.root) else str(path)

    def stop_watching(self) -> None:
        wake.disarm_all(self)
        for inner in list(self.helper_workspaces):
            inner.stop_watching()

    def stop_terminals(self) -> None:
        self.terminals.stop_all()
        for inner in list(self.helper_workspaces):
            inner.stop_terminals()

    def stop_jobs(self) -> None:
        self.stop_watching()
        self.terminals.stop_all()
        for job in self.jobs.values():
            if job.process.poll() is None:
                stop(job.process)
                job.process.wait()
        for inner in list(self.helper_workspaces):
            inner.stop_jobs()


def read_text(path: Path) -> str:
    if not path.is_file():
        raise ToolError(f"{path} is not a file")
    try:
        with open(path, encoding="utf-8", newline="") as handle:
            return handle.read()
    except UnicodeDecodeError:
        raise ToolError(f"{path} is not a text file") from None


def is_unlinked_place(root: Path, place: Path) -> bool:
    root = Path(root)
    return Path(place).resolve() == root.resolve() / Path(place).relative_to(root)


def refuse_linked_place(root: Path, place: Path) -> None:
    if not is_unlinked_place(root, place):
        raise ToolError(LINKED_PLACE.format(place=Path(place).relative_to(root).as_posix(),
                                            target=Path(place).resolve()))


def real_existing(paths) -> list[Path]:
    found = [Path(os.path.realpath(path)) for path in paths if os.path.exists(path)]
    return sorted(dict.fromkeys(found), key=lambda place: len(place.parts))


def jobs_writable_roots(root: Path | None) -> list[Path]:
    project = [] if root is None or admin.is_system_place(Path(os.path.realpath(root))) else [root]
    return real_existing([*admin.temporary_folders(), *project])


def private_cache(root: Path) -> Path | None:
    place = settings.auto_cache_dir(root)
    try:
        place.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return Path(os.path.realpath(place))


def home_binds(root: Path | None, home: Path) -> list[tuple[Path, bool]]:
    writable = jobs_writable_roots(root)
    home_place = Path(os.path.realpath(home))
    held = [(home_place, False)] if any(home_place.is_relative_to(place) for place in writable) else []
    return [(place, True) for place in writable] + held


def by_depth(binds: list[tuple[Path, bool]]) -> list[tuple[Path, bool]]:
    return sorted(binds, key=lambda bind: len(bind[0].parts))


def jobs_binds(root: Path | None, home: Path) -> list[tuple[Path, bool]]:
    cache = private_cache(root) if root is not None else None
    return by_depth(home_binds(root, home) + ([(cache, True)] if cache is not None else []))


def is_writable_for_jobs(place: Path, binds: list[tuple[Path, bool]]) -> bool:
    holders = [bind for bind in binds if place.is_relative_to(bind[0])]
    deepest = max(holders, key=lambda bind: len(bind[0].parts), default=None)
    return deepest is not None and deepest[1]


def is_changeable_by_jobs(folder: Path, root: Path | None) -> bool:
    named = [settings.auto_caches_dir(), *([] if sys.platform == "win32" else [settings.runtime_dir()])]
    binds = by_depth(home_binds(root, Path.home()) + [(Path(os.path.realpath(place)), True) for place in named])
    return is_writable_for_jobs(Path(os.path.realpath(folder)), binds)


def written_place(path: Path, root: Path | None) -> Path:
    current, waiting, hops = Path(path.anchor), list(Path(path).parts[1:]), 0
    while waiting:
        part = waiting.pop(0)
        if part in ("", "."):
            continue
        step = current.parent if part == ".." else current / part
        if part == ".." or not (step.is_symlink() or link_safety.is_folder_junction(step)):
            current = step
            continue
        hops += 1
        if hops > MAX_LINK_HOPS or is_changeable_by_jobs(current, root):
            raise ToolError(LINK_IN_REACH.format(place=path, real=os.path.realpath(path)))
        target = Path(link_safety.link_target(step))
        current = Path(target.anchor) if target.is_absolute() else current
        waiting = [*target.parts[1:], *waiting] if target.is_absolute() else [*target.parts, *waiting]
    return current


def writing_root(path: Path, root: Path | None) -> tuple[Path, tuple[str, ...]]:
    if root is not None and Path(path).is_relative_to(root):
        return Path(root), Path(path).relative_to(root).parts
    return Path(Path(path).anchor), Path(path).parts[1:]


def next_held_folder(held: int, part: str, make: bool, place: Path) -> int:
    try:
        try:
            return os.open(part, NO_LINK_FOLDER_FLAGS, dir_fd=held)
        except FileNotFoundError:
            if not make:
                raise
        with contextlib.suppress(FileExistsError):
            os.mkdir(part, dir_fd=held)
        return os.open(part, NO_LINK_FOLDER_FLAGS, dir_fd=held)
    except OSError as error:
        if error.errno in LINK_ERRORS:
            raise ToolError(LINKED_WHILE_WRITING.format(place=place)) from None
        raise
    finally:
        os.close(held)


@contextlib.contextmanager
def held_parent(path: Path, root: Path | None, make: bool):
    base, parts = writing_root(written_place(Path(path), root), root)
    held = os.open(base, HELD_FOLDER_FLAGS)
    for depth, part in enumerate(parts[:-1]):
        close_if_moved(held, Path(base, *parts[:depth]), path)
        held = next_held_folder(held, part, make, path)
    try:
        refuse_moved_folder(held, Path(base, *parts[:-1]), path)
        yield held, parts[-1]
    finally:
        os.close(held)


def held_folder_place(held: int) -> Path | None:
    try:
        return Path(os.readlink(OPEN_FOLDER_LINKS / str(held)))
    except OSError:
        return None


def refuse_moved_folder(held: int, expected: Path, place: Path) -> None:
    found = held_folder_place(held)
    if found is not None and found != Path(os.path.realpath(expected)):
        raise ToolError(LINKED_WHILE_WRITING.format(place=place))


def close_if_moved(held: int, expected: Path, place: Path) -> None:
    try:
        refuse_moved_folder(held, expected, place)
    except ToolError:
        os.close(held)
        raise


def existing_mode(name: str, held: int, place: Path) -> int | None:
    try:
        found = os.stat(name, dir_fd=held, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(found.st_mode):
        raise ToolError(LINKED_WHILE_WRITING.format(place=place))
    return found.st_mode & 0o7777


@contextlib.contextmanager
def links_refused(place: Path):
    try:
        yield
    except held_windows.LinkedFolder:
        raise ToolError(LINKED_WHILE_WRITING.format(place=place)) from None


def temporary_name(name: str) -> str:
    return f".{name}.{uuid.uuid4().hex}.arty-tmp"


def write_bytes_beneath(path: Path, data: bytes, root: Path | None = None) -> None:
    if not WRITES_BENEATH:
        base, parts = writing_root(written_place(Path(path), root), root)
        with links_refused(path):
            held_windows.write_beneath(base, parts, data, temporary_name(parts[-1]))
        return
    with held_parent(Path(path), root, True) as (held, name):
        mode = existing_mode(name, held, path)
        temporary = temporary_name(name)
        handle = os.open(temporary, TEMPORARY_FILE_FLAGS, NEW_FILE_MODE, dir_fd=held)
        try:
            with os.fdopen(handle, "wb") as written:
                written.write(data)
                if mode is not None:
                    os.fchmod(written.fileno(), mode)
            os.replace(temporary, name, src_dir_fd=held, dst_dir_fd=held)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=held)
            raise


def write_text_beneath(path: Path, text: str, root: Path | None = None) -> None:
    write_bytes_beneath(path, text.encode("utf-8"), root)


def remove_beneath(path: Path, root: Path | None = None) -> None:
    if not WRITES_BENEATH:
        base, parts = writing_root(written_place(Path(path), root), root)
        with links_refused(path):
            held_windows.remove_beneath(base, parts)
        return
    with held_parent(Path(path), root, False) as (held, name):
        os.unlink(name, dir_fd=held)


def uses_windows_line_ends(text: str) -> bool:
    return WINDOWS_LINE_END in text


def in_line_style_of(text: str, existing: str) -> str:
    if not uses_windows_line_ends(existing):
        return text
    return text.replace(WINDOWS_LINE_END, UNIX_LINE_END).replace(UNIX_LINE_END, WINDOWS_LINE_END)


def read_notebook(path: Path) -> dict:
    try:
        found = json.loads(read_text(path))
    except ValueError as error:
        raise ToolError(f"{path.name} isn't a readable notebook: {error}") from None
    if not isinstance(found, dict) or not isinstance(found.get("cells"), list):
        raise ToolError(f"{path.name} isn't a notebook (no list of cells)")
    return found


def joined_source(source) -> str:
    return "".join(source) if isinstance(source, list) else str(source or "")


def output_text(output: dict) -> str:
    kind = output.get("output_type")
    if kind == "stream":
        return joined_source(output.get("text"))
    if kind == "error":
        return f"{output.get('ename', 'Error')}: {output.get('evalue', '')}"
    data = output.get("data") or {}
    text = joined_source(data[TEXT_OUTPUT]) if TEXT_OUTPUT in data else ""
    others = " ".join(f"[{kind_of_data} output]" for kind_of_data in data if kind_of_data != TEXT_OUTPUT)
    return "\n".join(part for part in (text, others) if part)


def rendered_cell(number: int, cell: dict) -> str:
    shown = f"Cell {number} ({cell.get('cell_type', 'code')})\n{joined_source(cell.get('source'))}"
    outputs = [output_text(output) for output in cell.get("outputs") or [] if isinstance(output, dict)]
    outputs = [text.rstrip() for text in outputs if text.strip()]
    if outputs:
        shown += "\nOutput:\n" + "\n".join(outputs)
    return shown


def rendered_notebook(notebook: dict, limit: int) -> str:
    cells = [rendered_cell(number, cell) for number, cell in enumerate(notebook["cells"], start=1) if isinstance(cell, dict)]
    return clipped("\n\n".join(cells), limit) if cells else "The notebook has no cells."


def is_notebook(path: Path) -> bool:
    return path.suffix.lower() == NOTEBOOK_SUFFIX


def outline_of(text: str) -> list[str]:
    entries = [(number, line) for number, line in enumerate(text.splitlines(), start=1) if DEFINITION_LINE.match(line)]
    top_level = [(number, line) for number, line in entries if not line[:1].isspace()]
    chosen = entries if len(entries) <= MAX_OUTLINE_ENTRIES else top_level
    listed = [f"{number}: {line.strip()[:MAX_OUTLINE_LINE_CHARS]}" for number, line in chosen[:MAX_OUTLINE_ENTRIES]]
    more = len(chosen) - len(listed)
    return [OUTLINE_LEAD, *listed, *([f"... and {more} more"] if more > 0 else [])] if listed else []


def numbered_window(lines: list[str], start: int, count: int, budget: int) -> list[str]:
    shown, used = [], 0
    for number, line in enumerate(lines[start - 1:start - 1 + count], start=start):
        entry = f"{number}\t{line[:MAX_LINE_CHARS]}"
        if shown and used + len(entry) > budget:
            break
        shown.append(entry)
        used += len(entry) + 1
    return shown


def read_file(workspace, path, offset=1, limit=0):
    target = workspace.resolve(path)
    if is_notebook(target):
        shown = rendered_notebook(read_notebook(target), workspace.result_chars)
        workspace.note_seen(target, read_text(target))
        return shown
    whole = read_text(target)
    workspace.note_seen(target, whole)
    lines = whole.splitlines()
    start = max(int(offset), 1)
    if start > len(lines) and lines:
        raise ToolError(f"{path} has only {len(lines)} lines")
    count = line_count(limit, workspace.result_chars)
    outline = outline_of(whole) if start == 1 and len(lines) > count else []
    budget = max(workspace.result_chars - len("\n".join(outline)), MAX_LINE_CHARS)
    numbered = numbered_window(lines, start, count, budget)
    end = start + len(numbered) - 1
    left = len(lines) - end
    header = [f"[{workspace.shown(target)}: lines {start}-{end} of {len(lines)}; {start - 1} above, {left} below]"]
    tail = [f"... {left} more lines; read on with offset={end + 1}"] if left > 0 else []
    return "\n".join((header if start > 1 or left > 0 else []) + outline + numbered + tail)


def line_count(limit, result_chars: int) -> int:
    asked = int(limit or 0)
    return asked if asked > 0 else max(min(DEFAULT_READ_LINES, result_chars // AVERAGE_LINE_CHARS), 1)


WRITTEN_OUT_ESCAPES = {"\\n": "\n", "\\t": "\t", '\\"': '"'}


def unescaped(text: str) -> str:
    for written, real in WRITTEN_OUT_ESCAPES.items():
        text = text.replace(written, real)
    return text


WRITTEN_OUT_ESCAPE = re.compile(r'\\[nt"]')
CONTEXT_STOP = re.compile(r'\s|\\[nt"]')


def written_context(text: str, start: int, end: int) -> str:
    stops_before = [stop.end() for stop in CONTEXT_STOP.finditer(text, 0, start)]
    stop_after = CONTEXT_STOP.search(text, end)
    left = stops_before[-1] if stops_before else 0
    right = stop_after.start() if stop_after else len(text)
    return text[left:right]


def unescaped_new_text(new_text: str, before: str) -> str:
    def replaced(escape: re.Match) -> str:
        context = written_context(new_text, escape.start(), escape.end())
        file_has_this_escape = len(context) > len(escape.group()) and context in before
        return escape.group() if file_has_this_escape else WRITTEN_OUT_ESCAPES[escape.group()]

    return WRITTEN_OUT_ESCAPE.sub(replaced, new_text)


TYPOGRAPHIC_MARKS = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-",
    "\u00a0": " ", "\u2007": " ", "\u2009": " ", "\u200a": " ", "\u202f": " ", "\u3000": " ",
})
FILE_LINE = re.compile(r"[^\n]*\n|[^\n]+$")


def in_plain_marks(line: str) -> str:
    return line.translate(TYPOGRAPHIC_MARKS).strip()


@dataclass(frozen=True)
class Looseness:
    how: str
    key: Callable[[str], str]
    keeps_file_indentation: bool


LOOSER_MATCHES = (
    Looseness("ignoring spaces at line ends", str.rstrip, False),
    Looseness("ignoring indentation and spaces at line ends, keeping the file's indentation", str.strip, True),
    Looseness("after turning curly quotes, long dashes and odd spaces into plain ones, keeping the file's "
              "indentation", in_plain_marks, True),
)


@dataclass(frozen=True)
class AppliedEdit:
    after: str
    how: str = ""


def file_lines(text: str) -> list[str]:
    return FILE_LINE.findall(text)


def content_of(line: str) -> str:
    return line.removesuffix("\n").removesuffix("\r")


def pattern_lines(text: str) -> list[str]:
    return [line.removesuffix("\r") for line in text.removesuffix("\n").removesuffix("\r").split("\n")]


def leading_space(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def loose_starts(lines: list[str], pattern: list[str], looseness: Looseness) -> list[int]:
    wanted = [looseness.key(line) for line in pattern]
    keys = [looseness.key(content_of(line)) for line in lines]
    size = len(wanted)
    return [start for start in range(len(keys) - size + 1) if keys[start:start + size] == wanted]


def indentation_pairs(pattern: list[str], matched: list[str]) -> list[tuple[str, str]]:
    pairs = {leading_space(line): leading_space(original) for line, original in zip(pattern, matched) if line.strip()}
    return sorted(pairs.items(), key=lambda pair: len(pair[0]), reverse=True)


def reindented_line(line: str, pairs: list[tuple[str, str]]) -> str:
    if not line.strip():
        return ""
    for model_indent, file_indent in pairs:
        if line.startswith(model_indent):
            return file_indent + line[len(model_indent):]
    return line


def with_file_indentation(new_lines: list[str], pattern: list[str], matched: list[str]) -> list[str]:
    unchanged = {line: original for line, original in zip(pattern, matched) if line.strip()}
    pairs = indentation_pairs(pattern, matched)
    return [unchanged.get(line) or reindented_line(line, pairs) for line in new_lines]


def spliced(lines: list[str], start: int, pattern: list[str], new_text: str, looseness: Looseness) -> str:
    matched = lines[start:start + len(pattern)]
    line_end = "\r\n" if matched[0].endswith("\r\n") else "\n"
    new_lines = pattern_lines(new_text) if new_text else []
    if looseness.keeps_file_indentation:
        new_lines = with_file_indentation(new_lines, pattern, [content_of(line) for line in matched])
    last_end = matched[-1][len(content_of(matched[-1])):]
    replacement = line_end.join(new_lines) + last_end if new_lines else ""
    return "".join(lines[:start]) + replacement + "".join(lines[start + len(pattern):])


def loosely_edited(before: str, old_text: str, new_text: str) -> AppliedEdit | None:
    pattern = pattern_lines(old_text)
    if not any(line.strip() for line in pattern):
        return None
    lines = file_lines(before)
    for looseness in LOOSER_MATCHES:
        starts = loose_starts(lines, pattern, looseness)
        if len(starts) > 1:
            raise ToolError(f"old_text is in {len(starts)} places when matched {looseness.how}; "
                            "add more surrounding text")
        if starts:
            return AppliedEdit(spliced(lines, starts[0], pattern, new_text, looseness), looseness.how)
    return None


def stripped_lines(lines: list[str]) -> str:
    return "\n".join(line.strip() for line in lines)


def closest_start(lines: list[str], pattern: list[str]) -> int | None:
    size = len(pattern)
    wanted = stripped_lines(pattern)
    if not lines or not wanted.strip():
        return None
    matcher = difflib.SequenceMatcher(None, autojunk=False)
    matcher.set_seq2(wanted)

    def closeness(start: int, quick: bool) -> float:
        matcher.set_seq1(stripped_lines(lines[start:start + size]))
        return matcher.quick_ratio() if quick else matcher.ratio()

    starts = range(max(len(lines) - size + 1, 1))
    candidates = sorted(starts, key=lambda start: closeness(start, True), reverse=True)[:CLOSEST_CANDIDATES]
    best = max(candidates, key=lambda start: closeness(start, False))
    return best if closeness(best, False) >= MIN_CLOSENESS else None


def numbered_lines(lines: list[str], first: int, last: int) -> str:
    return "\n".join(f"{number + 1}\t{lines[number][:MAX_LINE_CHARS]}" for number in range(first, last))


def found_start(lines: list[str], pattern: list[str]) -> int | None:
    wanted = [line.strip() for line in pattern]
    if not any(wanted):
        return None
    stripped = [line.strip() for line in lines]
    size = len(wanted)
    return next((start for start in range(len(lines) - size + 1) if stripped[start:start + size] == wanted), None)


def adds_lines(old_text: str, new_text: str) -> bool:
    kept = {line.strip() for line in pattern_lines(old_text)}
    return any(line.strip() and line.strip() not in kept for line in pattern_lines(new_text))


def already_made_message(lines: list[str], old_text: str, new_text: str) -> str:
    if not adds_lines(old_text, new_text):
        return ""
    pattern = pattern_lines(new_text)
    start = found_start(lines, pattern)
    if start is None:
        return ""
    last = start + len(pattern)
    return ALREADY_MADE.format(first=start + 1, last=last, numbered=numbered_lines(lines, start, last))


def not_found_message(before: str, old_text: str, new_text: str = "") -> str:
    lines = before.splitlines()
    already = already_made_message(lines, old_text, new_text)
    if already:
        return already
    pattern = pattern_lines(old_text)
    start = closest_start(lines, pattern)
    if start is None:
        return BARE_MISS
    first = max(start - CLOSEST_CONTEXT_LINES, 0)
    last = min(start + len(pattern) + CLOSEST_CONTEXT_LINES, len(lines))
    return (f"{NOT_FOUND}. The closest lines in the file are these; copy old_text from them exactly, without the "
            f"line numbers:\n{numbered_lines(lines, first, last)}\n")


def definition_bounds(lines: list[str], around: int) -> tuple[int, int]:
    first = next((index for index in range(around, -1, -1) if DEFINITION_LINE.match(lines[index])), 0)
    indent = len(leading_space(lines[first]))
    following = (index for index in range(first + 1, len(lines))
                 if DEFINITION_LINE.match(lines[index]) and len(leading_space(lines[index])) <= indent)
    return first, next(following, len(lines))


def current_view(text: str, old_text: str, budget: int) -> tuple[str, str]:
    lines = text.splitlines()
    numbered = numbered_window(lines, 1, len(lines), budget)
    if len(numbered) == len(lines):
        return "whole", "\n".join(numbered)
    closest = closest_start(lines, pattern_lines(old_text))
    first, last = definition_bounds(lines, closest) if closest is not None else (0, len(lines))
    return "part", "\n".join(numbered_window(lines, first + 1, last - first, budget))


def changed_region(before: str, after: str) -> str:
    old_lines, new_lines = before.splitlines(), after.splitlines()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    changed = [(start, end) for tag, _a, _b, start, end in matcher.get_opcodes() if tag != "equal"]
    if not changed or not new_lines:
        return ""
    first = max(changed[0][0] - ECHO_CONTEXT_LINES, 0)
    last = min(max(changed[-1][1], changed[0][0] + 1) + ECHO_CONTEXT_LINES, len(new_lines))
    shown_last = min(last, first + MAX_ECHO_LINES)
    hidden = last - shown_last
    more = f"\n... {hidden} more lines changed or around the change; read_file shows them" if hidden else ""
    return f"\nLines {first + 1}-{shown_last} now:\n{numbered_lines(new_lines, first, shown_last)}{more}"


def applied_edit(before: str, old_text: str, new_text: str, replace_all: bool) -> AppliedEdit:
    if not old_text:
        raise ToolError("old_text is empty; use write_file to create a file")
    found = before.count(old_text)
    if found == 0 and before.count(unescaped(old_text)) > 0:
        old_text, new_text = unescaped(old_text), unescaped_new_text(new_text, before)
        found = before.count(old_text)
    if found == 0:
        loose = loosely_edited(before, old_text, new_text)
        if loose is None:
            raise ToolError(not_found_message(before, old_text, new_text))
        return loose
    if found > 1 and not replace_all:
        raise ToolError(f"old_text is in {found} places; add more surrounding text or set replace_all")
    return AppliedEdit(before.replace(old_text, new_text))


def edited_text(before: str, old_text: str, new_text: str, replace_all: bool) -> str:
    return applied_edit(before, old_text, new_text, replace_all).after


def applied_edits(before: str, edits) -> tuple[str, list[str]]:
    if not isinstance(edits, list) or not edits:
        raise ToolError("edits needs at least one {old_text, new_text} change")
    after, notes = before, []
    for number, edit in enumerate(edits, start=1):
        if not isinstance(edit, dict):
            raise ToolError(f"edit {number} should be an object with old_text and new_text; nothing was changed")
        old_text = in_line_style_of(str(edit.get("old_text", "")), before)
        new_text = in_line_style_of(str(edit.get("new_text", "")), before)
        try:
            applied = applied_edit(after, old_text, new_text, bool(edit.get("replace_all", False)))
        except ToolError as error:
            raise ToolError(f"edit {number}: {error}; nothing was changed") from None
        after = applied.after
        notes += [f"edit {number} matched {applied.how}"] if applied.how else []
    return after, notes


def multi_edited_text(before: str, edits) -> str:
    return applied_edits(before, edits)[0]


def match_note(name: str, arguments: dict, before: str) -> str:
    if name == "multi_edit":
        notes = applied_edits(before, arguments.get("edits"))[1]
        return f" ({'; '.join(notes)})" if notes else ""
    old_text = in_line_style_of(str(arguments.get("old_text", "")), before)
    new_text = in_line_style_of(str(arguments.get("new_text", "")), before)
    how = applied_edit(before, old_text, new_text, bool(arguments.get("replace_all", False))).how
    return f" (old_text matched {how})" if how else ""


def source_lines(text: str) -> list[str]:
    return str(text).splitlines(keepends=True)


def new_cell(cell_type: str, source: str, notebook: dict) -> dict:
    cell = {"cell_type": cell_type, "metadata": {}, "source": source_lines(source)}
    if cell_type == "code":
        cell.update(execution_count=None, outputs=[])
    if notebook.get("nbformat", 4) > 4 or notebook.get("nbformat_minor", 0) >= CELL_IDS_FROM_MINOR:
        cell["id"] = uuid.uuid4().hex[:CELL_ID_CHARS]
    return cell


def replaced_cell(cell: dict, source: str, cell_type: str) -> dict:
    changed = {**cell, "source": source_lines(source), "cell_type": cell_type or cell.get("cell_type", "code")}
    if changed["cell_type"] == "code":
        changed.update(execution_count=None, outputs=[])
    else:
        changed.pop("outputs", None)
        changed.pop("execution_count", None)
    return changed


def edited_notebook(notebook: dict, cell, source: str, cell_type: str, edit_mode: str) -> dict:
    if edit_mode not in EDIT_MODES:
        raise ToolError(f"edit_mode must be one of {', '.join(EDIT_MODES)}")
    if cell_type and cell_type not in CELL_TYPES:
        raise ToolError(f"cell_type must be one of {', '.join(CELL_TYPES)}")
    cells = list(notebook["cells"])
    number = int(cell)
    highest = len(cells) + 1 if edit_mode == "insert" else len(cells)
    if not 1 <= number <= highest:
        raise ToolError(f"cell must be from 1 to {highest}; the notebook has {len(cells)} cells")
    if edit_mode == "insert":
        cells.insert(number - 1, new_cell(cell_type or "code", source, notebook))
    elif edit_mode == "delete":
        del cells[number - 1]
    else:
        cells[number - 1] = replaced_cell(cells[number - 1], source, cell_type)
    return {**notebook, "cells": cells}


def notebook_json(notebook: dict) -> str:
    return json.dumps(notebook, indent=1, ensure_ascii=False) + "\n"


def placeholders_in(text: str) -> list[str]:
    return PLACEHOLDERS.findall(text.replace("\r\n", "\n"))


def refuse_placeholders(before: str, after: str) -> None:
    added = placeholders_in(after)
    if len(added) > len(placeholders_in(before)):
        raise ToolError(PLACEHOLDER_REFUSAL.format(placeholder=added[-1]))


def planned_change(name: str, arguments: dict, workspace) -> tuple[Path, str, str]:
    target, before, after = planned_text(name, arguments, workspace)
    if name in SAME_TEXT_TOOLS and after == before:
        raise ToolError(NO_CHANGE)
    refuse_placeholders(before, after)
    return target, before, after


def planned_text(name: str, arguments: dict, workspace) -> tuple[Path, str, str]:
    target = workspace.resolve(arguments.get("path", ""))
    if name == "write_file":
        if target.exists() and not arguments.get("overwrite"):
            raise ToolError(EXISTING_FILE_REFUSAL.format(path=workspace.shown(target)))
        before = read_text(target) if target.exists() else ""
        return target, before, in_line_style_of(str(arguments.get("content", "")), before)
    if name == "edit_file":
        before = read_text(target)
        old_text = in_line_style_of(str(arguments.get("old_text", "")), before)
        new_text = in_line_style_of(str(arguments.get("new_text", "")), before)
        after = edited_text(before, old_text, new_text, bool(arguments.get("replace_all", False)))
        return target, before, after
    if name == "multi_edit":
        before = read_text(target)
        return target, before, multi_edited_text(before, arguments.get("edits"))
    if name == "notebook_edit":
        if not is_notebook(target):
            raise ToolError("notebook_edit only changes .ipynb notebooks; use edit_file for other files")
        before = read_text(target)
        after = edited_notebook(read_notebook(target), arguments.get("cell", 0), str(arguments.get("source", "")),
                                str(arguments.get("cell_type", "")), str(arguments.get("edit_mode", "replace")))
        return target, before, in_line_style_of(notebook_json(after), before)
    raise ToolError(f"{name} doesn't change files")


def refuse_unshown_change(workspace, name: str, change: tuple[Path, str, str]) -> None:
    call = asked_call.current()
    if call is None or not call.is_about(workspace, name):
        return
    if call.shown_change is None and call.unshown_reason:
        raise ToolError(NOT_SHOWN.format(path=workspace.shown(change[0]), reason=call.unshown_reason))
    if call.shown_change not in (None, change):
        raise ToolError(CHANGED_SINCE_SHOWN.format(path=workspace.shown(change[0])))


def changed_file(workspace, name: str, arguments: dict) -> tuple[Path, str, str]:
    with workspace.change_lock:
        target, before, after = planned_change(name, arguments, workspace)
        refuse_unshown_change(workspace, name, (target, before, after))
        existed = target.exists()
        if existed:
            workspace.check_fresh(target, before)
        write_text_beneath(workspace.as_written(str(arguments.get("path", ""))), after, workspace.root)
        workspace.record_change(target, before if existed else None, after)
    return target, before, after


def change_problem(workspace, name: str, arguments: dict) -> str:
    try:
        target, before, _after = planned_change(name, arguments, workspace)
        if target.exists():
            workspace.check_fresh(target, before)
    except (ToolError, OSError, ValueError, TypeError) as error:
        return f"Error: {error}"
    return ""


def write_file(workspace, path, content, overwrite=False):
    arguments = {"path": path, "content": content, "overwrite": overwrite}
    target, before, after = changed_file(workspace, "write_file", arguments)
    verb = "Updated" if before else "Created"
    return f"{verb} {workspace.shown(target)} ({len(after.splitlines())} lines)" + workspace.lint_note(target, after)


def edit_file(workspace, path, old_text, new_text, replace_all=False):
    arguments = {"path": path, "old_text": old_text, "new_text": new_text, "replace_all": replace_all}
    target, before, after = changed_file(workspace, "edit_file", arguments)
    note = match_note("edit_file", arguments, before)
    return f"Edited {workspace.shown(target)}{note}{changed_region(before, after)}" + workspace.lint_note(target, after)


def multi_edit(workspace, path, edits):
    arguments = {"path": path, "edits": edits}
    target, before, after = changed_file(workspace, "multi_edit", arguments)
    note = match_note("multi_edit", arguments, before)
    return (f"Made {len(edits)} edits to {workspace.shown(target)}{note}{changed_region(before, after)}"
            + workspace.lint_note(target, after))


def notebook_edit(workspace, path, cell, source="", cell_type="", edit_mode="replace"):
    arguments = {"path": path, "cell": cell, "source": source, "cell_type": cell_type, "edit_mode": edit_mode}
    target, _before, _after = changed_file(workspace, "notebook_edit", arguments)
    done = {"insert": "Inserted", "delete": "Deleted"}.get(edit_mode, "Replaced")
    return f"{done} cell {cell} in {workspace.shown(target)}"


def split_pattern(pattern: str) -> tuple[str, list[str]]:
    parts = pattern.replace("\\", "/").split("/")
    fixed = []
    for index, part in enumerate(parts):
        if GLOB_CHARACTERS & set(part):
            return "/".join(fixed) or ("/" if fixed else ""), parts[index:]
        fixed.append(part)
    return "/".join(fixed[:-1]) or ("/" if len(fixed) > 1 else ""), fixed[-1:]


def listing_folder(workspace, pattern: str, path: str = ".") -> tuple[Path, list[str]]:
    prefix, rest = split_pattern(pattern or "**/*")
    if ".." in rest:
        raise ToolError("'..' can only come before the first wildcard in a pattern")
    folder = workspace.resolve(path or ".")
    return ((folder / os.path.expanduser(prefix)).resolve() if prefix else folder), rest


def matches(parts: tuple, pattern: list[str]) -> bool:
    if not pattern:
        return not parts
    head, rest = pattern[0], pattern[1:]
    if head == ANY_FOLDERS:
        return any(matches(parts[skipped:], rest) for skipped in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatch(parts[0], head) and matches(parts[1:], rest)


def is_linked_out(workspace, folder: Path, candidate: Path) -> bool:
    return folder.is_relative_to(workspace.root) and not candidate.resolve().is_relative_to(workspace.root)


def project_files(workspace, folder: Path, pattern: list[str], on_error=None) -> list[Path]:
    deepest = None if ANY_FOLDERS in pattern else len(pattern) - 1
    found = []
    for current, folders, files in os.walk(folder, onerror=on_error):
        depth = len(Path(current).relative_to(folder).parts)
        folders[:] = [] if deepest is not None and depth >= deepest else [
            name for name in folders if name not in SKIPPED_FOLDERS]
        for name in files:
            candidate = Path(current) / name
            if matches(candidate.relative_to(folder).parts, pattern) and not is_linked_out(workspace, folder, candidate):
                found.append(candidate)
    return sorted(found)


def list_files(workspace, pattern="**/*", path="."):
    folder, rest = listing_folder(workspace, str(pattern), str(path))
    found = [workspace.shown(candidate) for candidate in project_files(workspace, folder, rest)]
    if not found:
        return f"No files match {pattern} in {workspace.shown(folder) or '.'}"
    extra = len(found) - MAX_LISTED_FILES
    listed = "\n".join(found[:MAX_LISTED_FILES])
    return listed + (f"\n... and {extra} more" if extra > 0 else "")


ANY_FOLDERS_PREFIX = ANY_FOLDERS + "/"
ANY_FOLDERS_BETWEEN = "/" + ANY_FOLDERS + "/"


def glob_spellings(glob: str) -> set[str]:
    return {glob, glob.removeprefix(ANY_FOLDERS_PREFIX), glob.replace(ANY_FOLDERS_BETWEEN, "/")}


def matches_glob(name: str, relative: str, glob: str) -> bool:
    return any(fnmatch.fnmatch(name, spelling) or fnmatch.fnmatch(relative, spelling) for spelling in glob_spellings(glob))


def searched_files(workspace, target: Path, unreadable: list) -> list[Path]:
    if own_files.is_locked(target):
        unreadable.append(target)
        return []
    return [target] if target.is_file() else project_files(workspace, target, [ANY_FOLDERS, "*"], unreadable.append)


def unreadable_notes(count: int) -> list[str]:
    what = "file or folder could not be read and was" if count == 1 else "files or folders could not be read and were"
    return [f"{count} {what} not searched."] if count else []


SEARCH_SECONDS = 10
SEARCH_POLL_SECONDS = 0.1
READER_JOIN_SECONDS = 2
LINE_MATCHER = Path(__file__).with_name("line_matcher.py")
SEARCH_TOO_SLOW = ("the search stopped after {seconds} s because the pattern is too slow on some line "
                   "(nested repeats such as (a+)+ can take very long). Use a simpler pattern, or narrow the "
                   "search with path and glob.")
SEARCH_TIME_LIMIT = ("the search stopped after {seconds} s, its time limit, with {done} of {total} files searched. "
                     "Narrow it with path and glob.")
SEARCH_FAILED = "the search could not run its matcher ({reason})"


class SearchStopped(ToolError):
    pass


def matcher_lines(process: subprocess.Popen, lines: "queue.Queue") -> None:
    try:
        for line in process.stdout:
            lines.put(line)
    except (ValueError, OSError):
        pass
    lines.put(None)


def start_matcher(pattern: str, files: list[Path]) -> subprocess.Popen:
    process = subprocess.Popen([sys.executable, "-I", str(LINE_MATCHER)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    try:
        process.stdin.write(json.dumps({"pattern": pattern, "files": [str(candidate) for candidate in files]}))
        process.stdin.close()
    except OSError as error:
        stop_matcher(process, None)
        raise ToolError(SEARCH_FAILED.format(reason=error)) from None
    return process


def stop_matcher(process: subprocess.Popen, reader: threading.Thread | None) -> None:
    with contextlib.suppress(OSError):
        process.kill()
    process.wait()
    if reader is not None:
        reader.join(READER_JOIN_SECONDS)
    for stream in (process.stdin, process.stdout):
        with contextlib.suppress(OSError, ValueError):
            stream.close()


def stopped_for(seconds: float, files_done: int, total: int, last_progress: float) -> SearchStopped:
    stuck = time.monotonic() - last_progress >= seconds / 2
    if stuck:
        return SearchStopped(SEARCH_TOO_SLOW.format(seconds=f"{seconds:g}"))
    return SearchStopped(SEARCH_TIME_LIMIT.format(seconds=f"{seconds:g}", done=files_done, total=total))


def matcher_results(pattern: str, files: list[Path], seconds: float = None):
    seconds = SEARCH_SECONDS if seconds is None else seconds
    process = reader = None
    lines: queue.Queue = queue.Queue()
    files_done, last_progress = 0, time.monotonic()
    deadline = last_progress + seconds
    try:
        process = start_matcher(pattern, files)
        reader = threading.Thread(target=matcher_lines, args=(process, lines), daemon=True)
        reader.start()
        while True:
            try:
                line = lines.get(timeout=SEARCH_POLL_SECONDS)
            except queue.Empty:
                if time.monotonic() >= deadline:
                    raise stopped_for(seconds, files_done, len(files), last_progress) from None
                continue
            if line is None:
                raise SearchStopped(SEARCH_FAILED.format(reason="it ended early"))
            found = json.loads(line)
            if isinstance(found, dict):
                if "file" not in found:
                    return
                files_done, last_progress = found["file"] + 1, time.monotonic()
                continue
            yield found
    finally:
        if process is not None:
            stop_matcher(process, reader)


def search(workspace, pattern, path=".", glob="*"):
    if not isinstance(glob, str):
        raise wrong_type("glob", "text", glob)
    try:
        re.compile(pattern)
    except re.error as error:
        raise ToolError(f"bad pattern: {error}") from None
    unreadable, files = [], []
    for candidate in searched_files(workspace, workspace.resolve(path), unreadable):
        if not matches_glob(candidate.name, workspace.shown(candidate), glob):
            continue
        if own_files.is_locked(candidate):
            unreadable.append(candidate)
        elif candidate.stat().st_size <= MAX_SEARCHED_FILE_BYTES:
            files.append(candidate)
    return "\n".join([matched_text(workspace, pattern, files), *unreadable_notes(len(unreadable))])


def matched_text(workspace, pattern: str, files: list[Path]) -> str:
    if not files:
        return f"No matches for {pattern}"
    matches, used = [], 0
    try:
        for index, number, line in matcher_results(pattern, files):
            found = f"{workspace.shown(files[index])}:{number}:{line}"
            if used + len(found) > workspace.result_chars:
                return "\n".join(matches) + f"\n... stopped at about {workspace.result_chars} characters of matches"
            matches.append(found)
            used += len(found) + 1
            if len(matches) >= MAX_SEARCH_MATCHES:
                return "\n".join(matches) + f"\n... stopped at {MAX_SEARCH_MATCHES} matches"
    except SearchStopped as stopped:
        if not matches:
            raise
        return "\n".join(matches) + f"\n... {stopped}"
    return "\n".join(matches) if matches else f"No matches for {pattern}"


def clipped(output: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(output) <= limit:
        return output
    head = int(limit * OUTPUT_HEAD_SHARE)
    return f"{output[:head]}\n... {len(output) - limit} characters cut ...\n{output[-(limit - head):]}"


def windows_system_program(*parts: str) -> str:
    root = os.environ.get("SystemRoot", "C:\\Windows")
    return "\\".join([root.rstrip("\\"), "System32", *parts])


def windows_powershell() -> str:
    return windows_system_program("WindowsPowerShell", "v1.0", "powershell.exe")


def powershell_arguments(script: str) -> list[str]:
    return [windows_powershell(), "-NoProfile", "-NonInteractive", "-Command",
            POWERSHELL_UTF8_OUTPUT + script + POWERSHELL_EXIT_CODE]


def shell_command(command: str) -> tuple[list[str] | str, dict]:
    if sys.platform == "win32":
        return powershell_arguments(command), {"creationflags": OWN_HIDDEN_CONSOLE}
    bash = "/bin/bash" if Path("/bin/bash").exists() else None
    return command, {"shell": True, "executable": bash, "start_new_session": True}


def stop(process: subprocess.Popen) -> None:
    end_tree = getattr(process, "end_tree", None)
    if end_tree is not None:
        end_tree()
    elif sys.platform == "win32":
        subprocess.run([windows_system_program("taskkill.exe"), "/F", "/T", "/PID", str(process.pid)],
                       capture_output=True)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


PROCESS_FOLDER = Path("/proc")
PAUSE_PASSES = 100
PAUSE_SETTLE_SECONDS = 0.01
STOPPED_STATES = ("T", "t")
EXITED_STATES = ("Z", "X")
OWN_PROCESS = "self"


def process_table() -> dict[int, tuple[int, str]] | None:
    try:
        entries = [entry for entry in os.scandir(PROCESS_FOLDER) if entry.name.isdigit()]
    except OSError:
        return None
    table = {}
    for entry in entries:
        try:
            text = (Path(entry.path) / "stat").read_text()
        except OSError:
            continue
        state, parent = text[text.rindex(")") + 2:].split()[:2]
        table[int(entry.name)] = (int(parent), state)
    return table


def process_tree(root: int, table: dict[int, tuple[int, str]]) -> list[int]:
    children = {}
    for pid, (parent, _state) in table.items():
        children.setdefault(parent, []).append(pid)
    found, waiting = [], [root]
    while waiting:
        pid = waiting.pop()
        if pid in table and pid not in found:
            found.append(pid)
            waiting += children.get(pid, [])
    return found


def signalled(pid: int, wanted: signal.Signals) -> None:
    try:
        os.kill(pid, wanted)
    except ProcessLookupError:
        pass


def pid_space(pid: int | str) -> str:
    try:
        return os.readlink(PROCESS_FOLDER / str(pid) / "ns" / "pid")
    except OSError:
        return ""


def job_processes(roots: list[int], table: dict[int, tuple[int, str]]) -> list[int]:
    tree = [pid for root in roots for pid in process_tree(root, table)]
    own = pid_space(OWN_PROCESS)
    spaces = {space for space in map(pid_space, tree) if space and space != own}
    members = [pid for pid in table if pid_space(pid) in spaces]
    return list(dict.fromkeys([*tree, *members]))


def task_states(pid: int) -> list[str]:
    tasks = PROCESS_FOLDER / str(pid) / "task"
    try:
        names = os.listdir(tasks)
    except OSError:
        return []
    states = []
    for name in names:
        try:
            text = (tasks / name / "stat").read_text()
        except OSError:
            continue
        states.append(text[text.rindex(")") + 2])
    return states


def can_run(pid: int) -> bool:
    return any(state not in STOPPED_STATES + EXITED_STATES for state in task_states(pid))


def stopped_trees(roots: list[int]) -> bool:
    for _attempt in range(PAUSE_PASSES):
        table = process_table()
        if table is None:
            return False
        running = [pid for pid in job_processes(roots, table) if can_run(pid)]
        if not running:
            return True
        for pid in running:
            signalled(pid, signal.SIGSTOP)
        time.sleep(PAUSE_SETTLE_SECONDS)
    return False


def resumed_trees(roots: list[int]) -> None:
    table = process_table() or {}
    for pid in job_processes(roots, table):
        signalled(pid, signal.SIGCONT)


def running_job_roots(workspace) -> list[int]:
    terminals = getattr(workspace, "terminals", None)
    docked_pids = terminals.running_pids() if terminals is not None else []
    return [job.process.pid for job in workspace.jobs.values() if job.process.poll() is None] + docked_pids


@contextlib.contextmanager
def paused_jobs(workspace):
    roots = running_job_roots(workspace)
    if not roots:
        yield True
        return
    try:
        yield sys.platform != "win32" and stopped_trees(roots)
    finally:
        if sys.platform != "win32":
            resumed_trees(roots)


CONFINED = contextvars.ContextVar("confined", default=False)


@contextlib.contextmanager
def confined(wanted: bool):
    token = CONFINED.set(wanted)
    try:
        yield
    finally:
        CONFINED.reset(token)


def start_process(workspace, command: str) -> subprocess.Popen:
    pipes = {"cwd": workspace.root, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
             "stdin": subprocess.DEVNULL, "text": True, "encoding": "utf-8", "errors": "replace"}
    if workspace.sandbox is not None:
        sandboxed = workspace.sandbox.start(command, confined=CONFINED.get(), **pipes)
        if sandboxed is not None:
            return sandboxed
    arguments, options = shell_command(command)
    return subprocess.Popen(arguments, **pipes, **options)


@dataclass(frozen=True)
class HeldFolder:
    name: str
    place: Path
    identity: os.stat_result


def is_a_folder(place: Path) -> bool:
    try:
        return stat.S_ISDIR(os.stat(place).st_mode)
    except PermissionError:
        raise
    except (OSError, ValueError):
        return False


def command_folder(workspace, cwd: str) -> Path:
    if not cwd:
        return workspace.root
    folder = workspace.resolve(str(cwd))
    if not folder.is_relative_to(workspace.root):
        raise ToolError(f"cwd must be a folder inside the project, not {cwd}")
    if not is_a_folder(folder):
        raise ToolError(f"cwd {cwd} is not a folder in the project")
    return folder


def spelled_by_the_system(held: int, folder: Path) -> Path:
    if sys.platform == "darwin":
        import fcntl
        return Path(os.fsdecode(fcntl.fcntl(held, fcntl.F_GETPATH, bytes(MAC_PATH_BYTES)).rstrip(b"\0")))
    place = held_folder_place(held) or folder
    if place != folder:
        raise ToolError(FOLDER_CHANGED.format(place=folder))
    return place


@contextlib.contextmanager
def held_folder(workspace, cwd: str):
    folder = command_folder(workspace, cwd)
    name = workspace.shown(folder)
    if not WRITES_BENEATH:
        yield HeldFolder(name, folder, os.stat(folder))
        return
    held = os.open(folder, COMMAND_FOLDER_FLAGS)
    try:
        yield HeldFolder(name, spelled_by_the_system(held, folder), os.fstat(held))
    finally:
        os.close(held)


def refuse_changed_folder(held: HeldFolder) -> None:
    try:
        is_same = os.path.samestat(os.stat(held.place), held.identity) and held.place.resolve() == held.place
    except PermissionError:
        raise ToolError(FOLDER_CLOSED.format(place=held.place)) from None
    except OSError:
        is_same = False
    if not is_same:
        raise ToolError(FOLDER_CHANGED.format(place=held.place))
    if not os.access(held.place, os.X_OK):
        raise ToolError(FOLDER_CLOSED.format(place=held.place))


def in_folder(command: str, held: HeldFolder) -> str:
    if sys.platform == "win32":
        quoted = POWERSHELL_QUOTE.sub(r"\g<0>\g<0>", held.name)
        return command if held.name == "." else f"Set-Location -LiteralPath '{quoted}' -ErrorAction Stop; {command}"
    place = shlex.quote(str(held.place))
    refusal = shlex.quote(f"Error: {FOLDER_CHANGED.format(place=held.place)}")
    printed = shlex.quote(f"{held.place}\n{NAME_END}")
    return (f'cd -- {place} && [ "$(env pwd -P; echo {NAME_END})" = {printed} ] || {{ echo {refusal}; exit 1; }}; '
            f"{command}")


def asked_command(workspace) -> asked_call.AskedCall | None:
    call = asked_call.current()
    return call if call is not None and call.workspace is workspace and call.name in COMMAND_TOOLS else None


@contextlib.contextmanager
def folder_to_run_in(workspace, cwd: str):
    call = asked_command(workspace)
    if call is None:
        with held_folder(workspace, cwd) as held:
            yield held
        return
    if call.folder is None:
        raise ToolError(call.folder_problem)
    yield call.folder


def placed_command(workspace, command: str, cwd: str) -> str:
    with folder_to_run_in(workspace, cwd) as held:
        refuse_changed_folder(held)
        return in_folder(command, held)


def start_job(workspace, command: str, run_as: str = "", cwd: str = "", rules: tuple = NO_WAKE) -> str:
    job_id = str(len(workspace.jobs) + 1)
    watching = wake.for_job(job_id, *rules)
    if watching is not None:
        wake.check_room(workspace)
    workspace.jobs[job_id] = Job(command, start_process(workspace, run_as or command), cwd, watching)
    return f"Job {job_id} started in the background. Read it with command_output, end it with stop_command."


def job_of(workspace, job) -> Job:
    found = workspace.jobs.get(str(job))
    if found is None:
        raise ToolError(f"there is no background job {job}")
    return found


def command_output(workspace, job, wait_seconds=DEFAULT_OUTPUT_WAIT_SECONDS):
    running = job_of(workspace, job)
    running.wait_for_end(min(max(float(wait_seconds), 0), workspace.max_command_seconds))
    if running.wake is not None:
        running.wake.model_read(running.state() != STILL_RUNNING)
    return clipped(running.unread(), workspace.result_chars) + f"\n[job {job} {running.state()}]"


def stop_command(workspace, job):
    running = job_of(workspace, job)
    if running.process.poll() is None:
        stop(running.process)
        running.process.wait()
    if running.wake is not None:
        running.wake.disarm()
    return clipped(running.unread(), workspace.result_chars) + f"\n[job {job} stopped]"


def todo_write(workspace, items):
    if not isinstance(items, list):
        raise ToolError("items should be a list")
    for item in items:
        if not isinstance(item, dict) or item.get("status") not in TODO_MARKS or not str(item.get("text", "")).strip():
            raise ToolError("each item needs text and a status of pending, in_progress or done")
    workspace.todos = items
    return "\n".join(f"{TODO_MARKS[item['status']]} {item['text']}" for item in items) or "The list is empty."


def web_fetch(workspace, url):
    try:
        return webfetch.fetch(str(url))
    except webfetch.FetchError as error:
        raise ToolError(str(error)) from None


def text_of(output) -> str:
    if isinstance(output, bytes):
        return output.decode("utf-8", errors="replace")
    return output or ""


def output_after_stop(process: subprocess.Popen) -> str:
    try:
        return process.communicate(timeout=STOPPED_OUTPUT_SECONDS)[0]
    except subprocess.TimeoutExpired as error:
        process.wait()
        return text_of(error.output) + STRAY_OUTPUT_NOTE


STOPPED_LEAD = "[stopped after"


def timed_out_note(seconds: int, most: int) -> str:
    return (f"{STOPPED_LEAD} {seconds} s while still running, so it is not running now. A server or watcher "
            f"should run with background: true, then command_output reads it; a long install or build can run "
            f"again with a bigger timeout_seconds (up to {most}). Its output before it was stopped:]\n")


def interrupt_poll_seconds() -> float | None:
    return WINDOWS_INTERRUPT_POLL_SECONDS if sys.platform == "win32" else None


def wait_for_output(process: subprocess.Popen, seconds: float, poll_seconds: float | None) -> tuple[str, str]:
    if poll_seconds is None:
        return process.communicate(timeout=seconds)
    deadline = time.monotonic() + seconds
    while True:
        remaining = deadline - time.monotonic()
        try:
            return process.communicate(timeout=max(min(poll_seconds, remaining), 0))
        except subprocess.TimeoutExpired:
            if remaining <= poll_seconds:
                raise


def run_command(workspace, command, timeout_seconds=DEFAULT_COMMAND_SECONDS, background=False, cwd="",
                wake_on_exit=False, wake_on_match="", wake_when_quiet=None):
    run_as = placed_command(workspace, command, cwd)
    rules = (bool(wake_on_exit), wake_on_match or "", wake_when_quiet or None)
    if background:
        return start_job(workspace, command, run_as, cwd, rules)
    if rules != NO_WAKE:
        raise ToolError(WAKE_NEEDS_BACKGROUND)
    most = workspace.max_command_seconds
    seconds = min(max(int(timeout_seconds), 1), most)
    process = start_process(workspace, run_as)
    try:
        output, _ = wait_for_output(process, seconds, interrupt_poll_seconds())
    except subprocess.TimeoutExpired:
        stop(process)
        return timed_out_note(seconds, most) + clipped(output_after_stop(process), workspace.result_chars)
    except (KeyboardInterrupt, SystemExit):
        stop(process)
        process.wait()
        raise
    return clipped(output, workspace.result_chars) + f"\n[exit code {process.returncode}]"


def end_terminal_process(process: subprocess.Popen) -> None:
    table = process_table() if sys.platform != "win32" else None
    for pid in reversed(job_processes([process.pid], table) if table else []):
        signalled(pid, signal.SIGKILL)
    stop(process)
    try:
        process.wait(timeout=docked.STOP_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        pass


def terminal_spawn(workspace, run_as: str):
    def spawn(follower: int) -> tuple[subprocess.Popen, bool]:
        pipes = {"cwd": workspace.root, "stdin": follower, "stdout": follower, "stderr": follower}
        if workspace.sandbox is not None:
            sandboxed = workspace.sandbox.start(run_as, confined=CONFINED.get(), **pipes)
            if sandboxed is not None:
                return sandboxed, True
        arguments, options = shell_command(run_as)
        return subprocess.Popen(arguments, **pipes, **options, preexec_fn=docked.take_controlling_terminal), False

    return spawn


def waited_seconds(workspace, wait_seconds) -> float:
    return min(max(float(wait_seconds), 0), workspace.max_command_seconds)


def terminal_notes(terminal: docked.DockedTerminal) -> list[str]:
    if terminal.held_by_user():
        return [docked.USER_HOLDS_NOTE]
    return [docked.HIDDEN_INPUT_NOTE] if terminal.reads_hidden_input() else []


def terminal_report(workspace, terminal: docked.DockedTerminal, lead: str = "") -> str:
    terminal.settle_exit()
    shown = clipped(terminal.unread() or docked.NO_NEW_OUTPUT, workspace.result_chars)
    report = "\n".join([*([lead] if lead else []), shown, *terminal_notes(terminal), docked.state_line(terminal)])
    if not terminal.is_running():
        workspace.terminals.forget(terminal)
    return report


def require_docked() -> None:
    if not docked.SUPPORTED:
        raise ToolError(docked.NOT_HERE)


def terminal_start(workspace, command, cwd="", wait_seconds=docked.DEFAULT_WAIT_SECONDS, until=""):
    require_docked()
    if not str(command or "").strip():
        raise ToolError("command must name the program to start")
    if docked.is_shell(command):
        run_as = docked.SHELL_SETUP + placed_command(workspace, docked.without_line_editing(command), cwd)
    else:
        run_as = placed_command(workspace, command, cwd)
    terminal = workspace.terminals.start(command, terminal_spawn(workspace, run_as))
    terminal.wait_for_output(waited_seconds(workspace, wait_seconds), str(until or ""))
    return terminal_report(workspace, terminal)


def terminal_send(workspace, terminal, text="", enter=True, key="", wait_seconds=docked.DEFAULT_WAIT_SECONDS,
                  until=""):
    require_docked()
    found = workspace.terminals.running(terminal)
    found.type_for_model(str(text or ""), str(key or ""), enter is not False)
    found.wait_for_output(waited_seconds(workspace, wait_seconds), str(until or ""))
    return terminal_report(workspace, found)


def terminal_read(workspace, terminal, wait_seconds=docked.DEFAULT_WAIT_SECONDS, until=""):
    require_docked()
    found = workspace.terminals.named(terminal)
    if found.is_running() and not found.held_by_user():
        found.wait_for_output(waited_seconds(workspace, wait_seconds), str(until or ""))
    return terminal_report(workspace, found)


def terminal_handover(workspace, terminal, reason=""):
    require_docked()
    found = workspace.terminals.running(terminal)
    keyboard = workspace.terminals.keyboard
    if keyboard is None:
        raise ToolError(docked.NO_KEYBOARD)
    outcome = keyboard.hand_over(found, str(reason or ""))
    lead = docked.HANDED_BACK_ANSWER if outcome == docked.HANDED_BACK else docked.PROGRAM_ENDED_ANSWER
    return terminal_report(workspace, found, lead)


def terminal_stop(workspace, terminal):
    require_docked()
    found = workspace.terminals.stop(terminal)
    return terminal_report(workspace, found)


def search_transcripts(workspace, query):
    if not isinstance(query, str):
        raise wrong_type("query", "text", query)
    if workspace.transcripts is None:
        raise ToolError("this session keeps no transcripts")
    return clipped(workspace.transcripts.search(query), workspace.result_chars)


def impact(workspace, target, depth=2):
    from arty_cli import codesearch
    return codesearch.impact(workspace, target, depth)


def search_code(workspace, query, path=".", glob="*"):
    from arty_cli import codesearch
    return codesearch.search_code(workspace, query, path, glob)


HANDLERS = {
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "multi_edit": multi_edit,
    "notebook_edit": notebook_edit,
    "list_files": list_files,
    "search": search,
    "search_code": search_code,
    "impact": impact,
    "run_command": run_command,
    "command_output": command_output,
    "stop_command": stop_command,
    "todo_write": todo_write,
    "web_fetch": web_fetch,
    TRANSCRIPT_TOOL: search_transcripts,
    "terminal_start": terminal_start,
    "terminal_send": terminal_send,
    "terminal_read": terminal_read,
    "terminal_handover": terminal_handover,
    "terminal_stop": terminal_stop,
}


def function(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": {"type": "object", "properties": properties,
                                                            "required": required}}}


TEXT = {"type": "string"}
NUMBER = {"type": "integer"}
DEFINITIONS = [
    function("read_file", "Read a text file in the project. Lines come back numbered. A long file comes back "
                          f"{DEFAULT_READ_LINES} lines at a time with a header and, first time, an outline of its "
                          "definitions with line numbers; read on or jump with offset. A Jupyter notebook (.ipynb) "
                          "comes back as numbered cells with their text output.",
             {"path": TEXT, "offset": {**NUMBER, "description": "first line, from 1"},
              "limit": {**NUMBER, "description": "how many lines"}}, ["path"]),
    function("write_file", "Create a new file. An existing file is refused: change it with edit_file, or set "
                           "overwrite to true only when the whole file really has to be replaced.",
             {"path": TEXT, "content": TEXT,
              "overwrite": {"type": "boolean", "description": "replace an existing file completely"}},
             ["path", "content"]),
    function("edit_file", "Replace old_text with new_text in a file. old_text must match exactly once "
                          "(copy it from read_file without the line numbers) unless replace_all is true.",
             {"path": TEXT, "old_text": TEXT, "new_text": TEXT, "replace_all": {"type": "boolean"}},
             ["path", "old_text", "new_text"]),
    function("multi_edit", "Make several edit_file changes to one file in one step, in order, each applied to the "
                           "result of the one before. Each old_text must match exactly once unless its replace_all "
                           "is true. All or nothing: if any edit fails, the file is left as it was.",
             {"path": TEXT, "edits": {"type": "array", "items": {"type": "object", "properties": {
                 "old_text": TEXT, "new_text": TEXT, "replace_all": {"type": "boolean"}},
                 "required": ["old_text", "new_text"]}}}, ["path", "edits"]),
    function("notebook_edit", "Change one cell of a Jupyter notebook (.ipynb); never edit notebooks with edit_file. "
                              "cell is the number read_file shows. edit_mode: replace (default; a code cell's old "
                              "output is cleared), insert (the new cell takes that number) or delete.",
             {"path": TEXT, "cell": NUMBER, "source": TEXT,
              "cell_type": {"type": "string", "enum": list(CELL_TYPES)},
              "edit_mode": {"type": "string", "enum": list(EDIT_MODES)}}, ["path", "cell"]),
    function("list_files", "List files in the project by glob pattern, e.g. **/*.py.",
             {"pattern": TEXT, "path": {**TEXT, "description": "folder to look in, default the project"}}, []),
    function("search", "Search file contents with a regular expression. Returns file:line:text.",
             {"pattern": TEXT, "path": TEXT, "glob": {**TEXT, "description": "file name filter, e.g. *.py"}},
             ["pattern"]),
    function("search_code", "Find code by exact identifier or regular expression and by meaning in one search: "
                            "exact lines first, then definitions whose names, paths or docstrings are related to the "
                            "words (the result says how meaning was matched). Respects .gitignore and skips secret "
                            "files. Use search when you need every raw line.",
             {"query": TEXT, "path": {**TEXT, "description": "folder in the project, default all of it"},
              "glob": {**TEXT, "description": "file name filter, e.g. *.py"}}, ["query"]),
    function("impact", "What could break if this changes: who calls a function or method, up to depth levels out "
                       "(default 2, most 4), with file:line, the tests that reach it, and a note when the answer is "
                       "approximate. target is a name (Class.method works), file:line, or a file for everything in it "
                       "used elsewhere.",
             {"target": TEXT, "depth": NUMBER}, ["target"]),
    function("run_command", "Run a shell command in the project folder (bash on Linux, PowerShell on Windows). "
                            "Returns the output with stderr included, and the exit code; long output is trimmed to "
                            "its start and end, so no 2>&1 or tail is needed. To run it in a subfolder pass "
                            "cwd instead of cd. It is stopped after timeout_seconds "
                            f"(default {DEFAULT_COMMAND_SECONDS}); give long installs and builds more. Servers and "
                            "watchers never end, so start them with background: true. Instead of polling "
                            "command_output add wake_on_exit, wake_on_match (text) or wake_when_quiet "
                            f"(seconds); one-shot (print) runs wait {wake.PRINT_WAIT_SECONDS} s at most.",
             {"command": TEXT, "timeout_seconds": NUMBER,
              "background": {"type": "boolean"},
              "wake_on_exit": {"type": "boolean"}, "wake_on_match": TEXT, "wake_when_quiet": NUMBER,
              "cwd": {**TEXT, "description": "folder in the project"}},
             ["command"]),
    function("command_output", "Read new output from a background job. Waits up to "
                               f"wait_seconds (default {DEFAULT_OUTPUT_WAIT_SECONDS}) for the job to finish first; "
                               "pass more to wait for a long build.",
             {"job": TEXT, "wait_seconds": NUMBER}, ["job"]),
    function("stop_command", "Stop a background job.", {"job": TEXT}, ["job"]),
    function("todo_write", "Keep a short checklist for a job with several steps; send the whole list each time "
                           "with each item's status (pending, in_progress, done). The user sees it.",
             {"items": {"type": "array", "items": {"type": "object", "properties": {
                 "text": TEXT, "status": {"type": "string", "enum": ["pending", "in_progress", "done"]}},
                 "required": ["text", "status"]}}}, ["items"]),
    function("web_fetch", "Fetch a web page (documentation, an issue, an API reference) as text.",
             {"url": TEXT}, ["url"]),
    function(TRANSCRIPT_TOOL, "Search saved earlier conversation. All words must match.",
             {"query": TEXT}, ["query"]),
    *docked.OFFERED,
]

PROPERTIES = {definition["function"]["name"]: definition["function"]["parameters"]["properties"]
              for definition in DEFINITIONS}


def strict_boolean(key: str, value) -> bool:
    if value is None or isinstance(value, bool):
        return bool(value)
    word = str(value).strip().lower()
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    raise ToolError(f"{key} should be true or false, not {value!r}")


def from_json_text(schema: dict, value):
    wanted = JSON_TYPES.get(schema.get("type"))
    if wanted is None or not isinstance(value, str):
        return value
    try:
        found = json.loads(value)
    except ValueError:
        return value
    return found if isinstance(found, wanted) else value


def enum_value(schema: dict, value):
    allowed = schema.get("enum")
    if not allowed or not isinstance(value, str) or value in allowed:
        return value
    plain = value.strip().lower()
    plain = VALUE_ALIASES.get(plain, plain)
    return plain if plain in allowed else value


def typed_value(key: str, schema: dict, value):
    if schema.get("type") == "boolean":
        return strict_boolean(key, value)
    value = enum_value(schema, from_json_text(schema, value))
    item_properties = (schema.get("items") or {}).get("properties")
    if schema.get("type") == "array" and item_properties and isinstance(value, list):
        return [typed_values(item_properties, item) if isinstance(item, dict) else item for item in value]
    return value


def with_right_names(properties: dict, values: dict) -> dict:
    renamed = dict(values)
    for key in values:
        right = KEY_ALIASES.get(key)
        if key not in properties and right in properties and right not in renamed:
            renamed[right] = renamed.pop(key)
    return renamed


def typed_values(properties: dict, values: dict) -> dict:
    named = with_right_names(properties, values) if properties else values
    return {key: typed_value(key, properties.get(key, {}), value) for key, value in named.items()}


def typed_arguments(name: str, arguments: dict) -> dict:
    if name == "run_command" and not isinstance(arguments.get("command", ""), str):
        raise ToolError(NOT_TEXT_COMMAND)
    properties = PROPERTIES.get(name, {})
    typed = typed_values(properties, arguments)
    return {key: checked_value(key, properties.get(key, {}), value) for key, value in typed.items()}


def checked_value(key: str, schema: dict, value):
    if value is None:
        return value
    kind = schema.get("type")
    if kind == "string":
        return text_value(key, value)
    if kind == "integer":
        return number_value(key, value)
    if kind == "array":
        return checked_list(key, schema, value)
    if kind == "object":
        return checked_object(key, schema, value)
    return value


def wrong_type(key: str, expected: str, value) -> ToolError:
    return ToolError(f"wrong arguments: {key} should be {expected}, not {clipped(repr(value), WRONG_TYPE_ECHO_CHARS)}")


def text_value(key: str, value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    raise wrong_type(key, "text", value)


def number_value(key: str, value) -> int | float:
    found = finite_number(value)
    if found is None:
        raise wrong_type(key, "a number", value)
    return found if key in FRACTIONAL_NUMBERS else int(found)


def finite_number(value) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str) and NUMBER_TEXT.fullmatch(value.strip()):
        return number_from_text(value.strip())
    return None


def number_from_text(text: str) -> int | float | None:
    try:
        return int(text)
    except ValueError:
        found = float(text)
    return found if math.isfinite(found) else None


def checked_list(key: str, schema: dict, value) -> list:
    if not isinstance(value, list):
        raise wrong_type(key, "a list", value)
    item_schema = schema.get("items") or {}
    return [checked_value(f"{key}[{position}]", item_schema, item) for position, item in enumerate(value)]


def checked_object(key: str, schema: dict, value) -> dict:
    if not isinstance(value, dict):
        raise wrong_type(key, "an object", value)
    properties = schema.get("properties") or {}
    return {name: checked_value(f"{key}.{name}", properties.get(name, {}), found) for name, found in value.items()}


def parameter_note(name: str) -> str:
    definition = next((found["function"] for found in DEFINITIONS if found["function"]["name"] == name), None)
    if definition is None:
        return ""
    names = ", ".join(definition["parameters"]["properties"])
    needed = ", ".join(definition["parameters"]["required"])
    return f". Its parameters are {names}" + (f" ({needed} needed)" if needed else "")


def run(name: str, arguments: dict, workspace: Workspace) -> str:
    handler = HANDLERS.get(name)
    if handler is None:
        return f"Error: there is no tool called {name}"
    try:
        return handler(workspace, **arguments)
    except TypeError as error:
        return f"Error: wrong arguments for {name}: {error}{parameter_note(name)}"
    except (ToolError, OSError, ValueError) as error:
        return f"Error: {error}"
    except Exception as error:
        return f"Error: {name} failed unexpectedly ({type(error).__name__}: {error})"
