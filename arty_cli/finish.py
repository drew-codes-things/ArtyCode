import re
import shlex
import string
import threading
from dataclasses import dataclass, field

TEST_PROGRAMS = {"pytest", "py.test", "tox", "nox", "jest", "vitest", "mocha", "rspec", "phpunit", "ctest"}
TEST_MODULES = {"pytest", "unittest", "tox", "nox"}
TEST_TASK_RUNNERS = {"npm", "yarn", "pnpm", "bun", "deno", "go", "cargo", "make", "dotnet", "mvn", "gradle",
                     "gradlew", "mix", "swift"}
TEST_TASK = re.compile(r"test\b")
TASK_VALUE_FLAGS = {"-C", "--cwd", "--prefix", "--filter", "-F", "-w", "--workspace", "--dir", "-f", "--file", "--project",
                    "--manifest-path"}
CHECK_TASK_RUNNERS = {"make", "gradle", "gradlew"}
SHELLS = {"bash", "sh", "zsh", "dash"}
TEST_SCRIPT = re.compile(r"(?:run[_-]?)?tests?\.(?:sh|bash|zsh)$", re.I)
PYTHON_PROGRAM = re.compile(r"(?:python[\d.]*|py)$")
LAUNCHERS = {"env", "time", "command", "exec", "nice", "nohup", "npx", "bunx", "pnpx", "xvfb-run", "timeout"}
TWO_WORD_LAUNCHERS = {("uv", "run"), ("poetry", "run"), ("pipenv", "run"), ("pdm", "run"), ("rye", "run"),
                      ("hatch", "run"), ("bundle", "exec"), ("pnpm", "exec"), ("yarn", "exec"), ("npm", "exec")}
PIECE_SEPARATORS = re.compile(r"&&|\|\||(?<![<>&])&(?![>&])|[;|\n()]")
ENVIRONMENT_SETTING = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
DURATION = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")
WINDOWS_PROGRAM_ENDINGS = (".exe", ".bat", ".cmd")
EXIT_CODE_AT_THE_END = re.compile(r"\[(?:job \S+ finished with )?exit code (-?\d+)\]\s*$")
FAILURE_COUNTS = re.compile(r"\b(\d+) (?:failed|failures?|errors?)\b", re.I)
UNITTEST_COUNTS = re.compile(r"(?:failures|errors)=(\d+)")
UNITTEST_FAILED = re.compile(r"^FAILED \(")
MAX_FOLLOW_UPS = 2
TAIL_LINES = 25
MAX_TAIL_CHARS = 2_500
FOLLOW_UP = ("Before you finish: the last test run still fails ({summary}), from `{command}`. The end of its output:"
             "\n```\n{tail}\n```\n"
             "Keep fixing the code until the tests pass and run them again to show it. If they can't pass, explain "
             "clearly why, naming the tests that still fail.")
SHOWN_NOTE = "Finish check: the last test run still fails ({summary}), so Arty was asked to keep going"
PASSED_COUNT = re.compile(r"\b(\d+) passed\b", re.I)
TESTS_RAN = re.compile(r"\b\d+ (?:passed|failed)\b|\bRan \d+ tests?\b|^--- (?:PASS|FAIL):|^ok\s", re.I | re.M)
FAILED_NAMES = (re.compile(r"^(?:FAILED|ERROR) ([^\s(]\S*)"), re.compile(r"^(?:FAIL|ERROR): (\S+)"),
                re.compile(r"^\s*--- FAIL: (\S+)"),
                re.compile(r"^\s*[\u2715\u00d7] (.+?)(?: \(\d+ m?s\))?$"))
MAX_NAMED_TESTS = 8
UNDO_TOOL = "undo_edits"
WORSE_LEAD = "ArtyCode check: your edits made the tests worse."
NEWLY_FAILING_LEAD = "Newly failing:"
WORSE_NOTE = (WORSE_LEAD + " `{command}` gave {before} at an earlier run in this request; now it gives {now}. "
              "{newly}Fix what your last edits broke, or call " + UNDO_TOOL + " to put the files back as they were "
              "at that earlier run, then run the tests again.")
