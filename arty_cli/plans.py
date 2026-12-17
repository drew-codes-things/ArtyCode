import os
import re
import secrets
import stat
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from arty_cli import capabilities, context, contract, file_lock, providers, settings, tools

PLANS_FOLDER = "plans"
PLAN, BUILD = "plan", "build"
PROGRESS_TOOL = "plan_progress"
PLANNED, BUILDING, BUILT = "planned", "building", "built"
STAMP_FORMAT = "%Y%m%d-%H%M%S-%f"
SAVED_FORMAT = "%Y-%m-%d %H:%M"
PRIVATE_FOLDER_MODE = 0o700
MAX_STEPS = 40
MAX_PLAN_FILE_BYTES = 1_000_000
MAX_STEP_CHARS = 200
MAX_SEND_BACKS = 2
MAX_LISTED_FILES = 12
WORKING_ROOM_TOKENS = 2_048
TITLE_CHARS = 100
REQUEST_HEADING, FILES_HEADING, PLAN_HEADING, STEPS_HEADING = "## Request", "## Files", "## Plan", "## Steps"
HEADINGS = (REQUEST_HEADING, FILES_HEADING, PLAN_HEADING, STEPS_HEADING)
ESCAPE = "\\"
STATUS_KEY, SAVED_KEY, PLAN_MODEL_KEY, BUILD_MODEL_KEY = "Status", "Saved", "Plan model", "Build model"
HEADER_LINE = re.compile(r"^([A-Za-z ]+): (.*)$")
NUMBERED_STEP = re.compile(r"^ {0,1}\d+[.)]\s+(?:\[[ xX]\]\s+)?(.*\S)\s*$")
BULLET_STEP = re.compile(r"^ {0,1}[-*]\s+(?:\[[ xX]\]\s+)?(.*\S)\s*$")
CHECKLIST_LINE = re.compile(r"^- \[( |x|X)\] (?:\d+\. )?(.*)$")
USAGE = ("Use /plan to switch plan mode, /plan save to keep the last plan, /plan build [id] to build a saved plan in "
         "a fresh conversation, /plan list, /plan models, or /plan model|build-model <name|off> for this session.")
PLAN_FILE_REFUSAL = ("The plan file is kept by ArtyCode and can't be changed with the file tools. Tick a step with "
                     "plan_progress; the user edits the file themselves.")
NO_PLAN_BEING_BUILT = "Error: there is no plan being built in this conversation."
STEP_NEEDED = "Error: say which step to tick, as a whole number in step."
STEP_DIGITS = re.compile(r"-?[0-9]{1,9}")
LOCK_SUFFIX = ".lock"
STEP_NOT_A_NUMBER = "Error: step should be a whole number, not {value!r}."
NO_SUCH_STEP = "There is no step {number} in this plan (it has {total})."
ALREADY_TICKED = "Step {number} is already ticked."
TICKED = "Ticked step {number}: {text} ({done} of {total} done)."
PLAN_FILE_UNREADABLE = "The plan file {path} can't be read, so its checklist can't be kept ({error})."
PLAN_FILE_MISSING = "it is gone or has lost its headings"
SHOWN_UNREADABLE = "The plan file can't be read; not checking the plan steps."
SEND_BACK = ("The saved plan still has steps that are not ticked off:\n{listed}\nFinish them and tick each with "
             "plan_progress, or, if you are not doing them, say so in your report with Outcome: PARTIAL and why.")
SHOWN_SEND_BACK = "{count} plan step{plural} not ticked off yet; asking for them."
STATEMENT = "Not done: {done} of {total} plan steps ticked off. Not ticked: {listed}."
UNFINISHED = "unfinished ({done} of {total} steps ticked)"
NO_TOOLS_PROBLEM = "{model} can't use tools, and the {phase} phase needs them."
TOO_SMALL_PROBLEM = ("{model} reads {window:,} tokens at once, too few for the {phase} phase (the plan hand-off is about "
                     "{needed:,} and it needs room to work).")
UNCHECKABLE_PROBLEM = "Couldn't check {model} for the {phase} phase: {error}"
HANDOFF_LEAD = ("You are building from a saved plan, in a fresh conversation. The conversation that made the plan is "
                "not shown to you; everything you need is below. Work through the steps in order. When a step is "
                "done, call plan_progress with its number: ArtyCode keeps the checklist, so don't edit the plan file. "
                "Then check the work the way the plan says and report what you changed.")
PROGRESS_DEFINITION = tools.function(
    PROGRESS_TOOL,
    "Tick off one step of the saved plan you are building once it is done. Give the step's number from the plan's "
    "checklist. ArtyCode keeps the checklist file; never edit it yourself.",
    {"step": tools.NUMBER}, ["step"])


