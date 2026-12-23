import inspect
import re
import threading
import time

import pytest

from arty_cli import at_once, chat_session, cli, commands, context_view, conversation, look, own_files, permissions, review, suggest, tui, view
from tests.scripted import ScriptedBrain, project, session_for
from tests.test_tui import CTRL_C, DOWN, ESCAPE, PATIENCE_SECONDS, plain, started, typed_text, until

assert project and started
COMMAND_NAME = re.compile(r'"(/[a-z]+)"')
FORMS = [f"{name} {form}".strip() for name, forms in at_once.SHOWN_AT_ONCE.items() for form in forms or ("alpha",)]
VIEWING_SECONDS = 2


def every_command():
    named = set(COMMAND_NAME.findall(inspect.getsource(chat_session.Session.command)))
    return named | set(suggest.slash_choices(chat_session.HELP_GROUPS, {})) | set(review.COMMANDS) | set(commands.BUILT_IN)


def busy_session(folder):
    (folder / "a.txt").write_text("alpha\n")
    brain = ScriptedBrain([[("read_file", {"path": "a.txt"})], "Done."])
    session = session_for(folder, brain, mode=permissions.DEFAULT)
    assert session.ask("read a.txt")
    session.workspace.todos = [{"text": "Read a.txt", "status": "done"}]
    return session


def state_of(session, folder):
    return {"messages": [dict(message) for message in session.messages], "todos": list(session.workspace.todos),
            "mode": session.gate.mode, "model": session.client.model, "saved": session.saved.path.read_text(),
            "told": dict(session.workspace.left_out), "rules": chat_session.rules_level(session.workspace),
            "turns": list(session.turns), "undo": list(session.workspace.checkpoints),
            "files": {path: path.read_bytes() for path in folder.parent.rglob("*") if path.is_file()},
            "shown": (session.terminal.out.getvalue(), session.terminal.err.getvalue()),
            "asked": len(session.client.prompts)}


def test_every_command_is_sorted_into_shown_at_once_or_waiting():
    shown, waiting = set(at_once.SHOWN_AT_ONCE), set(at_once.WAITING)
    assert shown | waiting == every_command() and not shown & waiting


@pytest.mark.parametrize("line", ["/help", "?", "/status", "/todos", "/memory", "/context", "/helpers", "/hooks", "/skills",
                                  "/permissions", "/last", "/mode", "/rules", "/learned", "/plan list"])
def test_commands_that_only_show_something_run_at_once(line):
    assert at_once.is_shown_at_once(line)


@pytest.mark.parametrize("line", ["/context 16k", "/context auto", "/mode auto", "/rules off", "/learned forget all", "/plan",
                                  "/plan build", "/rewind 1", "/model", "/diff", "/apply", "/mcp", "/resume", "/exit",
                                  "/mine", "/statuses", "/help\nme", "look at /status", "!ls", "# note", ""])
def test_everything_else_waits(line):
    assert not at_once.is_shown_at_once(line)


@pytest.mark.parametrize("line", FORMS)
def test_a_command_shown_at_once_changes_nothing(project, line):
    session = busy_session(project)
    before = state_of(session, project)
    lines = session.shown_lines(line)
    assert lines and not any(line.startswith("Unknown command") for line in lines)
    assert state_of(session, project) == before


def test_the_lines_shown_are_those_the_command_prints_when_it_waits(project):
    session = busy_session(project)
    shown = session.shown_lines("/status")
    already = len(session.terminal.err.getvalue().splitlines())
    session.command("/status")
    assert shown == session.terminal.err.getvalue().splitlines()[already:]


def test_context_is_a_view_with_no_slider(project, monkeypatch):
    session = busy_session(project)
    monkeypatch.setattr(chat_session.screen, "is_interactive", lambda: True)
    monkeypatch.setattr(cli.sys, "stdout", tui.Scroll(lambda line: None))
    monkeypatch.setattr(chat_session.slider_prompt, "ask", lambda slider: pytest.fail("a slider opened"))
    assert session.shown_lines("/context") == context_view.lines(session)


