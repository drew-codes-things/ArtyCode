import argparse
import contextlib
import hashlib
import importlib
import io
import signal
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from arty_cli import extras as extras_module
from arty_cli import local_servers
from arty_cli import eyes
from arty_cli import checks, claims, finish
from arty_cli import rules

from arty_cli import (__version__, agent, auto_watch, brain, commands, context, helpers, hooks, learned, lint, mcp, mcp_sign_in,
                      memory, own_files, permissions, plan_build, plans, prompt_line, providers, remote, repomap, review, sandbox, screen, sessions,
                      settings, sign_ins, skills, speed, tools, wake, websearch, worktrees, wrap)
from arty_cli import serve, update, upkeep
from arty_cli import look, notify, view
from arty_cli.chat_session import SESSIONS_FOLDER, Session
from arty_cli.conversation import HELP_MARK, NOTE_MARK, RESUME, SHELL_MARK, STARTUP
from arty_cli.login_flow import (FAILED, list_outside_servers, local_server, login, outside_server,
                                 remove_outside_server)
from arty_cli.screen import NOTIFICATION_LEADS, PERMISSION_PROMPT, PLAN_APPROVAL, JsonLines, Terminal
from arty_cli.welcome import say_how_to_resume, welcome, welcome_header

NOT_SET_UP = 2
SIGNAL_EXIT_BASE = 128
ENDING_SIGNALS = ("SIGTERM", "SIGHUP")
WORKTREE_WITH_NAME, NAMED_WORKTREE, END_OF_OPTIONS = "--worktree=", "--worktree-name", "--"
PROMPT = "› "
CONTINUATION_PROMPT = "… "
LINE_CONTINUES = "\\"
TRUST_QUESTION = ("This folder has its own Arty setup: notes Arty would follow (ARTY.md or AGENTS.md), /commands, skills, helpers, "
                  "or hooks and MCP servers that run programs on this computer. Only say yes if you trust whoever wrote them. "
                  "Trust this folder? [y/n]: ")
CHANGED_QUESTION = ("This folder's hooks, MCP servers or permission rules (.arty/settings.json, .arty/mcp.json) "
                    "changed since you trusted it, so they may run different programs now. Trust it again? [y/n]: ")
NOTES_QUESTION = "Follow them? [y/n]: "
SETUP_LEAD = "Saying yes lets ArtyCode use these files, now or when the work reaches their folder:"
SETTINGS_NOT_RECORDED = ("You trusted this folder with an older version that kept no record of its hooks, MCP servers and "
                         "permission rules:")
NOT_RECORDED_QUESTION = "They may run programs on this computer. Do you still trust this folder? [y/n]: "
SETTINGS_CHANGED = "This folder's hooks or MCP servers changed since you trusted it."
MORE_FILES = "and {count} more notes, commands, skills or helpers, none of them a link"
CHECKLIST_ROW = "{place} (its checklist goes with /review)"
LINK_COUNT = "Files that lead somewhere else, listed last: {count}"
MAX_LISTED_FILES = 40
SEARCH_WAS_CUT = ("This folder is too big to search, so its subfolders can hold more ARTY.md and AGENTS.md files. Those "
                  "won't be followed.")
REPO_MAP_FOLDER = "repomap"
FINGERPRINTED_FILES = (hooks.PROJECT_FOLDER / hooks.SETTINGS_FILE, mcp.PROJECT_FILE)
SETUP_FOLDERS = (commands.PROJECT_COMMANDS, skills.PROJECT_SKILLS, helpers.PROJECT_HELPERS)
SETUP_PLACES = (*SETUP_FOLDERS, *FINGERPRINTED_FILES)
LOCKED_CONTENT = b"\0locked\0"
SETUP_CHANGED_BEFORE_SAVE = ("This folder's settings or MCP servers changed since you trusted it, so you'll be "
                             "asked about them again next time.")
BRANCH_CHECK_SECONDS = 5.0
TEXT_OUTPUT, JSON_OUTPUT, STREAM_JSON_OUTPUT = "text", "json", "stream-json"
OUTPUT_FORMATS = (TEXT_OUTPUT, JSON_OUTPUT, STREAM_JSON_OUTPUT)
REMOTE_ONLY_IN_CHAT = "--remote works in the chat, not with a single question."
PLAN_THEN_BUILD_NEEDS_A_QUESTION = "--plan-then-build works with a single question (-p), not in the chat; use /plan there."
NOTICE_GRACE_SECONDS = 1.0
ACP_COMMAND = "acp"
REVIEW_RESULT_UNUSED = ("--review-result does nothing here: this run isn't working in a sandbox copy of the project "
                        "(it needs the sandbox on Linux, see --sandbox).")
CHECKS_NOT_GREEN = 3


