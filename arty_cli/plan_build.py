from dataclasses import dataclass

from arty_cli import context, permissions, plans

SAVED_NOTE = "Saved the plan to {path}. Edit it if you like; /plan build {id} builds it in a fresh conversation."
KEPT_NOTE = "The plan is saved at {path}; /plan build {id} builds it once the model is sorted out."
PLANNING_WITH = "Planning with {model}."
BUILDING_WITH = "Building with {model}."
BACK_ON = "Back on {model}."
PLAN_REFUSED = "{problem} Planning with {model} instead."
BUILD_REFUSED = "{problem} The plan stays saved at {path}; pick another model with /plan build-model, then /plan build {id}."
NO_PLAN_YET = "No plan has been presented in this conversation yet."
NO_SAVED_PLAN = "No saved plan in this project; /plan save keeps the last one presented."
NO_SUCH_PLAN = "No plan {wanted} in this project; /plan list shows them."
NO_SAVED_PLANS = "No saved plans in this project."
FOLDER_LINE = "Plans are kept in {folder}."
MODELS_LINE = "{phase} phase model: {model}"
CURRENT_MODEL = "the current model"
NOT_SAVED = "Couldn't save the plan: {error}. /plan save tries again."
NOT_BUILDING = "Not building now; the plan stays saved."
STOPPED_BEFORE_BUILD = "Stopped before the build started. The plan is saved; /plan build {id} builds it."
NOT_PRESENTED = "The model did not present a plan, so there is nothing to build."
NEEDS_NAME = "Give a model name, or off to use the current model."
LIST_TITLE_CHARS = 60
MODEL_COMMANDS = {"model": plans.PLAN, "build-model": plans.BUILD}
OFF_WORDS = ("off", "default", "none")


@dataclass
class PhaseState:
    in_plan: bool = False
    base_model: str = ""
    applied: str = ""


def store_of(session) -> plans.Store:
    return plans.Store(plans.store_folder(session.workspace.root))


def planning_files(session) -> tuple[str, ...]:
    root = session.workspace.root
    found = sorted(path for path in session.paths_in_steps() if path.is_file() and path.is_relative_to(root))
    shown = (session.workspace.shown(path) for path in found)
    return tuple(name for name in shown if plans.is_plain_name(name))[:plans.MAX_LISTED_FILES]


def save_plan(session, body: str) -> plans.Plan:
    request = session.request or session.goal
    plan = store_of(session).save(request, planning_files(session), body, session.client.model)
    session.last_saved_plan = plan
    return plan


def recorded_model(session) -> str:
    state = session.phase
    return state.base_model if state.applied and session.client.model == state.applied else session.client.model


def settle_plan_phase(session) -> None:
    state, wanted = session.phase, session.phase_models.plan
    planning = session.gate.mode == permissions.PLAN
    if planning and wanted and not state.in_plan:
        enter_plan_phase(session, wanted)
    elif not planning and state.in_plan:
        leave_plan_phase(session)


def enter_plan_phase(session, wanted: str) -> None:
    state, client = session.phase, session.client
    state.in_plan = True
    if wanted == client.model:
        return
    problem = plans.model_problem(client, wanted, plans.PLAN, 0)
    if problem:
        session.terminal.note(PLAN_REFUSED.format(problem=problem, model=client.model), "error")
        return
    state.base_model, state.applied, client.model = client.model, wanted, wanted
    session.terminal.note(PLANNING_WITH.format(model=wanted))


def leave_plan_phase(session) -> None:
    state, client = session.phase, session.client
    if state.applied and client.model == state.applied:
        client.model = state.base_model
        session.terminal.note(BACK_ON.format(model=client.model))
    session.phase = PhaseState()


def phase_problem(session) -> str:
    for phase in (plans.PLAN, plans.BUILD):
        model = session.phase_models.for_phase(phase)
        problem = plans.model_problem(session.client, model, phase, 0) if model else ""
        if problem:
            return problem
    return ""


def choose_build_model(session, plan: plans.Plan, message: str) -> str | None:
    wanted = session.phase_models.build or (
        session.phase.base_model if session.phase.applied == session.client.model else session.client.model)
    problem = plans.model_problem(session.client, wanted, plans.BUILD, context.text_tokens(message))
    if problem:
        session.terminal.note(BUILD_REFUSED.format(problem=problem, path=plan.path, id=plan.id), "error")
        return None
    return wanted


