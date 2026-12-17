import ast
import difflib
import io
import os
import re
import shlex
import stat
import subprocess
import threading
import tokenize
from dataclasses import dataclass, field, replace
from pathlib import Path

from arty_cli import admin, contract, finish, rules, safe_git, tools

PYTHON_SUFFIXES = {".py", ".pyi"}
HASH_SUFFIXES = {".sh", ".bash", ".zsh", ".rb", ".pl", ".pm", ".r", ".ps1", ".psm1", ".nim", ".ex", ".exs", ".jl",
                 ".cr"}
C_LIKE_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".go", ".rs", ".c", ".h", ".cpp",
                   ".cc", ".cxx", ".hpp", ".hh", ".java", ".kt", ".kts", ".swift", ".cs", ".scala", ".dart", ".php",
                   ".m", ".mm", ".groovy", ".proto", ".css", ".scss", ".less", ".sass", ".zig", ".v", ".sol", ".glsl",
                   ".hlsl"}
PYTHON_DIRECTIVE = re.compile(r"^#\s*(!|-\*-|noqa|type:|pragma|pylint|mypy:|ruff:|flake8:|isort:|fmt:|nosec|"
                              r"pyright:|coding[:=]|SPDX-License-Identifier)")
HASH_DIRECTIVE = re.compile(r"^#\s*(!|shellcheck|frozen_string_literal|rubocop|encoding:|nolint|region|endregion|"
                            r"requires|SPDX-License-Identifier)", re.I)
C_LIKE_DIRECTIVE = re.compile(
    r"^(//|/\*+|#)\s*("
    r"@ts-|eslint|prettier|biome-|istanbul|c8 |v8 |go:|nolint|noinspection|tslint|jshint|jslint|jscs|global |globals |"
    r"cspell|spell-checker|<reference|sourceMappingURL|@__PURE__|@type |@typedef|@ts-check|@jsx|@flow|@refresh|"
    r"#region|#endregion|region\b|endregion\b|swiftlint|clang-format|NOLINT|IWYU|rustfmt|clippy|deno-|webpack|vite-|"
    r"turbo-ignore|prettier-ignore|@license|@preserve|@vite-|coverage:|SPDX-|"
    r"==/?UserScript==|@name\b|@namespace\b|@version\b|@description\b|@author\b|@match\b|@include\b|@exclude\b|"
    r"@grant\b|@connect\b|@run-at\b|@noframes\b|@require\b|@resource\b|@icon\b|@downloadURL\b|@updateURL\b|"
    r"@homepageURL\b|@supportURL\b|@sandbox\b|@antifeature\b|@inject-into\b|@unwrap\b"
    r")",
    re.I,
)
QUOTED = re.compile(r'"(?:\\.|[^"\\\n])*"' r"|'(?:\\.|[^'\\\n])*'" r"|`(?:\\.|[^`\\])*`", re.S)
WEB_ADDRESS_SCHEME = re.compile(r"https?://")
TRAILING_HASH_COMMENT = re.compile(r"(?<![\$\{\\\w])\s#(?!\{)")
LINE_COMMENT, BLOCK_START, BLOCK_END = "//", "/*", "*/"
SHEBANG = "#!"
EM_DASH = "\u2014"
COMMENT, DOCSTRING, EM_DASH_KIND = "comment", "docstring", "em dash"
MAX_SHOWN_CHARS = 120
MAX_COMMENT_SEND_BACKS = 3
GIT_LISTING_SECONDS = 5
GIT_ALL_WORDS = ("--no-optional-locks", "ls-files", "-z", "-t", "--cached", "--others", "--exclude-standard")
GIT_INDEX_WORDS = ("--no-optional-locks", "ls-files", "-z", "-s", "-v")
GIT_DIRTY_WORDS = ("--no-optional-locks", "diff", "--name-only", "-z", "--relative")
GIT_IGNORE_STAT_WORDS = ("config", "--bool", "--get", "core.ignoreStat")
GIT_HASH_WORDS = ("hash-object", "--stdin-paths")
GIT_HASHING_SECONDS = 30
UNTRACKED_TAG = "?"
SKIP_WORKTREE_TAG = "S"
SYMLINK_MODE = "120000"
LINE_ENDINGS = {"\n", "\r"}
GIT_RECORDS = ".arty/"
MAX_GIT_FILES = 50000
MAX_TREE_FILES = 5000
UNWATCHED_FOLDERS = {"node_modules", "__pycache__", "venv", "target", "dist", "build"}
JOB_STARTED = re.compile(r"^Job (\S+) started in the background")
EXIT_CODE_AT_THE_END = re.compile(r"\[(?:job \S+ finished with )?exit code (-?\d+)\]\s*$")
STOPPED_AT_THE_END = re.compile(r"\[stopped after \d+ s\b[^\]]*\]\s*$")
NOT_RUN_EXIT_CODES = ("126", "127")
COMMAND_SEPARATORS = re.compile(r"&&|\|\||[;|&\n]")
ENVIRONMENT_SETTING = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
NOT_CHECKING_PROGRAMS = {
    "cd", "pushd", "popd", "echo", "printf", "mkdir", "touch", "cp", "mv", "rm", "ln", "chmod", "ls", "cat", "head",
    "tail", "less", "grep", "rg", "find", "sed", "awk", "wc", "pwd", "which", "true", "false", "sleep", "tee", "sort",
    "uniq", "diff", "tree", "stat", "file", "du", "export", "set", "git", "dir", "type", "write-output",
    "write-host", "get-content", "get-childitem", "select-string", "set-location", "new-item", "remove-item",
}
HITS_LEAD = "Rule check: remove these from the lines you added (the task can't finish while they are there):"
HITS_ADVICE = ("Delete each comment or docstring (one turned into a # comment is still a comment) and say it in "
               "code instead: a clearer name, a smaller function or a named constant; reasons go in the history "
               "entry. Only tool directives may stay (shebangs, encoding lines, lint or type suppressions, license "
               "headers). Replace an em dash with a comma, colon or brackets.")
