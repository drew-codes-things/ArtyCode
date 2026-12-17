import dataclasses
import json
import os
import re
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from arty_cli import agent, checks, claims, conversation, finish, permissions, prune, receipts, settings, tools, wake

PASSED, FAILED, INCOMPLETE = "passed", "failed", "incomplete"
FINISHED, STEP_FAILED, UNFINISHED = "finished", "failed", "unfinished"
MATCHES_THE_CHANGE = "matches the change"
AS_BEFORE = "as before the change"
MATCHES_NEITHER = "matches neither the old file nor the change"
UNREADABLE_ON_DISK = "can't be read"
NOT_CHECKABLE = "can't be checked, its name was hidden"
REQUEST_NOT_SAVED = "(request not saved)"
REQUEST_CLEARED = "(earlier request, no longer in the conversation)"
RESULT_HIDDEN = "result hidden to save room"
EXPORT_FORMAT, EXPORT_VERSION = "arty-replay", 1
MAX_SESSIONS = 20
MAX_TURNS = 300
MAX_RESULT_CHARS = 200_000
MAX_JOURNAL_ENTRIES = 3_000
MAX_STEPS_PER_TURN = 200
LARGE_HISTORY_BYTES = 2_000_000
REQUEST_CHARS = 100
OUTCOME_CHARS = 160
TAIL_CHARS = 1_200
PRIVATE_FOLDER_MODE = 0o700
OVERWRITE_WORD = "overwrite"
REPLAYS_FOLDER = "replays"
EXPORT_FILE = "arty-replay-{stamp}.json"
EXPORT_STAMP = "%Y%m%d-%H%M%S-%f"
SESSION_STEM = re.compile(r"^(?P<stem>[^.]+)(?:\.json|\.receipts\.jsonl)$")
VALUE = r"(?:\"[^\"\n]*\"|'[^'\n]*'|\S+)"
VALUE_AT = re.compile(VALUE)
ENV_ASSIGNMENT = re.compile(r"(?<![\w./=-])((?:export[ \t]+)?[A-Z][A-Z0-9_]+[ \t]*=[ \t]*)" + VALUE)
ENV_ATTACHED_FLAG = re.compile(r"((?<![\w-])(?:--env=|-e(?=[A-Za-z_]))[A-Za-z_][A-Za-z0-9_]*=)" + VALUE)
ENV_TAKING_TOOLS = "docker-compose|docker|podman|nerdctl|env|kubectl|compose|apptainer|singularity|buildah|systemd-run"
ENV_TOOL = re.compile(rf"(?<![\w-])(?:{ENV_TAKING_TOOLS})(?![\w-])")
ENV_SPACED_FLAG = re.compile(r"(?:--env[ \t]+|--setenv[ \t=]+|(?<![\w-])-[eE][ \t]*)[A-Za-z_][A-Za-z0-9_]*=")
COMMAND_BREAK = re.compile(r"(?<!\\)(?<!\\\r)\n|[|;&]")
SECRET_WORDS = frozenset(("salt", "hmac", "pepper"))
SECRET_WORD_PAIRS = frozenset((("private", "key"), ("signing", "key")))
JOINED_SECRET_PARTS = ("salt", "hmac", "pepper", "privatekey", "signingkey")
ORDINARY_WORDS = frozenset(("basalt", "basalts", "saltine", "saltines", "peppermint", "peppers"))
KEY_SEPARATORS = re.compile(r"[_.-]+")
KEY_WORD_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
KEYED_VALUE = re.compile(r"(?<![\w.-])([\"']?([\w.-]+)[\"']?[ \t]*[:=][ \t]*)(\"[^\"\n]*\"|'[^'\n]*'|[^\s,}]+)")
STUB_SUFFIX = ". Do it again if you need it.]"
STUB_EXIT_CODE = re.compile(r", exit code (-?\d+)\)" + re.escape(STUB_SUFFIX) + r"\Z")
STUB_TIMED_OUT = f" ({tools.STOPPED_LEAD}"
PROGRAM_LEADS = (checks.FINISH_LEAD, claims.NOTE_LEAD, finish.WORSE_LEAD, agent.STOP_HOOK_LEAD,
                 agent.SUBAGENT_STOP_LEAD, agent.NOTHING_CHANGED_YET, agent.STUCK_NOTE, agent.STUCK_FAILING_NOTE,
                 agent.ANCHOR_LEAD, conversation.STEER_LEAD, conversation.EARLIER_STEER_LEAD, wake.WAKE_LEAD, conversation.SCOPED_LEAD, conversation.START_CONTEXT_LEAD,
                 receipts.MODEL_LEAD, receipts.MODEL_ERRORED_LEAD, receipts.MODEL_STOPPED_LEAD,
                 finish.FOLLOW_UP.split("{", 1)[0], *conversation.SUMMARY_LEADS)