def parse_arguments(argv):
    parser = argparse.ArgumentParser(prog="arty-cli", description="ArtyCode: reads, edits and runs code in the "
                                     "current folder, asking before it changes anything. Runs on your Arty.")
    parser.add_argument("words", nargs="*", help="`login` to connect to Arty (`login outside` to add a server, "
                        "`login outside list` and `login outside remove <name>` to see and remove them, `login local` to use a model server running on this computer), `doctor` to check the setup, `update` to get the newest version, "
                        "`acp` to serve editors that speak the Agent Client Protocol (see docs/editors.md), "
                        "`serve` for a local API other programs can drive (see `serve --help`), "
                        "or a question to ask once")
    parser.add_argument("-p", "--print", dest="once", help="ask once, print the answer and exit")
    parser.add_argument("--output-format", choices=OUTPUT_FORMATS, default=TEXT_OUTPUT,
                        help="with -p: text (streamed), json (one object with the answer at the end) or "
                             "stream-json (one JSON object per line as the work happens)")
    parser.add_argument("--require-green-checks", action="store_true",
                        help="with -p: exit with code 3 when a test, build or lint check the work relied on is "
                             "still failing, or has not run since the last change")
    parser.add_argument("-c", "--continue", dest="carry_on", action="store_true",
                        help="carry on with the last conversation in this project")
    parser.add_argument("-r", "--resume", metavar="ID", help="carry on with an earlier conversation (see /resume)")
    parser.add_argument("--model", help="model for this session, e.g. arty/qwen3:14b")
    parser.add_argument("--project", type=Path, default=None, help="project folder (default: here)")
    parser.add_argument("--worktree", dest="worktree", action="store_const", const="", default=None,
                        help="work in a new git worktree of the project on its own branch; --worktree=NAME works in "
                             "the worktree NAME (branch arty/NAME), made if missing; /worktree lists, opens and "
                             "finishes them")
    parser.add_argument(NAMED_WORKTREE, dest="worktree", help=argparse.SUPPRESS)
    parser.add_argument("--permission-mode", choices=permissions.MODES, default=permissions.DEFAULT,
                        help="how much to ask first (auto never asks: commands run in a sandbox where there is one, "
                             "and what it blocks is reported, not run outside; allow-all runs commands outside it and "
                             "asks only before a command it can't read: only in a throwaway folder)")
    parser.add_argument("--auto-edit", action="store_true", help="same as --permission-mode auto-edit")
    parser.add_argument("--remote", action="store_true",
                        help="share the chat with Arty on your phone or starfire.ai from the start (same as /remote)")
    parser.add_argument("--plan-then-build", action="store_true",
                        help="with -p: plan the request, save the plan, then build it in a fresh conversation, in the "
                             "permission mode given")
    parser.add_argument("--plan-model", metavar="MODEL", default="",
                        help="model for the planning phase (default: plan_model in settings, else the usual model)")
    parser.add_argument("--build-model", metavar="MODEL", default="",
                        help="model for the build phase (default: build_model in settings, else the usual model)")
    parser.add_argument("--rules", choices=rules.LEVELS, default=None,
                        help="built-in working rules for this run: on (told and checked), tell-only or off")
    parser.add_argument("--sandbox", action="store_true",
                        help="run commands in a sandbox, no network; on Linux commands and edits work in a copy of "
                             "the project that /diff shows and /apply brings back (\"sandboxReview\": false in "
                             "settings.json works directly in the folder instead)")
    parser.add_argument("--sandbox-review", action="store_true",
                        help="like --sandbox, and always work in a copy of the project, whatever settings.json says")
    parser.add_argument("--review-result", choices=review.RESULTS, default=None,
                        help="with -p in a sandbox copy: when the answer is done, print the copy's changes as a diff "
                             "(diff) or bring them into the project if the answer finished (apply)")
    parser.add_argument("--plain", action="store_true",
                        help="keep the plain line-at-a-time prompt instead of the full terminal interface")
    parser.add_argument("--version", action="version", version=f"ArtyCode {__version__}")
    return parser.parse_args(with_named_worktree(argv))


def with_named_worktree(argv: list[str]) -> list[str]:
    found = []
    for at, word in enumerate(argv):
        if word == END_OF_OPTIONS:
            return found + argv[at:]
        found += [NAMED_WORKTREE, word[len(WORKTREE_WITH_NAME):]] if word.startswith(WORKTREE_WITH_NAME) else [word]
    return found


def has_project_setup(workspace) -> bool:
    root = workspace.root
    if any(own_files.is_locked(root / place) for place in SETUP_PLACES):
        return True
    return (bool(memory.project_note_files(root)) or memory.scan_nested_notes(root).needs_asking
            or (root / commands.PROJECT_COMMANDS).is_dir()
            or (root / skills.PROJECT_SKILLS).is_dir() or (root / helpers.PROJECT_HELPERS).is_dir()
            or (root / hooks.PROJECT_FOLDER / hooks.SETTINGS_FILE).is_file()
            or (root / mcp.PROJECT_FILE).is_file())


def setup_fingerprint(workspace) -> str:
    digest = hashlib.sha256()
    for name in FINGERPRINTED_FILES:
        path = workspace.root / name
        digest.update(f"{name.as_posix()}\0".encode())
        if own_files.is_locked(path):
            digest.update(LOCKED_CONTENT)
        else:
            digest.update(path.read_bytes() if path.is_file() else b"\0absent\0")
    return digest.hexdigest()


def nested_notes_trusted(workspace, personal: Path) -> bool:
    return memory.is_trusted(personal, workspace.root, setup_fingerprint(workspace))


def approved_nested_notes(workspace, personal: Path) -> dict[str, str]:
    return memory.approved_notes(personal, workspace.root)


def watched_files(workspace) -> list[tuple[Path, bool]]:
    found = [(path, False) for path in memory.project_note_files(workspace.root)]
    for place, listed, watch_contents in ((commands.PROJECT_COMMANDS, commands.command_files, False),
                                          (helpers.PROJECT_HELPERS, helpers.helper_files, True),
                                          (skills.PROJECT_SKILLS, skills.skill_files, True)):
        if own_files.may_look_in(workspace, workspace.root / place):
            found += [(path, watch_contents) for path in listed(workspace.root / place)]
    return found


def setup_marks(workspace) -> tuple[dict[str, str], dict[str, own_files.OwnFile]]:
    marks = {f"{place.as_posix()}/": own_files.UNSEEN_MARK for place in SETUP_FOLDERS
             if own_files.is_locked(workspace.root / place)}
    files = {}
    for path, watch_contents in watched_files(workspace):
        try:
            found = own_files.read(workspace.root, path)
        except own_files.Refused as error:
            own_files.leave_out(workspace, str(error))
            if isinstance(error, own_files.Unreadable):
                marks[own_files.name_of(workspace.root, path)] = own_files.UNSEEN_MARK
            continue
        files[found.name] = found
        mark = found.content_mark() if watch_contents else found.link_mark()
        if mark:
            marks[found.name] = mark
    return marks, files


def setup_to_review(marks: dict[str, str], recorded: dict[str, str] | None, readable=()) -> set[str]:
    if recorded is None:
        return {name for name, mark in marks.items() if mark.endswith(own_files.SHARED_MARK)}
    changed = {name for name, mark in marks.items() if mark != own_files.UNSEEN_MARK
               and not own_files.is_approved(mark, own_files.approved_mark(recorded, name))}
    return changed | {name for name in readable
                      if own_files.approved_mark(recorded, name) == own_files.UNSEEN_MARK}