FINISH_LEAD = "Before you finish (ArtyCode's built-in rules):"
VERIFY_REQUEST = ("You changed files but ran nothing to check them after the last change. Run the project's tests "
                  "now with run_command (or a build, a lint or the program itself) and read the result. If it can't "
                  f"be checked, write {rules.UNVERIFIED} in your report with what would check it.")
FAILING_LEAD = "Your last test run still fails:"
FAILING_REQUEST = (FAILING_LEAD + " {summary}\nFix the code and run the tests again. If they can't pass, write "
                   f"{rules.UNVERIFIED} in your report and say why.")
REPORT_REMINDER = (f"Then finish with your report: Outcome (DONE, PARTIAL, BLOCKED or {rules.UNVERIFIED}), Changed, "
                   "Verification (each command and its result), Assumptions, Open items.")
VERIFY_STEP = "verify"
SENT_BACK_NOTE = "Rule check: sent back to"
LEFT_IN_NOTE = "Rule check: still in the lines added:"


@dataclass(frozen=True)
class Hit:
    line: int
    kind: str
    text: str


@dataclass
class Turn:
    baselines: dict = field(default_factory=dict)
    steps: int = 0
    changed_at: int = 0
    checked_at: int = 0
    comment_send_backs: int = 0
    failing_run: finish.TestRun | None = None
    declared: dict = field(default_factory=contract.Declared)
    last_test_cwd: str = ""
    contract_send_backs: int = 0
    jobs: dict = field(default_factory=dict)
    read_jobs: set = field(default_factory=set)
    told_could_not_run: set = field(default_factory=set)
    asked: set = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def next_step(self) -> int:
        self.steps += 1
        return self.steps


@dataclass(frozen=True)
class Watched:
    name: str
    command: str
    path: Path | None
    before: str | None
    cwd: str = ""
    tree: tuple | None = None
    baseline: tuple | None = None
    background: bool = False
    job: str = ""
    timeout: float = 0