NO_TURNS = "Nothing to replay yet: no conversation in this project has run a step."
NO_GOOD_CHECK = "No earlier passing check in this timeline."
INCOMPLETE_NOTE = ("This turn is incomplete: ArtyCode stopped before it was saved, so only what is on disk and in the "
                   "action journal is shown.")
UNSAVED_NOTE = "Recovered from the action journal: these steps are not in the saved conversation."
READING_NOTE = "Reading the saved conversations; a long history can take a few seconds."
SKIPPED_SESSION = "Skipped session {stem} in the replay: {error}"


@dataclass(frozen=True)
class GoodCheck:
    command: str
    counts: str
    exit_code: int
    turn: int
    session: str


@dataclass(frozen=True)
class Step:
    tool: str
    target: str
    state: str
    exit_code: int | None = None
    outcome: str = ""
    path: str = ""
    on_disk: str = ""
    tail: str = ""
    test: finish.TestRun | None = None
    read_only: bool = False

    def is_problem(self) -> bool:
        return self.state != FINISHED and not (self.state == STEP_FAILED and self.read_only)

    def changes_a_file(self) -> bool:
        return self.tool in tools.CHANGING_TOOLS

    def is_a_change_made(self) -> bool:
        return self.changes_a_file() and (self.state == FINISHED
                                          or (self.state == UNFINISHED and self.on_disk == MATCHES_THE_CHANGE))


@dataclass(frozen=True)
class Turn:
    number: int
    session: str
    request: str
    status: str
    saved: bool
    steps: tuple
    last_good: GoodCheck | None = None

    def problem_steps(self) -> tuple:
        return tuple(step for step in self.steps if step.is_problem())

    def changed_paths(self) -> tuple:
        seen = []
        for step in self.steps:
            if step.is_a_change_made() and step.path not in seen:
                seen.append(step.path)
        return tuple(seen)


@dataclass
class RawStep:
    tool: str
    arguments: dict
    result: str | None
    journal: dict | None = None


@dataclass
class RawTurn:
    request: str
    steps: list


def is_secret_word(word: str) -> bool:
    if word in SECRET_WORDS:
        return True
    return word not in ORDINARY_WORDS and any(part in word for part in JOINED_SECRET_PARTS)


def is_secret_key_name(name: str) -> bool:
    for piece in KEY_SEPARATORS.split(name):
        words = [word.lower() for word in KEY_WORD_PARTS.findall(piece)]
        if any(is_secret_word(word) for word in words):
            return True
        if any(pair in SECRET_WORD_PAIRS for pair in zip(words, words[1:])):
            return True
    return False


def hide_secret_key_value(found) -> str:
    return found.group(1) + receipts.HIDDEN if is_secret_key_name(found.group(2)) else found.group(0)


def hide_tool_env_values(text: str) -> str:
    result, position, covered = [], 0, 0
    for tool in ENV_TOOL.finditer(text):
        if tool.start() < covered:
            continue
        line_break = COMMAND_BREAK.search(text, tool.end())
        stop = line_break.start() if line_break else len(text)
        cursor = tool.start()
        while True:
            flag = ENV_SPACED_FLAG.search(text, cursor, stop)
            value = VALUE_AT.match(text, flag.end()) if flag else None
            if flag is None:
                break
            if value is None:
                cursor = flag.end()
                continue
            result += [text[position:flag.end()], receipts.HIDDEN]
            position = cursor = value.end()
        covered = max(stop, position)
    return "".join(result) + text[position:] if result else text


