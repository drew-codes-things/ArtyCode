import re
import shlex
import stat
import sys
import threading
import time
from contextlib import contextmanager

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Point
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import DummyOutput

from arty_cli import context, context_slider, docked, permissions, prompt_line, tools, tui, view, wake

COMMANDS = {"/model": "switch model", "/mode": "how much is asked", "/help": "this list"}
MODELS = {"arty/qwen3:14b": "14B, all tools", "arty/big-35b:latest": "35B, sees images"}
ESCAPE, CTRL_C, CTRL_D, CTRL_R, SHIFT_TAB, UP, DOWN = "\x1b", "\x03", "\x04", "\x12", "\x1b[Z", "\x1b[A", "\x1b[B"
ALT_ENTER = "\x1b\r"
PASTE_START, PASTE_END = "\x1b[200~", "\x1b[201~"


class Host:
    def __init__(self, root):
        self.root = root
        self.current = permissions.DEFAULT
        self.is_shared = False
        self.details = ("", "", None)
        self.logged = []

    def footer_details(self):
        return self.details

    def mode(self):
        return self.current

    def cycle_mode(self):
        self.current = prompt_line.next_mode(self.current)

    def shared(self):
        return self.is_shared

    def commands(self):
        return COMMANDS

    def models(self):
        return MODELS

    def steps(self):
        return self.logged

    def paint(self, text, colour):
        return text


PATIENCE_SECONDS = 10.0


def until(condition, seconds=PATIENCE_SECONDS):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def plain(fragments):
    return "".join(text for _style, text, *_rest in fragments)


def rows_text(rows):
    return [plain(row) for row in rows]


def shown_rows(interface, width, height):
    content = tui.TranscriptControl(interface.transcript, interface.live_lines).create_content(width, height)
    return [plain(content.get_line(number)) for number in range(content.line_count)]


def wheel(direction):
    return MouseEvent(Point(x=0, y=0), direction, MouseButton.NONE, frozenset())


def transcript_of(count):
    transcript = tui.Transcript()
    transcript.add_block(lambda width: [f"logo at {width}"])
    for number in range(1, count + 1):
        transcript.add_line(f"line {number}")
    return transcript


def shown_by(transcript, width=40, height=5):
    return rows_text(tui.TranscriptControl(transcript, list).create_content(width, height).get_line(number)
                     for number in range(min(height, len(transcript.rows_for(width)))))


class Clock:
    def __init__(self):
        self.ahead = 0.0

    def __call__(self):
        return time.monotonic() + self.ahead

    def advance(self, seconds):
        self.ahead += seconds


@contextmanager
def running(root, history_file=None):
    committed, interrupted, clock = [], [], Clock()
    with create_pipe_input() as typed, create_app_session(input=typed, output=DummyOutput()):
        interface = tui.Interface(Host(root), history_file, commit=committed.append,
                                  interrupt=lambda: interrupted.append(True), clock=clock)
        interface.start()
        interface.sent, interface.interrupted, interface.test_clock = committed, interrupted, clock
        try:
            yield interface, typed
        finally:
            interface.stop()