def shortened(text: str) -> str:
    stripped = text.strip()
    return stripped if len(stripped) <= MAX_SHOWN_CHARS else stripped[:MAX_SHOWN_CHARS - 3] + "..."


def python_token_hits(text: str) -> list[Hit]:
    found = []
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type != tokenize.COMMENT:
            continue
        is_shebang = token.start[0] <= 2 and token.string.startswith(SHEBANG)
        if is_shebang or PYTHON_DIRECTIVE.match(token.string):
            continue
        found.append(Hit(token.start[0], COMMENT, token.line.strip() or token.string))
    return found


def docstring_hits(text: str) -> list[Hit]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    documented = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return [Hit(node.body[0].lineno, DOCSTRING, ast.get_docstring(node, clean=False) or "")
            for node in ast.walk(tree)
            if isinstance(node, documented) and node.body and ast.get_docstring(node, clean=False) is not None]


def python_hits(text: str) -> list[Hit]:
    try:
        comments = python_token_hits(text)
    except (tokenize.TokenError, SyntaxError):
        return hash_hits(text)
    return comments + docstring_hits(text)


def hash_hits(text: str) -> list[Hit]:
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            allowed = (number == 1 and stripped.startswith(SHEBANG)) or HASH_DIRECTIVE.match(stripped)
            if not allowed:
                found.append(Hit(number, COMMENT, stripped))
            continue
        if TRAILING_HASH_COMMENT.search(QUOTED.sub('""', line)):
            found.append(Hit(number, COMMENT, stripped))
    return found


def opens_block(fragment: str) -> bool:
    return fragment.startswith(BLOCK_START) and BLOCK_END not in fragment


def c_like_line_hit(line: str) -> tuple[bool, bool]:
    stripped = line.strip()
    if stripped.startswith((LINE_COMMENT, BLOCK_START)):
        return not C_LIKE_DIRECTIVE.match(stripped), opens_block(stripped)
    cleaned = WEB_ADDRESS_SCHEME.sub("", QUOTED.sub('""', line))
    line_at, block_at = cleaned.find(LINE_COMMENT), cleaned.find(BLOCK_START)
    if line_at >= 0 and cleaned[:line_at].count("`") % 2 == 0 and not C_LIKE_DIRECTIVE.match(cleaned[line_at:].strip()):
        return True, False
    if block_at >= 0 and not C_LIKE_DIRECTIVE.match(cleaned[block_at:].strip()):
        return True, BLOCK_END not in cleaned[block_at:]
    return False, False


def c_like_hits(text: str) -> list[Hit]:
    found, in_block = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if in_block:
            found.append(Hit(number, COMMENT, line.strip()))
            in_block = BLOCK_END not in line
            continue
        is_comment, in_block = c_like_line_hit(line)
        if is_comment:
            found.append(Hit(number, COMMENT, line.strip()))
    return found


def comment_hits(path: Path, text: str) -> list[Hit]:
    suffix = Path(path).suffix.lower()
    if suffix in PYTHON_SUFFIXES:
        return python_hits(text)
    if suffix in HASH_SUFFIXES:
        return hash_hits(text)
    if suffix in C_LIKE_SUFFIXES:
        return c_like_hits(text)
    return []


def em_dash_hits(text: str) -> list[Hit]:
    return [Hit(number, EM_DASH_KIND, line.strip()) for number, line in enumerate(text.splitlines(), 1)
            if EM_DASH in line]


def added_line_numbers(before: str, after: str) -> set[int]:
    matcher = difflib.SequenceMatcher(None, before.splitlines(), after.splitlines(), autojunk=False)
    return {number + 1 for tag, _start, _end, added_from, added_to in matcher.get_opcodes()
            if tag in ("replace", "insert") for number in range(added_from, added_to)}


def added_hits(path: Path, before: str, after: str) -> list[Hit]:
    added = added_line_numbers(before, after)
    if not added:
        return []
    found = [hit for hit in comment_hits(path, after) + em_dash_hits(after) if hit.line in added]
    return sorted(found, key=lambda hit: (hit.line, hit.kind))