def redacted(text) -> str:
    cleaned = receipts.scrubbed(str(text))
    cleaned = ENV_ATTACHED_FLAG.sub(lambda found: found.group(1) + receipts.HIDDEN, cleaned)
    cleaned = hide_tool_env_values(cleaned)
    cleaned = ENV_ASSIGNMENT.sub(lambda found: found.group(1) + receipts.HIDDEN, cleaned)
    return KEYED_VALUE.sub(hide_secret_key_value, cleaned)


def one_line(text, limit: int) -> str:
    return tools.clipped(" ".join(redacted(text).split()), limit)


def display_path(path, root) -> str:
    text = str(path or "")
    if not text:
        return ""
    normal = os.path.normpath(text)
    for base, prefix in ((root, ""), (Path.home(), "~/")):
        if base and normal.startswith(os.path.normpath(str(base)) + os.sep):
            return redacted(prefix + normal[len(os.path.normpath(str(base))) + 1:])
    return redacted(text)


def is_program_note(text: str, extra_leads: tuple) -> bool:
    return text.startswith(PROGRAM_LEADS + tuple(extra_leads))


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return " ".join(part["text"] for part in content if isinstance(part, dict) and isinstance(part.get("text"), str))


def call_name(call) -> str:
    function = call.get("function") if isinstance(call, dict) else None
    name = function.get("name") if isinstance(function, dict) else None
    return name if isinstance(name, str) else ""


def arguments_of(call) -> dict:
    function = call.get("function") if isinstance(call, dict) else None
    given = function.get("arguments") if isinstance(function, dict) else None
    try:
        found = json.loads(given or "{}") if isinstance(given, str) else given
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def results_for(messages: list, index: int, calls: list) -> list:
    following = []
    for position in range(index + 1, len(messages)):
        message = messages[position]
        if not isinstance(message, dict) or message.get("role") != "tool":
            break
        following.append(message)
    contents = [str(message.get("content") or "") for message in following]
    if len(following) == len(calls):
        return contents
    by_id = {message.get("tool_call_id"): content for message, content in zip(following, contents)}
    return [by_id.get(call.get("id")) if isinstance(call, dict) and call.get("id") else None for call in calls]


def raw_turns_from(messages, extra_leads: tuple) -> list[RawTurn]:
    turns: list[RawTurn] = []
    if not isinstance(messages, list):
        return turns
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        text = text_of(message).strip() if role == "user" else ""
        if role == "user" and text and not is_program_note(text, extra_leads):
            turns.append(RawTurn(text, []))
        elif role == "assistant":
            calls = message.get("tool_calls")
            calls = calls if isinstance(calls, list) else []
            if calls and not turns:
                turns.append(RawTurn(REQUEST_CLEARED, []))
            for call, result in zip(calls, results_for(messages, index, calls)):
                turns[-1].steps.append(RawStep(call_name(call), arguments_of(call), result))
    return turns


def journal_events(records: list[dict]) -> tuple:
    entries, boundaries, by_id = [], [], {}
    for record in records:
        kind = record.get("step")
        if kind == receipts.BOUNDARY:
            boundaries.append({"count": len(entries), "kept": whole_number(record.get("kept")),
                               "calls": whole_number(record.get("calls")), "time": number_of(record.get("time"))})
        elif kind == receipts.RESTORE:
            kept_boundaries = whole_number(record.get("to"))
            if len(boundaries) > kept_boundaries:
                dropped_from = boundaries[kept_boundaries]["count"]
                for entry in entries[dropped_from:]:
                    entry["dropped"] = True
            boundaries = boundaries[:kept_boundaries]
        elif kind == receipts.STARTED:
            entry = {"start": record, "end": None, "settled": None, "seq": len(entries)}
            by_id[record["id"]] = entry
            entries.append(entry)
        elif record["id"] in by_id and kind in receipts.ENDED_STEPS + (receipts.STOPPED,):
            by_id[record["id"]]["settled" if kind == receipts.SETTLED else "end"] = record
    return entries, boundaries


