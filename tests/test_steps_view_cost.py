import time

import pytest
from prompt_toolkit.layout import FormattedTextControl, Window
from prompt_toolkit.layout.mouse_handlers import MouseHandlers
from prompt_toolkit.layout.screen import Screen, WritePosition
from prompt_toolkit.utils import get_cwidth

from arty_cli import tui, view
from tests.test_tui import (CTRL_O, DOWN, END, HOME, UP, plain, settle_keys, started, until)

STEPS = 300
RESULT_CHARS = 16_000
FRAME_SECONDS = 0.05
WIDTH = 60


def command_output(number, chars=RESULT_CHARS):
    line = f"src/module_{number}/file.py:12: warning: something happened in function handle_{number} id=ab12cd34\n"
    return (line * (chars // len(line) + 1))[:chars] + "\n[exit code 0]"


def many_steps(count=STEPS, chars=RESULT_CHARS):
    return [view.Step(f"Run job-{number}", "run_command", {"command": f"job-{number}"}, command_output(number, chars))
            for number in range(count)]


def best_frame(browser, rows=18):
    spent = []
    for _ in range(5):
        began = time.perf_counter()
        browser.window(rows)
        spent.append(time.perf_counter() - began)
    return min(spent)


@pytest.mark.parametrize("chars", [RESULT_CHARS, 100_000])
def test_a_frame_of_three_hundred_steps_is_cheap_collapsed_and_with_ten_open(chars):
    browser = tui.StepBrowser(many_steps(chars=chars), selected=STEPS - 1)
    browser.window(18)
    assert best_frame(browser) < FRAME_SECONDS
    browser.opened = set(range(0, STEPS, 30))
    browser.window(18)
    assert best_frame(browser) < FRAME_SECONDS


def test_each_step_is_summarised_and_concealed_once_however_many_frames_are_drawn(monkeypatch):
    calls = []
    real = view.concealed
    monkeypatch.setattr(view, "concealed", lambda text: calls.append(len(text)) or real(text))
    browser = tui.StepBrowser(many_steps(30, 2000), selected=29)
    browser.opened = {5}
    for _ in range(20):
        browser.window(10)
    first = len(calls)
    for _ in range(20):
        browser.window(10)
    assert len(calls) == first and first <= 2 * 30 + 1


def test_a_huge_output_is_cut_before_it_is_concealed(monkeypatch):
    sizes = []
    real = view.concealed
    monkeypatch.setattr(view, "concealed", lambda text: sizes.append(len(text)) or real(text))
    huge = "\n".join(f"line {number}" for number in range(200_000)) + "\n[exit code 0]"
    browser = tui.StepBrowser([view.Step("Run big", "run_command", {"command": "big"}, huge)], selected=0)
    browser.opened = {0}
    browser.window(10)
    assert max(sizes) < tui.MAX_EXPANDED_ROWS * (tui.MAX_ROW_CHARS + 1)
    assert max(sizes) < 200_000 * 8


def test_only_the_visible_rows_are_returned():
    browser = tui.StepBrowser(many_steps(50, 400), selected=49)
    assert len(browser.window(7)) == 7


def test_the_selection_follows_the_step_not_its_position_when_new_steps_arrive():
    steps = many_steps(5, 100)
    source = list(steps)
    browser = tui.StepBrowser(lambda: source, selected=2)
    source.append(view.Step("Run later", "run_command", {"command": "later"}, "ok\n[exit code 0]"))
    assert browser.selected == 2 and "Run job-2" in [text for text, number in browser.window(10)
                                                      if tui.POINTER in text][0]
    del source[0]
    assert browser.selected == 1


def painted(fragments, width=WIDTH, height=12):
    screen = Screen()
    window = Window(FormattedTextControl(fragments), wrap_lines=True)
    window.write_to_screen(screen, MouseHandlers(), WritePosition(0, 0, width, height), "", erase_bg=False,
                           z_index=None)
    return ["".join(screen.data_buffer[row][column].char for column in range(width)).rstrip() for row in range(height)]


def panel_for(interface, steps, opened):
    interface.host.logged = steps
    interface.browser = tui.StepBrowser(interface.host.steps, selected=len(steps) - 1)
    interface.browser.opened = opened
    interface.room = lambda: WIDTH
    return interface.browser_text()


def test_read_file_lines_show_without_a_caret_for_the_tab(started):
    interface, _typed = started
    step = view.Step("Read a.py", "read_file", {"path": "a.py"}, "1\tx = 1\n2\ty = 2")
    rows = painted(panel_for(interface, [step], {0}))
    assert not any("^I" in row or "\t" in row for row in rows) and any("1   x = 1" in row for row in rows)


def test_wide_characters_stay_inside_the_panel(started):
    interface, _typed = started
    step = view.Step("Run cat", "run_command", {"command": "cat"}, "漢" * 100 + "\n[exit code 0]")
    fragments = panel_for(interface, [step], {0})
    lines = "".join(text for _style, text in fragments).split("\n")
    assert all(get_cwidth(line) <= WIDTH for line in lines)
    assert len({get_cwidth(line) for line in lines}) == 1


def test_a_new_step_shows_up_in_an_open_steps_view(started):
    interface, typed = started
    first = view.Step("Read a.py", "read_file", {"path": "a.py"}, "1\tx = 1")
    interface.host.logged = [first]
    typed.send_text(CTRL_O)
    assert until(lambda: interface.browser is not None)
    interface.host.logged = [first, view.Step("Run make", "run_command", {"command": "make"}, "ok\n[exit code 0]")]
    assert until(lambda: any("Run make" in row for row in plain(interface.browser_text()).split("\n")))
    assert interface.browser.selected == 0 or interface.browser.selected == 1


def test_the_pause_list_never_drops_a_pause_a_running_status_still_needs(started):
    interface, _typed = started
    with interface.showing("Running npm test", interface.clock(), lambda: 0):
        for _ in range(250):
            interface.open_question("Run?", [("y", "Yes"), ("n", "No")])
            interface.test_clock.advance(1)
            interface.close_question()
        interface.test_clock.advance(2)
        assert f"({tui.waiting.elapsed_text(2)}" in "".join(text for _style, text in interface.status_text())