def hits_note(workspace, found: dict) -> str:
    listed = [f"{workspace.shown(path)}:{hit.line}: {hit.kind}: {shortened(hit.text)}"
              for path, hits in found.items() for hit in hits]
    return "\n".join([HITS_LEAD, *listed, HITS_ADVICE])


def program_of(part: str) -> str:
    try:
        words = shlex.split(part)
    except ValueError:
        words = part.split()
    words = [word for word in words if not ENVIRONMENT_SETTING.match(word)]
    return Path(words[0]).name.lower() if words else ""


def is_checking_command(command: str) -> bool:
    programs = [program_of(part) for part in COMMAND_SEPARATORS.split(command or "")]
    return any(program and program not in NOT_CHECKING_PROGRAMS for program in programs)


def text_or_none(path: Path) -> str | None:
    try:
        return tools.read_text(path)
    except (tools.ToolError, OSError):
        return None


def current_turn(workspace) -> Turn | None:
    if not rules.checked(workspace):
        return None
    turn = workspace.rules.turn
    return turn if isinstance(turn, Turn) else None


def known_checks(workspace) -> dict:
    turn = current_turn(workspace)
    return contract.carried(turn.declared) if turn is not None else contract.Declared()


def start_turn(workspace) -> None:
    if rules.checked(workspace):
        workspace.rules.turn = Turn(declared=known_checks(workspace))


def forget_checks(workspace, known: dict | None = None) -> None:
    if rules.checked(workspace):
        workspace.rules.turn = Turn(declared=contract.carried(known or {}))


def tree_of(root: Path) -> dict:
    found = {}
    for current, folders, files in os.walk(root):
        folders[:] = [name for name in folders if not name.startswith(".") and name not in UNWATCHED_FOLDERS]
        for name in files:
            path = Path(current) / name
            try:
                info = path.stat()
            except OSError:
                continue
            found[path] = (info.st_mtime_ns, info.st_size)
            if len(found) >= MAX_TREE_FILES:
                return found
    return found


def stat_of(path: Path) -> tuple | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISLNK(info.st_mode):
        return info.st_mtime_ns, info.st_size
    try:
        target = path.stat()
    except OSError:
        return info.st_mtime_ns, info.st_size, None
    return info.st_mtime_ns, info.st_size, target.st_mtime_ns, target.st_size


def git_output(root: Path, words: tuple, text: bytes | None = None, seconds: int = GIT_LISTING_SECONDS) -> bytes | None:
    git = admin.system_program(admin.GIT_PROGRAM, Path(root))
    if not git:
        return None
    extra = {} if text is None else {"input": text}
    try:
        finished = safe_git.run([git], words, cwd=str(root), capture_output=True, timeout=seconds, **extra)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return finished.stdout if finished.returncode == 0 else None


def names_of(listed: bytes) -> list[str]:
    return [os.fsdecode(name) for name in listed.split(b"\0") if name]


@dataclass(frozen=True)
class Listing:
    stats: dict
    index: dict
    unwatched: frozenset
    symlinks: frozenset


def is_kept(name: str) -> bool:
    return bool(name) and not name.startswith(GIT_RECORDS)


def all_git_files(root: Path) -> dict | None:
    listed = git_output(root, GIT_ALL_WORDS)
    if listed is None:
        return None
    entries = [(entry[:1] != UNTRACKED_TAG.encode(), os.fsdecode(entry[2:])) for entry in listed.split(b"\0")
               if len(entry) > 2]
    names = [name for _tracked, name in sorted(entries, key=lambda entry: not entry[0]) if is_kept(name)]
    return {name: stat_of(Path(root) / name) for name in names[:MAX_GIT_FILES]}


def is_unwatched(tag: str) -> bool:
    return tag.islower() or tag == SKIP_WORKTREE_TAG