SHOWN_WORSE = "Tests check: Arty's edits made the tests worse ({before}, now {now}); Arty was told and offered undo"
NOTHING_TO_GO_BACK_TO = "Error: there is no better test run in this request to go back to"
TOO_FAR_BACK = "Error: too many changes were made since the better test run for ArtyCode to undo them all"
UNDONE = "Undid {count} change{plural} since the better test run ({before}). Run the tests again to check."
UNDO_STOPPED = "Undid {count} of the changes since the better test run, then stopped: {reason}"
UNDO_QUESTION = ("Use undo_edits: put back {count} change{plural} ({files}) to how the files were at the test run "
                 "that gave {before}?")
UNDO_QUESTION_UNKNOWN = "Use undo_edits? (there is no better test run to go back to, so nothing would change)"


@dataclass(frozen=True)
class TestRun:
    command: str
    exit_code: int
    failed: bool
    summary: str
    tail: str
    failures: int | None
    passed: int | None = None
    failed_names: tuple = ()
    ran_tests: bool = False

    def counts(self) -> str:
        if self.failures is None and self.passed is None:
            return self.summary or f"exit code {self.exit_code}"
        return f"{self.failures or 0} failed, {self.passed or 0} passed"

    def standing(self) -> tuple[bool, bool, int, int]:
        return not self.failed, self.ran_tests, (self.passed if self.passed is not None else -1), -(self.failures or 0)


@dataclass(frozen=True)
class GoodRun:
    run: TestRun
    last_change: object


WORD_PUNCTUATION = "".join(mark for mark in string.punctuation if mark not in "();<>|&'\"\\")
SEPARATOR_TOKEN = re.compile(r"^[;&|()]+$")
SHELL_COMMAND_FLAG = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")
NOT_RUNNING_FLAGS = {"--collect-only", "--co", "--no-run", "--listTests", "--list-tests", "--version", "--help", "-h",
                     "--dry-run", "--dryrun", "--dry_run"}


WORD_STARTERS = " \t;&|()"


def without_comment(line: str) -> str:
    quote, previous = "", " "
    for index, char in enumerate(line):
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "#" and previous in WORD_STARTERS:
            return line[:index]
        previous = char
    return line


def command_words(piece: str) -> list[str]:
    try:
        return shlex.split(without_comment(piece.replace("\\", "/")))
    except ValueError:
        return piece.split()


def lexed_pieces(line: str) -> list[list[str]]:
    lexer = shlex.shlex(without_comment(line), posix=True, punctuation_chars=True)
    lexer.commenters = ""
    lexer.wordchars += WORD_PUNCTUATION
    try:
        tokens = list(lexer)
    except ValueError:
        return [piece.split() for piece in PIECE_SEPARATORS.split(line) if piece.split()]
    pieces, current = [], []
    for token in tokens:
        if SEPARATOR_TOKEN.match(token):
            pieces += [current] if current else []
            current = []
        else:
            current.append(token)
    return pieces + ([current] if current else [])


HEREDOC_MARKER = re.compile(r"<<(-?)[ \t]*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z_][\w.-]*))")
BODY_RUNS_AS_COMMANDS = SHELLS | {"ssh"}


