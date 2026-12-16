from dataclasses import dataclass, field
from pathlib import Path

from arty_cli import checks, contract, rules, tools

NOTHING_TO_PUT_BACK = "Nothing to put back: this request changed no files with Arty's file tools."
MAX_NAMED = 6
PUT_BACK_LINE = "Put back this request's edits to {files}{reason}. /redo brings a file back."
REASON = " because {listed}"
LEFT_ALONE_LINE = "Left alone, changed outside ArtyCode since Arty wrote them: {files}."
COULD_NOT_LINE = "Could not put back: {files}."
BY_COMMANDS_LINE = ("Changed by commands, with no earlier copy held, so not put back: {files}. "
                    "Check them with git or by hand.")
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
    too_many: bool = False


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


def turn_changes(workspace, last_checkpoint) -> tuple[list, bool]:
    kept = workspace.checkpoints
    started = last_checkpoint is not None and last_checkpoint not in kept
    own = kept[kept.index(last_checkpoint) + 1:] if last_checkpoint in kept else list(kept)
    too_many = started or (last_checkpoint is None and len(kept) >= tools.MAX_CHECKPOINTS)
    return own, too_many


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
    own, too_many = turn_changes(workspace, last_checkpoint)
    plan = Plan(too_many=too_many, by_commands=paths_by_commands(workspace, snapshot, own))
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
    workspace.keep_checkpoints([kept for kept in workspace.checkpoints if kept.path not in paths])
    workspace.undone = (workspace.undone + outcome.reverted)[-tools.MAX_CHECKPOINTS:]
    return outcome


def report_lines(workspace, outcome: Outcome, plan: Plan, why: str = "") -> list[str]:
    files = [workspace.shown(change.path) for change in outcome.reverted]
    lines = []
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