@pytest.fixture
def started(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n")
    (tmp_path / "README.md").write_text("hi\n")
    (tmp_path / ".git").mkdir()
    with running(tmp_path) as (interface, typed):
        yield interface, typed


def typed_text(interface):
    return interface.buffer.text


def test_complete_lines_go_to_the_scrollback_and_the_unfinished_one_stays_live():
    lines, redrawn = [], []
    scroll = tui.Scroll(lines.append, lambda: redrawn.append(1))
    scroll.write("Read a.py\n  └ 2 lines\nThe test fa")
    assert lines == ["Read a.py", "  └ 2 lines"] and scroll.pending == "The test fa" and redrawn
    scroll.write("ils")
    scroll.finish()
    assert lines[-1] == "The test fails" and scroll.pending == "" and scroll.isatty()


def test_a_word_moved_to_the_next_line_by_wrapping_is_taken_off_the_live_line():
    lines = []
    scroll = tui.Scroll(lines.append)
    scroll.write("it supports addi" + "\b" * 4 + "\033[K" + "\n" + "addition")
    assert lines == ["it supports "] and scroll.pending == "addition"


def test_a_line_typed_while_idle_is_the_next_message(started):
    interface, typed = started
    typed.send_text("fix the tests\r")
    assert interface.next_message() == "fix the tests"
    assert interface.queued == [] and typed_text(interface) == ""


def test_a_line_typed_while_arty_works_is_queued_and_sent_when_the_turn_ends(started):
    interface, typed = started
    with interface.working():
        typed.send_text("also run the linter\r")
        assert until(lambda: interface.queued == ["also run the linter"])
        assert plain(interface.queued_text()) == "  queued: also run the linter · ctrl+x to send now"
    assert interface.next_message() == "also run the linter"
    interface.show_request("also run the linter")
    assert interface.queued == [] and interface.sent == ["› also run the linter"]


def test_a_request_of_several_lines_is_shown_under_one_mark(started):
    interface, _typed = started
    interface.show_request("first line\nsecond line")
    assert interface.sent == ["› first line", "  second line"]


def test_escape_interrupts_only_while_a_turn_runs(started):
    interface, typed = started
    typed.send_text(ESCAPE)
    time.sleep(0.4)
    assert interface.interrupted == []
    with interface.working():
        typed.send_text(ESCAPE)
        assert until(lambda: interface.interrupted == [True])


def test_escape_stops_a_running_turn_even_with_a_slash_menu_open_and_keeps_the_draft(started):
    interface, typed = started
    with interface.working():
        typed.send_text("/mo")
        assert until(lambda: typed_text(interface) == "/mo" and interface.menu_is_open())
        typed.send_text(ESCAPE)
        assert until(lambda: interface.interrupted == [True])
    assert typed_text(interface) == "/mo"


def test_escape_closes_a_slash_menu_when_no_turn_is_running(started):
    interface, typed = started
    typed.send_text("/mo")
    assert until(lambda: typed_text(interface) == "/mo" and interface.menu_is_open())
    typed.send_text(ESCAPE)
    assert until(lambda: not interface.menu_is_open())
    assert interface.interrupted == [] and typed_text(interface) == "/mo"


def test_ctrl_c_clears_the_line_then_asks_again_before_quitting(started):
    interface, typed = started
    typed.send_text("half a thought")
    assert until(lambda: typed_text(interface) == "half a thought")
    typed.send_text(CTRL_C)
    assert until(lambda: typed_text(interface) == "")
    assert not interface.leaving
    typed.send_text(CTRL_C)
    assert until(lambda: plain(interface.bar_text()) == tui.QUIT_HINT)
    typed.send_text(CTRL_C)
    assert interface.next_message() is None and interface.leaving


def test_ctrl_d_quits_only_on_an_empty_line(started):
    interface, typed = started
    typed.send_text("abc" + CTRL_D)
    time.sleep(0.3)
    assert not interface.leaving
    typed.send_text(CTRL_C + CTRL_D)
    assert interface.next_message() is None


def test_quitting_while_a_turn_runs_interrupts_it_and_drops_what_was_queued(started):
    interface, typed = started
    with interface.working():
        typed.send_text("later\r")
        assert until(lambda: interface.queued == ["later"])
        typed.send_text(CTRL_D)
        assert until(lambda: interface.interrupted == [True])
    assert interface.next_message() is None


def test_a_slash_opens_a_menu_that_narrows_as_you_type_with_what_each_command_does(started):
    interface, typed = started
    typed.send_text("/")
    assert until(lambda: "/help" in plain(interface.menu_text()))
    typed.send_text("mo")
    assert until(lambda: "/help" not in plain(interface.menu_text()) and interface.menu_is_open())
    shown = plain(interface.menu_text())
    assert "/model  switch model" in shown and "/mode   how much is asked" in shown


def test_enter_takes_the_highlighted_command_and_a_second_enter_sends_it(started):
    interface, typed = started
    typed.send_text("/he")
    assert until(interface.menu_is_open)
    typed.send_text("\r")
    assert until(lambda: typed_text(interface) == "/help")
    assert interface.messages.empty()
    typed.send_text("\r")
    assert interface.next_message() == "/help"


def test_arrows_move_through_the_menu_and_tab_takes_the_choice(started):
    interface, typed = started
    typed.send_text("/mo")
    assert until(interface.menu_is_open)
    typed.send_text(DOWN)
    assert until(lambda: typed_text(interface) == "/mode")
    typed.send_text("\t")
    assert until(lambda: typed_text(interface) == "/mode")
    typed.send_text(CTRL_C + "/mo")
    assert until(lambda: typed_text(interface) == "/mo" and interface.menu_is_open())
    typed.send_text("\t")
    assert until(lambda: typed_text(interface) == "/model")


def test_after_slash_model_the_menu_lists_the_models(started):
    interface, typed = started
    typed.send_text("/model arty/b")
    assert until(lambda: "arty/big-35b:latest  35B, sees images" in plain(interface.menu_text()))
    assert "qwen3" not in plain(interface.menu_text())


def test_a_whole_slash_model_lists_every_model_with_what_it_does_without_a_space(started):
    interface, typed = started
    typed.send_text("/model")
    assert until(lambda: re.search(r"arty/qwen3:14b +14B, all tools", plain(interface.menu_text())))
    shown = plain(interface.menu_text())
    assert "arty/big-35b:latest  35B, sees images" in shown and "switch model" not in shown
    assert typed_text(interface) == "/model"


def test_typing_more_after_a_whole_slash_model_narrows_the_list(started):
    interface, typed = started
    typed.send_text("/model")
    assert until(lambda: "qwen3" in plain(interface.menu_text()))
    typed.send_text(" arty/b")
    assert until(lambda: "qwen3" not in plain(interface.menu_text()) and "big-35b" in plain(interface.menu_text()))


def test_enter_on_a_whole_slash_model_sends_it_instead_of_taking_the_first_model(started):
    interface, typed = started
    typed.send_text("/model")
    assert until(lambda: "qwen3" in plain(interface.menu_text()))
    typed.send_text("\r")
    assert until(lambda: not interface.messages.empty())
    assert interface.messages.get_nowait() == "/model" and typed_text(interface) == ""


def test_tab_and_the_arrows_pick_a_model_after_a_whole_slash_model(started):
    interface, typed = started
    typed.send_text("/model")
    assert until(lambda: "qwen3" in plain(interface.menu_text()))
    typed.send_text("\t")
    assert until(lambda: typed_text(interface) == "/model arty/qwen3:14b")
    typed.send_text(CTRL_C + "/model")
    assert until(lambda: typed_text(interface) == "/model" and "big-35b" in plain(interface.menu_text()))
    typed.send_text(DOWN)
    assert until(lambda: typed_text(interface) == "/model arty/big-35b:latest")
    typed.send_text("\r")
    assert until(lambda: interface.messages.empty() and typed_text(interface) == "/model arty/big-35b:latest")
    typed.send_text("\r")
    assert until(lambda: not interface.messages.empty())
    assert interface.messages.get_nowait() == "/model arty/big-35b:latest"


def test_a_whole_slash_mode_lists_the_modes(started):
    interface, typed = started
    typed.send_text("/mode")
    assert until(lambda: "plan" in plain(interface.menu_text()))
    shown = plain(interface.menu_text())
    assert "default" in shown and "looks and plans, changes nothing" in shown and "/model" not in shown
    typed.send_text("\r")
    assert until(lambda: not interface.messages.empty())
    assert interface.messages.get_nowait() == "/mode"


def test_typing_goes_on_normally_while_the_model_list_is_not_there_yet(started):
    interface, typed = started
    interface.host.models = lambda: {}
    typed.send_text("/model")
    typed.send_text(" x")
    assert until(lambda: typed_text(interface) == "/model x")


def test_a_menu_asked_for_while_the_list_is_still_loading_waits_for_it_and_then_shows_it(started):
    interface, typed = started
    arrived, waited = [], []

    def arrive(seconds):
        waited.append(seconds)
        time.sleep(0.3)
        arrived.append(True)

    interface.host.models = lambda: MODELS if arrived else {}
    interface.host.await_models = arrive
    typed.send_text("/model")
    assert until(lambda: "big-35b:latest" in plain(interface.menu_text()))
    assert waited == [tui.MODEL_WAIT_SECONDS] and typed_text(interface) == "/model"


def test_a_list_that_is_already_there_is_not_waited_for(started):
    interface, typed = started
    interface.host.await_models = lambda seconds: pytest.fail("waited for a list that was there")
    typed.send_text("/model")
    assert until(lambda: "big-35b:latest" in plain(interface.menu_text()))


def menu_stays_shut(interface, seconds=0.5):
    return not until(interface.menu_is_open, seconds)


def test_a_list_that_arrives_after_slash_model_was_typed_opens_the_menu_without_another_key(started):
    interface, typed = started
    arrived = []
    interface.host.models = lambda: MODELS if arrived else {}
    typed.send_text("/model")
    assert until(lambda: typed_text(interface) == "/model")
    assert until(lambda: menu_stays_shut(interface))
    arrived.append(True)
    interface.refresh_menu()
    assert until(lambda: "big-35b:latest" in plain(interface.menu_text()))
    assert typed_text(interface) == "/model"


def test_a_list_that_arrives_when_the_prompt_is_not_a_command_changes_nothing(started):
    interface, typed = started
    typed.send_text("look at this")
    assert until(lambda: typed_text(interface) == "look at this")
    interface.refresh_menu()
    assert not until(interface.menu_is_open, 0.5)
    assert typed_text(interface) == "look at this"


def test_a_list_that_arrives_while_a_question_is_open_leaves_it_alone(started):
    interface, typed = started
    arrived = []
    interface.host.models = lambda: MODELS if arrived else {}
    typed.send_text("/model")
    assert until(lambda: typed_text(interface) == "/model")
    until(lambda: interface.buffer.complete_state is not None, 2)
    interface.open_question("Run it?", [("y", "yes"), ("n", "no")])
    arrived.append(True)
    interface.refresh_menu()
    assert until(lambda: interface.buffer.complete_state is None)
    assert not until(interface.menu_is_open, 0.5)
    assert interface.question is not None


def test_an_at_sign_completes_file_paths_in_the_project(started):
    interface, typed = started
    typed.send_text("look at @")
    assert until(lambda: "@README.md" in plain(interface.menu_text()))
    shown = plain(interface.menu_text())
    assert "@src/" in shown and ".git" not in shown
    typed.send_text("src/a")
    assert until(lambda: plain(interface.menu_text()).strip() == "@src/app.py")
    typed.send_text("\t")
    assert until(lambda: typed_text(interface) == "look at @src/app.py")


def test_paths_outside_the_project_are_never_offered(tmp_path):
    (tmp_path / "project").mkdir()
    (tmp_path / "secret.txt").write_text("x")
    assert tui.project_paths(tmp_path / "project", "../") == []
    assert tui.project_paths(tmp_path / "project", "/etc/") == []


def test_a_trailing_backslash_or_alt_enter_adds_a_line_instead_of_sending(started):
    interface, typed = started
    typed.send_text("one\\\rtwo" + ALT_ENTER + "three\r")
    assert interface.next_message() == "one\ntwo\nthree"


def test_pasted_text_of_several_lines_stays_one_message(started):
    interface, typed = started
    typed.send_text(PASTE_START + "def f():\n    return 1" + PASTE_END)
    assert until(lambda: typed_text(interface) == "def f():\n    return 1")
    typed.send_text("\r")
    assert interface.next_message() == "def f():\n    return 1"


def test_shift_tab_cycles_the_mode_in_place_and_the_bar_follows(started):
    interface, typed = started
    assert plain(interface.bar_text()).startswith("  default mode (shift+tab to cycle) · ? for shortcuts")
    assert "esc to interrupt" not in plain(interface.bar_text())
    typed.send_text("keep this" + SHIFT_TAB)
    assert until(lambda: interface.host.current == permissions.AUTO_EDIT)
    assert plain(interface.bar_text()).startswith("  auto-edit mode") and typed_text(interface) == "keep this"
    interface.host.is_shared = True
    assert "· remote" in plain(interface.bar_text())


def test_the_status_line_names_the_step_time_and_tokens_while_it_is_shown(started):
    interface, _typed = started
    assert interface.status_text() == []
    with interface.showing("Run pytest -q", time.monotonic() - 65, lambda: 1234):
        shown = plain(interface.status_text())
        assert "Run pytest -q (1m 05s · ↓ 1.2k tokens · esc to interrupt)" in shown
    assert interface.status is None


CHOICES = [("y", "Yes"), ("a", "Yes, and don't ask again"), ("n", "No")]


def test_a_question_is_answered_with_its_letter_then_enter_and_typing_stays_out_of_the_box(started):
    interface, typed = started
    interface.open_question("Edit greet.py?", CHOICES)
    assert plain(interface.bar_text()) == tui.CHOICE_HINT
    assert interface.wait_answer(0.05) is None
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    typed.send_text("a")
    assert until(lambda: interface.question.selected == 1)
    assert f"{tui.POINTER} a  Yes, and don't ask again" in plain(interface.question_text())
    typed.send_text("\r")
    assert interface.wait_answer() == "a"
    interface.close_question()
    assert typed_text(interface) == "" and interface.messages.empty()


def watch_the_drop(interface) -> threading.Event:
    dropped = threading.Event()
    drop_typed_ahead = interface.drop_typed_ahead

    def drop_and_tell():
        drop_typed_ahead()
        dropped.set()

    interface.drop_typed_ahead = drop_and_tell
    return dropped


def settled_question(interface, text, choices):
    dropped = watch_the_drop(interface)
    interface.open_question(text, choices)
    assert dropped.wait(PATIENCE_SECONDS)


def test_arrows_choose_too_and_escape_refuses(started):
    interface, typed = started
    settled_question(interface, "Run: pytest -q", CHOICES)
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    typed.send_text(DOWN + DOWN + DOWN + UP + "\r")
    assert interface.wait_answer(3) == "a"
    interface.close_question()
    settled_question(interface, "Run: pytest -q", CHOICES)
    typed.send_text(ESCAPE)
    assert interface.wait_answer() == "n"
    assert interface.interrupted == []


def test_choosing_from_a_list_with_no_refusal_gives_nothing_on_escape(started):
    interface, typed = started
    answers, dropped = [], watch_the_drop(interface)
    asker = threading.Thread(target=lambda: answers.append(interface.choose("Which model?", [("1", "a"), ("2", "b")])))
    asker.start()
    assert until(interface.is_choosing) and dropped.wait(PATIENCE_SECONDS)
    typed.send_text(ESCAPE)
    asker.join(PATIENCE_SECONDS)
    assert answers == [None] and interface.question is None


def test_a_typed_answer_uses_the_box_and_gives_back_what_was_being_written(started):
    interface, typed = started
    typed.send_text("my draft")
    assert until(lambda: typed_text(interface) == "my draft")
    answers = []
    asker = threading.Thread(target=lambda: answers.append(interface.line("What should Arty do instead?")))
    asker.start()
    assert until(lambda: interface.wants_line and typed_text(interface) == "")
    assert plain(interface.bar_text()) == tui.LINE_HINT
    typed.send_text("use tabs\r")
    asker.join(PATIENCE_SECONDS)
    assert answers == ["use tabs"] and interface.messages.empty()
    assert until(lambda: typed_text(interface) == "my draft")


def test_answers_for_a_shared_chat_are_polled_from_the_question(started):
    interface, typed = started
    lines = interface.answer_lines()
    interface.open_question("Edit a.py?", CHOICES)
    assert lines.line(0.05) is None
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    typed.send_text("y\r")
    assert until(lambda: interface.question.answered.is_set())
    assert lines.line(0.05) == "y"
    lines.discard()


def test_up_brings_back_earlier_requests_kept_for_the_project_between_sessions(tmp_path):
    kept = tui.history_path(tmp_path / "config", tmp_path)
    with running(tmp_path, kept) as (interface, typed):
        typed.send_text("first request\r")
        assert interface.next_message() == "first request"
    with running(tmp_path, kept) as (interface, typed):
        assert until(lambda: "first request" in interface.buffer.history.get_strings(), PATIENCE_SECONDS)
        typed.send_text(UP)
        assert until(lambda: typed_text(interface) == "first request")
        typed.send_text("\r")
        assert interface.next_message() == "first request"


def test_ctrl_r_searches_the_earlier_requests(tmp_path):
    kept = tui.history_path(tmp_path / "config", tmp_path)
    with running(tmp_path, kept) as (interface, typed):
        typed.send_text("fix the login test\r")
        typed.send_text("add a dry run flag\r")
        assert [interface.next_message(), interface.next_message()] == ["fix the login test", "add a dry run flag"]
        typed.send_text(CTRL_R)
        assert until(lambda: interface.app.layout.is_searching)
        typed.send_text("login\r")
        assert until(lambda: typed_text(interface) == "fix the login test")
        typed.send_text("\r")
        assert interface.next_message() == "fix the login test"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_the_kept_requests_are_readable_only_by_you_and_separate_per_project(tmp_path):
    here = tui.history_path(tmp_path / "config", tmp_path / "a")
    there = tui.history_path(tmp_path / "config", tmp_path / "b")
    assert here != there and here.parent == tmp_path / "config" / tui.HISTORY_FOLDER
    assert stat.S_IMODE(here.stat().st_mode) == 0o600


def test_an_interface_that_cannot_start_says_why(tmp_path, monkeypatch):
    monkeypatch.setattr(tui.Interface, "build", lambda self: (_ for _ in ()).throw(OSError("no console here")))
    with pytest.raises(tui.InterfaceError, match="no console here"):
        tui.Interface(Host(tmp_path), commit=lambda line: None).start()


def test_queued_lines_can_be_taken_mid_turn_leaving_commands_for_later(started):
    interface, typed = started
    with interface.working():
        typed.send_text("also handle division by zero\r")
        typed.send_text("/status\r")
        assert until(lambda: len(interface.queued) == 2)
        taken = interface.take_queued(lambda text: not text.startswith("/"))
        assert taken == ["also handle division by zero"]
        assert interface.queued == ["/status"] and interface.sent == ["› also handle division by zero"]
    assert interface.next_message() == "/status"


def test_the_footer_names_the_model_branch_and_context_room_and_drops_extras_when_narrow():
    room = context.ContextRoom(8_400, 19_600)
    left, right = tui.footer_pieces(permissions.DEFAULT, False, "arty/qwen3:14b", "main", room, 120)
    assert plain(left) == "  default mode (shift+tab to cycle) · ? for shortcuts"
    assert plain(right) == "arty/qwen3:14b · ⎇ main · 8.4k / 19.6k · 57% context left"
    left, right = tui.footer_pieces(permissions.AUTO_EDIT, True, "arty/qwen3:14b", "main", room, 46)
    assert plain(left) + "  " + plain(right) == "  auto-edit mode · remote  57% context left"
    assert tui.fragment_width(left) + tui.fragment_width(right) <= 46
    small = context.ContextRoom(1_200, 12_000)
    left, right = tui.footer_pieces(permissions.DEFAULT, False, "arty/demo-coder", "shell-look", small, 80)
    assert plain(left) == "  default mode · ? for shortcuts" and plain(right) == "⎇ shell-look · 1.2k / 12.0k · 90% context left"
    left, right = tui.footer_pieces(permissions.DEFAULT, False, "arty/demo-coder", "shell-look", small, 79)
    assert plain(right) == "1.2k / 12.0k · 90% context left"


def test_the_footer_shows_no_context_when_it_is_unknown():
    left, right = tui.footer_pieces(permissions.DEFAULT, False, "arty/qwen3:14b", "main", None, 120)
    assert plain(right) == "arty/qwen3:14b · ⎇ main"


def test_the_footer_shows_what_the_host_reports(started, monkeypatch):
    interface, _typed = started
    monkeypatch.setattr(interface, "room", lambda: 110)
    interface.host.details = ("arty/big-35b:latest", "shell-look", context.ContextRoom(3_100, 24_000))
    shown = plain(interface.bar_text())
    assert shown.rstrip().endswith("arty/big-35b:latest · ⎇ shell-look · 3.1k / 24.0k · 87% context left")


def test_the_footer_shortens_a_long_hugging_face_model_name():
    assert tui.footer_model("arty/hf.co/owner" "/Big-A3B-GGUF:IQ4_XS") == "arty/Big-A3B"
    assert tui.footer_model("hf.co/owner/Tiny-gguf:Q8_0") == "Tiny"
    assert tui.footer_model("arty/qwen3:14b") == "arty/qwen3:14b"
    assert tui.footer_model("outside/hf.co/odd") == "outside/hf.co/odd"


def test_a_question_mark_in_an_empty_box_opens_the_shortcuts_and_escape_closes_them(started):
    interface, typed = started
    typed.send_text("?")
    assert until(lambda: interface.shortcuts_open)
    assert typed_text(interface) == "" and "shift+tab" in plain(interface.shortcuts_text())
    assert plain(interface.bar_text()) == tui.SHORTCUTS_HINT
    typed.send_text(ESCAPE)
    assert until(lambda: not interface.shortcuts_open)
    typed.send_text("why?")
    assert until(lambda: typed_text(interface) == "why?") and not interface.shortcuts_open


def test_enter_on_the_shortcuts_asks_for_the_full_help(started):
    interface, typed = started
    typed.send_text("?")
    assert until(lambda: interface.shortcuts_open)
    typed.send_text("\r")
    assert interface.next_message() == "/help" and not interface.shortcuts_open


def test_typing_closes_the_shortcuts_and_keeps_what_was_typed(started):
    interface, typed = started
    typed.send_text("?")
    assert until(lambda: interface.shortcuts_open)
    typed.send_text("f")
    assert until(lambda: typed_text(interface) == "f") and not interface.shortcuts_open


def test_the_empty_box_shows_a_placeholder_that_changes_while_arty_works(started):
    interface, _typed = started
    assert interface.placeholder() == tui.PLACEHOLDER
    with interface.working():
        assert interface.placeholder() == tui.BUSY_PLACEHOLDER


def test_the_placeholder_is_only_drawn_on_an_empty_first_line():
    placeholder = tui.Placeholder(lambda: "Ask")

    class Typed:
        def __init__(self, text, lineno=0, width=80):
            self.document = type("Document", (), {"text": text})()
            self.fragments, self.lineno, self.width = [("", text)], lineno, width

    assert plain(placeholder.apply_transformation(Typed("")).fragments) == "Ask"
    assert plain(placeholder.apply_transformation(Typed("x")).fragments) == "x"
    assert plain(placeholder.apply_transformation(Typed("", lineno=1)).fragments) == ""
    narrow = tui.Placeholder(lambda: tui.PLACEHOLDER)
    assert plain(narrow.apply_transformation(Typed("", width=30)).fragments) == tui.SHORT_PLACEHOLDER
    assert plain(narrow.apply_transformation(Typed("", width=5)).fragments) == ""


def test_a_permission_question_is_a_bordered_panel_with_its_choices(started):
    interface, _typed = started
    interface.open_question("Run: pytest -q?", CHOICES)
    rows = plain(interface.question_text()).split("\n")
    assert rows[0].startswith("╭─ Arty asks ") and rows[-1].startswith("╰") and rows[-1].endswith("╯")
    assert rows[1].startswith("│ Run: pytest -q?") and rows[1].endswith("│")
    assert any("  y  Yes" in row for row in rows) and tui.POINTER not in plain(interface.question_text())
    assert len({len(row) for row in rows}) == 1
    interface.pick_choice("y")
    assert f"{tui.POINTER} y  Yes" in plain(interface.question_text())


def test_a_long_question_wraps_inside_the_panel_at_phone_width(started, monkeypatch):
    interface, _typed = started
    monkeypatch.setattr(interface, "room", lambda: 45)
    interface.open_question("Run: python3 -c \"for n in range(1, 41): print(n)\"?", CHOICES)
    rows = plain(interface.question_text()).split("\n")
    assert all(len(row) == 45 for row in rows) and len(rows) > len(CHOICES) + 3
    assert "…" not in plain(interface.question_text())
    assert plain(interface.bar_text()) == tui.SHORT_CHOICE_HINT


def test_the_status_line_has_a_spinner_a_label_and_dim_details(started):
    interface, _typed = started
    with interface.showing("Run pytest -q", time.monotonic() - 3, lambda: 0):
        styles = [style for style, _text, *_rest in interface.status_text()]
        assert styles[0] == "class:spinner" and "class:status-label" in styles and styles[-1] == "class:dim"


def test_ctrl_o_asks_the_host_for_the_full_last_step(started):
    interface, typed = started
    asked = []
    interface.host.expand = lambda: asked.append(True)
    typed.send_text("\x0f")
    assert until(lambda: asked == [True])


def test_a_request_after_earlier_output_gets_a_blank_line_before_it(started):
    interface, _typed = started
    interface.scroll.write("● Read a.py\n")
    interface.show_request("next")
    assert interface.sent == ["● Read a.py", "", "› next"]


def test_a_live_answer_line_is_shown_until_it_is_finished(started):
    interface, _typed = started
    interface.show_partial("● The fix is")
    assert interface.live_lines() == ["● The fix is"]
    assert rows_text(interface.transcript.rows_for(80)) == [] and shown_rows(interface, 80, 10)[-1] == "● The fix is"


def test_the_bell_rings_through_the_interface_output(started):
    interface, _typed = started
    rung = []
    interface.app.output.bell = lambda: rung.append(True)
    interface.ring()
    assert until(lambda: rung == [True])


def test_a_narrow_status_line_drops_details_before_it_cuts_the_label():
    spinner, label, details = tui.status_parts(0, 65, "Run python3 -m pytest -q tests", 1234, 45)
    assert label == "Run python3 -m pytest -q tests" and details == " (1m 05s)"
    spinner, label, details = tui.status_parts(0, 65, "Run pytest -q", 1234, 100)
    assert details == " (1m 05s · ↓ 1.2k tokens · esc to interrupt)"
    assert len(spinner) + 1 + len(label) + len(details) <= 100


def test_the_interface_takes_the_alternate_screen_with_the_mouse_and_puts_it_back_when_it_stops(started):
    interface, _typed = started
    assert interface.app.full_screen and interface.app.mouse_support()


def test_a_short_conversation_starts_at_the_top_with_its_header_first():
    transcript = transcript_of(2)
    assert shown_by(transcript, height=10) == ["logo at 40", "line 1", "line 2"]


def test_a_long_conversation_follows_the_newest_lines_so_the_header_scrolls_away():
    transcript = transcript_of(20)
    assert shown_by(transcript) == ["line 16", "line 17", "line 18", "line 19", "line 20"]
    transcript.add_line("line 21")
    assert shown_by(transcript)[-1] == "line 21" and not transcript.is_scrolled()


def test_paging_up_holds_the_view_while_new_lines_arrive_and_paging_down_returns_to_the_newest():
    transcript = transcript_of(20)
    shown_by(transcript)
    transcript.page(-1)
    assert shown_by(transcript) == ["line 13", "line 14", "line 15", "line 16", "line 17"]
    transcript.add_line("line 21")
    assert shown_by(transcript)[0] == "line 13" and transcript.rows_below() == 4
    transcript.page(1)
    transcript.page(1)
    assert shown_by(transcript)[-1] == "line 21" and not transcript.is_scrolled()


def test_scrolling_stops_at_the_header_and_never_goes_past_it():
    transcript = transcript_of(20)
    shown_by(transcript)
    for _page in range(20):
        transcript.page(-1)
    assert shown_by(transcript)[0] == "logo at 40"


def test_the_mouse_wheel_scrolls_the_conversation_three_rows_at_a_time():
    transcript = transcript_of(20)
    control = tui.TranscriptControl(transcript, list)
    control.create_content(40, 5)
    assert control.mouse_handler(wheel(MouseEventType.SCROLL_UP)) is None
    assert shown_by(transcript)[-1] == "line 17"
    control.mouse_handler(wheel(MouseEventType.SCROLL_DOWN))
    assert shown_by(transcript)[-1] == "line 20"
    assert control.mouse_handler(wheel(MouseEventType.MOUSE_UP)) is NotImplemented


def test_a_block_is_drawn_again_for_the_new_width_and_long_lines_wrap_to_it():
    transcript = transcript_of(0)
    transcript.add_line("x" * 30)
    assert rows_text(transcript.rows_for(40)) == ["logo at 40", "x" * 30]
    assert rows_text(transcript.rows_for(12)) == ["logo at 12", "x" * 12, "x" * 12, "x" * 6]


def test_a_row_keeps_runs_of_one_style_together_not_one_piece_per_character():
    rows = tui.screen_rows("x" * 78 + "\033[31mred\033[0m", 200)
    assert len(rows[0]) == 2 and plain(rows[0]) == "x" * 78 + "red"


def test_the_conversation_keeps_only_the_newest_lines_once_it_is_very_long():
    transcript = transcript_of(tui.MAX_KEPT_ENTRIES + 500)
    assert len(transcript.entries) == tui.MAX_KEPT_ENTRIES
    assert rows_text(transcript.rows_for(40))[-1] == f"line {tui.MAX_KEPT_ENTRIES + 500}"
    assert len(transcript.rows_for(40)) == tui.MAX_KEPT_ENTRIES

def test_colours_and_wide_characters_and_tabs_are_kept_when_a_line_is_cut():
    rows = tui.screen_rows("\033[31mred\033[0m\tend", 40)
    assert plain(rows[0]) == "red     end" and rows[0][0][0] != ""
    assert rows_text(tui.screen_rows("日本語", 4)) == ["日本", "語"]


def test_page_keys_scroll_the_conversation_and_enter_brings_it_back_to_the_newest(started):
    interface, typed = started
    for number in range(60):
        interface.scroll.write(f"line {number}\n")
    assert until(lambda: interface.transcript.total == 60)
    typed.send_text("\x1b[5~")
    assert until(interface.transcript.is_scrolled)
    assert until(lambda: "more lines below" in plain(interface.scrolled_text()))
    typed.send_text("next\r")
    assert until(lambda: not interface.transcript.is_scrolled())


def test_a_question_brings_the_conversation_back_to_the_newest_lines(started):
    interface, _typed = started
    interface.transcript.top = 0
    interface.open_question("Edit a.py?", [("y", "Yes"), ("n", "No")])
    assert not interface.transcript.is_scrolled()
    interface.close_question()


def test_printed_output_and_the_header_land_in_the_conversation(started):
    interface, _typed = started
    interface.show_block(lambda width: [f"header {width}"])
    interface.stray.write("printed by a library\n")
    assert rows_text(interface.transcript.rows_for(50)) == ["header 50", "printed by a library"]


def test_a_stuck_interface_still_leaves_the_alternate_screen(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(tui, "JOIN_SECONDS", 0.05)
    with create_pipe_input() as typed, create_app_session(input=typed, output=DummyOutput()):
        interface = tui.Interface(Host(tmp_path), commit=lambda line: None)
        interface.start()
        output = interface.app.output
        for name in ("disable_mouse_support", "quit_alternate_screen", "reset_attributes", "show_cursor", "flush"):
            monkeypatch.setattr(output, name, lambda name=name: calls.append(name))
        monkeypatch.setattr(interface, "leave", lambda: None)
        interface.stop()
        assert {"disable_mouse_support", "quit_alternate_screen", "show_cursor", "flush"} <= set(calls)
        interface.app.loop.call_soon_threadsafe(interface.app.exit)
        interface.thread.join(PATIENCE_SECONDS)


KEYS_LAND_SECONDS = 0.15
GIT_PUSH_CHOICES = [("y", "Yes"), ("a", "Yes, and don't ask again for `git push`"),
                    ("s", "Yes, and save a rule for `git push`"), ("n", "No")]


def opened_while_typing(interface, typed, text="Run: git push --force origin main"):
    typed.send_text("and al")
    assert until(lambda: typed_text(interface) == "and al")
    interface.open_question(text, GIT_PUSH_CHOICES)


def keys_land(interface, typed, keys):
    typed.send_text(keys)
    time.sleep(KEYS_LAND_SECONDS)


@pytest.mark.parametrize("typed_ahead", ["\r", "and also fix the tests\r", "thanks\r", "no wait\r", "y\r", "a\r"])
def test_keys_typed_straight_after_a_question_opens_never_answer_it(started, typed_ahead):
    interface, typed = started
    with interface.working():
        opened_while_typing(interface, typed)
        keys_land(interface, typed, typed_ahead)
        assert interface.wait_answer(0.2) is None
        assert interface.question.selected is None
    interface.close_question()


def test_keys_typed_without_a_pause_after_the_question_settles_still_do_not_answer_it(started):
    interface, typed = started
    opened_while_typing(interface, typed)
    keys_land(interface, typed, "and also")
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    keys_land(interface, typed, " fix it")
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS / 4)
    keys_land(interface, typed, "s\r")
    assert interface.wait_answer(0.2) is None and interface.question.selected is None


def test_enter_alone_never_picks_a_choice_even_after_a_pause(started):
    interface, typed = started
    interface.open_question("Run: git push --force origin main", GIT_PUSH_CHOICES)
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    keys_land(interface, typed, "\r")
    assert interface.wait_answer(0.2) is None
    assert f"{tui.POINTER} y" not in plain(interface.question_text())


def test_a_letter_that_is_not_a_choice_drops_the_selection_so_typing_yes_does_not_save(started):
    interface, typed = started
    interface.open_question("Run: git push --force origin main", GIT_PUSH_CHOICES)
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    keys_land(interface, typed, "yes\r")
    assert interface.wait_answer(0.2) is None and interface.question.selected is None


def test_after_a_pause_a_letter_then_enter_answers_and_escape_always_refuses(started):
    interface, typed = started
    opened_while_typing(interface, typed)
    keys_land(interface, typed, "thanks")
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    keys_land(interface, typed, "n")
    assert until(lambda: interface.question.selected == 3)
    typed.send_text("\r")
    assert interface.wait_answer(3) == "n"
    interface.close_question()
    settled_question(interface, "Run: git push --force origin main", GIT_PUSH_CHOICES)
    typed.send_text(ESCAPE)
    assert interface.wait_answer(3) == "n"
    interface.close_question()
    assert typed_text(interface) == "and al"


def test_text_between_the_zero_width_marks_never_reaches_the_terminal_raw():
    rows = tui.screen_rows("\x01\x1b]52;c;cHduZWQ=\x07\x02ok", 80)
    assert all("ZeroWidthEscape" not in style and "\x1b" not in text for row in rows for style, text in row)
    assert rows_text(rows) == ["ok"]


HOME, END, BACKSPACE = "\x1b[H", "\x1b[F", "\x7f"
MODEL_CHOICES = [("1", "arty/qwen3:14b  14B"), ("2", "arty/big-35b  35B"), ("3", "own/Paint  coder"),
                 ("4", "own/Sketch  helper")]


def open_model_picker(interface, start="2"):
    dropped = watch_the_drop(interface)
    interface.open_question("Model: arty/big-35b. Switch to which?", MODEL_CHOICES, searchable=True, start=start)
    assert dropped.wait(PATIENCE_SECONDS)
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)


