import contextlib
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from arty_cli import extras as extras_module
from arty_cli import rules

from arty_cli import (agent, brain, checks, claims, context, contract, handoff, learned, memory, mentions, models, offering,
                      own_files, permissions, plan_build, plans, prompts, providers, prune, receipts, remote, sandbox, sessions, settings, skills, speed,
                      tools, turn_revert, wake)
from arty_cli.at_once import HELP_MARK
from arty_cli.marks import ERROR_MARK, NOTE_ACK

NOTE_MARK = "#"
SHELL_MARK = "!"
SUMMARY_LEAD = "Carry on from this summary of our conversation so far:"
SUMMARY_HEADING = "Summary of our conversation so far:"
SUMMARY_ACK = "Got it, carrying on from there."
COMPACTED_LEAD = "Carry on with the work from there: the conversation got too long, so this is where it stands."
LAST_OUTPUT_LEAD = "The end of the last command's output ({command}):"
LAST_FILE_LEAD = "The file you changed last, {path}, as it is now (it counts as read):"
CARRIED_OUTPUT_SHARE = 4
CARRIED_FILE_SHARE = 2
CARRIED_STATE_SHARE = 1 / CARRIED_OUTPUT_SHARE + 1 / CARRIED_FILE_SHARE
PRUNED_NOTE = "The conversation is long, so older results were dropped to make room."
COMMAND_STEP = "run_command "
STEER_LEAD = "(Mid-job correction from me, sent while you were working. Act on it now, in this same job, then carry on:)"
EARLIER_STEER_LEAD = "(I sent this while you were working; take it into account from here:)"
NOT_STEERING_MARKS = ("/", SHELL_MARK, NOTE_MARK, HELP_MARK)
REQUEST_LEAD = "The request you are working on:"
CHECKLIST_LEAD = "Your checklist:"
DONE_LEAD = "Changes and commands that already ran:"
NO_SUMMARY_LEAD = "The conversation got too long and was cleared to make room."
MAX_LISTED_DONE = 40
MAX_SUMMARISED_RESULT_CHARS = 2_000
STOPPED = "That request stopped before it finished."
ASK_AGAIN = "Ask again when it's back."
STOPPED_TO_SEND = "Stopped to send what you typed."
KEPT_TO_SEND = "The request and what already ran stay in the conversation."
HOOK_CONTEXT_LEAD = "(Added by a hook:)"
START_CONTEXT_LEAD = "(Added by a SessionStart hook:)"
MANUAL, AUTOMATIC = "manual", "auto"
STARTUP, RESUME, CLEAR = "startup", "resume", "clear"
MAX_TURN_CHARS = 80
NO_SUMMARY = "The model didn't send a note."
SUMMARY_REQUEST = handoff.REQUEST
SCOPED_LEAD = "(You are now working in a folder with its own notes; follow them for files under it:)"
NEW_NOTE_NOTICE = ("New rules file found at {path}; it was not loaded. It will be shown for approval next time "
                   "ArtyCode starts here.")
CHANGED_NOTE_NOTICE = ("The rules file {path} changed since it was approved; it was not loaded. It will be shown for "
                       "approval next time ArtyCode starts here.")
TOO_BIG_NOTICE = ("This folder is too big to search for rules files, so {path} was not loaded. Only notes found in "
                  "the first {limit:,} folders can be approved.")
PLAN_FILE_GONE = "The plan file for this conversation ({id}) is gone or can't be read, so its checklist can't be kept."
UNUSABLE_SAVED_PATH = "Ignored a saved rules file that can't be used: {path!r}."
FOLLOWING_NOTE = "Following {path} for files under {folder}"
TODO_MARKS = {"pending": "[ ]", "in_progress": "[~]", "done": "[x]"}
SUMMARY_LEADS = (COMPACTED_LEAD, SUMMARY_LEAD, SUMMARY_HEADING, NO_SUMMARY_LEAD)
PROGRAM_LEADS = SUMMARY_LEADS + (SCOPED_LEAD, START_CONTEXT_LEAD, STEER_LEAD, EARLIER_STEER_LEAD, wake.WAKE_LEAD)


def saved_calls_in(messages: list) -> int:
    return sum(len(message.get("tool_calls") or []) for message in messages
               if isinstance(message, dict) and message.get("role") == "assistant")


def is_lasting(error: Exception) -> bool:
    return isinstance(error, (brain.SetupProblem, brain.WindowOverflow))


