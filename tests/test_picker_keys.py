import pytest
from prompt_toolkit.buffer import CompletionState
from prompt_toolkit.completion import Completion
from prompt_toolkit.document import Document

from arty_cli import models, tui, view
from tests.test_tui import (BACKSPACE, CTRL_C, CTRL_O, DOWN, END, ESCAPE, HOME, PAGE_DOWN, PAGE_UP, PASTE_END,
                            PASTE_START, UP, plain, settle_keys, started, typed_text, until, watch_the_drop)
from tests.test_models import picking_session

QWEN_CHOICES = [("1", "arty/qwen3:14b  14B"), ("2", "arty/qwen3:32b  32B"), ("3", "own/Paint  coder"),
                ("4", "own/Sketch  helper")]


def open_picker(interface, choices, start):
    dropped = watch_the_drop(interface)
    interface.open_question("Model: x. Switch to which?", choices, searchable=True, start=start)
    assert dropped.wait(10)
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)


@pytest.mark.parametrize("word", ["qwen", "jinx", "kimi", "quick"])
def test_typing_a_word_that_starts_with_q_j_or_k_filters_instead_of_acting(started, word):
    interface, typed = started
    open_picker(interface, QWEN_CHOICES, start="3")
    settle_keys(typed, word)
    assert interface.wait_answer(0.3) is None
    assert interface.question.typed_filter == word


def test_the_picker_hint_names_only_keys_that_work():
    for hint in (tui.SEARCH_HINT, tui.SHORT_SEARCH_HINT):
        assert "j k" not in hint and " q" not in hint and "filter" in hint


def test_typing_a_listed_number_then_enter_picks_that_number(started):
    interface, typed = started
    open_picker(interface, QWEN_CHOICES, start="3")
    settle_keys(typed, "4\r")
    assert interface.wait_answer(3) == "4"


def test_a_two_digit_number_picks_that_row(started):
    interface, typed = started
    many = [(str(number), f"own/model-{number}") for number in range(1, 15)]
    open_picker(interface, many, start="1")
    settle_keys(typed, "12\r")
    assert interface.wait_answer(3) == "12"


def test_an_exact_model_name_wins_over_longer_matches(started):
    interface, typed = started
    choices = [("1", "arty/qwen3:14b-instruct  14B"), ("2", "arty/qwen3:14b  14B")]
    open_picker(interface, choices, start="1")
    settle_keys(typed, "arty/qwen3:14b\r")
    assert interface.wait_answer(3) == "2"


def test_backspace_in_the_steps_view_leaves_the_draft_alone(started):
    interface, typed = started
    typed.send_text("hello")
    assert until(lambda: typed_text(interface) == "hello")
    interface.host.logged = [view.Step("Read a.py", "read_file", {"path": "a.py"}, "1\tx = 1")]
    typed.send_text(CTRL_O)
    assert until(lambda: interface.browser is not None)
    settle_keys(typed, BACKSPACE * 3 + "\x17\x15\x0b")
    assert typed_text(interface) == "hello"


def test_pasting_in_the_steps_view_leaves_the_draft_alone(started):
    interface, typed = started
    typed.send_text("hello")
    assert until(lambda: typed_text(interface) == "hello")
    interface.host.logged = [view.Step("Read a.py", "read_file", {"path": "a.py"}, "1\tx = 1")]
    typed.send_text(CTRL_O)
    assert until(lambda: interface.browser is not None)
    settle_keys(typed, PASTE_START + "pasted" + PASTE_END)
    assert typed_text(interface) == "hello"


def test_pasting_into_the_picker_filters_and_leaves_the_draft_alone(started):
    interface, typed = started
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, PASTE_START + "paint" + PASTE_END)
    assert (interface.question.typed_filter, typed_text(interface)) == ("paint", "")


def test_a_multi_line_paste_into_the_picker_is_one_line_of_filter(started):
    interface, typed = started
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, PASTE_START + "pa\nint\r\n" + PASTE_END)
    assert interface.question.typed_filter == "paint"


def test_editing_keys_in_the_picker_leave_the_draft_alone_and_edit_the_filter(started):
    interface, typed = started
    typed.send_text("draft")
    assert until(lambda: typed_text(interface) == "draft")
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, "ownx" + BACKSPACE + "\x0b\x19")
    assert typed_text(interface) == "draft" and interface.question.typed_filter == "own"
    settle_keys(typed, "\x15")
    assert interface.question.typed_filter == ""