def heredoc_markers(line: str) -> list[tuple[int, int, str, bool]]:
    found, quote, index = [], "", 0
    while index < len(line):
        char = line[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif line.startswith("<<", index) and not line.startswith("<<<", index) and not (index and line[index - 1] in "<0123456789)"):
            marker = HEREDOC_MARKER.match(line, index)
            if marker:
                word = marker.group(2) or marker.group(3) or marker.group(4)
                found.append((marker.start(), marker.end(), word, bool(marker.group(1))))
                index = marker.end()
                continue
        index += 1
    return found


def feeds_a_shell(line: str, start: int) -> bool:
    words = without_launchers(command_words(line[:start]))
    return bool(words) and bare_program(words[0]) in BODY_RUNS_AS_COMMANDS


def without_heredoc_bodies(command: str) -> list[str]:
    kept, waiting, keeps_body = [], [], False
    for line in command.splitlines():
        if waiting:
            word, strip_tabs = waiting[0]
            if (line.lstrip("\t") if strip_tabs else line) == word:
                waiting.pop(0)
            elif keeps_body:
                kept.append(line)
            continue
        markers = heredoc_markers(line)
        pieces, last = [], 0
        for start, end, _word, _strip in markers:
            pieces.append(line[last:start])
            last = end
        pieces.append(line[last:])
        kept.append("".join(pieces))
        waiting = [(word, strip_tabs) for _start, _end, word, strip_tabs in markers]
        keeps_body = bool(markers) and feeds_a_shell(line, markers[0][0])
    return kept


def command_pieces(command: str) -> list[list[str]]:
    pieces = []
    for line in without_heredoc_bodies((command or "").replace("\\", "/")):
        pieces += lexed_pieces(line)
    return pieces


def shell_script_of(words: list[str]) -> str:
    if not words or bare_program(words[0]) not in SHELLS:
        return ""
    rest = words[1:]
    for index, word in enumerate(rest):
        if SHELL_COMMAND_FLAG.match(word):
            script = rest[index + 1:]
            script = script[1:] if script[:1] == ["--"] else script
            return script[0] if script else ""
        if not word.startswith("-"):
            return ""
    return ""


def piece_runs_tests(words: list[str]) -> bool:
    words = without_launchers(words)
    script = shell_script_of(words)
    return is_test_command(script) if script else runs_tests(words)


def is_test_command(command: str) -> bool:
    return any(piece_runs_tests(words) for words in command_pieces(command))


def bare_program(word: str) -> str:
    name = re.split(r"[\\/]", word)[-1].lower()
    for ending in WINDOWS_PROGRAM_ENDINGS:
        name = name.removesuffix(ending)
    return name


def without_duration(words: list[str]) -> list[str]:
    return words[1:] if words and DURATION.match(words[0]) else words


def without_launchers(words: list[str]) -> list[str]:
    while words:
        program = bare_program(words[0])
        if ENVIRONMENT_SETTING.match(words[0]) or words[0].startswith("-"):
            words = words[1:]
        elif program == "timeout":
            words = without_duration(words[1:])
        elif program in LAUNCHERS:
            words = words[1:]
        elif tuple(word.lower() for word in words[:2]) in TWO_WORD_LAUNCHERS:
            words = words[2:]
        else:
            return words
    return words


def python_module_of(arguments: list[str]) -> str:
    for index, word in enumerate(arguments):
        if word == "-m":
            return arguments[index + 1] if index + 1 < len(arguments) else ""
        if word.startswith("-m"):
            return word[2:]
        if not word.startswith("-"):
            return ""
    return ""


def without_leading_flags(words: list[str]) -> list[str]:
    index = 0
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in TASK_VALUE_FLAGS else 1
    return words[index:]


def task_words(rest: list[str]) -> list[str]:
    task = without_leading_flags(list(rest))
    return without_leading_flags(task[1:]) if task[:1] == ["run"] else task


def is_test_task(program: str, word: str) -> bool:
    runs_check = program in CHECK_TASK_RUNNERS and word == "check"
    return bool(TEST_TASK.match(word)) or runs_check or bare_program(word) in TEST_PROGRAMS


def is_test_script(word: str) -> bool:
    return bool(TEST_SCRIPT.match(bare_program(word)))


def runs_tests(words: list[str]) -> bool:
    words = without_launchers(words)
    if not words:
        return False
    program, rest = bare_program(words[0]), words[1:]
    if {word.split("=")[0] for word in rest} & NOT_RUNNING_FLAGS:
        return False
    if program in TEST_PROGRAMS:
        return True
    if PYTHON_PROGRAM.match(program):
        return python_module_of(rest) in TEST_MODULES
    if program in TEST_TASK_RUNNERS:
        task = task_words(rest)
        return bool(task) and is_test_task(program, task[0])
    if program in SHELLS:
        return is_test_script(next((word for word in rest if not word.startswith("-")), ""))
    return is_test_script(program)


def counted_failures(line: str) -> int | None:
    counts = UNITTEST_COUNTS.findall(line) if UNITTEST_FAILED.match(line) else FAILURE_COUNTS.findall(line)
    return sum(int(count) for count in counts) if counts else None


def failure_line(lines: list[str]) -> tuple[str, int | None]:
    for line in reversed(lines):
        failures = counted_failures(line.strip())
        if failures:
            return line.strip(), failures
    return "", None


def output_tail(lines: list[str]) -> str:
    tail = "\n".join(lines[-TAIL_LINES:]).strip()
    return tail if len(tail) <= MAX_TAIL_CHARS else "..." + tail[-MAX_TAIL_CHARS:]


def passed_count(lines: list[str]) -> int | None:
    for line in reversed(lines):
        found = PASSED_COUNT.search(line)
        if found:
            return int(found.group(1))
    return None


def failed_names(lines: list[str]) -> tuple:
    names = []
    for line in lines:
        found = next((match for pattern in FAILED_NAMES for match in [pattern.match(line)] if match), None)
        if found and found.group(1) not in names:
            names.append(found.group(1))
    return tuple(names)


def command_key(command: str) -> str:
    return " ".join(command.split())


def newly_failing(run: TestRun, before: TestRun) -> str:
    names = [name for name in run.failed_names if name not in before.failed_names]
    if not names:
        return ""
    more = len(names) - MAX_NAMED_TESTS
    listed = ", ".join(names[:MAX_NAMED_TESTS]) + (f" and {more} more" if more > 0 else "")
    return f"{NEWLY_FAILING_LEAD} {listed}. "


def test_run_of(command: str, result: str) -> TestRun | None:
    ended = EXIT_CODE_AT_THE_END.search(result or "")
    if not is_test_command(command) or ended is None:
        return None
    lines = [line for line in result[:ended.start()].splitlines() if line.strip()]
    summary, failures = failure_line(lines)
    exit_code = int(ended.group(1))
    failed = exit_code != 0 or bool(failures)
    if failed and not summary:
        summary = lines[-1].strip() if lines else f"exit code {exit_code}"
    return TestRun(command, exit_code, failed, summary, output_tail(lines), failures, passed_count(lines),
                   failed_names(lines), bool(TESTS_RAN.search("\n".join(lines))))


def has_fewer_failures(run: TestRun, before: int | None) -> bool:
    return run.failures is not None and before is not None and run.failures < before


@dataclass
class FinishCheck:
    enabled: bool = True
    last: TestRun | None = None
    follow_ups: int = 0
    failures_when_asked: int | None = None
    best: dict = field(default_factory=dict)
    went_worse_from: GoodRun | None = None
    notice: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)

    def start_request(self) -> None:
        with self.lock:
            self.last, self.follow_ups, self.failures_when_asked = None, 0, None
            self.best, self.went_worse_from, self.notice = {}, None, ""

    def record(self, command: str, result: str, last_change: object = None) -> str:
        run = test_run_of(command, result)
        if run is None:
            return ""
        with self.lock:
            self.last = run
            return self.compared(run, last_change)

    def compared(self, run: TestRun, last_change: object) -> str:
        best = self.best.get(command_key(run.command))
        if best is None or not run.failed or run.standing() >= best.run.standing():
            self.best[command_key(run.command)], self.went_worse_from = GoodRun(run, last_change), None
            return ""
        if last_change is best.last_change:
            return ""
        self.went_worse_from = best
        self.notice = SHOWN_WORSE.format(before=best.run.counts(), now=run.counts())
        return WORSE_NOTE.format(command=run.command, before=best.run.counts(), now=run.counts(),
                                 newly=newly_failing(run, best.run))

    def take_notice(self) -> str:
        with self.lock:
            notice, self.notice = self.notice, ""
        return notice

    def undo_target(self) -> GoodRun | None:
        with self.lock:
            return self.went_worse_from

    def follow_up(self) -> str:
        with self.lock:
            run = self.last
            if not self.enabled or run is None or not run.failed or self.follow_ups >= MAX_FOLLOW_UPS:
                return ""
            if self.follow_ups and not has_fewer_failures(run, self.failures_when_asked):
                return ""
            self.follow_ups += 1
            self.failures_when_asked = run.failures
        return FOLLOW_UP.format(summary=run.summary, command=run.command, tail=run.tail)