def git_listing(root: Path) -> Listing | None:
    listed = git_output(root, GIT_INDEX_WORDS)
    if listed is None:
        return None
    index, unwatched, symlinks = {}, set(), set()
    for entry in listed.split(b"\0"):
        head, _, raw_name = entry.partition(b"\t")
        fields, name = head.decode(errors="replace").split(), os.fsdecode(raw_name)
        if len(fields) < 3 or not is_kept(name):
            continue
        index[name] = fields[2]
        if is_unwatched(fields[0]):
            unwatched.add(name)
        if fields[1] == SYMLINK_MODE:
            symlinks.add(name)
    kept = list(index)[:MAX_GIT_FILES]
    return Listing({name: stat_of(Path(root) / name) for name in kept}, index, frozenset(unwatched),
                   frozenset(symlinks))


def can_be_hashed(name: str) -> bool:
    return not set(name) & LINE_ENDINGS


def git_hashes(root: Path, names: list[str]) -> dict | None:
    hashable = [name for name in names if can_be_hashed(name)]
    if not hashable:
        return {}
    top = Path(root).resolve()
    lines = b"".join(os.fsencode(top / name) + b"\n" for name in hashable)
    printed = git_output(root, GIT_HASH_WORDS, lines, GIT_HASHING_SECONDS)
    ids = printed.decode().split() if printed is not None else []
    return dict(zip(hashable, ids)) if len(ids) == len(hashable) else None


def dirty_hashes(root: Path, names: list[str]) -> dict | None:
    present = [name for name in names if os.path.lexists(Path(root) / name)]
    hashed = git_hashes(root, present)
    return {**{name: None for name in names}, **hashed} if hashed is not None else None


def git_baseline(root: Path) -> tuple[Listing, dict | None] | None:
    listing = git_listing(root)
    if listing is None:
        return None
    ignores_stat = (git_output(root, GIT_IGNORE_STAT_WORDS) or b"").strip() == b"true"
    if ignores_stat:
        listing = replace(listing, unwatched=frozenset(listing.index))
    dirty = git_output(root, GIT_DIRTY_WORDS)
    names = [name for name in names_of(dirty) if name in listing.index] if dirty is not None else None
    return listing, dirty_hashes(root, names) if names is not None else None


def content_changed(root: Path, before: tuple, after: Listing) -> bool:
    earlier, dirty_hashes = before
    moved = [name for name in earlier.stats.keys() | after.stats.keys()
             if earlier.stats.get(name) != after.stats.get(name)]
    if not moved:
        return False
    if dirty_hashes is None or any(name in earlier.unwatched | after.unwatched | after.symlinks | earlier.symlinks
                                   or name not in earlier.index or name not in after.stats for name in moved):
        return True
    now = git_hashes(root, moved)
    if now is None:
        return True
    return any(now.get(name) is None or now.get(name) != dirty_hashes.get(name, earlier.index[name])
               for name in moved)


def workspace_snapshot(root: Path, is_check: bool, before: bool = True) -> tuple[tuple | None, object]:
    if is_check:
        found = git_baseline(root) if before else git_listing(root)
        listing = found[0] if before and found is not None else found
        return (("git", listing.stats), found) if listing is not None else (None, None)
    listed = all_git_files(root)
    return (("git", listed) if listed is not None else ("files", tree_of(root))), None


def project_folder(workspace, cwd) -> str:
    if not cwd:
        return ""
    try:
        inside = workspace.resolve(str(cwd)).relative_to(workspace.root)
        return "" if inside == Path(".") else inside.as_posix()
    except (tools.ToolError, OSError, ValueError):
        return str(cwd)


def watch(workspace, name: str, arguments: dict) -> Watched | None:
    if current_turn(workspace) is None:
        return None
    if name == "run_command":
        background = bool(arguments.get("background"))
        command = str(arguments.get("command") or "")
        tree, baseline = (None, None) if background else snapshot_for(workspace, command)
        return Watched(name, command, None, None, project_folder(workspace, arguments.get("cwd")), tree, baseline,
                       background, timeout=float(arguments.get("timeout_seconds") or 0))
    if name == "command_output":
        job = workspace.jobs.get(str(arguments.get("job")))
        return Watched(name, job.command if job is not None else "", None, None, getattr(job, "cwd", ""),
                       job=str(arguments.get("job")))
    if name not in tools.CHANGING_TOOLS:
        return None
    try:
        path = workspace.resolve(str(arguments.get("path") or ""))
    except (tools.ToolError, OSError, ValueError):
        return None
    return Watched(name, "", path, text_or_none(path))