class Step(NamedTuple):
    text: str
    done: bool


@dataclass
class Plan:
    id: str
    path: Path
    request: str
    files: tuple[str, ...]
    body: str
    steps: tuple[Step, ...]
    status: str = PLANNED
    plan_model: str = ""
    build_model: str = ""
    checking: bool = field(default=False, compare=False, repr=False)
    send_backs: int = field(default=0, compare=False, repr=False)

    def refresh(self) -> bool:
        found = read_plan(self.path)
        if found is None:
            return False
        self.request, self.files, self.body, self.steps = found.request, found.files, found.body, found.steps
        self.status, self.plan_model, self.build_model = found.status, found.plan_model, found.build_model
        return True

    def ticked_count(self) -> int:
        return sum(step.done for step in self.steps)

    def unticked(self) -> list[tuple[int, Step]]:
        return [(number, step) for number, step in enumerate(self.steps, 1) if not step.done]

    def unreadable(self, error) -> str:
        return PLAN_FILE_UNREADABLE.format(path=self.path, error=error)

    def lock(self):
        private_folder(self.path.parent)
        return file_lock.held(self.path.with_name(f"{self.path.name}{LOCK_SUFFIX}"))

    def tick(self, number: int) -> str:
        try:
            with self.lock():
                return self.tick_locked(number)
        except (OSError, ValueError) as error:
            return self.unreadable(error)

    def tick_locked(self, number: int) -> str:
        if not self.refresh():
            raise ValueError("it has no readable request, plan and steps")
        if not 1 <= number <= len(self.steps):
            return NO_SUCH_STEP.format(number=number, total=len(self.steps))
        if self.steps[number - 1].done:
            return ALREADY_TICKED.format(number=number)
        lines = self.path.read_text(encoding="utf-8").splitlines()
        at = [index for index, line in enumerate(lines) if CHECKLIST_LINE.match(line)][-len(self.steps):][number - 1]
        lines[at] = lines[at].replace("- [ ]", "- [x]", 1)
        write_private_text(self.path, "\n".join(lines) + "\n")
        self.refresh()
        if not self.unticked() and self.status != BUILT:
            self.set_header_locked(STATUS_KEY, BUILT)
        return TICKED.format(number=number, text=self.steps[number - 1].text, done=self.ticked_count(),
                             total=len(self.steps))

    def set_header(self, key: str, value: str) -> str:
        try:
            with self.lock():
                self.set_header_locked(key, value)
        except (OSError, ValueError) as error:
            return self.unreadable(error)
        return ""

    def set_header_locked(self, key: str, value: str) -> None:
        lines = self.path.read_text(encoding="utf-8").splitlines()
        first = lines.index(REQUEST_HEADING)
        header = lines[:first]
        wanted = f"{key}: {value}"
        at = next((index for index, line in enumerate(header) if line.startswith(f"{key}: ")), None)
        if at is not None:
            header[at] = wanted
        else:
            last = max((index for index, line in enumerate(header) if HEADER_LINE.match(line)), default=None)
            title = 1 if header and header[0].startswith("# ") else 0
            header.insert(title if last is None else last + 1, wanted)
            if last is None:
                header.insert(title + 1, "")
        write_private_text(self.path, "\n".join(header + lines[first:]) + "\n")
        self.refresh()


@dataclass(frozen=True)
class PhaseModels:
    plan: str = ""
    build: str = ""

    def with_phase(self, phase: str, model: str) -> "PhaseModels":
        return replace(self, **{phase: model})

    def for_phase(self, phase: str) -> str:
        return getattr(self, phase)


def write_private_text(target: Path, text: str) -> None:
    temporary = target.parent / f".{target.name}.{secrets.token_hex(8)}.tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, settings.PRIVATE_FILE_MODE)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        settings.replaced(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def escaped(text: str) -> str:
    return "\n".join(f"{ESCAPE}{line}" if line.rstrip() in HEADINGS else line for line in text.splitlines())


def unescaped(text: str) -> str:
    return "\n".join(line[1:] if line.startswith(ESCAPE) and line[1:].rstrip() in HEADINGS else line
                     for line in text.splitlines())


def steps_in(body: str) -> list[str]:
    lines = body.splitlines()
    for pattern in (NUMBERED_STEP, BULLET_STEP):
        found = [match.group(1) for match in (pattern.match(line) for line in lines) if match]
        if found:
            return [tools.clipped(" ".join(text.split()), MAX_STEP_CHARS) for text in found[:MAX_STEPS]]
    return []


def is_plain_name(name: str) -> bool:
    return bool(name.strip()) and name.isprintable()


