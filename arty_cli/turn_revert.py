import contextlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from arty_cli import checks, contract, finish, permissions, rules, tools

NOTHING_TO_PUT_BACK = "Nothing to put back: this request changed no files with Arty's file tools."
MAX_NAMED = 6
PUT_BACK_LINE = "Put back this request's edits to {files}{reason}. /redo brings a file back."
REASON = " because {listed}"
LEFT_ALONE_LINE = "Left alone, changed outside ArtyCode since Arty wrote them: {files}."
COULD_NOT_LINE = "Could not put back: {files}."
BY_COMMANDS_LINE = ("Changed by commands or outside ArtyCode, with no earlier copy held, so not put back: {files}. "
                    "Check them with git or by hand.")
START_LOST_LINE = ("Can't tell which changes belong to the last request (changes were undone or rewound since), "
                   "so nothing was put back.")
RERUN_LINE = "Running `{command}` once more before putting anything back."
PASSES_AGAIN_LINE = "`{command}` passes when run again, so this request's edits were kept."
CANT_CONFIRM_LINE = "`{command}` could not be run again, so this request's edits were kept."
HONEST_LINE = "This request's edits were kept: its report says it is not done ({status})."
ALL_OR_NOTHING_LINE = ("Put nothing back: {files} changed outside ArtyCode since Arty wrote them, and auto mode "
                       "puts back all or nothing. /undo turn puts back the rest by hand.")
NOTHING_TO_RESTORE = "Nothing put back to restore."
OUTSIDE_LINE = "Not restored, outside the project: {files}."
SETUP_LINE = "Not restored, in the project's setup folders (.git, .arty): {files}."
KNOWN, TOO_MANY, LOST = "known", "too_many", "lost"
TOO_MANY_LINE = "More changes were made than ArtyCode keeps copies of, so the earliest ones can't be put back."
NOTHING_REVERTIBLE = "Nothing could be put back automatically."
QUESTION = ("{listed}. Put back this request's edits to {files}? (They stay recoverable with /redo; files you "
            "changed yourself are left alone.)")
TELL_MODEL = ("(ArtyCode put back this request's edits to {files}{reason}. The files are as they were before it; "
              "read them again before changing them.)")
MODEL_ACK = "Understood."


@dataclass(frozen=True)
class Snapshot:
    last_checkpoint: object
    known: dict
    files: tuple | None


@dataclass
class Plan:
    revert: list = field(default_factory=list)
    left_alone: list = field(default_factory=list)
    by_commands: list = field(default_factory=list)
    own: list = field(default_factory=list)
    too_many: bool = False
    lost: bool = False


@dataclass
class Outcome:
    reverted: list = field(default_factory=list)
    left_alone: list = field(default_factory=list)
    failed: list = field(default_factory=list)


def take(workspace, last_checkpoint, watch_files: bool = True) -> Snapshot:
    files = checks.workspace_snapshot(workspace.root, False)[0] if watch_files else None
    return Snapshot(last_checkpoint, checks.known_checks(workspace), files)


def regressions(workspace, snapshot: Snapshot) -> list[dict]:
    turn = checks.current_turn(workspace)
    if turn is None:
        return []
    found = []
    for entry in contract.report(turn.declared, turn.changed_at):
        before = snapshot.known.get(contract.entry_key(entry))
        if entry["state"] == contract.FAILED and before is not None and not before.failed:
            found.append(entry)
    return found


def describe_regressions(entries: list[dict]) -> str:
    return "; ".join(f"`{contract.shortened(entry['command'])}` passed before this request and now fails"
                     f" ({entry.get('summary', '')})" for entry in entries[:contract.MAX_LISTED])


def position_of(kept: list, wanted) -> int | None:
    return next((index for index, each in enumerate(kept) if each is wanted), None)


def turn_changes(workspace, last_checkpoint) -> tuple[list, str]:
    kept = workspace.checkpoints
    if last_checkpoint is None:
        return list(kept), TOO_MANY if len(kept) >= tools.MAX_CHECKPOINTS else KNOWN
    index = position_of(kept, last_checkpoint)
    if index is not None:
        return kept[index + 1:], KNOWN
    if tools.change_key(last_checkpoint) in workspace.evicted:
        return list(kept), TOO_MANY
    return [], LOST


def net_changes(workspace, own: list) -> list:
    first, last = {}, {}
    for kept in own:
        if rules.is_record_path(workspace, kept.path):
            continue
        first.setdefault(kept.path, kept)
        last[kept.path] = kept
    merged = [tools.Checkpoint(path, first[path].before, last[path].after) for path in first]
    return [change for change in merged if change.before != change.after]


def current_digest(path: Path) -> str | None:
    try:
        return tools.digest_of(tools.read_text(path)) if path.is_file() else None
    except (tools.ToolError, OSError):
        return None


def is_unchanged_since(change: tools.Checkpoint) -> bool:
    return current_digest(change.path) == tools.digest_of(change.after)


def named(files: list[str]) -> str:
    shown = ", ".join(files[:MAX_NAMED])
    return shown + (f" and {len(files) - MAX_NAMED} more" if len(files) > MAX_NAMED else "")