def test_views_are_safe_while_the_worker_changes_what_they_read(project):
    session = busy_session(project)
    problems, looked = [], []
    ending = time.monotonic() + VIEWING_SECONDS

    def look_around():
        while time.monotonic() < ending:
            for line in FORMS:
                lines = session.shown_lines(line)
                looked.append(line)
                problems.extend(shown for shown in lines if shown.startswith(at_once.TROUBLE))

    viewers = [threading.Thread(target=look_around) for _ in range(2)]
    for viewer in viewers:
        viewer.start()
    number = 0
    while time.monotonic() < ending:
        number += 1
        session.messages.append({"role": "user", "content": f"message {number}"})
        session.workspace.todos.append({"text": str(number), "status": "pending"})
        session.workspace.left_out[str(number)] = False
        if number % 50 == 0:
            del session.messages[3:], session.workspace.todos[1:]
            session.workspace.left_out.clear()
    for viewer in viewers:
        viewer.join(PATIENCE_SECONDS)
    assert looked and problems == []


def test_a_view_that_goes_wrong_says_so_and_leaves_the_request_alone(project, monkeypatch):
    session = busy_session(project)
    monkeypatch.setattr(chat_session.Session, "show_status", lambda self: 1 / 0)
    shown = session.shown_lines("/status")
    assert len(shown) == 1 and shown[0].startswith(at_once.TROUBLE)


def with_views(interface, *lines):
    asked = []

    def shown_lines(line):
        asked.append(line)
        return list(lines)

    interface.host.shown_lines = shown_lines
    return asked


def test_a_view_opens_in_a_panel_at_once_and_stays_out_of_the_conversation(started):
    interface, typed = started
    asked = with_views(interface, "Mode: default", "Project: here")
    with interface.working(), interface.interruptible():
        interface.scroll.write("half a rep")
        typed.send_text("/status\r")
        assert until(lambda: interface.browser is not None)
        assert asked == ["/status"] and interface.queued == [] and typed_text(interface) == ""
        shown = plain(interface.browser_text())
        assert "/status" in shown and "Mode: default" in shown and "Project: here" in shown
        interface.scroll.write("ly\n")
        assert interface.sent == ["half a reply"]
        typed.send_text(ESCAPE)
        assert until(lambda: interface.browser is None)
        assert interface.interrupted == [] and interface.busy


def test_a_view_waits_its_turn_when_arty_is_idle(started):
    interface, typed = started
    asked = with_views(interface, "Mode: default")
    typed.send_text("/status\r")
    assert interface.next_message() == "/status" and asked == [] and interface.browser is None


def test_other_commands_wait_and_the_queued_line_says_so(started, monkeypatch):
    interface, typed = started
    asked = with_views(interface, "never shown")
    monkeypatch.setattr(interface, "room", lambda: 100)
    with interface.working():
        typed.send_text("/mode auto\r")
        assert until(lambda: interface.queued == ["/mode auto"])
        assert plain(interface.queued_text()) == (
            "  queued: /mode auto · runs after this request · ctrl+x to send now")
        monkeypatch.setattr(interface, "room", lambda: 50)
        assert plain(interface.queued_text()) == "  queued: /mode auto · runs after this request"
        monkeypatch.setattr(interface, "room", lambda: 30)
        assert plain(interface.queued_text()) == "  queued: /mode auto"
    assert asked == [] and interface.browser is None


def test_a_long_view_scrolls_and_says_how_much_is_below(started):
    interface, typed = started
    with_views(interface, *(f"line {number}" for number in range(1, 41)))
    with interface.working():
        typed.send_text("/help\r")
        assert until(lambda: interface.browser is not None)
        first = plain(interface.browser_text())
        assert "line 1 " in first and "line 40" not in first and "more below" in first
        typed.send_text(DOWN)
        assert until(lambda: "line 1 " not in plain(interface.browser_text()))
        typed.send_text("\x1b[F")
        assert until(lambda: "line 40" in plain(interface.browser_text()))
        assert "more below" not in plain(interface.browser_text())
        typed.send_text("q")
        assert until(lambda: interface.browser is None)