def rendered(plan_id: str, request: str, files, body: str, plan_model: str, saved: datetime) -> str:
    header = [f"# Plan {plan_id}", "", f"{STATUS_KEY}: {PLANNED}", f"{SAVED_KEY}: {saved.strftime(SAVED_FORMAT)}"]
    if plan_model:
        header.append(f"{PLAN_MODEL_KEY}: {plan_model}")
    checklist = [f"- [ ] {number}. {text}" for number, text in enumerate(steps_in(body), 1)]
    listed = [f"- {name}" for name in files if is_plain_name(name)]
    sections = [*header, "", REQUEST_HEADING, escaped(request.strip()), "", FILES_HEADING, *listed, "",
                PLAN_HEADING, escaped(body.strip()), "", STEPS_HEADING, *checklist]
    return "\n".join(sections) + "\n"


def section_between(lines: list[str], start: int, end: int) -> str:
    return unescaped("\n".join(lines[start + 1:end]).strip())


def is_readable_plan_file(path: Path) -> bool:
    try:
        found = path.stat()
    except OSError:
        return False
    return stat.S_ISREG(found.st_mode) and found.st_size <= MAX_PLAN_FILE_BYTES


def read_plan(path: Path) -> Plan | None:
    if not is_readable_plan_file(path):
        return None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        request = lines.index(REQUEST_HEADING)
        files = lines.index(FILES_HEADING, request + 1)
        body = lines.index(PLAN_HEADING, files + 1)
    except (OSError, ValueError):
        return None
    steps = max((index for index, line in enumerate(lines) if line.rstrip() == STEPS_HEADING), default=-1)
    if steps <= body:
        return None
    header = {match.group(1): match.group(2) for match in (HEADER_LINE.match(line) for line in lines[:request]) if match}
    listed = tuple(line[2:].strip() for line in lines[files + 1:body] if line.startswith("- ") and line[2:].strip())
    found = [CHECKLIST_LINE.match(line) for line in lines[steps + 1:]]
    checklist = tuple(Step(match.group(2).strip(), match.group(1) in "xX") for match in found if match)
    return Plan(path.stem, path, section_between(lines, request, files), listed, section_between(lines, body, steps),
                checklist, header.get(STATUS_KEY, PLANNED), header.get(PLAN_MODEL_KEY, ""),
                header.get(BUILD_MODEL_KEY, ""))


def plans_root(environ=os.environ) -> Path:
    return settings.state_dir(environ) / PLANS_FOLDER


def store_folder(root: Path, environ=os.environ) -> Path:
    return plans_root(environ) / settings.project_folder_name(root)


def private_folder(folder: Path) -> None:
    created = [each for each in (folder.parent, folder) if not each.exists()]
    folder.mkdir(mode=PRIVATE_FOLDER_MODE, parents=True, exist_ok=True)
    for each in created:
        each.chmod(PRIVATE_FOLDER_MODE)


class Store:
    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def save(self, request: str, files, body: str, plan_model: str = "") -> Plan:
        private_folder(self.folder)
        moment = datetime.now()
        while (self.folder / f"{moment.strftime(STAMP_FORMAT)}.md").exists():
            moment = moment.replace(microsecond=(moment.microsecond + 1) % 1_000_000)
        plan_id = moment.strftime(STAMP_FORMAT)
        path = self.folder / f"{plan_id}.md"
        write_private_text(path, rendered(plan_id, request, files, body, plan_model, moment))
        return read_plan(path)

    def load(self, plan_id: str) -> Plan | None:
        if not plan_id or Path(plan_id).name != plan_id:
            return None
        return read_plan(self.folder / f"{plan_id}.md")

    def listed(self) -> list[Plan]:
        if not self.folder.is_dir():
            return []
        found = (read_plan(path) for path in sorted(self.folder.glob("*.md"), reverse=True))
        return [plan for plan in found if plan is not None]

    def latest(self) -> Plan | None:
        listed = self.listed()
        return listed[0] if listed else None


def one_line(text: str, limit: int = TITLE_CHARS) -> str:
    return tools.clipped(" ".join(text.split()), limit)


def handoff_message(plan: Plan) -> str:
    files = "\n".join(f"- {name}" for name in plan.files[:MAX_LISTED_FILES])
    steps = "\n".join(f"{number}. [{'x' if step.done else ' '}] {step.text}" for number, step in enumerate(plan.steps, 1))
    parts = [handoff_label(plan), HANDOFF_LEAD, f"Original request:\n{plan.request}",
             f"Plan file: {plan.path}"]
    if files:
        parts.append(f"Files the planning looked at:\n{files}")
    parts.append(f"Plan:\n{plan.body}")
    if steps:
        parts.append(f"Steps (tick each with {PROGRESS_TOOL} when it is done):\n{steps}")
    return "\n\n".join(parts)