def without(marks: dict[str, str], waiting: set[str]) -> dict[str, str]:
    return {name: mark for name, mark in marks.items() if name not in waiting}


def held_back(marks: dict[str, str], waiting: set[str], recorded: dict[str, str] | None) -> dict[str, str]:
    still_unseen = {name: own_files.UNSEEN_MARK for name in waiting
                    if own_files.approved_mark(recorded or {}, name) == own_files.UNSEEN_MARK}
    return {**without(marks, waiting), **still_unseen}


def settings_files(workspace) -> list[own_files.OwnFile]:
    found = []
    for path in (workspace.root / name for name in FINGERPRINTED_FILES):
        with contextlib.suppress(own_files.Refused):
            found += [own_files.read(workspace.root, path)] if own_files.is_there_file(path) else []
    return found


def tell_files(terminal: Terminal, lead: str, files, own_settings=(), checklist: str = "") -> None:
    ordered = sorted(files, key=lambda found: found.name)
    others = [found.described() for found in ordered if not found.leads_elsewhere()]
    always = [found.described() for found in own_settings if not found.leads_elsewhere()]
    always += [CHECKLIST_ROW.format(place=checklist)] if checklist else []
    linked = [found.described() for found in [*own_settings, *ordered] if found.leads_elsewhere()]
    left = len(others) - MAX_LISTED_FILES
    more = [MORE_FILES.format(count=left)] if left > 0 else []
    terminal.note(lead, "error")
    terminal.note_rows([*others[:MAX_LISTED_FILES], *more, *always, *linked], "error")
    if linked:
        terminal.note(LINK_COUNT.format(count=len(linked)), "error")


def shown_setup(workspace, terminal: Terminal) -> tuple[dict[str, str], dict[str, str]]:
    scan = memory.scan_nested_notes(workspace.root)
    nested = memory.nested_notes(workspace.root, scan.files)
    marks, files = setup_marks(workspace)
    if not scan.complete:
        terminal.note(SEARCH_WAS_CUT, "error")
    for problem in own_files.untold(workspace):
        terminal.note(problem, "error")
    listed, own_settings = [*files.values(), *nested.values()], settings_files(workspace)
    checklist = commands.review_place(workspace.root)
    if listed or own_settings or checklist:
        tell_files(terminal, SETUP_LEAD, listed, own_settings, checklist)
    return memory.digests_of(nested), marks


def report_unsaved(workspace, problem: str) -> None:
    if problem:
        own_files.leave_out(workspace, problem)


def trust_reviewed(workspace, personal: Path, fingerprint: str, notes: dict[str, str], setup: dict[str, str]) -> None:
    report_unsaved(workspace, memory.trust(personal, workspace.root, fingerprint, notes, setup))
    workspace.approved_setup = setup


def review_nested_notes(workspace, personal: Path, terminal: Terminal, fingerprint: str) -> None:
    nested = memory.nested_notes(workspace.root, memory.scan_nested_notes(workspace.root).files)
    recorded = memory.approved_notes(personal, workspace.root)
    current = memory.digests_of(nested)
    waiting = {path for path, digest in current.items() if recorded.get(path) != digest}
    marks, files = setup_marks(workspace)
    approved_before = memory.approved_setup(personal, workspace.root)
    setup_waiting = setup_to_review(marks, approved_before, files)
    count = len(waiting) + len(setup_waiting)
    if not count:
        trust_reviewed(workspace, personal, fingerprint, current, marks)
        return
    unchanged = {path: digest for path, digest in current.items() if path not in waiting}
    listed = [*(files[name] for name in setup_waiting), *(nested[path] for path in waiting)]
    if screen.is_interactive():
        tell_files(terminal, f"{count} new or changed rules file{'' if count == 1 else 's'} since you trusted "
                             "this folder:", listed)
        try:
            answer = terminal.asked(NOTES_QUESTION).strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer in ("y", "yes"):
            trust_reviewed(workspace, personal, fingerprint, current, marks)
            return
    else:
        tell_files(terminal, f"{count} new or changed rules file(s) in this folder were not followed. Start ArtyCode "
                             "here in a terminal to approve them:", listed)
    trust_reviewed(workspace, personal, fingerprint, unchanged, held_back(marks, setup_waiting, approved_before))
    terminal.note("Leaving the new or changed rules files out.")


def project_notes_allowed(workspace, personal: Path, terminal: Terminal) -> bool:
    while True:
        fingerprint = setup_fingerprint(workspace)
        allowed = setup_allowed(workspace, personal, terminal, fingerprint)
        if not allowed or setup_fingerprint(workspace) == fingerprint:
            return allowed


def setup_allowed(workspace, personal: Path, terminal: Terminal, fingerprint: str) -> bool:
    lacks_record = memory.lacks_fingerprint(personal, workspace.root)
    if lacks_record and not any(own_files.is_there_file(workspace.root / name) for name in FINGERPRINTED_FILES):
        report_unsaved(workspace, memory.trust(personal, workspace.root, fingerprint))
    state = memory.trust_state(personal, workspace.root, fingerprint)
    if state == memory.TRUSTED:
        review_nested_notes(workspace, personal, terminal, fingerprint)
        return True
    if not has_project_setup(workspace):
        workspace.approved_setup = {}
        return True
    if not screen.is_interactive():
        reason = "its hooks or MCP servers changed since it was trusted" if state == memory.CHANGED else "this folder isn't trusted yet"
        terminal.note(f"Not following this project's ARTY.md or AGENTS.md, /commands, skills, helpers, hooks or MCP servers: {reason}. "
                      "Start ArtyCode here in a terminal to trust it.", "error")
        return False
    if state == memory.CHANGED:
        tell_files(terminal, SETTINGS_NOT_RECORDED if lacks_record else SETTINGS_CHANGED, [], settings_files(workspace))
    else:
        notes, marks = shown_setup(workspace, terminal)
    changed_question = NOT_RECORDED_QUESTION if lacks_record else CHANGED_QUESTION
    try:
        answer = terminal.asked(changed_question if state == memory.CHANGED else TRUST_QUESTION).strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer in ("y", "yes"):
        if state == memory.CHANGED:
            kept = memory.approved_setup(personal, workspace.root) or {}
            report_unsaved(workspace, memory.trust(personal, workspace.root, fingerprint, setup=kept))
            review_nested_notes(workspace, personal, terminal, fingerprint)
        else:
            trust_reviewed(workspace, personal, fingerprint, notes, marks)
        return True
    terminal.note("Leaving this folder's notes, /commands, skills, helpers, hooks and MCP servers out.")
    return False


