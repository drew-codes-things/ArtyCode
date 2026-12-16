from dataclasses import replace
from pathlib import Path

from arty_cli import (agent, brain, claims, cli, eyes, finish, lint, memory, permissions, providers, repomap, rules,
                      sandbox, sessions, settings, tools)
from arty_cli.chat_session import SESSIONS_FOLDER, Session
from arty_cli.conversation import RESUME, STARTUP

MODE_RANK = {permissions.PLAN: 0, permissions.DEFAULT: 1, permissions.AUTO_EDIT: 2, permissions.AUTO: 3,
             permissions.ALLOW_ALL: 4}
MODE_NAMES = {permissions.PLAN: "Plan", permissions.DEFAULT: "Default", permissions.AUTO_EDIT: "Auto-edit",
              permissions.AUTO: "Auto", permissions.ALLOW_ALL: "Allow all"}
MODE_DESCRIPTIONS = {permissions.PLAN: "Look and plan, change nothing",
                     permissions.DEFAULT: "Ask before every change and command",
                     permissions.AUTO_EDIT: "Make file edits without asking, ask before commands",
                     permissions.AUTO: "Never ask: commands run in the sandbox where there is one",
                     permissions.ALLOW_ALL: "Run everything, asking only before a command it can't read"}
NOT_LOGGED_IN = "ArtyCode isn't logged in to Arty yet. Run `arty-cli login` in a terminal first."


class SetupFailed(Exception):
    pass


def modes_up_to(ceiling: str) -> list[str]:
    return [mode for mode in permissions.MODES if MODE_RANK[mode] <= MODE_RANK[ceiling]]


def mode_state(current: str, ceiling: str) -> dict:
    return {"currentModeId": current,
            "availableModes": [{"id": mode, "name": MODE_NAMES[mode], "description": MODE_DESCRIPTIONS[mode]}
                               for mode in modes_up_to(ceiling)]}


class Factory:
    def __init__(self, options, load_settings=settings.load, make_client=providers.make):
        self.options = options
        self.ceiling = permissions.AUTO_EDIT if options.auto_edit else options.permission_mode
        self.load_settings = load_settings
        self.make_client = make_client
        self.store = sessions.Store(settings.config_dir() / SESSIONS_FOLDER)

    def saved_for(self, folder: Path, session_id: str | None):
        if session_id is None:
            return self.store.start(folder)
        return self.store.load(folder, session_id)

    def configured(self) -> settings.Settings:
        try:
            config = self.load_settings()
        except settings.SettingsError as error:
            raise SetupFailed(str(error)) from None
        if not config.is_ready():
            raise SetupFailed(NOT_LOGGED_IN)
        if self.options.model:
            config = replace(config, model=self.options.model)
        return config

    def chosen_model(self, client, saved) -> None:
        if saved.model and not self.options.model and brain.is_known_model(saved.model):
            client.model = saved.model
        elif not self.options.model and not settings.model_was_chosen():
            client.model = cli.brains_coding_model(client) or client.model

    def assemble(self, folder: Path, saved, terminal) -> tuple[Session, "Closer"]:
        config = self.configured()
        personal = settings.config_dir()
        workspace = tools.Workspace(folder)
        terminal.workspace = workspace
        workspace.max_command_seconds = settings.positive_number(config, "max_command_seconds") or tools.MAX_COMMAND_SECONDS
        workspace.finish_check = finish.FinishCheck(enabled=settings.is_on(config, "finish_check"))
        workspace.claim_check = claims.ClaimCheck(enabled=settings.is_on(config, "finish_check"))
        gate = permissions.Gate(workspace, terminal.ask, mode=self.ceiling)
        try:
            client = self.make_client(config)
        except providers.ERRORS as error:
            raise SetupFailed(str(error)) from None
        self.chosen_model(client, saved)
        trusted = cli.project_notes_allowed(workspace, personal, terminal)
        nested_trusted = trusted and cli.nested_notes_trusted(workspace, personal)
        approved = cli.approved_nested_notes(workspace, personal) if nested_trusted else {}
        gate.rules, problems = permissions.load_rules(personal, workspace, trusted)
        for problem in problems:
            terminal.note(problem, "error")
        choice = sandbox.chosen(personal, workspace.root, trusted, self.options.sandbox)
        workspace.sandbox = sandbox.Sandbox(workspace.root, choice, secret_paths=(personal,))
        if lint.wanted(personal, workspace.root, trusted):
            workspace.lint = lint.Checker(workspace.root, confine=workspace.sandbox.confined_program,
                                          diagnostics=lint.diagnostics_wanted(personal, workspace.root, trusted),
                                          go_vet=lint.go_vet_wanted(personal))
        if repomap.wanted(personal, workspace.root, trusted):
            workspace.repo_map = repomap.RepoMap(workspace.root, personal / cli.REPO_MAP_FOLDER)
        workspace.rules = rules.Rules(rules.chosen(personal, workspace.root, trusted, self.options.rules))
        loaded = cli.session_extras(workspace, trusted, terminal, cli.chosen_search(client, config, terminal),
                                    eyes.Eyes(workspace, client))
        gate.instead = terminal.instead
        gate.notice = lambda text: terminal.note(text, "error")
        gate.review = terminal.review_plan
        terminal.can_leave_plan = MODE_RANK[self.ceiling] > MODE_RANK[permissions.PLAN]
        terminal.sent_mode = gate.mode
        session = Session(client, workspace, gate, terminal, saved, project_trusted=trusted, extras=loaded,
                          approved_notes=approved,
                          search_was_cut=not memory.scan_nested_notes(workspace.root).complete)
        if workspace.repo_map and workspace.repo_map.problem:
            terminal.note(workspace.repo_map.problem, "error")
        cli.tell_sandbox_state(workspace, terminal)
        warning = sandbox.auto_warning(workspace) if gate.mode == permissions.AUTO else ""
        terminal.tell_mode_entered(gate.mode, warning)
        session.start_hook(RESUME if saved.messages else STARTUP)
        return session, Closer(session, loaded, terminal)


class Closer:
    def __init__(self, session, loaded, terminal):
        self.session = session
        self.loaded = loaded
        self.terminal = terminal

    def close(self) -> None:
        workspace = self.session.workspace
        workspace.watch_wording = agent.watch_wording(self.session.gate)
        workspace.stop_jobs()
        for problem in self.loaded.close():
            self.terminal.note(problem, "error")