def ran_to_the_end(result: str) -> bool:
    ended = EXIT_CODE_AT_THE_END.search(result)
    if ended is not None:
        return ended.group(1) not in NOT_RUN_EXIT_CODES
    return STOPPED_AT_THE_END.search(result) is not None


def could_not_run(result: str) -> bool:
    ended = EXIT_CODE_AT_THE_END.search(result)
    return ended is not None and ended.group(1) in NOT_RUN_EXIT_CODES


def note_for_contract(turn: Turn, watched: Watched, result: str) -> None:
    if not watched.job:
        contract.noted(turn.declared, watched.command, watched.cwd, result, turn.next_step(), watched.timeout)
        return
    if watched.job in turn.read_jobs:
        return
    turn.read_jobs.add(watched.job)
    contract.noted(turn.declared, watched.command, watched.cwd, result, turn.jobs.pop(watched.job, 0))


def after_command(turn: Turn, watched: Watched, result: str) -> None:
    if not is_checking_command(watched.command):
        return
    ran = ran_to_the_end(result)
    if not (ran or could_not_run(result)):
        return
    with turn.lock:
        note_for_contract(turn, watched, result)
    if not ran:
        return
    run = finish.test_run_of(watched.command, result)
    with turn.lock:
        if run is not None:
            turn.last_test_cwd = contract.folder_of(watched.cwd, watched.command)
        turn.failing_run = run if run is not None and run.failed else None
        if turn.failing_run is None:
            turn.checked_at = turn.next_step()


def started_job(turn: Turn, result: str) -> None:
    started = JOB_STARTED.match(result)
    if started is not None:
        with turn.lock:
            turn.jobs[started.group(1)] = turn.next_step()


def snapshot_for(workspace, command: str, before: bool = True) -> tuple[tuple | None, object]:
    return workspace_snapshot(workspace.root, bool(contract.kind_of(command)), before)


def command_changed_files(workspace, watched: Watched) -> bool:
    after, listing = snapshot_for(workspace, watched.command, before=False)
    if watched.tree is None or after is None or after == watched.tree:
        return False
    if watched.baseline is None:
        return True
    return content_changed(workspace.root, watched.baseline, listing)


def changed_by_command(turn: Turn, watched: Watched, workspace) -> None:
    if not command_changed_files(workspace, watched):
        return
    with turn.lock:
        turn.changed_at = turn.next_step()


def checked_result(workspace, watched: Watched | None, result: str) -> str:
    turn = current_turn(workspace)
    if turn is None or watched is None:
        return result
    if watched.path is None:
        if watched.background:
            started_job(turn, result)
        changed_by_command(turn, watched, workspace)
        after_command(turn, watched, result)
        return result
    after = text_or_none(watched.path)
    if after is None or after == watched.before:
        return result
    with turn.lock:
        baseline = turn.baselines.setdefault(watched.path, watched.before or "")
        step = turn.next_step()
        if not rules.is_record_path(workspace, watched.path):
            turn.changed_at = step
    hits = added_hits(watched.path, baseline, after)
    return f"{result}\n\n{hits_note(workspace, {watched.path: hits})}" if hits else result


def outstanding_hits(turn: Turn) -> dict:
    found = {}
    for path, baseline in list(turn.baselines.items()):
        current = text_or_none(path)
        hits = added_hits(path, baseline, current) if current is not None else []
        if hits:
            found[path] = hits
    return found


def verify_request(workspace, turn: Turn) -> str:
    if turn.failing_run is None:
        return VERIFY_REQUEST
    return "" if finish.is_on(workspace) else FAILING_REQUEST.format(summary=turn.failing_run.summary)


def missing_steps(workspace, turn: Turn, answer: str) -> list[tuple[str, str]]:
    missing = []
    request = verify_request(workspace, turn)
    if turn.checked_at <= turn.changed_at and rules.UNVERIFIED not in answer and request:
        missing.append((VERIFY_STEP, request))
    return [(step, request) for step, request in missing if step not in turn.asked]


