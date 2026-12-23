import contextlib
import copy
import socket
import sys
from pathlib import Path

from arty_cli import (agent, at_once, checks, commands, context, context_slider, context_view, handoff, helpers, hooks, learned, mcp, mcp_sign_in, memory,
                      models, oauth, own_files, permissions, plan_build, providers, pullrequests, remote, replay, review, rules, sandbox, screen, sessions,
                      settings, sign_ins, skills, slider_prompt, suggest, tools, view, worktrees)
from arty_cli.at_once import HELP_COMMAND, HELP_MARK
from arty_cli.conversation import NOTE_ACK, RESUME, SUMMARY_ACK, SUMMARY_LEADS, TODO_MARKS, Conversation

SESSIONS_FOLDER = sessions.SESSIONS_FOLDER
MAX_LISTED_SESSIONS = 20
THIS_SESSION = "  (this one)"
RESUME_HINT = "Carry on with one here with /resume <id>, or start with arty-cli --resume <id>."
NOTE_LEAD = "(I added this note to the project's ARTY.md; follow it from now on:)"
UNDO_TURN = "turn"
UNDO_TURN_BACK = "turn back"
UNDO_LEAD = "(I undid your last file change with /undo:)"
REDO_LEAD = "(I put back the change I had undone with /redo:)"
SHELL_LEAD = "(I ran `"
ASIDE_LEADS = (NOTE_LEAD, UNDO_LEAD, REDO_LEAD, SHELL_LEAD, review.APPLY_LEAD, review.DISCARD_LEAD)
AUTOMATIC_WORD = "auto"
HELP_GROUPS = (
    ("Asking", {
        "@path": "attach a file (pictures too)",
        "!command": "run a shell command yourself; Arty sees the output",
        "# note": "add a note to this project's ARTY.md",
        "line \\": "carry on typing on the next line",
        "/init": "look through the project and write ARTY.md",
        "/review": "review the uncommitted changes",
        "/worktree [new|open|finish] [name]": "list git worktrees, start a task in its own one, or merge one back",
        "/pr [open|checks|comments|tasks]": "the pull request of this branch: open it, CI, review",
        "/diff, /apply, /discard": "in a sandbox copy: see its changes, bring them into your folder, or throw them away",
    }),
    ("Going back", {
        "/undo [turn|turn back]": "put back the last file change Arty made, or all of the last request's; turn back restores what ArtyCode put back by itself",
        "/redo": "make the change you just undid again",
        "/rewind [number]": "list your requests, or go back to before one and its file changes",
        "/clear": "start a fresh conversation",
        "/resume [id]": "pick an earlier conversation in this project and carry on with it",
        "/compact": "swap the older conversation for a handoff note to free up room; the whole of it is saved",
        "/transcripts <text>": "search the saved transcripts of earlier, compacted conversations in this project",
        "/replay [number|export]": "list the turns, open one to see what broke, or save them with secrets hidden",
    }),
    ("Settings", {
        "/model [number|name]": "list Arty's models, or switch to one (remembered)",
        "/mode [name]": f"how much is asked first: {', '.join(permissions.MODES)}",
        "/plan [save|build|list|models|model|build-model]": "plan mode on or off (look and plan, change nothing); save, list or build plans in a fresh conversation; pick a model per phase",
        "/status": "model, mode, project and conversation size",
        "/remote [off]": "share this chat with your phone or starfire.ai (off to stop)",
        "/rules [on|tell-only|off]": "built-in working rules: told and checked, told only, or off",
    }),
    ("Looking at the setup", {
        "/todos": "the current checklist",
        "/last": "everything the last step gave back (only a few lines are shown)",
        "/memory": "which ARTY.md and AGENTS.md notes are loaded",
        "/learned [forget <number|all>|tools]": "short facts Arty learned about this repo, forgetting them, or offering dropped tools again",
        "/context [tokens|auto]": "the model, its context limit, what fills it, and a slider to set the window by hand (or give a number, or auto)",
        "/mcp, /skills": "MCP servers and skills",
        "/mcp add [service]": "pick an online service and sign in to it in the browser",
        "/mcp login|remove <name>": "sign in to a service again, or remove it",
        "/helpers, /hooks": "your own helpers and hooks",
        "/permissions": "the permission rules in use: deny, then allow and ask in the order they apply",
    }),
    ("Keys", {
        "Shift+Tab": "next mode: default, auto-edit, auto, plan",
        "Esc": "stop the current request, keeping what finished; then type /remote or anything else straight away",
        "Ctrl-C": "clear what you typed, twice to leave (at the plain prompt it stops the request)",
        "Ctrl-D, /exit": "leave",
        "Enter while Arty works": "queue a message: Arty reads it at its next step (commands wait, those that only show something open at once)",
        "Ctrl-X": "send what is queued (and typed) now: ends the running step, letting an edit, git step or changing MCP tool finish",
        "Alt+Enter": "start another line (so does a line ending in \\)",
        "Up, Down, Ctrl-R": "earlier requests in this project, and searching them",
        "Tab, Enter": "take the highlighted /command, model or @file from the menu",
        "Ctrl-O": "everything the last step gave back, like /last",
        "PageUp, PageDown": "scroll the conversation, as the mouse wheel does (Shift+drag selects text)",
        "?, /help": "this list",
    }),
)
CUSTOM_HELP_HEADING = "Your commands"
HELP_GAP = 2
REMOTE_ON_LEAD = "Remote control is on"
REMOTE_OPEN_IN = "  Open it in the Arty app (More > Computers) or on starfire.ai's Arty CLI page."
REMOTE_RULES = "  A phone needs its Arty CLI switch on to see it. /remote off stops sharing."
REMOTE_OFF = "Remote control is off; this session is no longer shared."
REMOTE_ALREADY_ON = "Remote control is already on. /remote off stops it."
REMOTE_USAGE = "Use /remote to share this session, /remote name <new name> to rename it, or /remote off to stop."
REMOTE_NAME_USAGE = "Give the new name: /remote name <new name>."
REMOTE_NAME_NEEDS_SHARING = "Turn remote control on with /remote first, then rename it."
REMOTE_NAME = "name"
MCP_USAGE = "Use /mcp, /mcp add [service or https address] [name], /mcp login <name> or /mcp remove <name>."
LOADING_MODELS = "Loading models..."
SIGN_IN_AGAIN_CHOICES = (("y", "Yes, open the sign-in page"), ("n", "Not now"))
SIGN_IN_TROUBLE = (mcp_sign_in.SignInStopped, sign_ins.SignInError, oauth.OAuthError, mcp.McpError, OSError)