class RefreshingPicker:
    def __init__(self, session, client, answer):
        self.session, self.client, self.answer, self.offered = session, client, answer, None

    def choose(self, text, choices, searchable=False, start=None):
        self.offered = dict(choices)
        self.client.listed = [("arty/new-model", ""), *self.client.listed]
        self.session.listing.loaded_at -= models.STALE_SECONDS
        self.session.listing.load()
        return self.answer


def test_the_model_picked_is_the_one_that_was_shown(tmp_path, monkeypatch):
    session, client, terminal = picking_session(tmp_path, monkeypatch, [("arty/qwen3:14b", ""), ("own/Paint", "")])
    picker = RefreshingPicker(session, client, "2")
    terminal.console = picker
    session.command("/model")
    shown_as_two = picker.offered["2"].split()[0]
    assert client.model == shown_as_two


def test_a_typed_number_still_switches_through_the_same_path(tmp_path, monkeypatch):
    session, client, _terminal = picking_session(tmp_path, monkeypatch, [("arty/qwen3:14b", ""), ("own/Paint", "")])
    session.command("/model 2")
    assert client.model == "own/Paint"


def put_up_a_completion_menu(interface):
    interface.buffer.complete_state = CompletionState(Document("/model"), [Completion("/model")])


def test_a_question_opening_cancels_a_completion_menu_under_it(started):
    interface, _typed = started
    put_up_a_completion_menu(interface)
    assert interface.menu_is_open()
    interface.open_question("Run it?", [("y", "yes"), ("n", "no")])
    assert interface.buffer.complete_state is None
    put_up_a_completion_menu(interface)
    interface.buffer.on_completions_changed.fire()
    assert interface.buffer.complete_state is None


def type_draft(interface, typed, text):
    typed.send_text(text)
    assert until(lambda: typed_text(interface) == text)


@pytest.mark.parametrize("keys", ["\x1b#", "\x1b.", "\x11x", "\x1b\x19", "\x18\x15", "\t", "\x1b/"],
                         ids=["alt-hash", "alt-dot", "ctrl-q-x", "alt-ctrl-y", "ctrl-x-ctrl-u", "tab", "alt-slash"])
def test_unlisted_keys_in_the_picker_leave_the_draft_alone(started, keys):
    interface, typed = started
    type_draft(interface, typed, "draft")
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, keys)
    assert typed_text(interface) == "draft" and interface.question is not None


@pytest.mark.parametrize("keys", ["\x1b#", "\x1b.", "\x11x", "\t", "\x1b/"],
                         ids=["alt-hash", "alt-dot", "ctrl-q-x", "tab", "alt-slash"])
def test_unlisted_keys_in_the_steps_view_leave_the_draft_alone(started, keys):
    interface, typed = started
    type_draft(interface, typed, "draft")
    interface.host.logged = [view.Step("Read a.py", "read_file", {"path": "a.py"}, "1\tx = 1")]
    typed.send_text(CTRL_O)
    assert until(lambda: interface.browser is not None)
    settle_keys(typed, keys)
    assert typed_text(interface) == "draft" and interface.messages.empty()


def test_the_letters_n_and_slash_and_question_mark_still_filter_with_the_draft_locked(started):
    interface, typed = started
    type_draft(interface, typed, "draft")
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, "n/N?")
    assert interface.question.typed_filter == "n/N?" and typed_text(interface) == "draft"


def test_the_draft_can_be_edited_again_once_the_picker_closes(started):
    interface, typed = started
    type_draft(interface, typed, "draft")
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, ESCAPE)
    assert interface.wait_answer(3) == ""
    interface.close_question()
    typed.send_text("!")
    assert until(lambda: typed_text(interface) == "draft!")


def test_the_draft_can_be_edited_again_once_the_steps_view_closes(started):
    interface, typed = started
    type_draft(interface, typed, "draft")
    interface.host.logged = [view.Step("Read a.py", "read_file", {"path": "a.py"}, "1\tx = 1")]
    typed.send_text(CTRL_O)
    assert until(lambda: interface.browser is not None)
    typed.send_text(ESCAPE)
    assert until(lambda: interface.browser is None)
    typed.send_text("!")
    assert until(lambda: typed_text(interface) == "draft!")