def shortened_value(value):
    if isinstance(value, str):
        return tools.clipped(value, MAX_SUMMARISED_RESULT_CHARS)
    if isinstance(value, dict):
        return {key: shortened_value(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [shortened_value(inner) for inner in value]
    return value


def shortened_call(call: dict) -> dict:
    function = call.get("function") or {}
    try:
        arguments = json.dumps(shortened_value(agent.parsed_arguments(function.get("arguments"))))
    except ValueError:
        return call
    return {**call, "function": {**function, "arguments": arguments}}


def shortened(message: dict) -> dict:
    if message.get("role") == "tool":
        return {**message, "content": tools.clipped(str(message.get("content") or ""), MAX_SUMMARISED_RESULT_CHARS)}
    if message.get("tool_calls"):
        return {**message, "tool_calls": [shortened_call(call) for call in message["tool_calls"]]}
    return message


def stopped_note(done: list[str]) -> str:
    return f"{STOPPED} Already done: {'; '.join(done)}." if done else STOPPED


@dataclass(frozen=True)
class ScopedLoad:
    digest: str
    files: tuple[Path, ...]

    def stored(self) -> dict:
        return {"digest": self.digest, "files": [str(path) for path in self.files]}


def digest_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def is_scoped_message(message: dict) -> bool:
    content = message.get("content")
    return message.get("role") == "user" and isinstance(content, str) and content.startswith(SCOPED_LEAD)


def scoped_loads_from(stored: list[dict]) -> list[ScopedLoad]:
    return [ScopedLoad(item["digest"], tuple(Path(path) for path in item["files"])) for item in stored]


@dataclass(frozen=True)
class Turn:
    index: int
    checkpoints: int
    text: str
    content: object
    steps: int = 0
    checks: dict = field(default_factory=dict)


def changes_after(count: int) -> str:
    return f" ({count} file change{'' if count == 1 else 's'} after it)" if count else ""


class Conversation:
    def __init__(self, client, workspace, gate, terminal, saved, project_trusted=True, extras=None,
                 approved_notes=None, search_was_cut=False, phase_models=None):
        self.client = client
        self.phase_models = phase_models or plans.PhaseModels()
        self.phase = plan_build.PhaseState()
        self.last_saved_plan = None
        self.extras = extras or extras_module.NONE
        self.workspace = workspace
        self.gate = gate
        if gate is not None:
            gate.on_plan_approved = lambda: plan_build.leave_plan_phase(self)
        self.terminal = terminal
        self.workspace.finishing = terminal.finishing
        self.saved = saved
        self.personal = settings.config_dir()
        self.project_trusted = project_trusted
        self.turn_start = 0
        self.compacted_in_turn = False
        self.goal = ""
        self.originals = {}
        self.handoff_floor = None
        self.declined_told = False
        self.cleared_changes = []
        self.auto_wakes = 0
        self.held_wakes = []
        self.first_answer, self.wake_failed = "", False
        self.listing = models.Listing(lambda: models.listed_for(self.client, self.client.model))
        self.turns = []
        self.request, self.done = "", []
        self.last_checkpoint = None
        self.snapshot = None
        self.put_backs = []
        client.on_thinking = terminal.count_thinking
        client.on_notice = lambda text: terminal.note(text, "error")
        self.show_waiting_notices()
        self.remote = None
        self.remote_name = ""
        self.situational = set()
        self.touched: set[Path] = set()
        self.scoped_seen: set[Path] = set()
        self.scoped_active: list[Path] = []
        self.scoped_loads: list[ScopedLoad] = []
        self.boundaries = 0
        self.search_was_cut = search_was_cut
        self.known_notes = {Path(path): digest for path, digest in (approved_notes or {}).items()}
        self.notice_situational_tools("")
        self.transcripts = self.workspace.transcripts = handoff.Transcripts.beside(saved)
        if self.transcripts and self.transcripts.has_any():
            self.situational.add(handoff.TRANSCRIPT_TOOL)
        self.messages = self.restored(saved)
        self.settle_unfinished_actions()

    def show_waiting_notices(self) -> None:
        waiting = getattr(self.client, "notices", [])
        while waiting:
            self.terminal.note(waiting.pop(0), "error")

    def settle_unfinished_actions(self) -> None:
        self.workspace.receipts = receipts.Journal.beside(self.saved, self.terminal.note)
        journal = self.workspace.receipts
        self.adopt_saved_boundaries(journal)
        findings = receipts.unfinished_findings(journal) if journal else []
        groups = [([found for found in findings if found.stopped], receipts.stopped_lead),
                  ([found for found in findings if found.errored], receipts.errored_lead),
                  ([found for found in findings if not found.stopped and not found.errored], receipts.crashed_lead)]
        shown = [(group, lead) for group, lead in groups if group]
        for position, (group, lead) in enumerate(shown):
            if position:
                self.terminal.note("")
            self.report_findings(group, lead)
        if findings:
            self.messages.append({"role": "user", "content": receipts.note_for_model(findings)})
            self.remember()
            receipts.settle(journal, findings)

    def adopt_saved_boundaries(self, journal) -> None:
        effective = journal.boundary_count() if journal is not None else 0
        reflected = self.saved.boundaries
        if reflected is not None and reflected < effective:
            journal.mark_restore(reflected)
            effective = reflected
        self.boundaries = effective

    def report_findings(self, findings: list, lead) -> None:
        self.terminal.note(lead(findings), receipts.lead_colour(findings))
        for found in findings:
            calm = found.stopped or found.verdict == receipts.DID_NOT_HAPPEN
            self.terminal.note(found.text, "dim" if calm else "error")

    def restored(self, saved) -> list[dict]:
        self.workspace.todos = list(getattr(saved, "todos", None) or [])
        self.workspace.checkpoints = list(getattr(saved, "checkpoints", None) or [])
        self.cleared_changes = list(getattr(saved, "cleared_changes", None) or [])
        self.put_backs = [list(group) for group in getattr(saved, "put_backs", None) or []]
        self.workspace.evicted = {}
        self.workspace.undone = []
        self.workspace.plan = self.saved_plan(saved)
        kept = list(saved.messages or [])
        self.scoped_loads = scoped_loads_from(list(getattr(saved, "scoped_loads", None) or []))
        self.scoped_from(kept)
        if not kept:
            return self.fresh()
        return self.fresh() + kept[1:] if kept[0].get("role") == "system" else self.fresh() + kept

    def saved_plan(self, saved) -> plans.Plan | None:
        wanted = getattr(saved, "plan", "")
        if not wanted:
            return None
        found = plans.Store(plans.store_folder(self.workspace.root)).load(wanted)
        if found is None:
            self.terminal.note(PLAN_FILE_GONE.format(id=wanted), "error")
            return None
        found.checking = found.status == plans.BUILDING
        return found

    def start_fresh_for(self, plan: plans.Plan) -> None:
        saved = sessions.Store(self.personal / sessions.SESSIONS_FOLDER).start(self.workspace.root)
        saved.plan = plan.id
        self.saved = saved
        self.transcripts = self.workspace.transcripts = handoff.Transcripts.beside(saved)
        self.handoff_floor, self.declined_told = None, False
        self.messages = self.restored(saved)
        self.settle_unfinished_actions()
        self.forget_wakes()
        self.workspace.evicted, self.originals, self.turns, self.touched = {}, {}, [], set()
        claims.forget(self.workspace)
        checks.forget_checks(self.workspace)
        self.forget_scoped()
        self.request = self.goal = plan.request
        self.start_hook(CLEAR)
        self.terminal.note(f"Fresh conversation {saved.id} for the plan.")
        self.notice_situational_tools(plan.request)

    def usable_saved_files(self, load: ScopedLoad, content: str) -> tuple[Path, ...]:
        usable = []
        for path in load.files:
            if memory.is_inside(self.workspace.root, path) and f"Notes from {path} " in content:
                usable.append(path)
            else:
                self.terminal.note(UNUSABLE_SAVED_PATH.format(path=str(path)), "error")
        return tuple(usable)

    def scoped_from(self, messages: list[dict]) -> None:
        contents = {digest_of(message["content"]): message["content"] for message in messages if is_scoped_message(message)}
        self.scoped_loads = [ScopedLoad(load.digest, self.usable_saved_files(load, contents[load.digest]))
                             for load in self.scoped_loads if load.digest in contents]
        self.scoped_active = [path for load in self.scoped_loads for path in load.files]
        self.scoped_seen = {path.resolve() for path in self.scoped_active}

    def forget_scoped(self) -> None:
        self.scoped_seen, self.scoped_active, self.scoped_loads = set(), [], []

    def paths_in_steps(self) -> set[Path]:
        found = set()
        for step in (step for step in prune.steps_of(self.messages) if step.path()):
            try:
                found.add(self.workspace.resolve(step.path()))
            except (tools.ToolError, OSError, ValueError):
                continue
        return found

    def new_scoped_notes(self) -> list[Path]:
        self.touched |= self.paths_in_steps()
        already = {path.resolve() for path in memory.memory_files(self.workspace, self.personal)} | self.scoped_seen
        wanted = memory.scoped_candidates(self.workspace.root, self.touched)
        fresh = [path for path in wanted if already.isdisjoint((path.resolve(), Path(memory.note_key(path))))]
        self.scoped_seen |= {Path(memory.note_key(path)) for path in fresh}
        return fresh

    def is_approved_note(self, read: memory.NoteRead) -> bool:
        return bool(read.digest) and self.known_notes.get(Path(memory.note_key(read.path))) == read.digest

    def tell_unapproved(self, read: memory.NoteRead) -> None:
        shown = own_files.shown_name(self.workspace.shown(read.path))
        is_known = Path(memory.note_key(read.path)) in self.known_notes
        if self.search_was_cut and not is_known:
            self.terminal.note(TOO_BIG_NOTICE.format(path=shown, limit=memory.MAX_SCANNED_FOLDERS), "error")
            return
        lead = CHANGED_NOTE_NOTICE if is_known else NEW_NOTE_NOTICE
        self.terminal.note(lead.format(path=shown), "error")

    def approved_reads(self, found: list[Path]) -> list[memory.NoteRead]:
        approved = {}
        for read in (memory.read_note(path, self.workspace.root) for path in found):
            if read.problem:
                self.terminal.note(read.problem, "error")
            elif self.is_approved_note(read):
                approved.setdefault(read.path.resolve(), read)
            else:
                self.tell_unapproved(read)
        self.scoped_seen |= set(approved)
        return list(approved.values())

    def load_scoped_notes(self) -> None:
        if not self.project_trusted:
            return
        read = memory.scoped_instructions(self.workspace, self.approved_reads(self.new_scoped_notes()))
        if not read.text:
            return
        content = f"{SCOPED_LEAD}\n{read.text}"
        self.scoped_active += list(read.loaded)
        self.scoped_loads.append(ScopedLoad(digest_of(content), read.loaded))
        self.messages.append({"role": "user", "content": content})
        for path in read.loaded:
            folder = own_files.shown_name(f"{path.parent.relative_to(self.workspace.root).as_posix()}/")
            shown = own_files.shown_name(self.workspace.shown(path))
            self.terminal.note(FOLLOWING_NOTE.format(path=shown, folder=folder))

    def after_round(self) -> None:
        self.load_scoped_notes()
        self.remember()

    def tell_left_out(self) -> None:
        for problem in own_files.untold(self.workspace):
            self.terminal.note(problem, "error")

    def fresh(self) -> list[dict]:
        notes = memory.instructions(self.workspace, self.personal, self.project_trusted)
        self.tell_left_out()
        listed = skills.listing(self.extras.skills)
        mapped = self.workspace.repo_map.render() if self.workspace.repo_map else ""
        built_in = rules.instructions(self.workspace)
        notes = "\n\n".join(part for part in (built_in, notes, learned.statement_for(self.workspace), listed, mapped)
                           if part)
        return [{"role": "system", "content": prompts.system_prompt(self.workspace, notes)}]

    def refuses_reading(self, relative: str) -> bool:
        return bool(self.gate.rule_refusal("read_file", {"path": relative}))

    def prompt_hook(self, text: str) -> str | None:
        outcome = self.extras.hook("UserPromptSubmit", {"prompt": text})
        for problem in outcome.problems:
            self.terminal.note(f"hook: {problem}", "error")
        if outcome.blocked:
            self.terminal.note(f"A hook stopped this request: {outcome.feedback or 'no reason given'}", "error")
            return None
        return f"{text}\n\n{HOOK_CONTEXT_LEAD}\n{outcome.context}" if outcome.context else text

    def remember(self) -> None:
        self.saved.save(self.messages, plan_build.recorded_model(self), todos=self.workspace.todos,
                        checkpoints=self.workspace.checkpoints,
                        scoped_loads=[load.stored() for load in self.scoped_loads], boundaries=self.boundaries,
                        cleared_changes=self.cleared_changes, put_backs=self.put_backs)

    def offered(self) -> list[dict]:
        return agent.offered_definitions(self.extras, self.situational, agent.asks_brain(self.client, "uses_code_mode"))

    def sent_definitions(self) -> list[dict]:
        return self.offered() + agent.planning_definitions(self.gate) + plans.definitions_for(
            self.workspace, self.gate.mode == permissions.PLAN)

    def notice_situational_tools(self, request: str) -> None:
        if set(offering.SITUATIONAL_TOOLS) <= self.situational:
            return
        self.situational |= offering.wanted_tools(self.workspace.root, request, learned.dropped_for(self.workspace))

    def compact_limit(self) -> int:
        return context.handoff_limit(self.client, self.sent_definitions())

    def refresh_budget(self) -> None:
        self.workspace.result_chars = context.result_chars(
            context.compact_limit(self.client, self.sent_definitions()), self.client)

    def is_too_long(self, messages: list[dict]) -> bool:
        return context.estimated_tokens(messages, self.client) > self.compact_limit()

    def pruned_enough(self, messages: list[dict], limit: int | None = None) -> bool:
        limit = self.compact_limit() if limit is None else limit
        self.keeping_originals(messages, lambda: prune.prune(messages, limit, self.client))
        self.forget_unseen(messages)
        return context.estimated_tokens(messages, self.client) <= limit

    def keeping_originals(self, messages: list[dict], change) -> None:
        before = list(messages)
        change()
        for old, new in zip(before, messages):
            if new is not old:
                self.originals[id(new)] = (new, old)

    def original_of(self, message: dict) -> dict:
        while id(message) in self.originals and self.originals[id(message)][0] is message:
            message = self.originals[id(message)][1]
        return message

    def fixed_tokens(self, messages: list[dict]) -> int:
        return context.estimated_tokens(self.fresh() + self.pinned_in(messages), self.client)

    def worth_handing_off(self, messages: list[dict]) -> bool:
        limit = self.compact_limit()
        grown = self.handoff_floor is None or context.estimated_tokens(messages, self.client) >= (
            self.handoff_floor + limit * handoff.MIN_GROWTH_SHARE)
        smallest = self.fixed_tokens(messages) + handoff.MIN_NOTE_TOKENS + handoff.OVERHEAD_TOKENS
        if grown and smallest <= limit * handoff.LAND_SHARE:
            return True
        if not self.declined_told:
            self.declined_told = True
            self.terminal.note(handoff.DECLINED_NOTE)
        return False

    def forget_unseen(self, messages: list[dict]) -> None:
        for path in prune.paths_out_of_view(messages):
            try:
                self.workspace.seen.pop(self.workspace.resolve(path), None)
            except (tools.ToolError, OSError, ValueError):
                continue

    def compact_before_asking(self) -> None:
        if not self.is_too_long(self.messages) or self.pruned_enough(self.messages):
            return
        if not self.worth_handing_off(self.messages):
            return
        self.terminal.note(handoff.WORKING_NOTE)
        try:
            with agent.thinking(self.terminal), self.terminal.interruptible():
                self.compact(AUTOMATIC)
        except KeyboardInterrupt:
            self.terminal.note(handoff.STOPPED_NOTE, "error")
        finally:
            self.terminal.stopped_listening()

    def ask(self, text: str, program: bool = False, label: str = "", picks=(), own_words: str | None = None) -> bool:
        self.gate.build_plan = None
        plan_build.settle_plan_phase(self)
        if not program:
            self.notice_situational_tools(text)
        self.compact_before_asking()
        allowed = text if program else self.prompt_hook(text)
        if allowed is None:
            return False
        if not program:
            self.auto_wakes = 0
        self.keep_wakes_that_fired()
        held, self.held_wakes = "\n\n".join(self.held_wakes), []
        self.turn_start, self.compacted_in_turn = len(self.messages), False
        speed.begin_turn(self.client)
        self.refresh_budget()
        content = allowed
        if not program:
            content, notes, ranged = mentions.expand_noting(allowed, self.workspace, self.refuses_reading, picks,
                                                            text if own_words is None else own_words)
            self.touched |= ranged | {path for _name, path in mentions.mentioned_files(allowed, self.workspace)}
            for note in notes:
                self.terminal.note(note, "dim")
        content = f"{content}\n\n{held}" if held else content
        self.messages.append({"role": "user", "content": content})
        self.turns.append(Turn(self.turn_start, len(self.workspace.checkpoints), label or (wake.WOKEN_TURN if program else text),
                                 content, claims.steps_so_far(self.workspace), checks.known_checks(self.workspace)))
        self.request, self.done = (self.request if program else text), []
        self.goal = self.goal or (self.request if program else text)
        self.last_checkpoint = self.workspace.checkpoints[-1] if self.workspace.checkpoints else None
        self.snapshot = turn_revert.take(self.workspace, self.last_checkpoint, self.workspace.auto_revert)
        self.terminal.start_turn()
        try:
            with self.running(remote.IN_TURN), self.terminal.interruptible():
                agent.run_turn(self.messages, self.client, self.workspace, self.gate, self.terminal, done=self.done,
                               squeeze=self.squeeze, extras=self.extras, steer=self.steering_messages,
                               late_steer=self.typed_steering,
                               on_round=self.after_round,
                               offered=self.sent_definitions())
        except KeyboardInterrupt:
            self.workspace.stop_terminals()
            if self.terminal.stopped_to_send():
                self.abandon_turn(self.done, STOPPED_TO_SEND, keeps_request=True)
            else:
                self.abandon_turn(self.done, (self.remote.stop_reason() if self.remote else "") or "Stopped.")
            self.keep_dropped_wakes(held)
            plan_build.keep_pending(self)
            return False
        except providers.ERRORS as error:
            self.abandon_turn(self.done, str(error) if is_lasting(error) else f"{error} {ASK_AGAIN}")
            self.keep_dropped_wakes(held)
            plan_build.keep_pending(self)
            return False
        finally:
            self.terminal.stopped_listening()
            agent.settle_watch(self.workspace, self.gate.confirm_keep, self.terminal,
                               wording=agent.watch_wording(self.gate))
            self.tell_mode()
        self.terminal.end_line()
        self.terminal.finish_turn()
        self.put_back_regression()
        self.keep_history(str(self.messages[-1].get("content") or "") if self.messages else "")
        self.remember()
        plan_build.build_pending(self)
        return True

    def put_back_regression(self) -> None:
        snapshot = self.snapshot
        if snapshot is None or not self.workspace.auto_revert or self.gate.mode == permissions.PLAN:
            return
        found = turn_revert.regressions(self.workspace, snapshot)
        if not found:
            return
        status = rules.report_status(rules.report_sections(str(self.messages[-1].get("content") or "")))
        if status in contract.HONEST_STATUSES:
            self.terminal.note(turn_revert.HONEST_LINE.format(status=status))
            return
        plan = turn_revert.plan_for(self.workspace, snapshot.last_checkpoint, snapshot)
        if plan.lost or not plan.revert:
            self.tell_put_back(turn_revert.report_lines(self.workspace, turn_revert.Outcome(), plan), "error")
            return
        failing = self.still_failing(found)
        if not failing:
            return
        why = turn_revert.describe_regressions(failing)
        if self.gate.runs_like_auto() and plan.left_alone:
            files = turn_revert.named([self.workspace.shown(change.path) for change in plan.left_alone])
            self.terminal.note(turn_revert.ALL_OR_NOTHING_LINE.format(files=files), "error")
            return
        files = turn_revert.named([self.workspace.shown(change.path) for change in plan.revert])
        if not self.gate.runs_like_auto() and self.gate.ask(turn_revert.QUESTION.format(listed=why, files=files),
                                                            "") not in permissions.AGREEING:
            self.terminal.note("Kept this request's edits.")
            return
        if self.settle_put_back(plan, why):
            turn_revert.mark_unknown(self.workspace, snapshot, failing)

    def still_failing(self, found: list[dict]) -> list[dict]:
        failing = []
        helpers = agent.Helpers(self.client, self.workspace, self.gate, self.terminal, self.extras)
        helpers.offered = self.sent_definitions()
        for entry in found:
            shown = contract.shortened(entry["command"])
            arguments = turn_revert.rerun_of(self.workspace, entry)
            if arguments is None:
                self.terminal.note(turn_revert.CANT_CONFIRM_LINE.format(command=shown), "error")
                continue
            self.terminal.note(turn_revert.RERUN_LINE.format(command=shown))
            call = {"id": "rerun", "type": "function", "function": {"name": "run_command",
                                                                    "arguments": json.dumps(arguments)}}
            with turn_revert.outside_the_finish_check(self.workspace):
                result = turn_revert.raw_result(agent.result_of(call, helpers, True, [], self.extras))
            if not turn_revert.finished_normally(result):
                self.terminal.note(turn_revert.CANT_CONFIRM_LINE.format(command=shown), "error")
            elif contract.outcome_of(entry["command"], entry["kind"], result)[0]:
                failing.append(entry)
            else:
                self.terminal.note(turn_revert.PASSES_AGAIN_LINE.format(command=shown))
        return failing

    def settle_put_back(self, plan, why: str = "") -> bool:
        outcome = turn_revert.apply(self.workspace, plan)
        self.tell_put_back(turn_revert.report_lines(self.workspace, outcome, plan, why),
                           "green" if outcome.reverted else "error")
        if outcome.reverted:
            self.put_backs = sessions.kept_groups(self.put_backs + [list(outcome.reverted)])
            files = turn_revert.named([self.workspace.shown(change.path) for change in outcome.reverted])
            reason = turn_revert.REASON.format(listed=why) if why else ""
            self.messages.append({"role": "user", "content": turn_revert.TELL_MODEL.format(files=files, reason=reason)})
            self.messages.append({"role": "assistant", "content": turn_revert.MODEL_ACK})
            self.remember()
        return bool(outcome.reverted)

    def restore_put_back(self) -> None:
        if not self.put_backs:
            self.terminal.note(turn_revert.NOTHING_TO_RESTORE, "error")
            return
        group, outside, setup = turn_revert.restorable(self.workspace, self.put_backs.pop())
        for lead, skipped in ((turn_revert.OUTSIDE_LINE, outside), (turn_revert.SETUP_LINE, setup)):
            if skipped:
                self.terminal.note(lead.format(files=turn_revert.named([self.workspace.shown(c.path) for c in skipped])),
                                   "error")
        waiting = self.workspace.undone
        left = []
        for change in reversed(group):
            self.workspace.undone = [change]
            self.redo()
            if self.workspace.undone:
                left.append(change)
        self.workspace.undone = [kept for kept in waiting if not any(kept is each for each in group)]
        if left:
            self.put_backs.append(list(reversed(left)))
        self.remember()

    def tell_put_back(self, lines: list[str], style: str) -> None:
        for number, line in enumerate(lines):
            self.terminal.note(line, style if number == 0 else "error")

    def put_back_last_request(self) -> None:
        if not self.turns:
            self.terminal.note(turn_revert.NOTHING_TO_PUT_BACK, "error")
            return
        plan = turn_revert.plan_for(self.workspace, self.last_checkpoint)
        if not (plan.revert or plan.left_alone or plan.lost):
            self.terminal.note(turn_revert.NOTHING_TO_PUT_BACK, "error")
            return
        if plan.lost:
            self.tell_put_back(turn_revert.report_lines(self.workspace, turn_revert.Outcome(), plan), "error")
            return
        self.settle_put_back(plan)

    def changes_this_request(self) -> list:
        return turn_revert.turn_changes(self.workspace, self.last_checkpoint)[0]

    def changed_in_turn(self) -> list[str]:
        shown = [self.workspace.shown(kept.path) for kept in self.changes_this_request()
                 if not rules.is_record_path(self.workspace, kept.path)]
        return list(dict.fromkeys(shown))

    def checked_after_last_change(self) -> bool:
        changes = [index for index, step in enumerate(self.done) if not step.startswith(COMMAND_STEP)]
        last_change = changes[-1] if changes else -1
        return any(step.startswith(COMMAND_STEP) for step in self.done[last_change + 1:])

    def keep_history(self, report: str, stopped: str = "") -> None:
        changed = self.changed_in_turn()
        if not rules.told(self.workspace) or not changed:
            return
        commands = [step.removeprefix(COMMAND_STEP).strip() for step in self.done if step.startswith(COMMAND_STEP)]
        record = rules.Record(self.request, changed, [f"run_command {command}" for command in commands],
                              self.checked_after_last_change(), report, stopped)
        try:
            rules.append_history(self.workspace, record)
        except (tools.ToolError, OSError) as error:
            self.terminal.note(f"Couldn't add to {rules.HISTORY.as_posix()}: {error}", "error")

    def show_wake_note(self) -> str:
        note = wake.take_note(self.workspace)
        if note:
            self.terminal.note(note, "accent")
        return note

    def keep_wakes_that_fired(self) -> None:
        note = self.show_wake_note()
        if note:
            self.held_wakes.append(wake.message_of(note))

    def keep_dropped_wakes(self, held: str) -> None:
        if held and len(self.messages) <= self.turn_start:
            self.held_wakes.insert(0, held)

    def forget_wakes(self) -> None:
        self.workspace.stop_watching()
        self.held_wakes, self.auto_wakes = [], 0

    def wake_ready(self) -> bool:
        return wake.ready(self.workspace)

    def is_watching_jobs(self) -> bool:
        return wake.is_watching(self.workspace)

    def meet_wake(self) -> None:
        note = self.show_wake_note()
        if not note:
            return
        if self.gate.runs_like_auto() and self.auto_wakes < wake.MAX_AUTO_WAKES:
            self.auto_wakes += 1
            self.ask(wake.message_of(note), program=True)
            return
        self.held_wakes.append(wake.message_of(note))

    def carry_on_after_wakes(self) -> None:
        started = time.monotonic()
        self.wake_failed = False
        try:
            for _ in range(wake.MAX_PRINT_WAKES):
                note = wake.wait_for_note(self.workspace, wake.PRINT_WAIT_SECONDS - (time.monotonic() - started))
                if not note:
                    break
                self.terminal.note(note, "accent")
                self.wake_failed = not self.ask(wake.message_of(note), program=True) or self.wake_failed
        except KeyboardInterrupt:
            self.terminal.note("Stopped.", "error")
        if wake.is_watching(self.workspace):
            self.terminal.note(wake.GAVE_UP.format(seconds=round(time.monotonic() - started)), "error")

    def steering_messages(self) -> list[dict]:
        note = self.show_wake_note()
        typed = self.typed_steering()
        if not note:
            return typed
        woken = wake.message_of(note)
        return [{"role": "user", "content": "\n\n".join([*(message["content"] for message in typed), woken])}]

    def typed_steering(self) -> list[dict]:
        taking = getattr(self.terminal.console, "take_queued", None)
        if taking is None:
            return []
        texts = taking(self.is_steering_text)
        try:
            corrections = self.allowed_corrections(texts)
        except KeyboardInterrupt:
            self.give_back_queued(texts)
            raise
        if not corrections:
            return []
        return [{"role": "user", "content": "\n\n".join([STEER_LEAD, *corrections])}]

    def allowed_corrections(self, texts: list[str]) -> list[str]:
        corrections = []
        for text in texts:
            allowed = self.prompt_hook(text)
            if allowed is None:
                continue
            self.tell_remote({"type": "user", "text": text})
            self.request = f"{self.request}\n{text}"
            corrections.append(allowed)
        return corrections

    def give_back_queued(self, texts: list[str]) -> None:
        giving_back = getattr(self.terminal.console, "restore_queued", None)
        if giving_back is not None:
            giving_back(texts)

    def is_steering_text(self, text: str) -> bool:
        return is_steering_text(text, self.workspace.root)

    def finished_upto(self) -> int:
        index = kept = self.turn_start + 1
        while index < len(self.messages):
            calls = self.messages[index].get("tool_calls") or []
            answered = self.messages[index + 1:index + 1 + len(calls)]
            if len(answered) < len(calls) or any(message.get("role") != "tool" for message in answered):
                break
            index = kept = index + 1 + len(calls)
        return kept

    def mark_history_boundary(self, kept_messages: list | None = None) -> None:
        journal = getattr(self.workspace, "receipts", None)
        if journal is not None:
            kept = 0 if kept_messages is None else saved_calls_in(kept_messages)
            if journal.mark_boundary(kept, saved_calls_in(self.messages)):
                self.boundaries += 1

    def abandon_turn(self, done: list[str], reason: str, keeps_request: bool = False) -> None:
        self.tell_remote({"type": "error", "text": reason})
        kept = self.finished_upto()
        if not keeps_request and not done and not self.compacted_in_turn and kept == self.turn_start + 1:
            self.mark_history_boundary(self.messages[:self.turn_start])
            del self.messages[self.turn_start:]
            self.terminal.note(f"{reason} That request was dropped from the conversation.", "error")
            return
        del self.messages[kept:]
        self.messages.append({"role": "assistant", "content": stopped_note(done)})
        self.keep_history("", f"stopped before it finished: {reason}")
        self.remember()
        if keeps_request:
            self.terminal.note(f"{reason} {KEPT_TO_SEND}")
            return
        self.terminal.note(f"{reason} What already ran is noted in the conversation.", "error")

    def kept_turns(self) -> list[Turn]:
        return [turn for turn in self.turns if turn.index < len(self.messages)
                and self.messages[turn.index].get("role") == "user"
                and self.messages[turn.index].get("content") == turn.content]

    def rewind(self, choice: str) -> None:
        turns = self.kept_turns()
        if not choice:
            self.list_turns(turns)
            return
        if not choice.isdigit() or not 1 <= int(choice) <= len(turns):
            self.terminal.note(f"No request {choice}; /rewind lists them.", "error")
            return
        number = int(choice)
        turn = turns[number - 1]
        self.files_back_to(turn.checkpoints)
        claims.forget_after(self.workspace, turn.steps)
        checks.forget_checks(self.workspace, turn.checks)
        self.mark_history_boundary(self.messages[:turn.index])
        del self.messages[turn.index:]
        self.scoped_from(self.messages)
        self.touched = self.paths_in_steps()
        self.turns = turns[:number - 1]
        self.remember()
        self.terminal.note(f"Went back to before request {number}. You asked: {turn.text}", "green")

    def list_turns(self, turns: list[Turn]) -> None:
        if not turns:
            self.terminal.note("No requests to go back to since ArtyCode started (or since /clear or a summary).")
            return
        for number, turn in enumerate(turns, 1):
            first_line = turn.text.strip().splitlines()[0] if turn.text.strip() else ""
            undone = len(self.workspace.checkpoints) - turn.checkpoints
            self.terminal.note(f"{number}. {first_line[:MAX_TURN_CHARS]}{changes_after(undone)}")
        self.terminal.note("Go back to before one with /rewind <number>.")

    def files_back_to(self, checkpoints: int) -> None:
        while len(self.workspace.checkpoints) > checkpoints:
            outcome = self.workspace.undo_last()
            undone = outcome.startswith("Undid")
            self.terminal.note(outcome if undone else f"{outcome} Stopped putting files back there.",
                               "green" if undone else "error")
            if not undone:
                break
        self.workspace.undone = []

    def start_hook(self, source: str) -> None:
        outcome = self.extras.hook("SessionStart", {"source": source}, source)
        for problem in outcome.problems:
            self.terminal.note(f"hook: {problem}", "error")
        if outcome.blocked and outcome.feedback:
            self.terminal.note(f"SessionStart hook: {outcome.feedback}", "error")
        if outcome.context:
            self.messages.append({"role": "user", "content": f"{START_CONTEXT_LEAD}\n{outcome.context}"})
            self.messages.append({"role": "assistant", "content": NOTE_ACK})

    def clear(self) -> None:
        self.mark_history_boundary()
        self.messages = self.fresh()
        self.goal, self.handoff_floor, self.declined_told = "", None, False
        self.cleared_changes = list(self.workspace.checkpoints)
        self.forget_wakes()
        self.workspace.evicted, self.originals = {}, {}
        self.turns = []
        self.touched = set()
        claims.forget(self.workspace)
        checks.forget_checks(self.workspace)
        self.forget_scoped()
        self.workspace.plan = None
        self.start_hook(CLEAR)
        self.terminal.note("Fresh conversation.")

    def compact_instructions(self, trigger: str) -> str | None:
        outcome = self.extras.hook("PreCompact", {"trigger": trigger, "custom_instructions": ""}, trigger)
        for problem in outcome.problems:
            self.terminal.note(f"hook: {problem}", "error")
        if outcome.blocked:
            self.terminal.note(f"A PreCompact hook stopped the summary: {outcome.feedback or 'no reason given'}",
                               "error")
            return None
        return outcome.context

    def summary_of(self, messages: list[dict], instructions: str = "", facts: handoff.Facts | None = None) -> str:
        asked = f"{SUMMARY_REQUEST}\n\n{instructions}" if instructions else SUMMARY_REQUEST
        recorded = [{"role": "user", "content": handoff.facts_message(facts)}] if facts else []
        request = self.fitted_for_summary(messages) + recorded + [{"role": "user", "content": asked}]
        offered = self.offered()
        summary = (self.client.reply(request, tools=offered, on_text=lambda text: None).get("content") or "").strip()
        if not summary:
            raise providers.ProviderError(NO_SUMMARY)
        return summary

    def fitted_for_summary(self, messages: list[dict]) -> list[dict]:
        fitted = list(messages)
        for index, message in enumerate(messages):
            if not self.is_too_long(fitted):
                break
            fitted[index] = shortened(message)
        return fitted

    def changed_files(self, messages: list[dict]) -> list[str]:
        cleared = {tools.change_key(kept) for kept in self.cleared_changes}
        stale = [key[0] for key in self.workspace.evicted if key not in cleared]
        live = [kept.path for kept in self.workspace.checkpoints if kept not in self.cleared_changes]
        return list(dict.fromkeys(self.workspace.shown(path) for path in [*stale, *live]
                                  if not rules.is_record_path(self.workspace, path)))

    def goal_of(self, messages: list[dict]) -> str:
        if self.goal:
            return self.goal
        for message in messages:
            content = message.get("content")
            if message.get("role") == "user" and isinstance(content, str) and not content.startswith(PROGRAM_LEADS):
                return wake.user_text(content)
        return self.request

    def handoff_note(self, messages: list[dict], instructions: str, room: int) -> str:
        facts = handoff.facts_from(messages, self.changed_files(messages))
        try:
            return handoff.note_with_facts(self.summary_of(messages, instructions, facts), facts, room)
        except providers.ERRORS as error:
            self.terminal.note(f"{error} {handoff.MECHANICAL_NOTICE}", "error")
            return handoff.mechanical_note(self.goal_of(messages), facts, room)

    def archive(self, messages: list[dict]) -> tuple[Path | None, str]:
        if self.transcripts is None:
            return None, handoff.NO_STORE
        try:
            return self.transcripts.save([self.original_of(message) for message in messages]), ""
        except OSError as error:
            return None, str(error)

    def pinned_in(self, dropped: list[dict]) -> list[dict]:
        pinned = []
        for index, message in enumerate(dropped):
            starts_session = message.get("role") == "user" and str(message.get("content") or "").startswith(
                START_CONTEXT_LEAD)
            if starts_session or is_scoped_message(message):
                pinned.append(message)
            if starts_session and index + 1 < len(dropped) and dropped[index + 1].get("content") == NOTE_ACK:
                pinned.append(dropped[index + 1])
        return pinned

    def install_handoff(self, messages: list[dict], lead: str, acknowledged: bool) -> int:
        before = context.estimated_tokens(messages, self.client)
        saved, why_not = self.archive(messages)
        self.originals = {}
        pointer = handoff.TRANSCRIPT_POINTER if saved else ""
        head = {"role": "user", "content": f"{lead}\n\n{pointer}" if pointer else lead}
        ack = {"role": "assistant", "content": SUMMARY_ACK}
        limit = self.compact_limit()
        used = context.estimated_tokens(self.fresh() + self.pinned_in(messages) + [head, ack], self.client)
        start = handoff.tail_start(messages, handoff.tail_budget(limit, used), self.client)
        tail = messages[start:]
        opening = self.fresh() + self.pinned_in(messages[:start])
        rebuilt = opening + [head]
        if tail and tail[0].get("role") == "user" or not tail and acknowledged:
            rebuilt.append(ack)
        self.mark_history_boundary(tail)
        messages[:] = rebuilt + tail
        self.scoped_from(messages)
        self.turns = []
        if saved:
            self.situational.add(handoff.TRANSCRIPT_TOOL)
        self.handoff_floor = context.estimated_tokens(messages, self.client)
        self.remember()
        self.terminal.note(handoff.compacted_line(before - self.handoff_floor, self.handoff_floor, limit, saved,
                                                  why_not))
        return len(opening)

    def hand_off(self, messages: list[dict], instructions: str, squeezing: bool) -> int:
        limit = self.compact_limit()
        room = max(int(limit * handoff.LAND_SHARE) - self.fixed_tokens(messages) - handoff.OVERHEAD_TOKENS,
                   handoff.MIN_NOTE_TOKENS)
        cap = max(min(int(limit * handoff.NOTE_SHARE), room // 2 if squeezing else room), handoff.MIN_NOTE_TOKENS)
        note = self.handoff_note(messages, instructions, int(cap * context.CHARS_PER_TOKEN))
        self.goal = self.goal_of(messages)
        if not squeezing:
            index = self.install_handoff(messages, f"{SUMMARY_LEAD}\n{note}", acknowledged=True)
            self.tell_remote(remote.compacted_event(note, SUMMARY_LEADS, handoff.POINTER_LEAD))
            return index
        work = self.work_so_far()
        spare = max(room - context.text_tokens(note) - context.text_tokens(work), 0)
        state = tools.clipped(self.carried_state(messages), int(spare * context.CHARS_PER_TOKEN))
        parts = (COMPACTED_LEAD, f"{SUMMARY_HEADING}\n{note}", work, state)
        carry_on = "\n\n".join(part for part in parts if part)
        index = self.install_handoff(messages, carry_on, acknowledged=False)
        self.tell_remote(remote.compacted_event(carry_on, SUMMARY_LEADS, handoff.POINTER_LEAD))
        return index

    def work_so_far(self) -> str:
        parts = [f"{REQUEST_LEAD}\n{self.request}"] if self.request else []
        if self.workspace.todos:
            listed = "\n".join(f"{TODO_MARKS.get(item.get('status'), '[ ]')} {item.get('text', '')}"
                                for item in self.workspace.todos)
            parts.append(f"{CHECKLIST_LEAD}\n{listed}")
        if self.done:
            parts.append(f"{DONE_LEAD}\n" + "\n".join(f"- {step}" for step in self.done[-MAX_LISTED_DONE:]))
        return "\n\n".join(parts)

    def last_command_output(self, messages: list[dict]) -> str:
        for step in reversed(prune.steps_of(messages)):
            content = str(messages[step.index].get("content") or "")
            if step.name == "run_command" and not prune.is_stub(content) and agent.EXIT_CODE.search(content):
                tail = content[-(self.workspace.result_chars // CARRIED_OUTPUT_SHARE):]
                return f"{LAST_OUTPUT_LEAD.format(command=step.command())}\n{tail}"
        return ""

    def last_changed_file(self) -> str:
        lines = max(self.workspace.result_chars // CARRIED_FILE_SHARE // tools.AVERAGE_LINE_CHARS, 1)
        for checkpoint in reversed(self.workspace.checkpoints):
            if not checkpoint.path.is_file():
                continue
            try:
                numbered = tools.read_file(self.workspace, str(checkpoint.path), 1, lines)
            except (tools.ToolError, OSError, ValueError):
                continue
            return f"{LAST_FILE_LEAD.format(path=self.workspace.shown(checkpoint.path))}\n{numbered}"
        return ""

    def is_step_on(self, step: prune.Step, path: Path) -> bool:
        try:
            return bool(step.path()) and self.workspace.resolve(step.path()) == path
        except (tools.ToolError, OSError, ValueError):
            return False

    def has_current_view(self, messages: list[dict], path: Path) -> bool:
        lead = LAST_FILE_LEAD.format(path=self.workspace.shown(path))
        steps = prune.steps_of(messages)
        changes = [step.index for step in steps if step.name in tools.CHANGING_TOOLS and self.is_step_on(step, path)
                   and not str(messages[step.index].get("content") or "").startswith(ERROR_MARK)]
        last_change = changes[-1] if changes else -1
        for step in steps:
            content = str(messages[step.index].get("content") or "")
            if step.index <= last_change or prune.is_stub(content):
                continue
            if lead in content or (step.name == prune.READ_TOOL and self.is_step_on(step, path)):
                return True
        return False

    def keep_edited_file_in_view(self, messages: list[dict]) -> None:
        changes = self.changes_this_request()
        if not changes or not messages or messages[-1].get("role") != "tool":
            return
        if self.has_current_view(messages, changes[-1].path):
            return
        view = self.last_changed_file()
        if view:
            self.keeping_originals(messages, lambda: messages.__setitem__(
                -1, {**messages[-1], "content": f"{messages[-1].get('content') or ''}\n\n{view}"}))

    def carried_state(self, messages: list[dict]) -> str:
        output = self.last_command_output(messages)
        self.workspace.seen.clear()
        return "\n\n".join(part for part in (output, self.last_changed_file()) if part)

    def squeeze(self, messages: list[dict], overflowed: bool = False) -> None:
        limit = self.compact_limit()
        limit = prune.overflow_limit(messages, self.client, limit) if overflowed else limit
        if not prune.needs_pruning(messages, limit, self.client):
            return
        pruned = self.pruned_enough(messages, limit)
        if not pruned:
            self.keeping_originals(messages, lambda: prune.cut_newest(messages, limit, self.client))
        if pruned or context.estimated_tokens(messages, self.client) <= limit:
            self.keep_edited_file_in_view(messages)
            self.terminal.note(PRUNED_NOTE)
            self.measure_room()
            return
        if not overflowed and not self.worth_handing_off(messages):
            return
        instructions = self.compact_instructions(AUTOMATIC)
        if instructions is None:
            return
        self.turn_start = self.hand_off(messages, instructions, squeezing=True)
        self.compacted_in_turn = True

    def measure_room(self) -> None:
        if self.terminal.measure:
            self.terminal.measure()

    def compact(self, trigger: str = MANUAL) -> bool:
        instructions = self.compact_instructions(trigger)
        if instructions is None:
            return False
        self.hand_off(self.messages, instructions, squeezing=False)
        return True

    def running(self, state: str):
        return self.remote.waker.during(state) if self.remote else contextlib.nullcontext()

    def tell_remote(self, event: dict) -> None:
        if self.remote:
            self.remote.send(event)

    def tell_mode(self) -> None:
        warning = sandbox.auto_warning(self.workspace) if self.gate.mode == permissions.AUTO else ""
        self.terminal.tell_mode_entered(self.gate.mode, warning)
        if self.remote:
            self.remote.tell_mode(self.gate.mode)


def is_plain_text(text: str) -> bool:
    return bool(text.strip()) and not text.startswith(NOT_STEERING_MARKS)


def is_steering_text(text: str, root: Path | None = None) -> bool:
    return is_plain_text(text) and not names_a_path(text, root)


def names_a_path(text: str, root: Path | None) -> bool:
    if root is None:
        return False
    for match in mentions.MENTION.finditer(text):
        try:
            named = (root / match.group(1).rstrip(".,;:!?)")).resolve()
            if named.is_relative_to(root.resolve()) and named.exists():
                return True
        except (OSError, RuntimeError, ValueError):
            continue
    return False
