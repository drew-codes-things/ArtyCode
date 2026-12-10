import time

import pytest

from arty_cli import models, tui, view
from tests.test_tui import (BACKSPACE, CTRL_C, CTRL_O, DOWN, END, ESCAPE, HOME, PASTE_END, PASTE_START, UP, plain,
                            settle_keys, started, typed_text, until, watch_the_drop)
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


def test_a_question_opening_cancels_a_completion_menu_under_it(started):
    interface, typed = started
    interface.host.models = lambda: tui_models()
    typed.send_text("/model")
    assert until(lambda: typed_text(interface) == "/model")
    until(lambda: interface.buffer.complete_state is not None, 2)
    interface.open_question("Run it?", [("y", "yes"), ("n", "no")])
    time.sleep(0.4)
    assert interface.buffer.complete_state is None


def tui_models():
    from tests.test_tui import MODELS
    return MODELS