def question_lines(interface):
    return plain(interface.question_text()).split("\n")


def shown_choice_rows(interface):
    return [line for line in question_lines(interface) if re.search(r"(arty/|own/|model-)", line)
            and not line.lstrip("│ ").startswith(("Model:", "Filter:"))]


def highlighted(interface):
    return [row for row in shown_choice_rows(interface) if tui.POINTER in row]


def settle_keys(typed, text):
    typed.send_text(text)
    time.sleep(0.2)


def test_the_model_picker_starts_on_the_current_model_marked_with_a_pointer(started):
    interface, _typed = started
    open_model_picker(interface)
    marked = highlighted(interface)
    assert len(marked) == 1 and "arty/big-35b" in marked[0]


def test_down_and_up_move_the_highlight_and_enter_picks_it(started):
    interface, typed = started
    open_model_picker(interface)
    settle_keys(typed, DOWN + DOWN + UP + "\r")
    assert interface.wait_answer(3) == "3"


def test_home_and_end_jump_to_the_first_and_last_model(started):
    interface, typed = started
    open_model_picker(interface)
    settle_keys(typed, END + "\r")
    assert interface.wait_answer(3) == "4"
    interface.close_question()
    open_model_picker(interface)
    settle_keys(typed, HOME + "\r")
    assert interface.wait_answer(3) == "1"


