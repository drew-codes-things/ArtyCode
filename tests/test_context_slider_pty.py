import json
import sys

import pytest

from arty_cli import settings
from tests.test_escape_pty import (FIRST_ANSWER, FIRST_QUESTION, FakeBrain, Terminal, reached_the_brain, send_line,
                                   wait_until)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals are POSIX only")

LEFT, RIGHT, ENTER_KEY, ESCAPE_KEY = b"\x1b[D", b"\x1b[C", b"\r", b"\x1b"
WINDOW_AFTER_TWO_STEPS = 6144
SLIDER_TEXT = "Window:"


@pytest.fixture(params=[[], ["--plain"]], ids=["interface", "plain"])
def running(request, tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    brain = FakeBrain(folder)
    terminal = Terminal(brain, tmp_path, ["--permission-mode", "allow-all", *request.param])
    assert wait_until(terminal, lambda: "Ask Arty" in terminal.shown or "Mode" in terminal.shown), terminal.shown
    terminal.read_for(1.0)
    send_line(terminal, FIRST_QUESTION)
    assert terminal.sees(FIRST_ANSWER), terminal.shown[-800:]
    yield terminal, brain, tmp_path / "config" / settings.APP_FOLDER / settings.CONFIG_NAME
    terminal.close()
    brain.stop()


def saved_window(path):
    return json.loads(path.read_text()).get("context_tokens") if path.exists() else None


def open_the_slider(terminal):
    send_line(terminal, "/context")
    assert terminal.sees(SLIDER_TEXT), terminal.shown[-1500:]
    terminal.read_for(0.5)


def ask_and_get_the_request(terminal, brain, text):
    before = len(brain.requests)
    send_line(terminal, text)
    assert wait_until(terminal, reached_the_brain(brain, text)), terminal.shown[-800:]
    return brain.requests[before]


def test_the_slider_saves_the_chosen_window_and_the_next_request_asks_the_engine_for_it(running):
    terminal, brain, config = running
    open_the_slider(terminal)
    terminal.type(RIGHT + RIGHT)
    terminal.read_for(0.5)
    terminal.type(ENTER_KEY)
    assert wait_until(terminal, lambda: saved_window(config) == str(WINDOW_AFTER_TWO_STEPS)), terminal.shown[-1500:]
    request = ask_and_get_the_request(terminal, brain, "after the slider")
    assert request["options"] == {"num_ctx": WINDOW_AFTER_TWO_STEPS}


def test_auto_clears_the_saved_window_and_the_request_stops_naming_one(running):
    terminal, brain, config = running
    send_line(terminal, "/context 16k")
    assert wait_until(terminal, lambda: saved_window(config) == "16384"), terminal.shown[-1500:]
    assert ask_and_get_the_request(terminal, brain, "with a window")["options"] == {"num_ctx": 16384}
    send_line(terminal, "/context auto")
    assert wait_until(terminal, lambda: not saved_window(config)), terminal.shown[-1500:]
    assert "options" not in ask_and_get_the_request(terminal, brain, "back on auto")


def test_escape_leaves_the_slider_without_saving_and_the_prompt_still_works(running):
    terminal, brain, config = running
    open_the_slider(terminal)
    terminal.type(RIGHT)
    terminal.read_for(0.5)
    terminal.type(ESCAPE_KEY)
    assert terminal.sees("left as it was") if "--plain" not in terminal.process.args else True
    terminal.read_for(1.0)
    assert not config.exists() or not saved_window(config)
    request = ask_and_get_the_request(terminal, brain, "after cancelling")
    assert "options" not in request