def build_from(session, plan: plans.Plan, mode: str) -> bool:
    if not plan.refresh():
        session.terminal.note(plan.unreadable(plans.PLAN_FILE_MISSING), "error")
        return False
    message = plans.handoff_message(plan)
    model = choose_build_model(session, plan, message)
    if model is None:
        return False
    session.phase = PhaseState()
    session.client.model = model
    session.terminal.note(BUILDING_WITH.format(model=model))
    session.start_fresh_for(plan)
    if session.workspace.plan is None:
        return False
    session.gate.mode = mode if mode != permissions.PLAN else permissions.DEFAULT
    problems = (session.workspace.plan.set_header(plans.BUILD_MODEL_KEY, model),
                plans.begin_building(session.workspace))
    for problem in filter(None, problems):
        session.terminal.note(problem, "error")
    session.tell_mode()
    session.ask(message, program=True, label=plans.handoff_label(plan))
    return True


def saved_or_noted(session, body: str) -> plans.Plan | None:
    try:
        return save_plan(session, body)
    except OSError as error:
        session.terminal.note(NOT_SAVED.format(error=error), "error")
        return None


def build_pending(session) -> None:
    pending, session.gate.build_plan = session.gate.build_plan, None
    if pending is None:
        return
    body, mode = pending
    plan = saved_or_noted(session, body)
    if plan is None:
        return
    session.terminal.note(SAVED_NOTE.format(path=plan.path, id=plan.id), "green")
    if not mode:
        session.terminal.note(NOT_BUILDING)
        return
    try:
        build_from(session, plan, mode)
    except KeyboardInterrupt:
        session.terminal.note(STOPPED_BEFORE_BUILD.format(id=plan.id), "error")


def keep_pending(session) -> None:
    pending, session.gate.build_plan = session.gate.build_plan, None
    if pending is None:
        return
    plan = saved_or_noted(session, pending[0])
    if plan is None:
        return
    session.terminal.note(KEPT_NOTE.format(path=plan.path, id=plan.id), "green")


class Commands:
    def __init__(self, session):
        self.session = session
        self.terminal = session.terminal

    def run(self, rest: str) -> bool:
        word, _, argument = rest.partition(" ")
        argument = argument.strip()
        if not word:
            self.session.set_mode(permissions.DEFAULT if self.session.gate.mode == permissions.PLAN
                                  else permissions.PLAN)
        elif word == "save":
            self.save()
        elif word == "build":
            self.build(argument)
        elif word == "list":
            self.list_plans()
        elif word == "models":
            self.show_models()
        elif word in MODEL_COMMANDS:
            self.set_model(MODEL_COMMANDS[word], argument)
        else:
            self.terminal.note(plans.USAGE, "error")
        return True

    def save(self) -> None:
        body = self.session.gate.last_plan
        if not body.strip():
            self.terminal.note(NO_PLAN_YET, "error")
            return
        plan = saved_or_noted(self.session, body)
        if plan is None:
            return
        self.terminal.note(SAVED_NOTE.format(path=plan.path, id=plan.id), "green")

    def build(self, wanted: str) -> None:
        store = store_of(self.session)
        plan = store.load(wanted) if wanted else store.latest()
        if plan is None:
            self.terminal.note(NO_SUCH_PLAN.format(wanted=wanted) if wanted else NO_SAVED_PLAN, "error")
            return
        build_from(self.session, plan, self.session.gate.mode)

    def list_plans(self) -> None:
        store = store_of(self.session)
        listed = store.listed()
        for plan in listed:
            title = plans.one_line(plan.request, LIST_TITLE_CHARS)
            self.terminal.note(f"{plan.id}  {plan.ticked_count()}/{len(plan.steps)}  {plan.status}  {title}", "reset")
        self.terminal.note(FOLDER_LINE.format(folder=store.folder) if listed else NO_SAVED_PLANS)

    def show_models(self) -> None:
        for phase in MODEL_COMMANDS.values():
            shown = self.session.phase_models.for_phase(phase) or CURRENT_MODEL
            self.terminal.note(MODELS_LINE.format(phase=phase.capitalize(), model=shown))

    def set_model(self, phase: str, argument: str) -> None:
        if not argument:
            self.terminal.note(NEEDS_NAME, "error")
            return
        model = "" if argument in OFF_WORDS else argument
        problem = plans.model_problem(self.session.client, model, phase, 0) if model else ""
        if problem:
            self.terminal.note(problem, "error")
            return
        self.session.phase_models = self.session.phase_models.with_phase(phase, model)
        self.show_models()