def test_moving_past_either_end_wraps_round(started):
    interface, typed = started
    open_model_picker(interface, start="4")
    settle_keys(typed, DOWN + "\r")
    assert interface.wait_answer(3) == "1"
    interface.close_question()
    open_model_picker(interface, start="1")
    settle_keys(typed, UP + "\r")
    assert interface.wait_answer(3) == "4"


def test_typing_filters_the_list_and_enter_picks_the_first_match(started):
    interface, typed = started
    open_model_picker(interface)
    settle_keys(typed, "own/")
    assert until(lambda: len(shown_choice_rows(interface)) == 2)
    assert highlighted(interface)
    settle_keys(typed, "ske")
    assert until(lambda: len(shown_choice_rows(interface)) == 1)
    settle_keys(typed, "\r")
    assert interface.wait_answer(3) == "4"


def test_typing_fast_is_not_dropped_as_typed_ahead_text(started):
    interface, typed = started
    open_model_picker(interface)
    typed.send_text("paint")
    assert until(lambda: interface.question.typed_filter == "paint")


def test_backspace_widens_the_filter_again(started):
    interface, typed = started
    open_model_picker(interface)
    settle_keys(typed, "paintx")
    assert until(lambda: shown_choice_rows(interface) == [])
    settle_keys(typed, BACKSPACE)
    assert until(lambda: len(shown_choice_rows(interface)) == 1)