def line_from(session, reader, kept: str) -> tuple[str, bool]:
    terminal, mode, shared = session.terminal, session.gate.mode, bool(session.remote)
    if not terminal.shows_status():
        prompt, width = prompt_line.mode_prompt(terminal, mode, shared=shared)
        return reader.read(prompt, width, kept)
    prompt, width = prompt_line.box_prompt(terminal)
    return reader.read(prompt, width, kept, prompt_line.mode_box(terminal, mode, shared))


def first_line(session, reader) -> str:
    if reader is None:
        return input(PROMPT)
    kept = ""
    while True:
        kept, wants_next_mode = line_from(session, reader, kept)
        if not wants_next_mode:
            return kept
        session.gate.mode = prompt_line.next_mode(session.gate.mode)
        session.tell_mode()


def read_request(session, reader) -> str:
    lines = [first_line(session, reader)]
    while lines[-1].rstrip().endswith(LINE_CONTINUES):
        lines[-1] = lines[-1].rstrip()[:-1].rstrip()
        lines.append(input(CONTINUATION_PROMPT))
    return "\n".join(lines).strip()


def handle(session: Session, line: str) -> bool:
    if line == HELP_MARK:
        line = "/help"
    if line.startswith("/"):
        return session.command(line)
    if line.startswith(SHELL_MARK) and len(line) > 1:
        session.run_shell(line[1:].strip())
    elif line.startswith(NOTE_MARK) and len(line) > 1:
        session.add_note(line[1:].strip())
    else:
        session.tell_remote({"type": "user", "text": line})
        session.ask(line)
    return True


def handle_once(session: Session, line: str) -> bool:
    carried_on = handle(session, line)
    answered = carried_on is not False and session.messages[-1]["role"] == "assistant"
    session.first_answer = str(session.messages[-1].get("content") or "") if answered else ""
    if carried_on is not False:
        session.carry_on_after_wakes()
    return answered


def context_room(session: Session) -> context.ContextRoom | None:
    limit = session.compact_limit()
    if limit <= 0:
        return None
    return context.ContextRoom(context.estimated_tokens(session.messages, session.client), limit)


def context_left(session: Session) -> int | None:
    room = context_room(session)
    return room.left_percent if room else None


class SessionHost:
    def __init__(self, session: Session, clock=time.monotonic):
        self.session = session
        self.root = session.workspace.root
        self.commands = session.slash_choices
        self.models = session.model_choices
        self.await_models = session.await_models
        self.shown_lines = session.shown_lines
        self.paint = session.terminal.paint
        self.theme = look.theme_for(session.terminal.colour)
        self.clock = clock
        self.room = None
        self.branch, self.branch_checked = "", None

    def measure(self) -> None:
        try:
            self.room = context_room(self.session)
        except providers.ERRORS:
            self.room = None

    def current_branch(self) -> str:
        now = self.clock()
        if self.branch_checked is None or now - self.branch_checked >= BRANCH_CHECK_SECONDS:
            self.branch, self.branch_checked = look.git_branch(self.root) or "", now
        return self.branch

    def slow_note(self) -> str:
        return speed.slow_note(speed.last_report(self.session.client))

    def footer_details(self) -> tuple[str, str, context.ContextRoom | None]:
        return self.session.client.model, self.current_branch(), self.room

    def expand(self) -> None:
        self.session.terminal.show_last()

    def steps(self) -> list:
        return self.session.terminal.step_log

    def mode(self) -> str:
        return self.session.gate.mode

    def docked_terminal(self):
        return self.session.workspace.terminals.shown()

    def cycle_mode(self) -> None:
        self.session.gate.mode = prompt_line.next_mode(self.session.gate.mode)
        self.session.tell_mode()

    def shared(self) -> bool:
        return bool(self.session.remote)


def started_interface(session: Session):
    terminal = session.terminal
    if not (screen.is_interactive() and terminal.shows_status()):
        return None
    try:
        tui = importlib.import_module("arty_cli.tui")
    except ImportError as error:
        terminal.note(f"The full interface needs prompt_toolkit ({error}); using the plain prompt.", "error")
        return None
    interface = tui.Interface(SessionHost(session), tui.history_path(settings.config_dir(), session.workspace.root))
    try:
        interface.start()
    except tui.InterfaceError as error:
        terminal.note(f"The full interface couldn't start ({error}); using the plain prompt.", "error")
        return None
    return interface


def chat_in_interface(session: Session, interface, share: bool, notice: update.StartupNotice | None = None) -> None:
    terminal = session.terminal
    before = (terminal.out, terminal.err, sys.stdout, sys.stderr)
    terminal.out = terminal.err = interface.scroll
    sys.stdout = sys.stderr = interface.stray
    terminal.console = interface
    host = getattr(interface, "host", None) or SessionHost(session)
    try:
        terminal.view = view.View(interface.scroll, host.theme, session.workspace,
                                  interface_notifier(session, interface), room=getattr(interface, "room", wrap.room))
        terminal.view.partial = getattr(interface, "show_partial", None)
        terminal.measure = host.measure
        welcome_header(session, host.theme, interface.show_block)
        show_update_notice(session, notice, NOTICE_GRACE_SECONDS)
        host.measure()
        if hasattr(interface, "refresh_menu"):
            session.listing.when_loaded(interface.refresh_menu)
        session.prefetch_models()
        if share:
            session.start_remote()
        talk_in_interface(session, interface, notice)
    finally:
        if session.remote:
            session.stop_remote()
        terminal.end_line()
        terminal.console = None
        terminal.view = None
        terminal.measure = None
        interface.stop()
        terminal.out, terminal.err, sys.stdout, sys.stderr = before
    if interface.failure is not None:
        terminal.note(f"The interface stopped unexpectedly: {interface.failure}", "error")


