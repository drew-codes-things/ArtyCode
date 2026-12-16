import re
import threading
import time
from dataclasses import dataclass

WOKEN = object()
WAKE_LEAD = "(A background job you asked to hear about has news:)"
GAVE_UP = "Stopped waiting for background jobs after {seconds} s."

MAX_PATTERN_CHARS = 200
MAX_LINE_CHARS = 300
MAX_OPEN_REPEATS = 3
MIN_QUIET_SECONDS = 1
MAX_QUIET_SECONDS = 3600
MAX_WATCHED_JOBS = 8
MAX_EVENTS_PER_NOTE = 5
MAX_NOTE_CHARS = 2000
MAX_EXCERPT_CHARS = 240
EXCERPT_LINE_CHARS = 120
TAIL_LINES = 3
MAX_AUTO_WAKES = 10
MAX_PRINT_WAKES = 5
PRINT_WAIT_SECONDS = 300
WAIT_POLL_SECONDS = 0.1

BACKREFERENCE = re.compile(r"\\[1-9]|\(\?P=")
COUNTED_REPEAT = re.compile(r"\{(\d*)(,?)(\d*)\}")
MORE_LINE = "\n... and {count} more"


class WakeError(ValueError):
    pass


def class_end(pattern: str, start: int) -> int:
    index = start + 1
    if pattern.startswith("^", index):
        index += 1
    if pattern.startswith("]", index):
        index += 1
    while index < len(pattern) and pattern[index] != "]":
        index += 2 if pattern[index] == "\\" else 1
    return index


def repeat_at(pattern: str, index: int) -> tuple[bool, bool, int]:
    if index >= len(pattern):
        return False, False, index
    if pattern[index] in "*+":
        return True, True, index + 1
    counted = COUNTED_REPEAT.match(pattern, index) if pattern[index] == "{" else None
    if counted is None or not (counted.group(1) or counted.group(3)):
        return False, False, index
    lower, comma, upper = counted.groups()
    unbounded = bool(comma) and not upper
    many = unbounded or int(upper or lower or 0) > 1
    return many, unbounded, counted.end()


def runaway_reason(pattern: str) -> str:
    if BACKREFERENCE.search(pattern):
        return "it refers back to an earlier group"
    inside, open_repeats, index = [], 0, 0
    while index < len(pattern):
        mark = pattern[index]
        if mark == "\\":
            index += 2
            continue
        if mark == "[":
            index = class_end(pattern, index) + 1
            continue
        if mark == "(":
            inside.append(False)
        elif mark == "|" and inside:
            inside[-1] = True
        elif mark == ")" and inside:
            held = inside.pop()
            many, unbounded, after = repeat_at(pattern, index + 1)
            if many and held:
                return "a repeated group contains a repeat or a choice"
            open_repeats += unbounded
            if inside and (held or many):
                inside[-1] = True
            index = after
            continue
        else:
            many, unbounded, after = repeat_at(pattern, index)
            if many:
                open_repeats += unbounded
                if inside:
                    inside[-1] = True
                index = after
                continue
        index += 1
    if open_repeats > MAX_OPEN_REPEATS:
        return f"it has more than {MAX_OPEN_REPEATS} open-ended repeats"
    return ""


def compiled_pattern(pattern: str) -> re.Pattern:
    if len(pattern) > MAX_PATTERN_CHARS:
        raise WakeError(f"wake_on_match is longer than {MAX_PATTERN_CHARS} characters")
    try:
        found = re.compile(pattern)
    except re.error as error:
        raise WakeError(f"wake_on_match is not a valid pattern: {error}") from None
    reason = runaway_reason(pattern)
    if reason:
        raise WakeError(f"wake_on_match could run away on some lines ({reason}); use a simpler pattern")
    return found


def quiet_seconds_of(value) -> int | None:
    if value is None:
        return None
    if not MIN_QUIET_SECONDS <= value <= MAX_QUIET_SECONDS:
        raise WakeError(f"wake_when_quiet should be between {MIN_QUIET_SECONDS} and {MAX_QUIET_SECONDS} seconds")
    return int(value)


@dataclass
class Event:
    kind: str
    text: str


def excerpt_of(lines: list[str]) -> str:
    kept = [line.rstrip("\r\n")[:EXCERPT_LINE_CHARS] for line in lines if line.strip()]
    return "\n".join(f"  {line}" for line in kept)[:MAX_EXCERPT_CHARS]


def state_of(job) -> str:
    code = job.process.poll()
    return "still running" if code is None else f"finished with exit code {code}"