def test_enter_with_nothing_matching_picks_nothing(started):
    interface, typed = started
    open_model_picker(interface)
    settle_keys(typed, "zzz\r")
    assert interface.wait_answer(0.3) is None


def test_escape_cancels_without_choosing(started):
    interface, typed = started
    open_model_picker(interface)
    settle_keys(typed, ESCAPE)
    assert interface.wait_answer(3) == ""


def test_control_c_cancels_the_picker(started):
    interface, typed = started
    open_model_picker(interface)
    settle_keys(typed, CTRL_C)
    assert interface.wait_answer(3) == ""
    assert interface.interrupted == []


def test_a_small_window_shows_fewer_rows_and_scrolls_to_keep_the_highlight_in_view(started, monkeypatch):
    interface, typed = started
    many = [(str(number), f"model-{number}") for number in range(1, 31)]
    monkeypatch.setattr(interface, "choice_rows", lambda: 3)
    dropped = watch_the_drop(interface)
    interface.open_question("Pick", many, searchable=True, start="1")
    assert dropped.wait(PATIENCE_SECONDS)
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    assert len(shown_choice_rows(interface)) == 3
    settle_keys(typed, END)
    assert until(lambda: "model-30" in shown_choice_rows(interface)[-1])
    rows = shown_choice_rows(interface)
    assert len(rows) == 3 and "model-30" in rows[-1] and tui.POINTER in rows[-1]