def interface_notifier(session: Session, interface) -> notify.Notifier | None:
    ring = getattr(interface, "ring", None)
    if ring is None or not notify.wanted(getattr(session.client, "settings", None)):
        return None
    return notify.Notifier(ring)


def talk_in_interface(session: Session, interface, notice: update.StartupNotice | None = None) -> None:
    while True:
        show_update_notice(session, notice)
        try:
            with interface.working():
                session.run_remote_requests()
            with session.running(remote.AT_PROMPT):
                line = interface.next_message(**wake_waiting(session))
        except KeyboardInterrupt:
            continue
        if line is None:
            return
        if line is wake.WOKEN:
            meet_woken(session, interface)
            continue
        interface.show_request(line)
        try:
            with interface.working():
                carries_on = handle(session, line)
        except KeyboardInterrupt:
            session.terminal.note("Stopped.", "error")
            continue
        finally:
            if session.terminal.measure:
                session.terminal.measure()
        if not carries_on:
            return


def wake_waiting(session: Session) -> dict:
    return {"ready": session.wake_ready} if session.is_watching_jobs() else {}


def meet_woken(session: Session, interface) -> None:
    try:
        with interface.working():
            session.meet_wake()
    except KeyboardInterrupt:
        session.terminal.note("Stopped.", "error")


def show_update_notice(session: Session, notice: update.StartupNotice | None, wait_seconds: float = 0.0) -> None:
    line = notice.take(wait_seconds) if notice is not None else ""
    if line:
        session.terminal.note(line, "accent")


def started_update_notice(config: settings.Settings) -> update.StartupNotice | None:
    if not settings.is_on(config, "update_notice"):
        return None
    state_path = settings.config_dir() / update.NOTICE_STATE_NAME
    return update.StartupNotice(
        lambda: update.startup_notice(state_path, config.skipped_update, update.read_release)).start()


def chat(session: Session, share: bool = False, plain: bool = False,
         notice: update.StartupNotice | None = None) -> None:
    terminals = session.workspace.terminals
    terminals.keyboard = session.terminal if screen.is_interactive() else None
    try:
        chat_with_keyboard(session, share, plain, notice)
    finally:
        terminals.keyboard = None


def chat_with_keyboard(session: Session, share: bool, plain: bool, notice: update.StartupNotice | None) -> None:
    interface = None if plain else started_interface(session)
    if interface is not None:
        chat_in_interface(session, interface, share, notice)
        return
    welcome(session)
    show_update_notice(session, notice, NOTICE_GRACE_SECONDS)
    reader = prompt_line.line_reader(screen.is_interactive, session.slash_choices, session.model_choices)
    if reader is not None:
        session.prefetch_models()
    if share:
        session.start_remote()
    try:
        talk(session, reader, notice)
    finally:
        if session.remote:
            session.stop_remote()


def talk(session: Session, reader, notice: update.StartupNotice | None = None) -> None:
    while True:
        show_update_notice(session, notice)
        try:
            session.run_remote_requests()
            with session.running(remote.AT_PROMPT):
                line = read_request(session, reader)
        except EOFError:
            session.terminal.end_line()
            return
        except KeyboardInterrupt:
            session.terminal.note("")
            continue
        if line and not handle(session, line):
            return


def ready_settings(arguments, terminal: Terminal) -> tuple[settings.Settings, bool]:
    config = settings.load()
    tried_login = not config.is_ready() and screen.is_interactive()
    if tried_login:
        terminal.note("First run: choose how ArtyCode connects.", "accent")
        if not found_local_server(terminal):
            login(terminal)
        config = settings.load()
    if arguments.model:
        config = replace(config, model=arguments.model)
    return config, tried_login


def found_local_server(terminal: Terminal) -> bool:
    terminal.note("Looking for a model server on this computer...")
    found = local_servers.scan()
    return bool(found) and local_server(terminal, found) == 0


def saved_conversation(arguments, store: sessions.Store, project: Path, terminal: Terminal):
    if arguments.resume:
        found = store.load(project, arguments.resume)
        if found is None:
            terminal.note(f"No conversation {arguments.resume} in this project; starting a new one.", "error")
        return found or store.start(project)
    if arguments.carry_on:
        return store.latest(project) or store.start(project)
    return store.start(project)


def leave_on_signal(number, _frame) -> None:
    for name in ENDING_SIGNALS:
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.SIG_IGN)
    raise SystemExit(SIGNAL_EXIT_BASE + number)


def is_chat_session(arguments) -> bool:
    return screen.is_interactive() and not arguments.once and not arguments.words


@contextlib.contextmanager
def signals_end_cleanly(takes_interrupt_back: bool = False):
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for name in ENDING_SIGNALS:
            number = getattr(signal, name, None)
            if number is not None:
                previous[number] = signal.signal(number, leave_on_signal)
        if takes_interrupt_back and signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
            previous[signal.SIGINT] = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def main(argv=None) -> int:
    screen.write_utf8_when_redirected()
    argv = sys.argv[1:] if argv is None else argv
    if upkeep.handles(argv):
        return upkeep.run(argv)
    if mcp_sign_in.handles(argv):
        return mcp_sign_in.run(argv)
    if argv[:1] == [ACP_COMMAND]:
        return importlib.import_module("arty_cli.acp_server").run(argv)
    if serve.handles(argv):
        return serve.run(argv)
    arguments = parse_arguments(argv)
    with signals_end_cleanly(takes_interrupt_back=is_chat_session(arguments)):
        return main_session(arguments)


