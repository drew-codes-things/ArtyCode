import dataclasses
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from arty_cli import agent, checks, claims, conversation, finish, receipts, settings, tools

PASSED, FAILED, INCOMPLETE = "passed", "failed", "incomplete"
FINISHED, STEP_FAILED, UNFINISHED = "finished", "failed", "unfinished"
MATCHES_THE_CHANGE = "matches the change"
AS_BEFORE = "as before the change"
MATCHES_NEITHER = "matches neither the old file nor the change"
UNREADABLE_ON_DISK = "can't be read"
REQUEST_NOT_SAVED = "(request not saved)"
EXPORT_FORMAT, EXPORT_VERSION = "arty-replay", 1
MAX_SESSIONS = 20
REQUEST_CHARS = 100
OUTCOME_CHARS = 160
TAIL_CHARS = 1_200
SESSION_STEM = re.compile(r"^(?P<stem>[^.]+)(?:\.json|\.receipts\.jsonl)$")
ENV_ASSIGNMENT = re.compile(r"(?m)^([ \t]*(?:export[ \t]+)?[A-Z][A-Z0-9_]{2,}[ \t]*=[ \t]*)"
                            r"(?:\"[^\"\n]*\"|'[^'\n]*'|\S+)")
PROGRAM_LEADS = (checks.FINISH_LEAD, claims.NOTE_LEAD, finish.WORSE_LEAD, agent.STOP_HOOK_LEAD,
                 agent.SUBAGENT_STOP_LEAD, agent.NOTHING_CHANGED_YET, agent.STUCK_NOTE, agent.STUCK_FAILING_NOTE,
                 agent.ANCHOR_LEAD, conversation.STEER_LEAD, conversation.SCOPED_LEAD, conversation.START_CONTEXT_LEAD,
                 receipts.MODEL_LEAD, receipts.MODEL_ERRORED_LEAD, receipts.MODEL_STOPPED_LEAD,
                 finish.FOLLOW_UP.split("{", 1)[0], *conversation.SUMMARY_LEADS)
NO_TURNS = "Nothing to replay yet: no conversation in this project has run a step."
NO_GOOD_CHECK = "No earlier passing check in this timeline."
INCOMPLETE_NOTE = ("This turn is incomplete: ArtyCode stopped before it was saved, so only what is on disk and in the "
                   "action journal is shown.")
UNSAVED_NOTE = "Recovered from the action journal; the request and the model's reply were never saved."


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

    def is_problem(self) -> bool:
        return self.state != FINISHED

    def changes_a_file(self) -> bool:
        return self.tool in tools.CHANGING_TOOLS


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
            shown = step.path or step.target
            if step.changes_a_file() and shown not in seen:
                seen.append(shown)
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


def redacted(text: str) -> str:
    return ENV_ASSIGNMENT.sub(lambda found: found.group(1) + receipts.HIDDEN, receipts.scrubbed(str(text)))


def one_line(text: str, limit: int) -> str:
    return tools.clipped(" ".join(redacted(text).split()), limit)


def is_program_note(text: str, extra_leads: tuple) -> bool:
    return text.startswith(PROGRAM_LEADS + tuple(extra_leads))


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return " ".join(part.get("text", "") for part in content or [] if isinstance(part, dict))


def arguments_of(call: dict) -> dict:
    try:
        found = json.loads((call.get("function") or {}).get("arguments") or "{}")
    except (ValueError, TypeError):
        return {}
    return found if isinstance(found, dict) else {}


def results_after(messages: list, index: int) -> dict:
    found = {}
    for message in messages[index + 1:]:
        if not isinstance(message, dict) or message.get("role") != "tool":
            break
        found[message.get("tool_call_id")] = str(message.get("content") or "")
    return found


def raw_turns_from(messages: list, extra_leads: tuple) -> list[RawTurn]:
    turns: list[RawTurn] = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        text = text_of(message).strip() if role == "user" else ""
        if role == "user" and text and not is_program_note(text, extra_leads):
            turns.append(RawTurn(text, []))
        elif role == "assistant" and turns:
            results = results_after(messages, index)
            for call in message.get("tool_calls") or []:
                name = (call.get("function") or {}).get("name") or ""
                turns[-1].steps.append(RawStep(name, arguments_of(call), results.get(call.get("id"))))
    return turns