def test_the_other_questions_still_take_letters_and_do_not_filter(started):
    interface, typed = started
    settled_question(interface, "Run: pytest -q", CHOICES)
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    typed.send_text("a\r")
    assert interface.wait_answer(3) == "a"


def test_the_picker_hint_tells_about_typing_to_filter(started):
    interface, _typed = started
    open_model_picker(interface)
    assert "type to filter" in plain(interface.bar_text())


CTRL_O, PAGE_UP, PAGE_DOWN = "\x0f", "\x1b[5~", "\x1b[6~"


def logged_steps(count=3):
    steps = [view.Step("Read a.py", "read_file", {"path": "a.py"}, "1\tx = 1\n2\ty = 2")]
    steps += [view.Step(f"Run job-{number}", "run_command", {"command": f"job-{number}"},
                        "\n".join(f"job-{number} line {row}" for row in range(1, 41)) + "\n[exit code 0]")
              for number in range(1, count)]
    return steps


def browsed(interface):
    return plain(interface.browser_text()).split("\n")


def open_steps(interface, typed, steps):
    interface.host.logged = steps
    typed.send_text(CTRL_O)
    assert until(lambda: interface.browser is not None)


def test_ctrl_o_opens_every_step_collapsed_with_the_latest_picked_and_marked(started):
    interface, typed = started
    open_steps(interface, typed, logged_steps())
    rows = browsed(interface)
    marked = [row for row in rows if tui.POINTER in row]
    assert len(marked) == 1 and "Run job-2" in marked[0]
    assert any("Read a.py" in row and tui.COLLAPSED_MARK in row for row in rows)
    assert not any(tui.OUTPUT_INDENT + "job-2 line" in row for row in rows)
    assert "enter" in plain(interface.bar_text()) and "esc" in plain(interface.bar_text())