def main_session(arguments, terminal: Terminal | None = None) -> int:
    terminal = terminal or Terminal()
    try:
        if arguments.words in (["login"], ["setup"]):
            return login(terminal)
        if arguments.words == ["login", "local"]:
            return local_server(terminal)
        if arguments.words == ["login", "outside"]:
            return outside_server(terminal)
        if arguments.words == ["login", "outside", "list"]:
            return list_outside_servers(terminal)
        if arguments.words[:3] == ["login", "outside", "remove"] and len(arguments.words) == 4:
            return remove_outside_server(terminal, arguments.words[3])
        config, tried_login = ready_settings(arguments, terminal)
        if not config.is_ready():
            if not tried_login:
                terminal.note("ArtyCode isn't logged in yet. Run `arty-cli login` first (`arty-cli login outside` for any OpenAI-compatible server, `arty-cli login local` for a model server on this computer).", "error")
            return NOT_SET_UP
        settings.positive_number(config, "context_tokens")
        if arguments.worktree is not None:
            arguments.project = worktree_folder(arguments, terminal)
        while True:
            arguments.review = review_copy(arguments, terminal)
            code = session_in_folder(arguments, config, terminal)
            moved = getattr(arguments, "moving_to", None)
            if moved is None:
                return code
            arguments.project, arguments.moving_to = moved, None
            arguments.carry_on, arguments.resume = False, None
    except (*providers.ERRORS, settings.SettingsError, worktrees.WorktreeError, review.ReviewError) as error:
        terminal.note(str(error), "error")
        return FAILED


def worktree_folder(arguments, terminal: Terminal) -> Path:
    root = arguments.project or Path.cwd()
    worktree, made = worktrees.opened_for_flag(root, arguments.worktree)
    said = "Made" if made else "Opened"
    terminal.note(f"{said} the worktree {worktree.name} at {worktree.path} on branch {worktree.branch}.", "green")
    return worktrees.repository(root).inside(worktree.path)


def sandbox_asked(arguments) -> bool:
    return bool(getattr(arguments, "sandbox", False) or getattr(arguments, "sandbox_review", False))


def folder_setup(folder: Path) -> SimpleNamespace:
    return SimpleNamespace(root=Path(folder).resolve(), left_out={})


def already_trusted(folder: Path) -> bool:
    found = folder_setup(folder)
    return memory.is_trusted(settings.config_dir(), found.root, setup_fingerprint(found))


def review_copy(arguments, terminal: Terminal) -> review.Job | None:
    real = Path(arguments.project or Path.cwd()).resolve()
    forced = bool(getattr(arguments, "sandbox_review", False))
    if not review.possible() or not review.wanted(settings.config_dir(), forced):
        return None
    choice = sandbox.chosen(settings.config_dir(), real, already_trusted(real), sandbox_asked(arguments))
    if choice.mode == sandbox.OFF or sandbox.platform_problem(real):
        return None
    try:
        job, said = review.opened(real)
    except review.CopyImpossible as error:
        if forced:
            raise
        terminal.note(str(error), "error")
        return None
    terminal.note(said, "green")
    carry_trust(real, job.copy)
    return job


def carry_trust(real: Path, copy: Path) -> None:
    personal = settings.config_dir()
    fingerprint = setup_fingerprint(folder_setup(real))
    if memory.trust_state(personal, real, fingerprint) != memory.TRUSTED:
        return
    if setup_fingerprint(folder_setup(copy)) != fingerprint:
        return
    notes = {str(copy / Path(path).relative_to(real)): digest
             for path, digest in memory.approved_notes(personal, real).items() if Path(path).is_relative_to(real)}
    memory.trust(personal, copy, fingerprint, notes, carried_setup(personal, real, copy, fingerprint))


def carried_setup(personal: Path, real: Path, copy: Path, fingerprint: str) -> dict[str, str]:
    recorded = memory.approved_setup(personal, real)
    if recorded is None:
        marks, _files = setup_marks(folder_setup(real))
        recorded = without(marks, setup_to_review(marks, None))
        memory.trust(personal, real, fingerprint, setup=recorded)
    marks, _files = setup_marks(folder_setup(copy))
    same = without(marks, setup_to_review(marks, recorded))
    unseen = {name: mark for name, mark in recorded.items() if mark == own_files.UNSEEN_MARK}
    return {**(memory.approved_setup(personal, copy) or {}), **same, **unseen}


def session_in_folder(arguments, config, terminal: Terminal) -> int:
    job = getattr(arguments, "review", None)
    workspace = tools.Workspace(job.copy if job is not None else arguments.project or Path.cwd())
    workspace.review = job
    workspace.max_command_seconds = settings.positive_number(config, "max_command_seconds") or tools.MAX_COMMAND_SECONDS
    workspace.finish_check = finish.FinishCheck(enabled=settings.is_on(config, "finish_check"))
    workspace.claim_check = claims.ClaimCheck(enabled=settings.is_on(config, "finish_check"))
    workspace.auto_revert = settings.is_on(config, "auto_revert")
    settings.is_on(config, "update_notice")
    try:
        return run_session(arguments, config, workspace, terminal)
    finally:
        workspace.stop_jobs()
        agent.settle_watch(workspace, kept_by(terminal), terminal,
                           wording=workspace.watch_wording or auto_watch.ASKING)
        if workspace.review is not None:
            left = review.left_note(workspace.review)
            if left:
                terminal.note(left)


def kept_by(terminal: Terminal):
    return lambda question: terminal.ask(question, "", permissions.KEEP_OR_PUT_BACK) in permissions.AGREEING


def brains_coding_model(client) -> str | None:
    named = getattr(client, "coding_model", None)
    return named() if named is not None else None


def adopt_project_profiles(client, workspace, trusted: bool, terminal: Terminal) -> None:
    adopting = getattr(client, "adopt_project_profiles", None)
    if adopting is None:
        return
    try:
        adopting(workspace.root, trusted)
    except settings.SettingsError as error:
        terminal.note(str(error), "error")