def show(screen, line: str) -> None:
    shown = getattr(screen, "show_activity", None)
    if shown is not None:
        shown(line)


def finish_reasons(workspace, turn: Turn, answer: str, screen) -> list[str]:
    reasons = []
    outstanding = outstanding_hits(turn)
    if outstanding and turn.comment_send_backs < MAX_COMMENT_SEND_BACKS:
        turn.comment_send_backs += 1
        reasons.append(hits_note(workspace, outstanding))
    elif outstanding:
        show(screen, f"{LEFT_IN_NOTE} {', '.join(workspace.shown(path) for path in outstanding)}")
    missing = missing_steps(workspace, turn, answer)
    if missing:
        step, request = missing[0]
        turn.asked.add(step)
        reasons.append(request)
    return reasons


def sent_back(workspace, messages: list[dict], answer: str, screen=None) -> bool:
    turn = current_turn(workspace)
    if turn is None or not turn.changed_at:
        return False
    reasons = finish_reasons(workspace, turn, answer, screen)
    if not reasons:
        return False
    show(screen, f"{SENT_BACK_NOTE} {', '.join(sent_for(reason) for reason in reasons)}")
    messages.append({"role": "user", "content": "\n\n".join([FINISH_LEAD, *reasons, REPORT_REMINDER])})
    return True


def sent_for(reason: str) -> str:
    if reason.startswith(HITS_LEAD):
        return "remove comments or em dashes"
    if reason.startswith(FAILING_LEAD):
        return "fix the failing tests"
    return "check the work"


def contract_entries(workspace) -> list[dict]:
    turn = current_turn(workspace)
    return contract.report(turn.declared, turn.changed_at) if turn is not None else []


def contract_is_green(workspace) -> bool:
    turn = current_turn(workspace)
    return turn is None or contract.is_green(turn.declared, turn.changed_at)


def unmet_checks(workspace, planning: bool, answer: str) -> tuple[Turn | None, list[dict]]:
    turn = current_turn(workspace)
    if turn is None or planning or contract.reports_honestly(answer):
        return None, []
    return turn, contract.unmet(turn.declared, turn.changed_at)


def already_sent_back_keys(workspace, turn: Turn) -> set:
    keys = set()
    found = finish.check_of(workspace)
    if found is not None and found.follow_ups and found.last is not None:
        keys.add(contract.key_of(turn.last_test_cwd, found.last.command))
    if turn.failing_run is not None and VERIFY_STEP in turn.asked:
        keys.add(contract.key_of(turn.last_test_cwd, turn.failing_run.command))
    return keys


def worth_sending_back(workspace, turn: Turn, entries: list[dict]) -> list[dict]:
    covered = already_sent_back_keys(workspace, turn)
    return [entry for entry in entries
            if not (entry["state"] == contract.FAILED and contract.entry_key(entry) in covered)
            and not (entry["state"] == contract.COULD_NOT_RUN and contract.entry_key(entry) in turn.told_could_not_run)]


def contract_sent_back(workspace, planning: bool, messages: list[dict], answer: str, screen=None) -> bool:
    turn, entries = unmet_checks(workspace, planning, answer)
    entries = worth_sending_back(workspace, turn, entries) if entries else []
    if not entries or turn.contract_send_backs >= finish.MAX_FOLLOW_UPS:
        return False
    turn.contract_send_backs += 1
    turn.told_could_not_run |= {contract.entry_key(entry) for entry in entries
                                if entry["state"] == contract.COULD_NOT_RUN}
    show(screen, contract.SHOWN_REQUEST.format(count=len(entries), plural=contract.plural_of(len(entries))))
    messages.append({"role": "user", "content": contract.request_for(entries)})
    return True


def contract_statement(workspace, planning: bool, answer: str) -> str:
    _turn, entries = unmet_checks(workspace, planning, answer)
    return contract.statement_for(entries) if entries else ""