def check_of(workspace) -> FinishCheck | None:
    return getattr(workspace, "finish_check", None)


def is_on(workspace) -> bool:
    found = check_of(workspace)
    return found is not None and found.enabled


def start_request(workspace) -> None:
    found = check_of(workspace)
    if found is not None:
        found.start_request()


def ran_command(workspace, name: str, arguments: dict) -> str:
    if name == "run_command":
        return str(arguments.get("command") or "")
    if name == "command_output":
        job = workspace.jobs.get(str(arguments.get("job")))
        return job.command if job is not None else ""
    return ""


def last_change_of(workspace) -> object:
    return workspace.checkpoints[-1] if workspace.checkpoints else None


def record(workspace, name: str, arguments: dict, result: str) -> str:
    found = check_of(workspace)
    if found is None:
        return ""
    return found.record(ran_command(workspace, name, arguments), result, last_change_of(workspace))


def take_notice(workspace) -> str:
    found = check_of(workspace)
    return found.take_notice() if found is not None else ""


def offers_undo(workspace) -> bool:
    found = check_of(workspace)
    return found is not None and found.undo_target() is not None


def changes_since(workspace, target: GoodRun) -> list:
    kept = list(workspace.checkpoints)
    start = next((index + 1 for index, change in enumerate(kept) if change is target.last_change), 0)
    return kept[start:]