def equipped(workspace, gate, client, config, terminal: Terminal, trusted: bool, arguments, replaced_servers=()):
    gate.rules, problems = permissions.load_rules(settings.config_dir(), workspace, trusted)
    if trusted:
        gate.rule_file = project_rule_file(workspace, terminal)
    for problem in problems:
        terminal.note(problem, "error")
    adopt_project_profiles(client, workspace, trusted, terminal)
    in_copy = getattr(workspace, "review", None) is not None
    choice = sandbox.chosen(settings.config_dir(), workspace.root, trusted, sandbox_asked(arguments) or in_copy)
    workspace.sandbox = sandbox.Sandbox(workspace.root, choice, secret_paths=(settings.config_dir(),),
                                        copy_of=review.real_of(workspace))
    if lint.wanted(settings.config_dir(), workspace.root, trusted):
        workspace.lint = lint.Checker(workspace.root, confine=workspace.sandbox.confined_program,
                                      diagnostics=lint.diagnostics_wanted(settings.config_dir(), workspace.root, trusted),
                                      go_vet=lint.go_vet_wanted(settings.config_dir()))
    if repomap.wanted(settings.config_dir(), workspace.root, trusted):
        workspace.repo_map = repomap.RepoMap(workspace.root, settings.config_dir() / REPO_MAP_FOLDER)
    if learned.wanted(settings.config_dir(), workspace.root, trusted):
        workspace.learner = learned.Learner(settings.config_dir() / learned.FOLDER, workspace.root,
                                            tell=lambda text: terminal.note(text, "error"))
    workspace.rules = rules.Rules(rules.chosen(settings.config_dir(), workspace.root, trusted, arguments.rules))
    loaded = session_extras(workspace, trusted, terminal, chosen_search(client, config, terminal),
                            eyes.Eyes(workspace, client), replaced_servers)
    gate.ask = notifying(terminal.ask, loaded, terminal)
    gate.instead = terminal.instead
    gate.notice = lambda text: terminal.note(text, "error")
    gate.review = notifying(terminal.review_plan, loaded, terminal, PLAN_APPROVAL)
    return loaded


def run_session(arguments, config, workspace, terminal: Terminal) -> int:
    mode = permissions.AUTO_EDIT if arguments.auto_edit else arguments.permission_mode
    gate = permissions.Gate(workspace, terminal.ask, mode=mode)
    store = sessions.Store(settings.config_dir() / SESSIONS_FOLDER)
    saved = saved_conversation(arguments, store, workspace.root, terminal)
    client = providers.make(config)
    if saved.model and not arguments.model and brain.is_known_model(saved.model):
        client.model = saved.model
    elif not arguments.model and not settings.model_was_chosen():
        client.model = brains_coding_model(client) or client.model
    trusted = project_notes_allowed(workspace, settings.config_dir(), terminal)
    nested_trusted = trusted and nested_notes_trusted(workspace, settings.config_dir())
    approved = approved_nested_notes(workspace, settings.config_dir()) if nested_trusted else {}
    loaded = equipped(workspace, gate, client, config, terminal, trusted, arguments)
    try:
        phase_models = plans.PhaseModels(getattr(arguments, "plan_model", "") or config.plan_model,
                                         getattr(arguments, "build_model", "") or config.build_model)
        session = Session(client, workspace, gate, terminal, saved, project_trusted=trusted, extras=loaded,
                          approved_notes=approved, phase_models=phase_models,
                          search_was_cut=not memory.scan_nested_notes(workspace.root).complete)
        once = arguments.once or " ".join(arguments.words)
        workspace.auto_revert = workspace.auto_revert and not once
        if workspace.repo_map and workspace.repo_map.problem:
            terminal.note(workspace.repo_map.problem, "error")
        if once:
            tell_sandbox_state(workspace, terminal)
        if once and getattr(arguments, "review_result", None) and workspace.review is None:
            terminal.note(REVIEW_RESULT_UNUSED, "error")
        warning = sandbox.auto_warning(workspace) if gate.mode == permissions.AUTO else ""
        terminal.tell_mode_entered(gate.mode, warning if once else "")
        session.start_hook(RESUME if saved.messages else STARTUP)
        served = getattr(arguments, "served", None)
        if served is not None:
            return served(session)
        if once and arguments.remote:
            terminal.note(REMOTE_ONLY_IN_CHAT, "error")
            return FAILED
        if getattr(arguments, "plan_then_build", False) and not once:
            terminal.note(PLAN_THEN_BUILD_NEEDS_A_QUESTION, "error")
            return FAILED
        run_once = once_runner(arguments, mode)
        if once and arguments.output_format == JSON_OUTPUT:
            return green_exit(session, answered_as_json(session, once, review_result(arguments, workspace), run_once),
                              arguments)
        if once and arguments.output_format == STREAM_JSON_OUTPUT:
            return green_exit(session, answered_as_stream(session, once, review_result(arguments, workspace), run_once),
                              arguments)
        if once:
            answered = run_once(session, once)
            return green_exit(session, printed_review_end(session, review_result(arguments, workspace), answered), arguments)
        try:
            chat(session, share=arguments.remote, plain=arguments.plain, notice=started_update_notice(config))
        finally:
            say_how_to_resume(session)
        arguments.moving_to = session.moving_to
        return 0
    finally:
        workspace.watch_wording = agent.watch_wording(gate)
        if gate.mode == permissions.AUTO:
            workspace.stop_jobs()
            agent.settle_watch(workspace, gate.confirm_keep, terminal, wording=workspace.watch_wording)
        for problem in loaded.close():
            terminal.note(problem, "error")


def tell_sandbox_state(workspace, terminal: Terminal) -> None:
    if workspace.sandbox.problem:
        terminal.note(workspace.sandbox.problem, "error")
    elif workspace.sandbox.active:
        terminal.note(workspace.sandbox.describe())


def notifying(ask, extras, terminal: Terminal, kind: str = PERMISSION_PROMPT):
    def asked(question: str, *rest):
        if screen.is_interactive():
            outcome = extras.hook("Notification", {"message": f"{NOTIFICATION_LEADS[kind]}: {question}",
                                                   "notification_type": kind})
            for problem in outcome.problems:
                terminal.note(f"hook: {problem}", "error")
        return ask(question, *rest)

    return asked