def handoff_label(plan: Plan) -> str:
    return f"Build from saved plan: {one_line(plan.request)}"


def tools_are_refused(client) -> bool:
    asking = getattr(client, "facts_for_current", None)
    facts = asking() if callable(asking) else None
    refused = getattr(client, "tools_refused", None)
    return bool(isinstance(facts, capabilities.ModelFacts) and facts.tools is False) or bool(
        callable(refused) and refused())


def model_problem(client, model: str, phase: str, needed_tokens: int) -> str:
    before = client.model
    client.model = model
    try:
        if tools_are_refused(client):
            return NO_TOOLS_PROBLEM.format(model=model, phase=phase)
        window = context.reported_number(client, "context_tokens")
    except providers.ERRORS as error:
        return UNCHECKABLE_PROBLEM.format(model=model, phase=phase, error=error)
    finally:
        client.model = before
    if window is not None and window < needed_tokens + WORKING_ROOM_TOKENS:
        return TOO_SMALL_PROBLEM.format(model=model, window=window, phase=phase, needed=needed_tokens)
    return ""


def plan_of(workspace) -> Plan | None:
    return getattr(workspace, "plan", None)


def definitions_for(workspace, planning: bool = False) -> list[dict]:
    plan = plan_of(workspace)
    offered = plan is not None and not planning and bool(plan.unticked())
    return [PROGRESS_DEFINITION] if offered else []


def record_progress(workspace, arguments: dict) -> str:
    plan = plan_of(workspace)
    if plan is None:
        return NO_PLAN_BEING_BUILT
    given = arguments.get("step")
    if given is None or given == "":
        return STEP_NEEDED
    if isinstance(given, bool) or not STEP_DIGITS.fullmatch(str(given).strip()):
        return STEP_NOT_A_NUMBER.format(value=str(given)[:20])
    return plan.tick(int(str(given).strip()))


def is_plan_file(workspace, arguments: dict) -> bool:
    given = arguments.get("path")
    if not given:
        return False
    try:
        place = workspace.resolve(str(given))
    except (tools.ToolError, OSError, ValueError):
        return False
    return place.is_relative_to(plans_root().resolve())


def begin_building(workspace) -> str:
    plan = plan_of(workspace)
    plan.checking, plan.send_backs = True, 0
    return plan.set_header(STATUS_KEY, BUILDING)


def start_request(workspace) -> None:
    plan = plan_of(workspace)
    if plan is not None:
        plan.send_backs = 0


def is_being_checked(workspace, planning: bool) -> bool:
    plan = plan_of(workspace)
    return plan is not None and plan.checking and not planning


def listed_steps(unticked: list[tuple[int, Step]]) -> str:
    return "\n".join(f"{number}. {step.text}" for number, step in unticked)


def show(screen, line: str) -> None:
    shown = getattr(screen, "show_activity", None)
    if shown is not None:
        shown(line)


def sent_back(workspace, planning: bool, messages: list[dict], answer: str, screen=None) -> bool:
    if not is_being_checked(workspace, planning):
        return False
    plan = plan_of(workspace)
    if not plan.refresh():
        show(screen, SHOWN_UNREADABLE)
        return False
    unticked = plan.unticked()
    if not unticked or contract.reports_honestly(answer) or plan.send_backs >= MAX_SEND_BACKS:
        return False
    plan.send_backs += 1
    show(screen, SHOWN_SEND_BACK.format(count=len(unticked), plural="" if len(unticked) == 1 else "s"))
    messages.append({"role": "user", "content": SEND_BACK.format(listed=listed_steps(unticked))})
    return True


def statement(workspace, planning: bool, answer: str) -> str:
    if not is_being_checked(workspace, planning):
        return ""
    plan = plan_of(workspace)
    plan.checking = False
    if not plan.refresh():
        return plan.unreadable(PLAN_FILE_MISSING)
    unticked = plan.unticked()
    if not unticked:
        return plan.set_header(STATUS_KEY, BUILT)
    done, total = plan.ticked_count(), len(plan.steps)
    problem = plan.set_header(STATUS_KEY, UNFINISHED.format(done=done, total=total))
    spoken = "" if contract.reports_honestly(answer) else STATEMENT.format(
        done=done, total=total, listed=", ".join(str(number) for number, _step in unticked))
    return "\n".join(part for part in (problem, spoken) if part)


def summary(workspace) -> dict | None:
    plan = plan_of(workspace)
    if plan is None:
        return None
    plan.refresh()
    return summary_of(plan)


def summary_of(plan: Plan) -> dict:
    return {"id": plan.id, "path": str(plan.path), "steps_done": plan.ticked_count(), "steps_total": len(plan.steps),
            "status": plan.status}