def test_long_lines_in_a_view_wrap_instead_of_being_cut(started, monkeypatch):
    interface, _typed = started
    monkeypatch.setattr(interface, "room", lambda: 40)
    panel = tui.TextPanel("/permissions", ["word " * 20], lambda: 36)
    shown = " ".join(text for text, _number in panel.window(tui.BROWSER_ROWS))
    assert shown.split().count("word") == 20


def test_a_view_never_covers_a_question_and_opens_once_it_is_answered(started):
    interface, typed = started
    begun, go_on = threading.Event(), threading.Event()

    def slow_view(_line):
        begun.set()
        go_on.wait(PATIENCE_SECONDS)
        return ["Mode: default"]

    interface.host.shown_lines = slow_view
    with interface.working():
        typed.send_text("/status\r")
        assert begun.wait(PATIENCE_SECONDS)
        interface.open_question("Run it?", [("y", "yes"), ("n", "no")])
        go_on.set()
        assert not until(lambda: interface.browser is not None, 0.5)
        assert not interface.question.answered.is_set()
        interface.close_question()
        assert until(lambda: interface.browser is not None)
        typed.send_text(CTRL_C)
        assert until(lambda: interface.browser is None)


def test_the_session_offers_its_views_to_the_interface(project):
    session = busy_session(project)
    assert cli.SessionHost(session).shown_lines("/todos") == ["[x] Read a.txt"]


def test_the_last_step_is_shown_in_full(project):
    session = busy_session(project)
    session.terminal.last_step = view.Step("Read a.txt", "read_file", {"path": "a.txt"}, "one\ntwo")
    assert session.shown_lines("/last") == [f"{look.STEP_MARK} Read a.txt", "    one", "    two"]


def test_a_view_keeps_reading_the_conversation_it_opened_on(project):
    session = busy_session(project)
    real = session.turns[0]

    class TurnThatIsDroppedWhileRead(conversation.Turn):
        @property
        def content(self):
            session.messages.clear()
            return real.content

        @content.setter
        def content(self, _given):
            pass

    session.turns = [TurnThatIsDroppedWhileRead(real.index, real.checkpoints, real.text, real.content, real.steps,
                                                real.checks)] * 2
    assert [line[:2] for line in session.shown_lines("/rewind")[:2]] == ["1.", "2."]


def test_the_last_step_opens_in_the_panel_and_not_in_the_live_steps(project):
    session = busy_session(project)
    session.terminal.last_step = view.Step("Read a.txt", "read_file", {"path": "a.txt"}, "one")

    class LiveSteps:
        def full_step(self, _step):
            raise AssertionError("the step went to the live screen")

    session.terminal.view = LiveSteps()
    assert session.shown_lines("/last") == [f"{look.STEP_MARK} Read a.txt", "    one"]


def test_a_view_leaves_the_notes_about_left_out_files_for_the_conversation(project):
    session = busy_session(project)
    session.workspace.left_out = {"ARTY.md was left out.": False}
    assert "ARTY.md was left out." not in session.shown_lines("/mode")
    session.command("/mode")
    assert "ARTY.md was left out." in session.terminal.err.getvalue()


def test_a_view_that_finds_a_file_to_leave_out_does_not_touch_the_list_the_request_reads(project, monkeypatch):
    session = busy_session(project)
    monkeypatch.setattr(chat_session.context_view, "active_rule_files",
                        lambda apart: own_files.leave_out(apart.workspace, "ARTY.md was left out.") or [])
    session.shown_lines("/memory")
    assert session.workspace.left_out == {}


def test_a_view_leaves_the_reply_on_the_live_screen_as_it_is(project):
    session = busy_session(project)
    terminal, stopped, reset = session.terminal, [], []

    class ThinkingLine:
        def stop(self):
            stopped.append(True)

    class Flow:
        def reset(self):
            reset.append(True)

    terminal.waiting, terminal.flow, terminal.mid_line, terminal.colour = ThinkingLine(), Flow(), True, True
    assert session.shown_lines("/mode") == [f"Mode: {permissions.DEFAULT}"]
    assert terminal.mid_line and stopped == [] and reset == []