def paths_by_commands(workspace, snapshot: Snapshot, own: list) -> list[str]:
    if snapshot is None or snapshot.files is None:
        return []
    after = checks.workspace_snapshot(workspace.root, False)[0]
    if after is None or after[0] != snapshot.files[0]:
        return []
    held = {workspace.shown(kept.path) for kept in own}
    before_map, after_map = snapshot.files[1], after[1]
    names = {workspace.shown(Path(workspace.root) / str(name)) for name in set(before_map) | set(after_map)
             if before_map.get(name) != after_map.get(name)}
    return sorted(name for name in names - held if not rules.is_record_path(workspace, workspace.root / name))


def plan_for(workspace, last_checkpoint, snapshot: Snapshot | None = None) -> Plan:
    own, state = turn_changes(workspace, last_checkpoint)
    plan = Plan(own=own, too_many=state == TOO_MANY, lost=state == LOST,
                by_commands=paths_by_commands(workspace, snapshot, own))
    for change in net_changes(workspace, own):
        (plan.revert if is_unchanged_since(change) else plan.left_alone).append(change)
    return plan


def apply(workspace, plan: Plan) -> Outcome:
    outcome = Outcome(left_alone=[workspace.shown(change.path) for change in plan.left_alone])
    for change in plan.revert:
        shown = workspace.shown(change.path)
        if not is_unchanged_since(change):
            outcome.left_alone.append(shown)
            continue
        try:
            workspace.put_back(change)
        except (OSError, tools.ToolError):
            outcome.failed.append(shown)
            continue
        outcome.reverted.append(change)
    paths = {change.path for change in outcome.reverted}
    taken = {id(kept) for kept in plan.own if kept.path in paths}
    workspace.keep_checkpoints([kept for kept in workspace.checkpoints if id(kept) not in taken])
    workspace.undone = (workspace.undone + outcome.reverted)[-tools.MAX_CHECKPOINTS:]
    return outcome


def report_lines(workspace, outcome: Outcome, plan: Plan, why: str = "") -> list[str]:
    files = [workspace.shown(change.path) for change in outcome.reverted]
    lines = []
    if plan.lost:
        return [START_LOST_LINE]
    if files:
        lines.append(PUT_BACK_LINE.format(files=named(files), reason=REASON.format(listed=why) if why else ""))
    else:
        lines.append(NOTHING_REVERTIBLE)
    if outcome.left_alone:
        lines.append(LEFT_ALONE_LINE.format(files=named(outcome.left_alone)))
    if outcome.failed:
        lines.append(COULD_NOT_LINE.format(files=named(outcome.failed)))
    if plan.by_commands:
        lines.append(BY_COMMANDS_LINE.format(files=named(plan.by_commands)))
    if plan.too_many:
        lines.append(TOO_MANY_LINE)
    return lines


def rerun_of(workspace, entry: dict) -> dict | None:
    turn = checks.current_turn(workspace)
    run = turn.declared.get(contract.entry_key(entry)) if turn is not None else None
    if run is None or not is_only_checks(run.command):
        return None
    return {"command": run.command, **({"cwd": run.ran_cwd} if run.ran_cwd else {}),
            **({"timeout_seconds": int(run.timeout)} if run.timeout else {})}


WINDOWS_WRAPPER = re.compile(r"(?<![\w./-])(?:cmd|powershell|pwsh)(?:\.exe)?\s+(?:/c\b|-Command\b)", re.I)
EXIT_MARKER = re.compile(r"(?:^|\n)\[exit code -?\d+\]")
RUNS_OTHER_THINGS = ("`", "$(", "<(", ">(")


def runs_a_shell_script(words: list[str]) -> bool:
    return bool(finish.shell_script_of(finish.without_launchers(words)))


def is_only_checks(command: str) -> bool:
    text = command or ""
    if WINDOWS_WRAPPER.search(text) or any(mark in text for mark in RUNS_OTHER_THINGS):
        return False
    pieces = finish.command_pieces(contract.LEADING_CD.sub("", text, count=1))
    if any(runs_a_shell_script(words) for words in pieces):
        return False
    return bool(pieces) and all(contract.piece_identity(words)[0] for words in pieces)


def raw_result(result: str) -> str:
    if result.startswith(tools.STOPPED_LEAD):
        return result
    ends = [found.end() for found in EXIT_MARKER.finditer(result)]
    return result[:ends[-1]] if ends else result


@contextlib.contextmanager
def outside_the_finish_check(workspace):
    held = getattr(workspace, "finish_check", None)
    workspace.finish_check = None
    try:
        yield
    finally:
        workspace.finish_check = held


def finished_normally(result: str) -> bool:
    ended = finish.EXIT_CODE_AT_THE_END.search(result)
    return ended is not None and ended.group(1) not in checks.NOT_RUN_EXIT_CODES


def mark_unknown(workspace, snapshot: Snapshot, entries: list[dict]) -> None:
    turn = checks.current_turn(workspace)
    if turn is None:
        return
    for entry in entries:
        key = contract.entry_key(entry)
        if key in snapshot.known:
            turn.declared[key] = snapshot.known[key]


def restorable(workspace, group: list) -> tuple[list, list, list]:
    inside, outside, setup = [], [], []
    for change in group:
        resolved = Path(change.path).resolve()
        if not resolved.is_relative_to(workspace.root):
            outside.append(change)
        elif permissions.is_protected_place(resolved, workspace.root):
            setup.append(change)
        else:
            inside.append(change)
    return inside, outside, setup