def journal_steps(records: list[dict]) -> list[dict]:
    started = {}
    for record in records:
        number = record["id"]
        if record.get("step") == receipts.STARTED:
            started[number] = {"start": record, "end": None, "settled": None}
        elif number in started and record.get("step") in receipts.ENDED_STEPS + (receipts.STOPPED,):
            slot = "settled" if record["step"] == receipts.SETTLED else "end"
            started[number][slot] = record
    return list(started.values())


def journal_key(entry: dict) -> tuple:
    start = entry["start"]
    return start.get("tool"), start.get("target")


def raw_key(step: RawStep) -> tuple:
    if step.tool in tools.CHANGING_TOOLS:
        return step.tool, None
    planned = receipts.planned_record(None, step.tool, step.arguments)
    return step.tool, (planned or {}).get("target")


def path_matches(step: RawStep, entry: dict) -> bool:
    wanted = str(step.arguments.get("path") or "").replace("\\", "/").lstrip("./")
    recorded = str(entry["start"].get("path") or "").replace("\\", "/")
    return bool(wanted) and recorded.endswith(wanted)


def same_action(step: RawStep, entry: dict) -> bool:
    if step.tool != entry["start"].get("tool"):
        return False
    if step.tool in tools.CHANGING_TOOLS:
        return path_matches(step, entry)
    return raw_key(step) == journal_key(entry)


def attach_journal(turns: list[RawTurn], entries: list[dict]) -> list[dict]:
    flat = [step for turn in turns for step in turn.steps]
    cursor, leftovers = 0, []
    for entry in entries:
        found = next((index for index in range(cursor, len(flat)) if flat[index].journal is None
                      and same_action(flat[index], entry)), None)
        if found is None:
            leftovers.append(entry)
            continue
        flat[found].journal = entry
        cursor = found + 1
    return leftovers


def journal_state(entry: dict | None) -> str:
    end = (entry or {}).get("end")
    if end is None or end.get("step") == receipts.STOPPED:
        return UNFINISHED
    return STEP_FAILED if end.get("step") == receipts.FAILED else FINISHED


def exit_code_in(tool: str, text: str) -> int | None:
    return claims.final_exit_code(tool, text)[0]


def step_from_result(step: RawStep, command: str) -> tuple:
    exit_code = exit_code_in(step.tool, step.result)
    run = finish.test_run_of(command, step.result) if step.tool == claims.COMMAND_TOOL else None
    succeeded = claims.did_succeed(step.tool, step.result, True, exit_code)
    failed = run.failed if run is not None else not succeeded
    outcome = run.summary if run is not None and run.failed else claims.first_line(step.result)
    tail = run.tail if run is not None and run.failed else ""
    return (STEP_FAILED if failed else FINISHED), exit_code, outcome, tail, run


def step_from_journal(step: RawStep) -> tuple:
    entry = step.journal
    summary = ((entry or {}).get("end") or {}).get("summary", "")
    return journal_state(entry), exit_code_in(step.tool, summary), summary, "", None


def shown_target(step: RawStep, entry: dict | None) -> str:
    if step.tool == claims.COMMAND_TOOL:
        return one_line(str(step.arguments.get("command") or ""), receipts.COMMAND_CHARS)
    if step.tool in tools.CHANGING_TOOLS:
        recorded = (entry or {}).get("start", {}).get("target", "")
        return redacted(receipts.scrubbed_name(str(step.arguments.get("path") or recorded)))
    return one_line(json.dumps(step.arguments, default=str), receipts.COMMAND_CHARS)


def built_step(step: RawStep) -> Step:
    command = str(step.arguments.get("command") or "")
    state, exit_code, outcome, tail, run = (step_from_result(step, command) if step.result is not None
                                            else step_from_journal(step))
    path = redacted(str((step.journal or {}).get("start", {}).get("path") or "")) if step.journal else ""
    return Step(step.tool, shown_target(step, step.journal), state, exit_code, one_line(outcome, OUTCOME_CHARS),
                path, "", tools.clipped(redacted(tail), TAIL_CHARS), run)