def test_a_step_replaced_at_the_same_place_shows_its_new_output():
    from arty_cli import tui as tui_module
    first = view.Step("Run make", "run_command", {"command": "make"}, "old output\n[exit code 0]")
    logged = [first]
    browser = tui_module.StepBrowser(lambda: logged)
    browser.toggle()
    assert any("old output" in text for text, _ in browser.window(10))
    logged[0] = view.Step("Run make", "run_command", {"command": "make"}, "new output\n[exit code 0]")
    assert any("new output" in text for text, _ in browser.window(10))


def test_the_remembered_pick_is_forgotten_when_its_step_leaves_the_log():
    from arty_cli import tui as tui_module
    logged = [view.Step(f"Run job-{number}", "run_command", {"command": "x"}, "ok\n[exit code 0]") for number in range(3)]
    browser = tui_module.StepBrowser(lambda: logged, selected=0)
    gone = logged[0]
    logged = logged[1:]
    browser.window(10)
    assert browser.picked_id is None and id(gone) not in browser.entries


STATE_SETTING_KEYS = {
    "ctrl-q": "\x11", "ctrl-v": "\x16", "ctrl-r": "\x12", "ctrl-s": "\x13", "ctrl-g": "\x07", "ctrl-space": "\x00",
    "ctrl-bracket": "\x1d", "ctrl-backslash": "\x1c", "ctrl-caret": "\x1e", "ctrl-x": "\x18", "ctrl-e": "\x05",
    "ctrl-a": "\x01", "ctrl-b": "\x02", "ctrl-f": "\x06", "ctrl-n": "\x0e", "ctrl-p": "\x10", "ctrl-l": "\x0c",
    "ctrl-x-open": "\x18(", "ctrl-x-e": "\x18e", "alt-digit": "\x1b5", "alt-minus": "\x1b-", "alt-underscore": "\x1b_",
    "alt-ctrl-bracket-x": "\x1b\x1dx", "ctrl-bracket-x": "\x1dx", "alt-dot": "\x1b.", "alt-b": "\x1bb",
    "alt-f": "\x1bf", "alt-u": "\x1bu", "alt-l": "\x1bl", "alt-c": "\x1bc", "alt-t": "\x1bt", "alt-star": "\x1b*",
    "alt-lt": "\x1b<", "alt-gt": "\x1b>", "alt-question": "\x1b?", "alt-backslash": "\x1b\\", "alt-slash": "\x1b/",
}


def ask_approval(interface):
    dropped = watch_the_drop(interface)
    interface.open_question("Run rm -rf build?", [("y", "yes"), ("n", "no")])
    assert dropped.wait(10)
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)


def open_steps_view(interface, typed):
    interface.host.logged = [view.Step("Run b", "run_command", {"command": "b"}, "ok\n[exit code 0]")]
    typed.send_text(CTRL_O)
    assert until(lambda: interface.browser is not None)


@pytest.mark.parametrize("keys", STATE_SETTING_KEYS.values(), ids=STATE_SETTING_KEYS.keys())
def test_no_default_key_leaves_the_picker_stuck(started, keys):
    interface, typed = started
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, keys)
    settle_keys(typed, CTRL_C)
    assert interface.question.answer is not None


@pytest.mark.parametrize("keys", STATE_SETTING_KEYS.values(), ids=STATE_SETTING_KEYS.keys())
def test_no_default_key_leaves_the_steps_view_stuck(started, keys):
    interface, typed = started
    open_steps_view(interface, typed)
    settle_keys(typed, keys)
    settle_keys(typed, CTRL_C)
    assert interface.browser is None


@pytest.mark.parametrize("keys", STATE_SETTING_KEYS.values(), ids=STATE_SETTING_KEYS.keys())
def test_no_default_key_leaves_an_approval_question_stuck(started, keys):
    interface, typed = started
    ask_approval(interface)
    settle_keys(typed, keys)
    interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
    settle_keys(typed, "n")
    settle_keys(typed, CTRL_C)
    assert interface.question.answer == "n"


def test_ctrl_q_then_a_key_does_not_quote_it_into_the_picker(started):
    interface, typed = started
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, "\x11")
    assert interface.app.quoted_insert is False