class TrustKeepingRuleFile:
    def __init__(self, workspace, terminal: Terminal):
        self.workspace = workspace
        self.job = getattr(workspace, "review", None)
        self.folder = folder_setup(self.job.real if self.job is not None else workspace.root)
        self.tell = terminal.note
        self.rules = permissions.RuleFile(self.folder.root / permissions.PROJECT_SETTINGS, terminal.note,
                                          self.folder.root)

    def setup_still_trusted(self) -> bool:
        state = memory.trust_state(settings.config_dir(), self.folder.root, setup_fingerprint(self.folder))
        return state == memory.TRUSTED

    def add_allow(self, rule: str) -> bool:
        trusted_before = self.setup_still_trusted()
        if not self.rules.add_allow(rule):
            return False
        if not trusted_before:
            self.tell(SETUP_CHANGED_BEFORE_SAVE)
        elif problem := memory.trust(settings.config_dir(), self.folder.root, setup_fingerprint(self.folder)):
            self.tell(problem, "error")
        if self.job is not None:
            self.mirrored_into_copy()
        return True

    def mirrored_into_copy(self) -> None:
        try:
            review.mirrored(self.job, permissions.PROJECT_SETTINGS.as_posix())
        except (review.ReviewError, OSError) as error:
            self.tell(f"Couldn't copy the new rule into the copy at {self.job.copy} ({error}); it counts from the "
                      "next start.")
            return
        carry_trust(self.job.real, self.job.copy)


def project_rule_file(workspace, terminal: Terminal) -> TrustKeepingRuleFile:
    terminal.offers_rules = True
    return TrustKeepingRuleFile(workspace, terminal)


def once_runner(arguments, mode: str):
    if not getattr(arguments, "plan_then_build", False):
        return handle_once
    return lambda session, request: plan_then_build(session, request, mode)


def plan_then_build(session: Session, request: str, mode: str) -> bool:
    problem = plan_build.phase_problem(session)
    if problem:
        session.terminal.note(problem, "error")
        return False
    session.gate.mode = permissions.PLAN
    session.gate.review = lambda plan: (permissions.build_decision(mode), "")
    answered = handle_once(session, request)
    if session.workspace.plan is None:
        if session.last_saved_plan is None:
            session.terminal.note(plan_build.NOT_PRESENTED, "error")
        return False
    return answered


def answered_quietly(session: Session, request: str, run_once=None) -> bool:
    shown, session.terminal.out = session.terminal.out, io.StringIO()
    try:
        return (run_once or handle_once)(session, request)
    finally:
        session.terminal.out = shown


def review_result(arguments, workspace) -> str:
    wanted = getattr(arguments, "review_result", None)
    return wanted if wanted and getattr(workspace, "review", None) is not None else ""


def review_end(session: Session, wanted: str, answered: bool) -> tuple[str, bool]:
    return review.headless_end(session.workspace, wanted, answered) if wanted else ("", True)


def printed_review_end(session: Session, wanted: str, answered: bool) -> int:
    said, worked = review_end(session, wanted, answered)
    if said:
        session.terminal.show_output(said + "\n")
    return 0 if answered and worked else FAILED


def green_exit(session: Session, code: int, arguments) -> int:
    if code or not getattr(arguments, "require_green_checks", False) or checks.contract_is_green(session.workspace):
        return code
    return CHECKS_NOT_GREEN


def result_event(session: Session, answered: bool, wanted: str = "") -> dict:
    last = str(session.messages[-1].get("content") or "") if answered else ""
    result = session.first_answer if answered and session.wake_failed else last
    event = {"type": "result", "is_error": not answered, "result": result, "session_id": session.saved.id,
             "model": session.client.model, "checks": checks.contract_entries(session.workspace),
             "checks_green": checks.contract_is_green(session.workspace)}
    planned = plans.summary(session.workspace) or (
        plans.summary_of(session.last_saved_plan) if session.last_saved_plan is not None else None)
    if planned is not None:
        event["plan"] = planned
    said, worked = review_end(session, wanted, answered)
    if wanted:
        event.update({"review_result": wanted, "review": said, "is_error": not (answered and worked)})
    return event


def answered_as_json(session: Session, request: str, wanted: str = "", run_once=None) -> int:
    answered = answered_quietly(session, request, run_once)
    event = result_event(session, answered, wanted)
    JsonLines(session.terminal.out).write(event)
    return FAILED if event["is_error"] else 0


def answered_as_stream(session: Session, request: str, wanted: str = "", run_once=None) -> int:
    events = JsonLines(session.terminal.out)
    offered = [definition["function"]["name"] for definition in session.offered()]
    events.write({"type": "system", "subtype": "init", "session_id": session.saved.id, "model": session.client.model,
                  "cwd": str(session.workspace.root), "permission_mode": session.gate.mode, "tools": offered})
    session.terminal.events = events
    try:
        answered = answered_quietly(session, request, run_once)
    finally:
        session.terminal.events = None
    event = result_event(session, answered, wanted)
    events.write(event)
    return FAILED if event["is_error"] else 0


def chosen_search(client, config, terminal: Terminal):
    try:
        return websearch.searcher(client, config.search_with or websearch.DESKTOP)
    except brain.BrainError as error:
        terminal.note(f"{error} Searching through Arty's desktop instead.", "error")
        return client.search_web


def session_extras(workspace, trusted: bool, terminal: Terminal, search, looks=None, replaced_servers=()):
    personal = settings.config_dir()
    found_hooks, problems = hooks.load(personal, workspace, trusted)
    wanted, trouble = mcp.configs(personal, workspace, trusted)
    problems += trouble
    problems += [f"The MCP server {config.name} from your settings isn't started in this session: the editor gives one "
                 f"of that name, which replaces it." for config in wanted if config.name in replaced_servers]
    wanted = [config for config in wanted if config.name not in replaced_servers]
    found_helpers, trouble = helpers.find(personal, workspace, trusted)
    problems += trouble
    found_skills = skills.find(personal, workspace, trusted)
    problems += own_files.untold(workspace)
    hub = mcp.Hub(workspace, sign_ins_store=sign_ins.Store(personal))
    if wanted:
        terminal.note(f"Starting MCP servers: {', '.join(config.name for config in wanted)}")
        problems += hub.start(wanted)
    for problem in problems:
        terminal.note(view.readable(problem), "error")
    return extras_module.Extras(hooks=found_hooks, skills=found_skills, hub=hub,
                                search=search, helpers=found_helpers, looks=looks)


if __name__ == "__main__":
    sys.exit(main())