def test_arrows_and_j_k_move_between_steps_and_stop_at_the_ends(started):
    interface, typed = started
    open_steps(interface, typed, logged_steps())
    typed.send_text(UP + UP + UP + UP)
    assert until(lambda: interface.browser.selected == 0)
    typed.send_text("j")
    assert until(lambda: interface.browser.selected == 1)
    typed.send_text(DOWN + DOWN + DOWN + "k")
    assert until(lambda: interface.browser.selected == 1)


def test_enter_expands_the_picked_step_in_full_and_again_collapses_it(started):
    interface, typed = started
    open_steps(interface, typed, logged_steps())
    typed.send_text("\r")
    assert until(lambda: any("job-2 line 1" in row for row in browsed(interface)))
    assert any(tui.EXPANDED_MARK in row and "Run job-2" in row for row in browsed(interface))
    typed.send_text(PAGE_DOWN * 4)
    assert until(lambda: any("job-2 line 40" in row for row in browsed(interface)))
    typed.send_text("\r")
    assert until(lambda: not any(tui.OUTPUT_INDENT + "job-2 line" in row for row in browsed(interface)))


def test_any_earlier_step_can_be_opened_not_just_the_last(started):
    interface, typed = started
    open_steps(interface, typed, logged_steps())
    typed.send_text(UP + UP + "\r")
    assert until(lambda: any("y = 2" in row for row in browsed(interface)))


def test_home_and_end_jump_to_the_first_and_last_step(started):
    interface, typed = started
    open_steps(interface, typed, logged_steps(6))
    typed.send_text(HOME)
    assert until(lambda: interface.browser.selected == 0)
    typed.send_text(END)
    assert until(lambda: interface.browser.selected == 5)


@pytest.mark.parametrize("leaving", [ESCAPE, "q", CTRL_C, CTRL_O])
def test_escape_q_ctrl_c_and_ctrl_o_go_back_without_stopping_the_work(started, leaving):
    interface, typed = started
    open_steps(interface, typed, logged_steps())
    typed.send_text(leaving)
    assert until(lambda: interface.browser is None)
    assert interface.interrupted == [] and typed_text(interface) == ""


def test_keys_in_the_steps_view_do_not_reach_the_prompt(started):
    interface, typed = started
    open_steps(interface, typed, logged_steps())
    typed.send_text("hello" + DOWN + "\r")
    time.sleep(0.2)
    assert typed_text(interface) == "" and interface.messages.empty()


def test_with_no_steps_yet_ctrl_o_keeps_asking_the_host_as_before(started):
    interface, typed = started
    asked = []
    interface.host.expand = lambda: asked.append(True)
    typed.send_text(CTRL_O)
    assert until(lambda: asked) and interface.browser is None


def test_a_short_window_scrolls_the_steps_view_to_keep_the_pick_in_view(started):
    interface, typed = started
    open_steps(interface, typed, logged_steps(40))
    interface.choice_rows = lambda limit=0: 4
    assert len(browsed(interface)) <= 4 + 2
    typed.send_text(HOME)
    assert until(lambda: any("Read a.py" in row for row in browsed(interface)))
    typed.send_text(END)
    assert until(lambda: any("Run job-39" in row and tui.POINTER in row for row in browsed(interface)))


def test_a_question_closes_the_steps_view(started):
    interface, typed = started
    open_steps(interface, typed, logged_steps())
    interface.open_question("Run it?", [("y", "yes"), ("n", "no")])
    assert interface.browser is None


def test_the_steps_view_masks_secrets_in_summaries_and_expanded_output(started):
    interface, typed = started
    step = view.Step("Run curl -H 'Authorization: Bearer abc123def456ghi789' https://x.io", "run_command",
                     {"command": "x"}, "TOKEN=zzz999yyy888\nsk-abcdefghijklmnopqrstuvwx\n[exit code 0]")
    open_steps(interface, typed, [step])
    typed.send_text("\r")
    assert until(lambda: any(tui.OUTPUT_INDENT in row for row in browsed(interface)))
    shown = "\n".join(browsed(interface))
    assert "abc123def456ghi789" not in shown and "zzz999yyy888" not in shown and "sk-abcdef" not in shown
    assert "•••" in shown
    assert "zzz999yyy888" in step.result


def status_details(interface):
    return "".join(text for _style, text in interface.status_text())