HISTORY_KEYS = {
    "ctrl-p": "\x10", "ctrl-n": "\x0e", "alt-lt": "\x1b<", "alt-gt": "\x1b>", "ctrl-up": "\x1b[1;5A",
    "ctrl-down": "\x1b[1;5B", "page-up": PAGE_UP, "page-down": PAGE_DOWN,
}


def draft_with_an_older_history_line(interface, typed):
    typed.send_text("an older message\r")
    assert until(lambda: typed_text(interface) == "")
    type_draft(interface, typed, "draft")


@pytest.mark.parametrize("keys", HISTORY_KEYS.values(), ids=HISTORY_KEYS.keys())
def test_history_keys_in_the_picker_leave_the_draft_alone(started, keys):
    interface, typed = started
    draft_with_an_older_history_line(interface, typed)
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, keys)
    shown_while_open = typed_text(interface)
    interface.question.settle("")
    interface.close_question()
    typed.send_text("!")
    assert shown_while_open == "draft"
    assert until(lambda: typed_text(interface) == "draft!")


@pytest.mark.parametrize("keys", HISTORY_KEYS.values(), ids=HISTORY_KEYS.keys())
def test_history_keys_in_the_steps_view_leave_the_draft_alone(started, keys):
    interface, typed = started
    draft_with_an_older_history_line(interface, typed)
    open_steps_view(interface, typed)
    settle_keys(typed, keys)
    shown_while_open = typed_text(interface)
    interface.close_browser()
    typed.send_text("!")
    assert shown_while_open == "draft"
    assert until(lambda: typed_text(interface) == "draft!")


RECALL_PRESSES = 10
FORWARD_HISTORY_KEYS = {
    "ctrl-n": "\x0e", "alt-gt": "\x1b>", "ctrl-down": "\x1b[1;5B", "page-down": PAGE_DOWN,
}


def recalled_oldest_of_two_history_lines(interface, typed):
    for line in ("first old", "second old"):
        typed.send_text(line + "\r")
        assert until(lambda: typed_text(interface) == "")
    for _ in range(RECALL_PRESSES):
        if typed_text(interface) == "first old":
            return
        settle_keys(typed, "\x10")
    assert typed_text(interface) == "first old"


@pytest.mark.parametrize("keys", FORWARD_HISTORY_KEYS.values(), ids=FORWARD_HISTORY_KEYS.keys())
def test_forward_history_keys_in_the_picker_leave_a_recalled_line_alone(started, keys):
    interface, typed = started
    recalled_oldest_of_two_history_lines(interface, typed)
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, keys)
    shown_while_open = typed_text(interface)
    interface.question.settle("")
    interface.close_question()
    typed.send_text("!")
    assert shown_while_open == "first old"
    assert until(lambda: typed_text(interface) == "first old!")


@pytest.mark.parametrize("keys", FORWARD_HISTORY_KEYS.values(), ids=FORWARD_HISTORY_KEYS.keys())
def test_forward_history_keys_in_the_steps_view_leave_a_recalled_line_alone(started, keys):
    interface, typed = started
    recalled_oldest_of_two_history_lines(interface, typed)
    open_steps_view(interface, typed)
    settle_keys(typed, keys)
    shown_while_open = typed_text(interface)
    interface.close_browser()
    typed.send_text("!")
    assert shown_while_open == "first old"
    assert until(lambda: typed_text(interface) == "first old!")


def test_arrow_keys_still_move_the_picker_highlight_with_history_behind_the_draft(started):
    interface, typed = started
    draft_with_an_older_history_line(interface, typed)
    open_picker(interface, QWEN_CHOICES, start="1")
    settle_keys(typed, DOWN + DOWN + UP)
    settle_keys(typed, "\r")
    assert interface.wait_answer(3) == "2" and typed_text(interface) == "draft"


def test_a_double_escape_cancels_the_picker(started):
    interface, typed = started
    open_picker(interface, QWEN_CHOICES, start="1")
    typed.send_text(ESCAPE + ESCAPE)
    assert interface.wait_answer(3) == ""


def test_a_double_escape_closes_the_steps_view(started):
    interface, typed = started
    open_steps_view(interface, typed)
    typed.send_text(ESCAPE + ESCAPE)
    assert until(lambda: interface.browser is None)