def step_from_leftover(entry: dict) -> Step:
    raw = RawStep(entry["start"].get("tool") or "", {}, None, entry)
    start = entry["start"]
    if raw.tool == claims.COMMAND_TOOL:
        raw.arguments = {"command": str(start.get("target") or "")}
    elif raw.tool in tools.CHANGING_TOOLS:
        raw.arguments = {"path": str(start.get("target") or "").strip('"')}
    state, exit_code, outcome, tail, _run = step_from_journal(raw)
    return Step(raw.tool, shown_target(raw, entry), state, exit_code, one_line(outcome, OUTCOME_CHARS),
                redacted(str(start.get("path") or "")), "", tail)


def disk_state(entry: dict) -> str:
    start = entry["start"]
    if not start.get("path") or "after" not in start:
        return ""
    current = receipts.digest_on_disk(Path(start["path"]))
    if current == receipts.UNREADABLE:
        return UNREADABLE_ON_DISK
    if current == start.get("after"):
        return MATCHES_THE_CHANGE
    return AS_BEFORE if current == start.get("before") else MATCHES_NEITHER


def with_disk_states(steps: list[Step], entries: list) -> list[Step]:
    return [dataclasses.replace(step, on_disk=disk_state(entry)) if entry is not None and step.changes_a_file() else step
            for step, entry in zip(steps, entries)]


def unrecovered(steps: list[Step]) -> list[Step]:
    return [step for index, step in enumerate(steps) if step.state == STEP_FAILED
            and not any(later.state == FINISHED and (later.tool, later.target) == (step.tool, step.target)
                        for later in steps[index + 1:])]


def last_runs(steps: list[Step]) -> list[Step]:
    latest = {}
    for step in steps:
        if step.test is not None:
            latest[finish.command_key(step.test.command)] = step
    return list(latest.values())


def has_failed(steps: list[Step]) -> bool:
    runs = last_runs(steps)
    if runs and any(step.test.failed for step in runs):
        return True
    open_failures = unrecovered([step for step in steps if step.test is None])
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
    turn = Turn(number, session, redacted(request), status, saved, tuple(steps), shown_good)
    return turn, good


def read_messages(path: Path) -> list:
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    messages = stored.get("messages") if isinstance(stored, dict) else None
    return messages if isinstance(messages, list) else []


def session_stems(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    found = {match.group("stem") for path in folder.iterdir() if (match := SESSION_STEM.match(path.name))}
    return sorted(found)[-MAX_SESSIONS:]


def timeline(folder: Path, extra_leads: tuple = ()) -> list[Turn]:
    folder = Path(folder)
    turns, good = [], None
    for stem in session_stems(folder):
        raw_turns = [turn for turn in raw_turns_from(read_messages(folder / f"{stem}.json"), tuple(extra_leads))]
        entries = journal_steps(receipts.Journal(folder / f"{stem}{receipts.RECEIPT_SUFFIX}").records())
        leftovers = attach_journal(raw_turns, entries)
        for raw in raw_turns:
            steps = [built_step(step) for step in raw.steps if step.tool in tools.CHANGING_TOOLS
                     or step.tool in claims.COMMAND_TOOLS or step.journal is not None]
            kept = [step.journal for step in raw.steps if step.tool in tools.CHANGING_TOOLS
                    or step.tool in claims.COMMAND_TOOLS or step.journal is not None]
            turn, good = assembled_turn(len(turns) + 1, stem, raw.request, steps, kept, True, good)
            turns.append(turn)
        if leftovers:
            lost, good = assembled_turn(len(turns) + 1, stem, REQUEST_NOT_SAVED,
                                        [step_from_leftover(entry) for entry in leftovers], leftovers, False, good)
            turns.append(lost)
    return turns


def listed_line(turn: Turn) -> str:
    request = " ".join(turn.request.split())[:REQUEST_CHARS]
    return f"{turn.number}. [{turn.status}] {request}  ({turn.session})"


def step_lines(step: Step) -> list[str]:
    code = f"exit code {step.exit_code}" if step.exit_code is not None else "exit code not recorded"
    if not step.changes_a_file():
        lines = [f"  {step.tool}: {step.target}", f"    {step.state}, {code}"]
    else:
        lines = [f"  {step.tool}: {step.path or step.target}", f"    {step.state}"]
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


def export(turns: list[Turn], target: Path) -> Path:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {"format": EXPORT_FORMAT, "version": EXPORT_VERSION,
                "exported": datetime.now().isoformat(timespec="seconds"),
                "turns": [exported_turn(turn) for turn in turns]}
    settings.write_private_json(target, document, indent=2)
    return target