def test_the_step_timer_stops_while_a_question_is_open_and_carries_on_after(started):
    interface, _typed = started
    with interface.showing("Running npm test", interface.clock(), lambda: 0):
        interface.test_clock.advance(2)
        interface.open_question("Run: npm test", [("y", "Yes"), ("n", "No")])
        interface.test_clock.advance(30)
        assert "(2s" in status_details(interface)
        interface.close_question()
        assert "(2s" in status_details(interface)
        interface.test_clock.advance(3)
        assert "(5s" in status_details(interface)


def test_two_questions_in_one_step_both_pause_the_timer(started):
    interface, _typed = started
    with interface.showing("Running npm test", interface.clock(), lambda: 0):
        interface.test_clock.advance(1)
        for _ in range(2):
            interface.open_question("Run?", [("y", "Yes"), ("n", "No")])
            interface.test_clock.advance(20)
            interface.close_question()
            interface.test_clock.advance(1)
        assert "(3s" in status_details(interface)


def test_a_question_before_the_step_began_does_not_shorten_it(started):
    interface, _typed = started
    interface.open_question("Earlier?", [("y", "Yes"), ("n", "No")])
    interface.test_clock.advance(10)
    interface.close_question()
    with interface.showing("Running x", interface.clock(), lambda: 0):
        interface.test_clock.advance(4)
        assert "(4s" in status_details(interface)


LEFT, RIGHT, ENTER, HOME, END = "\x1b[D", "\x1b[C", "\r", "\x1b[H", "\x1b[F"


def a_slider():
    return context_slider.Slider(sizes=[4096, 8192, 16384, 32768], index=0, automatic=32768,
                                 automatic_origin="reported by Arty's brain", current=None)


@contextmanager
def sliding_in_the_background(interface, slider):
    outcome = []
    worker = threading.Thread(target=lambda: outcome.append(interface.slide(slider)), daemon=True)
    worker.start()
    assert until(lambda: interface.sliding is not None)
    try:
        yield outcome
    finally:
        worker.join(3)


def test_the_slider_moves_with_arrows_and_letters_and_enter_saves_it(started):
    interface, typed = started
    slider = a_slider()
    with sliding_in_the_background(interface, slider) as outcome:
        typed.send_text(RIGHT + RIGHT + "l" + LEFT + "h" + "l")
        assert until(lambda: slider.index == 2)
        assert "Window: 8,192 tokens" in plain(interface.slider_text())
        typed.send_text(ENTER)
        assert until(lambda: outcome == [True])
    assert interface.sliding is None and slider.value == 8192


def test_home_and_end_go_to_auto_and_to_the_largest_window(started):
    interface, typed = started
    slider = a_slider()
    with sliding_in_the_background(interface, slider) as outcome:
        typed.send_text(END)
        assert until(lambda: slider.value == 32768)
        typed.send_text(HOME)
        assert until(lambda: slider.value is None)
        typed.send_text(ENTER)
        assert until(lambda: outcome == [True])


def test_escape_cancels_the_slider_and_the_prompt_and_draft_come_back(started):
    interface, typed = started
    typed.send_text("half a thought")
    assert until(lambda: typed_text(interface) == "half a thought")
    slider = a_slider()
    with sliding_in_the_background(interface, slider) as outcome:
        typed.send_text(RIGHT + ESCAPE)
        assert until(lambda: outcome == [False])
    assert interface.sliding is None and typed_text(interface) == "half a thought"
    assert interface.interrupted == []


def test_other_keys_do_not_type_into_the_prompt_while_the_slider_is_open(started):
    interface, typed = started
    slider = a_slider()
    with sliding_in_the_background(interface, slider) as outcome:
        typed.send_text("xyz")
        time.sleep(0.4)
        assert typed_text(interface) == ""
        typed.send_text(ENTER)
        assert until(lambda: outcome == [True])
    assert interface.sent == []


def test_the_slider_panel_shows_the_window_the_automatic_value_and_the_keys(started):
    interface, typed = started
    with sliding_in_the_background(interface, a_slider()) as outcome:
        shown = plain(interface.slider_text())
        assert "Context window" in shown and "Window: Auto" in shown and "Auto: 32,768 tokens" in shown
        assert "Esc cancels" in shown
        typed.send_text(ESCAPE)
        assert until(lambda: outcome == [False])


def test_an_idle_wait_ends_with_the_wake_marker_when_the_check_says_so(started):
    interface, _typed = started
    checks = iter([False, False, True])
    assert interface.next_message(lambda: next(checks)) is wake.WOKEN


def test_a_typed_line_wins_over_the_wake_check(started):
    interface, _typed = started
    interface.messages.put("hello")
    assert interface.next_message(lambda: True) == "hello"


DOCKED_LOOP = "while True:\n    line = input('calc> ')\n    print('got', line[::-1])"
needs_docked = pytest.mark.skipif(not docked.SUPPORTED, reason="the docked terminal needs a POSIX pseudo-terminal")


@contextmanager
def docked_loop(tmp_path):
    workspace = tools.Workspace(tmp_path)
    command = f"{shlex.quote(sys.executable)} -c {shlex.quote(DOCKED_LOOP)}"
    tools.run("terminal_start", {"command": command, "until": "calc>"}, workspace)
    try:
        yield workspace.terminals.get("1")
    finally:
        workspace.stop_jobs()


def screen_shows(terminal, text):
    return text in "\n".join(terminal.screen_rows(docked.MAX_KEPT_LINES))


@needs_docked
def test_a_running_docked_terminal_shows_in_its_own_panel(started, tmp_path):
    interface, _typed = started
    assert interface.terminal_text() == []
    with docked_loop(tmp_path) as terminal:
        interface.host.docked_terminal = lambda: terminal
        shown = plain(interface.terminal_text())
    assert "Terminal 1 · running ·" in shown and "calc>" in shown and "ctrl+t" in shown


@needs_docked
def test_the_handed_over_keyboard_types_into_the_program_and_never_into_the_chat(started, tmp_path):
    interface, typed = started
    with docked_loop(tmp_path) as terminal:
        outcome = []
        handing = threading.Thread(target=lambda: outcome.append(interface.hand_over(terminal, "type a word")))
        handing.start()
        assert until(terminal.held_by_user)
        typed.send_text("pretend-word\r")
        assert until(lambda: screen_shows(terminal, "got drow-dneterp"))
        typed.send_text(ESCAPE)
        handing.join(PATIENCE_SECONDS)
        assert outcome == [docked.HANDED_BACK]
        assert "pretend-word" not in terminal.unread()
    assert interface.buffer.text == ""
    assert not any("pretend-word" in line for line in interface.sent)


@needs_docked
def test_ctrl_t_takes_the_keyboard_and_esc_gives_it_back(started, tmp_path):
    interface, typed = started
    with docked_loop(tmp_path) as terminal:
        interface.host.docked_terminal = lambda: terminal
        typed.send_text("\x14")
        assert until(terminal.held_by_user)
        typed.send_text("abc\r")
        assert until(lambda: screen_shows(terminal, "got cba"))
        typed.send_text(ESCAPE)
        assert until(lambda: not terminal.held_by_user())
        assert docked.HANDED_BACK_NOTE in terminal.unread()
    assert interface.buffer.text == ""