def undo_question(workspace) -> str:
    found = check_of(workspace)
    target = found.undo_target() if found is not None else None
    if target is None:
        return UNDO_QUESTION_UNKNOWN
    changes = changes_since(workspace, target)
    files = ", ".join(dict.fromkeys(workspace.shown(change.path) for change in changes)) or "no files"
    return UNDO_QUESTION.format(count=len(changes), plural="" if len(changes) == 1 else "s", files=files,
                                before=target.run.counts())


def undo_edits(workspace) -> str:
    found = check_of(workspace)
    target = found.undo_target() if found is not None else None
    if target is None:
        return NOTHING_TO_GO_BACK_TO
    if target.last_change is not None and not any(kept is target.last_change for kept in workspace.checkpoints):
        return TOO_FAR_BACK
    count = 0
    while workspace.checkpoints and last_change_of(workspace) is not target.last_change:
        outcome = workspace.undo_last()
        if not outcome.startswith("Undid"):
            return UNDO_STOPPED.format(count=count, reason=outcome)
        count += 1
    with found.lock:
        found.went_worse_from = None
    return UNDONE.format(count=count, plural="" if count == 1 else "s", before=target.run.counts())


def sent_back(workspace, planning: bool, messages: list[dict], screen) -> bool:
    found = check_of(workspace)
    note = found.follow_up() if found is not None and not planning else ""
    if not note:
        return False
    shown = getattr(screen, "show_activity", None)
    if shown is not None:
        shown(SHOWN_NOTE.format(summary=found.last.summary))
    messages.append({"role": "user", "content": note})
    return True