class Wake:
    def __init__(self, job_id: str, on_exit: bool, pattern: re.Pattern | None, quiet_seconds: int | None,
                 clock=time.monotonic):
        self.job_id = job_id
        self.pattern = pattern
        self.quiet_seconds = quiet_seconds
        self.clock = clock
        self.lock = threading.Lock()
        self.events = []
        self.last_output = clock()
        self.exit_pending = on_exit
        self.match_pending = pattern is not None
        self.quiet_pending = quiet_seconds is not None
        self.armed = True

    def saw_line(self, line: str) -> None:
        with self.lock:
            if not self.armed:
                return
            self.last_output = self.clock()
            if not self.match_pending:
                return
            text = line.rstrip("\r\n")[:MAX_LINE_CHARS]
            if self.pattern.search(text):
                self.match_pending = False
                self.events.append(Event("match", text))

    def due_kind(self, finished: bool) -> str:
        with self.lock:
            if not self.armed:
                return ""
            if finished and self.exit_pending:
                self.exit_pending = self.quiet_pending = False
                return "exit"
            quiet_for = self.clock() - self.last_output
            if not finished and self.quiet_pending and quiet_for >= self.quiet_seconds:
                self.quiet_pending = False
                return "quiet"
            return ""

    def poll(self, job) -> None:
        finished = job.process.poll() is not None
        if finished:
            job.wait_for_end(0)
        kind = self.due_kind(finished)
        if not kind:
            return
        text = excerpt_of(job.tail(TAIL_LINES))
        with self.lock:
            if self.armed:
                self.events.append(Event(kind, text))

    def take(self) -> list[Event]:
        with self.lock:
            taken, self.events = self.events, []
        return taken

    def model_read(self, finished: bool) -> None:
        with self.lock:
            self.events = []
            self.armed = self.armed and not finished

    def disarm(self) -> None:
        with self.lock:
            self.armed = False
            self.events = []

    def has_events(self) -> bool:
        with self.lock:
            return bool(self.events)

    def is_active(self, job) -> bool:
        with self.lock:
            if not self.armed:
                return False
            if self.events:
                return True
            if job.process.poll() is not None:
                return self.exit_pending
            return self.exit_pending or self.match_pending or self.quiet_pending


def for_job(job_id: str, on_exit, match, quiet) -> Wake | None:
    pattern = compiled_pattern(match) if match else None
    seconds = quiet_seconds_of(quiet)
    if not on_exit and pattern is None and seconds is None:
        return None
    return Wake(job_id, bool(on_exit), pattern, seconds)


def watched_jobs(workspace) -> list:
    return [job for job in workspace.jobs.values() if job.wake is not None and job.wake.is_active(job)]


def check_room(workspace) -> None:
    if len(watched_jobs(workspace)) >= MAX_WATCHED_JOBS:
        raise WakeError(f"{MAX_WATCHED_JOBS} jobs are already watched; wait for one or stop one first")


def poll_all(workspace) -> None:
    for job in list(workspace.jobs.values()):
        if job.wake is not None:
            job.wake.poll(job)


def ready(workspace) -> bool:
    poll_all(workspace)
    return any(job.wake is not None and job.wake.has_events() for job in workspace.jobs.values())


def is_watching(workspace) -> bool:
    return bool(watched_jobs(workspace))


def describe(event: Event, job_id: str, job) -> str:
    if event.kind == "match":
        return f"job {job_id} printed a line that matched {job.wake.pattern.pattern!r} ({state_of(job)}): " \
               f"{event.text[:MAX_EXCERPT_CHARS]}"
    if event.kind == "exit":
        lead = f"job {job_id} {state_of(job)}"
    else:
        lead = f"job {job_id} has printed no output for {job.wake.quiet_seconds} s ({state_of(job)})"
    return f"{lead}. Last output:\n{event.text}" if event.text else lead


def take_note(workspace) -> str:
    poll_all(workspace)
    described = []
    for job_id, job in list(workspace.jobs.items()):
        if job.wake is not None:
            described += [describe(event, job_id, job) for event in job.wake.take()]
    if not described:
        return ""
    shown = "\n".join(described[:MAX_EVENTS_PER_NOTE])
    more = len(described) - MAX_EVENTS_PER_NOTE
    note = shown[:MAX_NOTE_CHARS]
    return note + MORE_LINE.format(count=more) if more > 0 else note


def message_of(note: str) -> str:
    return f"{WAKE_LEAD}\n{note}"


def wait_for_note(workspace, seconds: float, clock=time.monotonic, sleep=time.sleep) -> str:
    deadline = clock() + seconds
    while is_watching(workspace) and clock() < deadline and not ready(workspace):
        sleep(WAIT_POLL_SECONDS)
    return take_note(workspace)


def disarm_all(workspace) -> None:
    for job in workspace.jobs.values():
        if job.wake is not None:
            job.wake.disarm()