def whole_number(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def number_of(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def text_field(record: dict, name: str) -> str:
    found = record.get(name)
    return found if isinstance(found, str) else ""


def path_keys(path, roots: tuple) -> tuple:
    text = str(path or "")
    if not text:
        return ()
    if not roots:
        return (os.path.basename(os.path.normpath(text)),)
    joined = [os.path.normpath(text)] if os.path.isabs(text) else [os.path.normpath(os.path.join(root, text))
                                                                 for root in roots]
    return tuple(dict.fromkeys(joined + [os.path.realpath(path) for path in joined]))


def roots_of(root) -> tuple:
    if root is None:
        return ()
    plain = os.path.normpath(str(root))
    return tuple(dict.fromkeys((plain, os.path.realpath(plain))))


def step_keys(step: RawStep, roots: tuple, command_tools: set) -> tuple:
    if step.tool in tools.CHANGING_TOOLS:
        return tuple((step.tool, key) for key in path_keys(step.arguments.get("path"), roots))
    if step.tool not in command_tools:
        return ()
    planned = receipts.planned_record(None, step.tool, step.arguments)
    return ((step.tool, (planned or {}).get("target")),)


def current_target(tool, target) -> object:
    if not isinstance(target, str):
        return target
    keeps_hashes = tool == claims.COMMAND_TOOL and bool(receipts.GIT_COMMAND.match(target))
    return receipts.summarised(target, receipts.COMMAND_CHARS, keeps_hashes)


def entry_keys(entry: dict, roots: tuple) -> tuple:
    start = entry["start"]
    tool = start.get("tool")
    if tool in tools.CHANGING_TOOLS:
        found = path_keys(text_field(start, "path"), roots)
        return ((tool, found[0] if found else None),)
    stored = start.get("target")
    return tuple(dict.fromkeys(((tool, stored), (tool, current_target(tool, stored)))))


def kept_before(boundary: dict | None, json_time: float) -> int:
    if boundary is None:
        return 0
    return boundary["calls"] if json_time < boundary["time"] else boundary["kept"]


def counted_range(seq: int, boundaries: list, reflected: int) -> tuple | None:
    reflected = min(reflected, len(boundaries))
    segment = sum(1 for boundary in boundaries if boundary["count"] <= seq)
    if segment > reflected:
        return None
    lower = boundaries[segment - 1]["kept"] if segment else 0
    later = [boundary["kept"] for boundary in boundaries[segment:reflected]]
    return lower, (min(later) if later else float("inf"))


def uncounted_range(seq: int, boundaries: list, json_time: float) -> tuple:
    last = boundaries[-1] if boundaries else None
    kept = kept_before(last, json_time)
    if last is not None and seq < last["count"]:
        return 0, kept
    return kept, float("inf")


def attach_journal(turns: list[RawTurn], entries: list[dict], roots: tuple, boundaries: list | None = None,
                   json_time: float = 0.0, reflected: int | None = None) -> list[dict]:
    boundaries = boundaries or []
    flat = [step for turn in turns for step in turn.steps]
    first_keyed = max(0, len(flat) - MAX_JOURNAL_ENTRIES)
    command_tools = {entry["start"].get("tool") for entry in entries
                     if entry["start"].get("tool") not in tools.CHANGING_TOOLS}
    queues = defaultdict(deque)
    for index in range(first_keyed, len(flat)):
        for key in step_keys(flat[index], roots, command_tools):
            queues[key].append(index)
    cursor, leftovers = 0, []
    for entry in entries:
        allowed = (counted_range(entry["seq"], boundaries, reflected) if reflected is not None
                   else uncounted_range(entry["seq"], boundaries, json_time))
        candidates = entry_queues(queues, entry, roots)
        if allowed is None or entry.get("dropped") or not candidates:
            leftovers.append(entry)
            continue
        lower, upper = allowed
        cursor = max(cursor, lower)
        found = next_step(candidates, flat, cursor, upper)
        if found is None:
            leftovers.append(entry)
            continue
        flat[found].journal = entry
        cursor = found + 1
    return leftovers


def entry_queues(queues: dict, entry: dict, roots: tuple) -> list:
    return [queues[key] for key in entry_keys(entry, roots) if key in queues]


def next_step(candidates: list, flat: list, cursor: int, upper) -> int | None:
    for queue in candidates:
        while queue and (queue[0] < cursor or flat[queue[0]].journal is not None):
            queue.popleft()
        if queue and queue[0] < upper:
            return queue.popleft()
    return None


def journal_state(entry: dict | None) -> str:
    end = (entry or {}).get("end")
    if end is None or end.get("step") == receipts.STOPPED:
        return UNFINISHED
    return STEP_FAILED if end.get("step") == receipts.FAILED else FINISHED


def exit_code_in(tool: str, text) -> int | None:
    return claims.final_exit_code(tool, text)[0] if isinstance(text, str) else None


def is_quiet_command(step: RawStep) -> bool:
    command = step.arguments.get("command")
    return step.tool == claims.COMMAND_TOOL and isinstance(command, str) and permissions.is_read_only_command(command)


def step_from_stub(step: RawStep) -> tuple:
    ended = STUB_EXIT_CODE.search(step.result)
    exit_code = int(ended.group(1)) if ended else None
    journal_failed = journal_state(step.journal) == STEP_FAILED if step.journal is not None else False
    timed_out = step.tool == claims.COMMAND_TOOL and STUB_TIMED_OUT in step.result
    failed = exit_code != 0 if exit_code is not None else journal_failed or timed_out
    return (STEP_FAILED if failed else FINISHED), exit_code, RESULT_HIDDEN, "", None


def step_from_result(step: RawStep, command: str) -> tuple:
    result = step.result[-MAX_RESULT_CHARS:]
    exit_code = exit_code_in(step.tool, result)
    run = finish.test_run_of(command, result) if step.tool == claims.COMMAND_TOOL else None
    succeeded = claims.did_succeed(step.tool, result, True, exit_code)
    failed = run.failed if run is not None else not succeeded
    outcome = run.summary if run is not None and run.failed else claims.first_line(result)
    tail = run.tail if run is not None and run.failed else ""
    return (STEP_FAILED if failed else FINISHED), exit_code, outcome, tail, run


def step_from_journal(step: RawStep) -> tuple:
    entry = step.journal
    summary = ((entry or {}).get("end") or {}).get("summary", "")
    return journal_state(entry), exit_code_in(step.tool, summary), summary, "", None


def shown_target(step: RawStep, root) -> str:
    if step.tool == claims.COMMAND_TOOL:
        return one_line(receipts.command_text(step.arguments), receipts.COMMAND_CHARS)
    if step.tool in tools.CHANGING_TOOLS:
        return display_path(step.arguments.get("path"), root)
    return one_line(json.dumps(step.arguments, default=str), receipts.COMMAND_CHARS)


def journal_path(step: RawStep, root) -> str:
    start = (step.journal or {}).get("start", {})
    return display_path(text_field(start, "path"), root) if step.journal else ""


def built_step(step: RawStep, root) -> Step:
    command = receipts.command_text(step.arguments) if step.tool == claims.COMMAND_TOOL else ""
    if step.result is None:
        state, exit_code, outcome, tail, run = step_from_journal(step)
    elif prune.is_stub(step.result):
        state, exit_code, outcome, tail, run = step_from_stub(step)
    else:
        state, exit_code, outcome, tail, run = step_from_result(step, command)
    target = shown_target(step, root)
    path = target if step.tool in tools.CHANGING_TOOLS else ""
    return Step(step.tool, target, state, exit_code, one_line(outcome, OUTCOME_CHARS), path, "",
                tools.clipped(redacted(tail), TAIL_CHARS), run, is_quiet_command(step))


def step_from_leftover(entry: dict, root) -> Step:
    start = entry["start"]
    tool = start.get("tool") if isinstance(start.get("tool"), str) else ""
    raw = RawStep(tool, {}, None, entry)
    state, exit_code, outcome, _tail, _run = step_from_journal(raw)
    if tool in tools.CHANGING_TOOLS:
        target = display_path(text_field(start, "path") or text_field(start, "target").strip('"'), root)
        return Step(tool, target, state, exit_code, one_line(outcome, OUTCOME_CHARS), target)
    return Step(tool, one_line(text_field(start, "target"), receipts.COMMAND_CHARS), state, exit_code,
                one_line(outcome, OUTCOME_CHARS))


def disk_state(entry: dict) -> str:
    start = entry["start"]
    path, after = text_field(start, "path"), start.get("after")
    if not path or not isinstance(after, str):
        return ""
    if start.get("path_hidden"):
        return NOT_CHECKABLE
    current = receipts.digest_on_disk(Path(path))
    if current == receipts.UNREADABLE:
        return UNREADABLE_ON_DISK
    if current == after:
        return MATCHES_THE_CHANGE
    return AS_BEFORE if current == start.get("before") else MATCHES_NEITHER


def with_disk_states(steps: list[Step], entries: list) -> list[Step]:
    return [dataclasses.replace(step, on_disk=disk_state(entry)) if entry is not None and step.changes_a_file() else step
            for step, entry in zip(steps, entries)]


def unrecovered(steps: list[Step]) -> list[Step]:
    recovered = set()
    open_failures = []
    for step in reversed(steps):
        key = (step.tool, step.target)
        if step.state == FINISHED:
            recovered.add(key)
        elif step.state == STEP_FAILED and key not in recovered:
            open_failures.append(step)
    return open_failures


def last_runs(steps: list[Step]) -> list[Step]:
    latest = {}
    for step in steps:
        if step.test is not None:
            latest[finish.command_key(step.test.command)] = step
    return list(latest.values())


def has_failed(steps: list[Step]) -> bool:
    runs = last_runs(steps)
    if any(step.test.failed for step in runs):
        return True
    open_failures = [step for step in unrecovered([step for step in steps if step.test is None]) if step.is_problem()]
    return any(step.changes_a_file() or not runs for step in open_failures)


def passing_check(step: Step, number: int, session: str) -> GoodCheck | None:
    run = step.test
    if run is None or run.failed or not run.ran_tests:
        return None
    return GoodCheck(finish.command_key(run.command), run.counts(), run.exit_code, number, session)


def status_of(steps: list[Step], saved: bool) -> str:
    if not saved or any(step.state == UNFINISHED for step in steps):
        return INCOMPLETE
    return FAILED if has_failed(steps) else PASSED


def good_before_the_trouble(steps: list[Step], good: GoodCheck | None, number: int, session: str) -> tuple:
    snapshot, taken = good, False
    for step in steps:
        if step.is_problem() and not taken:
            snapshot, taken = good, True
        good = passing_check(step, number, session) or good
    return (snapshot if taken else good), good


def assembled_turn(number: int, session: str, request: str, steps: list[Step], entries: list, saved: bool,
                   good: GoodCheck | None) -> tuple:
    status = status_of(steps, saved)
    if status == INCOMPLETE:
        steps = with_disk_states(steps, entries)
    shown_good, good = good_before_the_trouble(steps, good, number, session)
    return Turn(number, session, redacted(request), status, saved, tuple(steps), shown_good), good


def read_saved(path: Path) -> tuple:
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], None
    if not isinstance(stored, dict):
        return [], None
    messages = stored.get("messages")
    reflected = stored.get("boundaries")
    counted = reflected if isinstance(reflected, int) and not isinstance(reflected, bool) and reflected >= 0 else None
    return (messages if isinstance(messages, list) else []), counted


def session_stems(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    found = {match.group("stem") for path in folder.iterdir() if (match := SESSION_STEM.match(path.name))}
    return sorted(found)[-MAX_SESSIONS:]


def kept_steps(raw: RawTurn) -> list[RawStep]:
    found = [step for step in raw.steps if step.tool in tools.CHANGING_TOOLS or step.tool in claims.COMMAND_TOOLS
             or step.journal is not None]
    return found[-MAX_STEPS_PER_TURN:]


def leftover_runs(leftovers: list[dict], matched: set) -> list[list[dict]]:
    runs, current, last = [], [], None
    for entry in leftovers:
        if current and any(number in matched for number in range(last + 1, entry["seq"])):
            runs.append(current)
            current = []
        current.append(entry)
        last = entry["seq"]
    return runs + ([current] if current else [])


def positions_of(raw_turns: list[RawTurn], history_end: float) -> list[float]:
    known = []
    for raw in raw_turns:
        seqs = [step.journal["seq"] for step in raw.steps if step.journal is not None]
        known.append(float(min(seqs)) if seqs else None)
    anywhere = [position for position in known if position is not None]
    following = (min(anywhere) - 0.75) if anywhere else history_end
    filled, last = [], None
    for position in known:
        last = position if position is not None else (last if last is not None else following)
        filled.append(last)
    return filled


def placed_items(raw_turns: list[RawTurn], leftovers: list[dict], boundaries: list) -> list[tuple]:
    matched = {step.journal["seq"] for turn in raw_turns for step in turn.steps if step.journal is not None}
    history_limit = max([boundary["count"] for boundary in boundaries] + [max(matched, default=-1) + 1])
    history = [entry for entry in leftovers if entry["seq"] < history_limit]
    runs = leftover_runs(history, matched)
    history_end = max((run[-1]["seq"] for run in runs), default=-1) + 0.5
    items = [(position, "turn", raw) for position, raw in zip(positions_of(raw_turns, history_end), raw_turns)]
    items += [(run[0]["seq"] - 0.5, "history", run) for run in runs]
    lost = [entry for entry in leftovers if entry["seq"] >= history_limit]
    if lost:
        items.append((float("inf"), "lost", lost))
    return sorted(items, key=lambda item: item[0])


def modified_time(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def session_items(folder: Path, stem: str, extra_leads: tuple, roots: tuple) -> list[tuple]:
    saved_path = folder / f"{stem}.json"
    messages, reflected = read_saved(saved_path)
    raw_turns = raw_turns_from(messages, extra_leads)
    entries, boundaries = journal_events(receipts.Journal(folder / f"{stem}{receipts.RECEIPT_SUFFIX}").records())
    entries = entries[-MAX_JOURNAL_ENTRIES:]
    leftovers = attach_journal(raw_turns, entries, roots, boundaries, modified_time(saved_path), reflected)
    return [(stem, kind, payload) for _position, kind, payload in placed_items(raw_turns, leftovers, boundaries)]


def turn_from_item(item: tuple, number: int, good: GoodCheck | None, root) -> tuple:
    stem, kind, payload = item
    if kind == "turn":
        kept = kept_steps(payload)
        return assembled_turn(number, stem, payload.request, [built_step(step, root) for step in kept],
                              [step.journal for step in kept], True, good)
    payload = payload[-MAX_STEPS_PER_TURN:]
    steps = [step_from_leftover(entry, root) for entry in payload]
    request, saved = (REQUEST_CLEARED, True) if kind == "history" else (REQUEST_NOT_SAVED, False)
    return assembled_turn(number, stem, request, steps, payload, saved, good)


def timeline(folder: Path, root=None, extra_leads: tuple = (), problems: list | None = None) -> list[Turn]:
    folder, roots = Path(folder), roots_of(root)
    items = []
    for stem in session_stems(folder):
        try:
            items += session_items(folder, stem, tuple(extra_leads), roots)
        except Exception as error:
            if problems is not None:
                problems.append(SKIPPED_SESSION.format(stem=stem, error=error))
    turns, good = [], None
    for number, item in enumerate(items[-MAX_TURNS:], 1):
        turn, good = turn_from_item(item, number, good, root)
        turns.append(turn)
    return turns


def listed_line(turn: Turn) -> str:
    request = " ".join(turn.request.split())[:REQUEST_CHARS]
    return f"{turn.number}. [{turn.status}] {request}  ({turn.session})"


def step_lines(step: Step) -> list[str]:
    code = f"exit code {step.exit_code}" if step.exit_code is not None else "exit code not recorded"
    if not step.changes_a_file():
        lines = [f"  {step.tool}: {step.target}", f"    {step.state}, {code}"]
    else:
        lines = [f"  {step.tool}: {step.target}", f"    {step.state}"]
    if step.outcome:
        lines.append(f"    {step.outcome}")
    if step.on_disk:
        lines.append(f"    the file on disk now {step.on_disk}")
    return lines


def detail_lines(turn: Turn) -> list[str]:
    lines = [f"Turn {turn.number} ({turn.status}), session {turn.session}", f"Request: {turn.request}"]
    if turn.status == INCOMPLETE:
        lines.append(INCOMPLETE_NOTE if turn.saved else f"{INCOMPLETE_NOTE} {UNSAVED_NOTE}")
    shown = turn.problem_steps() or tuple(step for step in turn.steps if step.test is not None or step.exit_code
                                           not in (None, 0))
    if shown:
        lines.append("Steps that went wrong:" if turn.problem_steps() or turn.status == FAILED else "Checks:")
        for step in shown:
            lines += step_lines(step)
    changed = turn.changed_paths()
    lines.append("Changed files: " + (", ".join(changed) if changed else "none recorded"))
    if turn.last_good is None:
        lines.append(NO_GOOD_CHECK)
    else:
        good = turn.last_good
        lines.append(f"Last good check: {good.command}, {good.counts} (exit code {good.exit_code}, turn {good.turn})")
    return lines


def exported_step(step: Step) -> dict:
    return {"tool": step.tool, "target": redacted(step.target), "state": step.state, "exit_code": step.exit_code,
            "outcome": redacted(step.outcome), "path": redacted(step.path), "on_disk": step.on_disk,
            "tail": redacted(step.tail)}


def exported_turn(turn: Turn) -> dict:
    good = None if turn.last_good is None else {**dataclasses.asdict(turn.last_good),
                                               "command": redacted(turn.last_good.command)}
    return {"number": turn.number, "session": turn.session, "request": redacted(turn.request), "status": turn.status,
            "saved": turn.saved, "changed_files": [redacted(path) for path in turn.changed_paths()],
            "steps": [exported_step(step) for step in turn.steps], "last_good": good}


def missing_folders(target: Path) -> list[Path]:
    missing = []
    folder = Path(target).parent
    while not folder.exists() and folder != folder.parent:
        missing.append(folder)
        folder = folder.parent
    return missing[::-1]


def make_private_folders(target: Path) -> None:
    for folder in missing_folders(target):
        folder.mkdir(mode=PRIVATE_FOLDER_MODE, exist_ok=True)
        folder.chmod(PRIVATE_FOLDER_MODE)


def default_export_path() -> Path:
    stamp = datetime.now().strftime(EXPORT_STAMP)
    return settings.state_dir() / REPLAYS_FOLDER / EXPORT_FILE.format(stamp=stamp)


class TargetExists(FileExistsError):
    pass


def parse_export_arguments(rest: str) -> tuple:
    text = rest.strip()
    overwrite = text == OVERWRITE_WORD or text.endswith(" " + OVERWRITE_WORD)
    text = text[:-len(OVERWRITE_WORD)].rstrip() if overwrite else text
    found = re.match(r"(\d+)(?:\s+|$)", text)
    number = int(found.group(1)) if found else None
    return number, (text[found.end():] if found else text), overwrite


def is_large(folder: Path) -> bool:
    try:
        total = sum(path.stat().st_size for path in Path(folder).iterdir() if SESSION_STEM.match(path.name))
    except OSError:
        return False
    return total > LARGE_HISTORY_BYTES


def export(turns: list[Turn], target: Path, overwrite: bool = False) -> Path:
    target = Path(target)
    if target.exists() and not overwrite:
        raise TargetExists(f"{target} already exists")
    make_private_folders(target)
    document = {"format": EXPORT_FORMAT, "version": EXPORT_VERSION,
                "exported": datetime.now().isoformat(timespec="seconds"),
                "turns": [exported_turn(turn) for turn in turns]}
    settings.write_private_json(target, document, indent=2)
    return target
