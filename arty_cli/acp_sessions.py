from dataclasses import replace
from pathlib import Path

from arty_cli import (agent, auto_watch, brain, claims, cli, finish, memory, permissions, providers, sandbox, sessions,
                      settings, tools)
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
NOT_LOGGED_IN = "ArtyCode isn't logged in yet. Run `arty-cli login` in a terminal first."


class SetupFailed(Exception):
    pass


class RulesRefused(Exception):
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

    def session_rules(self, workspace) -> list[tuple[str, str]]:
        try:
            return permissions.session_rules(self.options.session_rules, workspace.root)
        except settings.SettingsError as error:
            raise RulesRefused(str(error)) from None

    def chosen_model(self, client, saved) -> None:
        if saved.model and not self.options.model and brain.is_known_model(saved.model):
            client.model = saved.model
        elif not self.options.model and not settings.model_was_chosen():
            client.model = cli.brains_coding_model(client) or client.model

    def assemble(self, folder: Path, saved, terminal, editor_servers=()) -> tuple[Session, "Closer"]:
        workspace = tools.Workspace(folder)
        session_rules = self.session_rules(workspace)
        config = self.configured()
        personal = settings.config_dir()
        terminal.workspace = workspace
        workspace.max_command_seconds = settings.positive_number(config, "max_command_seconds") or tools.MAX_COMMAND_SECONDS
        workspace.finish_check = finish.FinishCheck(enabled=settings.is_on(config, "finish_check"))
        workspace.claim_check = claims.ClaimCheck(enabled=settings.is_on(config, "finish_check"))
        workspace.auto_revert = settings.is_on(config, "auto_revert")
        gate = permissions.Gate(workspace, terminal.ask, mode=self.ceiling)
        try:
            client = self.make_client(config)
        except providers.ERRORS as error:
            raise SetupFailed(str(error)) from None
        self.chosen_model(client, saved)
        trusted = cli.project_notes_allowed(workspace, personal, terminal)
        nested_trusted = trusted and cli.nested_notes_trusted(workspace, personal)
        approved = cli.approved_nested_notes(workspace, personal) if nested_trusted else {}
        loaded = cli.equipped(workspace, gate, client, config, terminal, trusted, self.options,
                              {server.name for server in editor_servers})
        for word, rule in session_rules:
            gate.rules.add(word, rule, permissions.SESSION_RULES)
        closer = Closer(workspace, gate, loaded, terminal)
        try:
            start_editor_servers(loaded.hub, editor_servers, terminal)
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
        except BaseException:
            closer.close()
            raise
        return session, closer


def start_editor_servers(hub, wanted, terminal) -> None:
    for problem in hub.start(list(wanted)):
        terminal.note(problem, "error")


def put_back(_question: str) -> bool:
    return False


class Closer:
    def __init__(self, workspace, gate, loaded, terminal):
        self.workspace = workspace
        self.gate = gate
        self.loaded = loaded
        self.terminal = terminal

    def close(self) -> None:
        self.workspace.watch_wording = agent.watch_wording(self.gate)
        try:
            self.workspace.stop_jobs()
            agent.settle_watch(self.workspace, put_back, self.terminal,
                               wording=self.workspace.watch_wording or auto_watch.ASKING)
        finally:
            for problem in self.loaded.close():
                self.terminal.note(problem, "error")