class Session(Conversation):
    moving_to = None

    def run_shell(self, command: str) -> None:
        with self.terminal.stoppable(), self.finishing_first(command):
            output = tools.run("run_command", {"command": command}, self.workspace)
        self.terminal.show_output(output + "\n")
        self.messages.append({"role": "user", "content": f"{SHELL_LEAD}{command}` myself. Output:)\n{output}"})
        self.messages.append({"role": "assistant", "content": "Noted."})
        self.remember()

    def finishing_first(self, command: str):
        what = agent.command_under_way(command)
        return self.workspace.finishing(what) if what else contextlib.nullcontext()

    def add_note(self, note: str) -> None:
        try:
            path = memory.add_note(self.workspace, note)
        except own_files.Refused as error:
            self.terminal.note(f"The note wasn't added. {error}", "error")
            return
        self.messages.append({"role": "user", "content": f"{NOTE_LEAD}\n{note.strip()}"})
        self.messages.append({"role": "assistant", "content": NOTE_ACK})
        self.remember()
        self.terminal.note(f"Added to {path}", "green")

    def undo(self, scope: str = "") -> None:
        if scope == UNDO_TURN:
            self.put_back_last_request()
            return
        if scope == UNDO_TURN_BACK:
            self.restore_put_back()
            return
        outcome = self.workspace.undo_last()
        self.terminal.note(outcome, "green" if outcome.startswith("Undid") else "error")
        if outcome.startswith("Undid"):
            self.messages.append({"role": "user", "content": f"{UNDO_LEAD} {outcome}"})
            self.messages.append({"role": "assistant", "content": NOTE_ACK})
            self.remember()

    def redo(self) -> None:
        pending = self.workspace.next_redo()
        if pending is None:
            self.terminal.note(tools.NOTHING_TO_REDO, "error")
            return
        refusal = self.gate.check("write_file", {"path": str(pending.path), "content": pending.after,
                                                 "overwrite": pending.before is not None})
        if refusal:
            self.terminal.note(refusal, "error")
            return
        outcome = self.workspace.redo_last()
        self.terminal.note(outcome, "green" if outcome.startswith("Redid") else "error")
        if outcome.startswith("Redid"):
            self.messages.append({"role": "user", "content": f"{REDO_LEAD} {outcome}"})
            self.messages.append({"role": "assistant", "content": NOTE_ACK})
            self.remember()

    def show_status(self) -> None:
        self.terminal.note(f"Model: {self.client.model}")
        self.terminal.note(f"Address: {self.client.address() or 'not contacted yet'}")
        self.terminal.note(f"Mode: {self.gate.mode}", "error" if self.gate.mode in permissions.QUIET_MODES else "dim")
        self.terminal.note(f"Project: {self.workspace.root}")
        if self.gate.mode == permissions.AUTO:
            said, troubled = sandbox.auto_status_of(self.workspace)
            self.terminal.note(f"Auto: {said}", "error" if troubled else "reset")
        box = sandbox.status_of(self.workspace)
        if box:
            self.terminal.note(f"Sandbox: {box}")
        self.terminal.note(f'Remote control: on as "{self.remote_name}"' if self.remote else "Remote control: off")
        self.terminal.note(f"Conversation: {len(self.messages)} messages, about "
                           f"{context.estimated_tokens(self.messages, self.client)} tokens (summarised past "
                           f"{self.compact_limit()} of {context.window_tokens(self.client)}), saved as {self.saved.id}")

    def compact_when_asked(self) -> None:
        with self.terminal.stoppable():
            self.compact()

    def search_transcripts(self, query: str) -> None:
        if not query:
            self.terminal.note("Give some text to look for: /transcripts <text>", "error")
            return
        found = tools.run(handoff.TRANSCRIPT_TOOL, {"query": query}, self.workspace)
        for line in found.splitlines():
            self.terminal.note(line, "error" if found.startswith("Error") else "reset")

    def show_todos(self) -> None:
        if not self.workspace.todos:
            self.terminal.note("No checklist yet.")
        for item in self.workspace.todos:
            self.terminal.note(f"{TODO_MARKS.get(item.get('status'), '[ ]')} {item.get('text', '')}")

    def show_context(self) -> None:
        for line in context_view.lines(self):
            self.terminal.note(line)

    def context_command(self, rest: str) -> None:
        if not rest:
            self.show_context()
        if not rest and not self.can_slide():
            return
        try:
            self.change_window(rest)
        except context_slider.SliderError as error:
            self.terminal.note(str(error), "error")
        except (settings.SettingsError, OSError) as error:
            self.terminal.note(f"The context window couldn't be saved: {error}", "error")

    def can_slide(self) -> bool:
        return bool(self.terminal.console) or (screen.is_interactive() and sys.stdout.isatty())

    def change_window(self, rest: str) -> None:
        if rest.lower() == AUTOMATIC_WORD:
            self.apply_window(None)
        elif rest:
            self.apply_typed_window(context_slider.parse_size(rest))
        else:
            self.slide_window()

    def slide_window(self) -> None:
        if not context_slider.takes_a_chosen_window(self.client):
            raise context_slider.SliderError("This connection takes no manual context window.")
        slider = context_slider.slider_for(self.client)
        console = self.terminal.console
        saved = console.slide(slider) if console else slider_prompt.ask(slider)
        if saved and slider.value != slider.current:
            self.apply_window(slider.value)
        elif not saved:
            self.terminal.note("Context window left as it was.")

    def apply_typed_window(self, size: int) -> None:
        allowed, note = context_slider.within_reported(self.client, size)
        if note:
            self.terminal.note(note)
        self.apply_window(allowed)

    def apply_window(self, size: int | None) -> None:
        self.terminal.note(context_slider.apply_window(self.client, size))
        self.refresh_budget()

    def show_memory(self) -> None:
        files = context_view.active_rule_files(self)
        for path in files:
            self.terminal.note(f"{path} ({context_view.size_text(path)}, for {context_view.rule_scope(self, path)})")
        if not files:
            self.terminal.note(f"No notes yet. /init writes {self.workspace.root / memory.MEMORY_FILE}; "
                               f"'# note' adds one line; {self.personal / memory.MEMORY_FILE} holds notes for every project.")

    def learned_command(self, wanted: str) -> None:
        learner = learned.learner_of(self.workspace)
        if learner is None:
            self.terminal.note(learned.OFF_NOTE)
            return
        action, _, which = wanted.partition(" ")
        if action == "forget":
            self.forget_learned(learner, which.strip())
            return
        if action == "tools" and not which:
            learner.restore_tools()
            self.notice_situational_tools("")
            self.terminal.note(learned.TOOLS_BACK_NOTE)
            return
        if action:
            self.terminal.note(learned.USAGE_NOTE, "error")
            return
        stated = learner.stated_facts()
        for number, fact in enumerate(stated, 1):
            self.terminal.note(f"{number}. {fact.line()}")
        if not stated:
            self.terminal.note(learned.EMPTY_NOTE)
        dropped = sorted(learner.dropped_tools())
        if dropped:
            self.terminal.note(learned.DROPPED_NOTE.format(sessions=learned.MAX_TOOL_SESSIONS, names=", ".join(dropped)))

    def forget_learned(self, learner, which: str) -> None:
        if which != learned.FORGET_ALL and not which.isdigit():
            self.terminal.note(learned.USAGE_NOTE, "error")
            return
        everything = which == learned.FORGET_ALL
        removed = learner.forget(None if everything else int(which))
        if not removed and not everything:
            self.terminal.note(learned.NOT_FOUND_NOTE.format(which=which), "error")
            return
        if self.messages and self.messages[0].get("role") == "system":
            self.messages[0] = self.fresh()[0]
        self.terminal.note(learned.FORGOT_ALL_NOTE if everything else learned.FORGOT_ONE_NOTE)

    def resumable(self) -> list:
        listed = sessions.Store(self.personal / SESSIONS_FOLDER).listed(self.workspace.root)
        return [entry for entry in listed if entry.messages][:MAX_LISTED_SESSIONS]

    def session_line(self, entry) -> str:
        return f"{entry.id}  {entry.first_request}{THIS_SESSION if entry.id == self.saved.id else ''}"

    def resume(self, wanted: str) -> None:
        if not wanted:
            self.show_resumable()
            return
        if wanted == self.saved.id:
            self.terminal.note("That is this conversation already.")
            return
        found = sessions.Store(self.personal / SESSIONS_FOLDER).load(self.workspace.root, wanted)
        if found is None:
            self.terminal.note(f"No conversation {wanted} in this project; /resume lists them.", "error")
            return
        self.saved = found
        self.transcripts = self.workspace.transcripts = handoff.Transcripts.beside(found)
        self.goal, self.handoff_floor, self.declined_told = "", None, False
        self.messages = self.restored(found)
        self.settle_unfinished_actions()
        self.forget_wakes()
        self.turns = []
        checks.forget_checks(self.workspace)
        self.start_hook(RESUME)
        self.terminal.note(f"Carrying on with {found.id}: {found.first_request}", "green")

    def show_resumable(self) -> None:
        listed = self.resumable()
        if not listed:
            self.terminal.note("No earlier conversations in this project.")
            return
        if self.terminal.console:
            picked = self.terminal.console.choose("Carry on with which conversation?",
                                                  [(entry.id, self.session_line(entry)) for entry in listed])
            if picked:
                self.resume(picked)
            return
        for entry in listed:
            self.terminal.note(self.session_line(entry))
        self.terminal.note(RESUME_HINT)

    def replay_turns(self) -> list:
        problems = []
        if replay.is_large(self.saved.path.parent):
            self.terminal.note(replay.READING_NOTE)
        turns = replay.timeline(self.saved.path.parent, self.workspace.root, ASIDE_LEADS, problems)
        for problem in problems:
            self.terminal.note(problem, "error")
        return turns

    def replay_command(self, argument: str) -> None:
        turns = self.replay_turns()
        if not turns:
            self.terminal.note(replay.NO_TURNS)
            return
        word, _, rest = argument.partition(" ")
        if word == "export":
            self.replay_export(turns, rest.strip())
        elif not argument:
            self.show_replay_list(turns)
        elif argument.isdigit() and 1 <= int(argument) <= len(turns):
            self.show_replay_turn(turns[int(argument) - 1])
        else:
            self.terminal.note(f"No turn {argument}; /replay lists them.", "error")

    def show_replay_list(self, turns: list) -> None:
        if self.terminal.console:
            picked = self.terminal.console.choose("Replay which turn?", [(str(turn.number), replay.listed_line(turn))
                                                                         for turn in turns])
            if picked:
                self.show_replay_turn(turns[int(picked) - 1])
            return
        for turn in turns:
            self.terminal.note(replay.listed_line(turn), "error" if turn.status == replay.FAILED else "dim")
        self.terminal.note("Open one with /replay <number>; /replay export saves them with secrets hidden.")

    def show_replay_turn(self, turn) -> None:
        for line in replay.detail_lines(turn):
            self.terminal.note(line, "reset")

    def replay_target(self, file_name: str) -> Path:
        if not file_name:
            return replay.default_export_path()
        wanted = Path(file_name).expanduser()
        return wanted if wanted.is_absolute() else self.workspace.root / wanted

    def replay_export(self, turns: list, rest: str) -> None:
        number, file_name, overwrite = replay.parse_export_arguments(rest)
        chosen = turns
        if number is not None:
            if not 1 <= number <= len(turns):
                self.terminal.note(f"No turn {number}; /replay lists them.", "error")
                return
            chosen = [turns[number - 1]]
        target = self.replay_target(file_name.strip())
        created = replay.missing_folders(target)
        try:
            written = replay.export(chosen, target, overwrite)
        except replay.TargetExists:
            self.terminal.note(f"{target} already exists. To replace it, name it again with the word "
                               f"{replay.OVERWRITE_WORD} at the end.", "error")
            return
        except OSError as error:
            self.terminal.note(f"Couldn't write the replay file: {error}", "error")
            return
        if created:
            self.terminal.note(f"Created folder {created[0]} (private to you).")
        self.terminal.note(f"Wrote {len(chosen)} turn{'' if len(chosen) == 1 else 's'} to {written} "
                           "(secrets hidden; read it before you share it).", "green")

    def show_mcp(self) -> None:
        hub = self.extras.hub
        states = hub.states() if hub is not None else []
        if not states:
            self.terminal.note(f"No MCP servers. /mcp add signs in to an online one; or add them under "
                               f"\"mcpServers\" in {self.personal / mcp.SETTINGS_FILE} or {mcp.PROJECT_FILE} in a "
                               "trusted project.")
            return
        for state in states:
            self.show_mcp_state(state)
        self.offer_sign_in_again([state.name for state in states if state.status == mcp.NEEDS_SIGN_IN])

    def show_mcp_state(self, state: mcp.State) -> None:
        if state.status == mcp.CONNECTED:
            count = len(state.tools)
            self.terminal.note(f"{state.name} ({state.source}): connected with {count} tool{'' if count == 1 else 's'}")
            for exposed in state.tools:
                self.terminal.note(f"  {exposed}")
            return
        hint = f" (/mcp login {state.name})" if state.status == mcp.NEEDS_SIGN_IN else ""
        self.terminal.note(f"{state.name} ({state.source}): {state.status}{hint}", "error")
        if state.problem and state.status != mcp.NEEDS_SIGN_IN:
            self.terminal.note(f"  {view.readable(state.problem)}")

    def offer_sign_in_again(self, names: list[str]) -> None:
        if not names or self.remote or not screen.is_interactive():
            return
        prompt = self.terminal.show_choices(f"Sign in to {names[0]} again now?", SIGN_IN_AGAIN_CHOICES)
        answers = {"y": permissions.YES, "yes": permissions.YES, "n": permissions.NO, "no": permissions.NO}
        choice = self.terminal.answer(prompt, answers, f"Sign in to {names[0]} again now?")[0]
        if choice == permissions.YES:
            self.sign_in_again(names[0])

    def mcp_command(self, rest: str) -> None:
        action, _, wanted = rest.partition(" ")
        wanted = wanted.strip()
        if not action:
            self.show_mcp()
        elif action == mcp_sign_in.ADD:
            self.add_mcp_service(wanted)
        elif action == mcp_sign_in.LOGIN and wanted:
            self.sign_in_again(wanted)
        elif action == mcp_sign_in.REMOVE and wanted:
            self.remove_mcp_service(wanted)
        else:
            self.terminal.note(MCP_USAGE, "error")

    def sign_in_world(self) -> mcp_sign_in.World:
        return mcp_sign_in.World()

    def add_mcp_service(self, wanted: str) -> None:
        asked, _, name = wanted.partition(" ")
        service = mcp_sign_in.wanted_service(asked) if asked else mcp_sign_in.picked_service(self.terminal)
        if service is None:
            if asked:
                self.terminal.note(f"No service called {asked}. Pick one with /mcp add, or give an https address.",
                                   "error")
            return
        name = name.strip() or service.key
        if not mcp_sign_in.is_good_name(name):
            self.terminal.note(MCP_USAGE, "error")
            return
        self.connect_signed_in(lambda store: mcp_sign_in.added(self.terminal, self.personal, service, name, store,
                                                               self.sign_in_world()))

    def sign_in_again(self, name: str) -> None:
        self.connect_signed_in(lambda store: mcp_sign_in.signed_in_again(self.terminal, self.personal, name, store,
                                                                         self.sign_in_world()))

    def connect_signed_in(self, sign_in) -> None:
        store = sign_ins.Store(self.personal)
        try:
            config = sign_in(store)
        except SIGN_IN_TROUBLE as error:
            self.terminal.note(view.readable(f"{error} Nothing was saved."), "error")
            return
        hub = self.extras.hub
        if hub is None:
            self.terminal.note("Start a new session to use it.")
            return
        hub.sign_ins = hub.sign_ins or store
        for problem in hub.restart(config):
            self.terminal.note(view.readable(problem), "error")
        for state in hub.states():
            if state.name == config.name:
                self.show_mcp_state(state)

    def remove_mcp_service(self, name: str) -> None:
        try:
            gone = mcp_sign_in.removed(self.terminal, self.personal, name, sign_ins.Store(self.personal),
                                       self.sign_in_world().fetch)
        except SIGN_IN_TROUBLE as error:
            self.terminal.note(view.readable(str(error)), "error")
            return
        hub = self.extras.hub
        config = hub.config_of(name) if hub is not None and gone else None
        if config is not None and config.source == "yours":
            hub.drop(name)

    def show_skills(self) -> None:
        if not self.extras.skills:
            self.terminal.note(f"No skills. Add a folder with a SKILL.md under {self.personal / skills.SKILLS_FOLDER} "
                               f"or {skills.PROJECT_SKILLS} in a trusted project.")
        for skill in self.extras.skills.values():
            self.terminal.note(f"{skill.name} ({skill.source}): {skill.description}")

    def show_helpers(self) -> None:
        if not self.extras.helpers:
            self.terminal.note(f"No helpers. Add a <name>.md under {self.personal / helpers.HELPERS_FOLDER} "
                               f"or {helpers.PROJECT_HELPERS} in a trusted project.")
        for helper in self.extras.helpers.values():
            self.terminal.note(f"{helper.name} ({helper.source}): {helper.description} [{', '.join(helper.tools)}]")

    def show_hooks(self) -> None:
        listed = self.extras.hooks.listed() if self.extras.hooks else []
        if not listed:
            self.terminal.note(f"No hooks. Add them under \"hooks\" in {self.personal / hooks.SETTINGS_FILE} "
                               f"or {hooks.PROJECT_FOLDER / hooks.SETTINGS_FILE} in a trusted project.")
        for hook in listed:
            matcher = f" {hook.matcher}" if hook.matcher else ""
            self.terminal.note(f"{hook.event}{matcher}: {hook.command} ({hook.source})")

    def show_permissions(self) -> None:
        lines = permissions.rule_lines(self.gate.rules, self.gate.mode)
        if not lines:
            self.terminal.note(f"No permission rules. Add them under \"permissions\" in "
                               f"{self.personal / permissions.SETTINGS_FILE} or {permissions.PROJECT_SETTINGS} in a "
                               f"trusted project.")
        for line in lines:
            self.terminal.note(line)

    def set_mode(self, mode: str) -> None:
        if mode not in permissions.MODES:
            self.terminal.note(f"Modes: {', '.join(permissions.MODES)}", "error")
            return
        self.gate.mode = mode
        self.terminal.note(f"Mode: {mode}")
        self.tell_mode()

    def switch_remote(self, choice: str) -> None:
        if not choice:
            self.start_remote()
        elif choice == "off":
            self.stop_remote()
        elif choice.split()[0] == REMOTE_NAME:
            self.rename_remote(choice[len(REMOTE_NAME):].strip())
        else:
            self.terminal.note(REMOTE_USAGE, "error")

    def start_remote(self) -> None:
        if self.remote:
            self.terminal.note(REMOTE_ALREADY_ON)
            return
        details = {"name": socket.gethostname(), "folder": self.workspace.root.name, "model": self.client.model,
                   "mode": self.gate.mode}
        try:
            bridge = remote.connect(self.client, details, self.terminal.answer_lines())
        except remote.RelayError as error:
            self.terminal.note(f"{error}. Remote control stays off. {remote.next_step(error.status, starting=True)}",
                               "error")
            return
        except providers.ERRORS as error:
            self.terminal.note(f"{error} Remote control stays off.", "error")
            return
        if self.terminal.console:
            bridge.write_prompt = nothing_written
        self.remote = self.terminal.remote = self.terminal.events = bridge
        self.remote_name = bridge.title or details["name"]
        bridge.send_history(remote.history_events(self.messages, SUMMARY_LEADS, SUMMARY_ACK, handoff.POINTER_LEAD))
        computer = "" if self.remote_name == details["name"] else f" from {details['name']}"
        self.terminal.note(f'{REMOTE_ON_LEAD}: this chat is shared as "{self.remote_name}"{computer}.', "accent")
        self.terminal.note(REMOTE_OPEN_IN)
        self.terminal.note(REMOTE_RULES)

    def rename_remote(self, wanted: str) -> None:
        if not self.remote:
            self.terminal.note(REMOTE_NAME_NEEDS_SHARING)
            return
        if not wanted:
            self.terminal.note(REMOTE_NAME_USAGE, "error")
            return
        try:
            self.remote_name = self.remote.rename(wanted)
        except remote.RelayError as error:
            self.terminal.note(f"{error}. The name stays \"{self.remote_name}\".", "error")
            return
        self.terminal.note(f'{REMOTE_ON_LEAD}: this chat is now shared as "{self.remote_name}".', "accent")

    def stop_remote(self) -> None:
        if not self.remote:
            self.terminal.note(REMOTE_OFF)
            return
        bridge, self.remote = self.remote, None
        self.terminal.remote = self.terminal.events = None
        bridge.stop()
        self.show_remote_notices(bridge)
        self.terminal.note(REMOTE_OFF)

    def show_remote_notices(self, bridge) -> None:
        for notice in bridge.take_notices():
            self.terminal.note(notice, "error")

    def run_remote_requests(self) -> None:
        if not self.remote or self.terminal.sends_first():
            return
        self.show_remote_notices(self.remote)
        if self.remote.ended:
            self.stop_remote()
            return
        message = self.remote.next_message()
        while message:
            self.terminal.note(f"From {message.by} (remote control): {message.text}", "accent")
            self.ask(message.text)
            if not self.remote or self.terminal.sends_first():
                return
            message = self.remote.next_message()

    def custom_meanings(self, custom: dict) -> dict[str, str]:
        return {name: f"{command.template.strip().splitlines()[0][:60]} ({command.source})"
                for name, command in custom.items() if name not in commands.BUILT_IN}

    def slash_choices(self) -> dict[str, str]:
        custom = commands.find(self.workspace, self.personal, self.project_trusted)
        return suggest.slash_choices(HELP_GROUPS, self.custom_meanings(custom))

    def show_help(self, custom: dict) -> None:
        mine = self.custom_meanings(custom)
        groups = HELP_GROUPS + (((CUSTOM_HELP_HEADING, mine),) if mine else ())
        width = max(len(usage) for _heading, rows in groups for usage in rows) + HELP_GAP
        for number, (heading, rows) in enumerate(groups):
            if number:
                self.terminal.note("")
            self.terminal.note(heading, "accent")
            for usage, meaning in rows.items():
                self.terminal.note(f"  {usage:{width}}{self.terminal.paint(meaning, 'dim')}", "reset")

    def detached(self) -> "Session":
        apart = copy.copy(self)
        apart.terminal = self.terminal.detached()
        apart.messages, apart.turns = list(self.messages), list(self.turns)
        apart.workspace = copy.copy(self.workspace)
        apart.workspace.todos = list(self.workspace.todos)
        apart.workspace.left_out = dict(self.workspace.left_out)
        apart.can_slide = lambda: False
        apart.tell_left_out = lambda: None
        return apart

    def shown_lines(self, line: str) -> list[str]:
        try:
            apart = self.detached()
            apart.command(HELP_COMMAND if line == HELP_MARK else line)
        except Exception as error:
            return [f"{at_once.TROUBLE} ({type(error).__name__}: {error})."]
        return apart.terminal.out.getvalue().splitlines()

    def command(self, line: str) -> bool:
        name, _, rest = line.partition(" ")
        custom = commands.find(self.workspace, self.personal, self.project_trusted)
        self.tell_left_out()
        actions = {
            "/clear": self.clear,
            "/model": lambda: self.change_model(rest.strip()),
            "/mode": lambda: self.set_mode(rest.strip()) if rest.strip() else self.terminal.note(f"Mode: {self.gate.mode}"),
            "/status": self.show_status,
            "/todos": self.show_todos,
            "/memory": self.show_memory,
            "/learned": lambda: self.learned_command(rest.strip()),
            "/context": lambda: self.context_command(rest.strip()),
            "/compact": self.compact_when_asked,
            "/transcripts": lambda: self.search_transcripts(rest.strip()),
            "/undo": lambda: self.undo(rest.strip()),
            "/redo": self.redo,
            "/rewind": lambda: self.rewind(rest.strip()),
            "/resume": lambda: self.resume(rest.strip()),
            "/replay": lambda: self.replay_command(rest.strip()),
            "/remote": lambda: self.switch_remote(rest.strip()),
            "/rules": lambda: self.set_rules(rest.strip()),
            "/mcp": lambda: self.mcp_command(rest.strip()),
            "/skills": self.show_skills,
            "/helpers": self.show_helpers,
            "/hooks": self.show_hooks,
            "/permissions": self.show_permissions,
            "/last": self.terminal.show_last,
            "/help": lambda: self.show_help({k: v for k, v in custom.items() if k not in commands.BUILT_IN}),
        }
        if name in ("/exit", "/quit"):
            return False
        if name == "/worktree":
            return worktrees.Commands(self).run(rest.strip())
        if name == "/plan":
            return plan_build.Commands(self).run(rest.strip())
        if name == "/pr":
            return pullrequests.Commands(self).run(rest.strip())
        if name in review.COMMANDS:
            return review.Commands(self).run(name, rest.strip())
        if name in actions:
            try:
                actions[name]()
            except providers.ERRORS as error:
                self.terminal.note(str(error), "error")
        elif name in custom:
            self.ask(commands.prompt_for(custom[name], self.workspace, self.project_trusted, rest),
                     own_words=commands.own_words(custom[name], rest))
        else:
            self.terminal.note(unknown_command_note(name, self.slash_choices()), "error")
        return True

    def set_rules(self, wanted: str) -> None:
        if wanted and wanted not in rules.LEVELS:
            self.terminal.note(f"Unknown rules setting {wanted}: use {', '.join(rules.LEVELS[:-1])} or "
                               f"{rules.LEVELS[-1]}.", "error")
            return
        if wanted:
            self.workspace.rules = rules.Rules(wanted)
            if self.messages and self.messages[0].get("role") == "system":
                self.messages[0] = self.fresh()[0]
        level = rules_level(self.workspace)
        self.terminal.note(f"Rules: {level}: {rules.MEANINGS[level]}")

    def loaded_models(self) -> models.Choices:
        listed = self.listing.fresh()
        if listed is not None:
            return listed
        self.terminal.note(LOADING_MODELS, "dim")
        return self.listing.load()

    def model_choices(self) -> dict[str, str]:
        listed = self.listing.available()
        return models.menu_meanings(listed, self.client.model) if listed else {}

    def prefetch_models(self) -> None:
        self.listing.available()

    def await_models(self, seconds: float) -> None:
        self.listing.wait(seconds)

    def pick_model(self, listed: models.Choices) -> None:
        offered = [(str(number), models.picker_text(choice, self.client.model))
                   for number, choice in enumerate(listed.listed, 1)]
        note = models.unreachable_note(listed)
        asking = f"Model: {self.client.model}. Switch to which?" + (f" Not reachable: {note}." if note else "")
        current = next((str(number) for number, choice in enumerate(listed.listed, 1)
                        if choice.model == self.client.model), None)
        picked = self.terminal.console.choose(asking, offered, searchable=True, start=current)
        if picked:
            self.switch_to(listed.pick(picked))

    def show_models(self) -> None:
        listed = self.loaded_models()
        if self.terminal.console and listed.listed:
            self.pick_model(listed)
            return
        for line in listed.lines(self.client.model):
            self.terminal.note(line, "accent" if line.startswith("●") else "dim")
        if not listed.listed:
            return
        if not screen.is_interactive():
            self.terminal.note("Switch with /model <number or name>.")
            return
        answer = input("Number or name (Enter keeps the current model): ").strip()
        if answer:
            self.switch_to(self.chosen(answer, listed))

    def chosen(self, wanted: str, listed: models.Choices | None = None) -> models.Choice | None:
        if not wanted.isdigit():
            return models.Choice(wanted, "")
        listed = listed or self.listing.choices or self.loaded_models()
        picked = listed.pick(wanted)
        if picked is None:
            self.terminal.note(f"Pick a number from 1-{len(listed.listed)}; /model shows the list.", "error")
        return picked

    def change_model(self, wanted: str) -> None:
        if not wanted:
            self.show_models()
            return
        self.switch_to(self.chosen(wanted))

    def switch_to(self, choice: models.Choice | None) -> None:
        if choice is None:
            return
        self.client.model = choice.model
        settings.remember(model=choice.model)
        self.terminal.note(f"Model: {choice.model}, kept for next time.")


def unknown_command_note(name: str, choices: dict) -> str:
    guess = suggest.closest(name, choices)
    hint = f" Did you mean {guess}?" if guess else ""
    return f"Unknown command {name}.{hint} Type /help for the list."


def rules_level(workspace) -> str:
    found = rules.rules_of(workspace)
    return found.level if found is not None else rules.OFF


def nothing_written(_text: str) -> None:
    return None
