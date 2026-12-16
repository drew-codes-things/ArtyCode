import json

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from arty_cli import chat_session, context, context_slider, settings, slider_prompt
from tests.scripted import ScriptedBrain, project, session_for

LEFT, RIGHT, ENTER, HOME, END, PAGE_DOWN = "\x1b[D", "\x1b[C", "\r", "\x1b[H", "\x1b[F", "\x1b[6~"


class WindowedBrain(ScriptedBrain):
    def __init__(self, reported=32768, origin="", chosen=""):
        super().__init__([])
        self.settings = settings.Settings(context_tokens=chosen)
        self.reported = reported
        self.origin = origin

    def reported_size(self, mark):
        return self.reported

    def engine_context_origin(self):
        return self.origin

    def context_tokens(self):
        return settings.positive_number(self.settings, "context_tokens") or self.reported

    def context_origin(self):
        return "settings" if self.settings.context_tokens else "brain"


@pytest.fixture
def saved_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("ARTY_CLI_CONTEXT_TOKENS", raising=False)
    return settings.config_path()


def stored_value(path):
    return json.loads(path.read_text()).get("context_tokens") if path.exists() else None


def shown(session):
    return session.terminal.err.getvalue()


def test_the_steps_run_from_the_smallest_window_to_the_largest_in_sensible_jumps():
    assert context_slider.stops_between(4096, 32768) == [4096, 6144, 8192, 12288, 16384, 24576, 32768]


def test_a_largest_window_that_is_not_a_step_is_still_reachable():
    assert context_slider.stops_between(4096, 20480)[-2:] == [16384, 20480]


def test_a_window_set_by_hand_that_is_not_a_step_is_kept_as_a_step():
    assert 10000 in context_slider.stops_between(4096, 32768, (10000,))


def test_auto_is_the_first_position_and_the_slider_starts_there_when_nothing_is_set():
    slider = context_slider.slider_for(WindowedBrain())
    assert (slider.index, slider.value, slider.sizes[0], slider.sizes[-1]) == (0, None, 4096, 32768)


def test_the_slider_starts_on_the_window_set_by_hand():
    slider = context_slider.slider_for(WindowedBrain(chosen="16384"))
    assert slider.value == 16384 and slider.current == 16384


def test_moving_stops_at_both_ends_and_pages_jump_several_steps():
    slider = context_slider.slider_for(WindowedBrain())
    slider.move(-1)
    assert slider.value is None
    slider.move(1)
    assert slider.value == 4096
    slider.move(context_slider.PAGE_STEPS)
    assert slider.value == 16384
    slider.move(100)
    assert slider.value == 32768
    slider.jump(to_auto=True)
    assert slider.value is None
    slider.jump(to_auto=False)
    assert slider.value == 32768


def test_a_client_that_reports_nothing_gets_a_ceiling_and_says_auto_is_a_guess():
    slider = context_slider.slider_for(WindowedBrain(reported=None))
    assert slider.sizes[-1] == context_slider.FALLBACK_CEILING_TOKENS
    assert slider.automatic is None and context.GUESSED_ORIGIN in slider.automatic_text()


def test_the_slider_says_where_the_automatic_number_came_from():
    asked = context_slider.slider_for(WindowedBrain(reported=20480, origin="request"))
    assert "20,480 tokens (asked of ArtyEngine in the request)" in asked.automatic_text()
    plain = context_slider.slider_for(WindowedBrain(reported=24576))
    assert "24,576 tokens (reported by Arty's brain)" in plain.automatic_text()


def test_the_lines_show_the_current_value_the_automatic_value_and_the_keys():
    slider = context_slider.slider_for(WindowedBrain(chosen="8192"))
    text = "\n".join(slider.lines())
    assert "Window: 8,192 tokens" in text and "Now: 8,192 tokens" in text and "Auto: 32,768 tokens" in text
    assert "Enter saves" in text and "Esc cancels" in text
    assert text.splitlines()[0].startswith("Auto ") and text.splitlines()[0].endswith("32,768")


def test_the_bar_marker_moves_from_one_end_to_the_other():
    slider = context_slider.slider_for(WindowedBrain())
    assert slider.bar(10).index("●") == 0
    slider.jump(to_auto=False)
    assert slider.bar(10).index("●") == 9


@pytest.mark.parametrize("typed, size", [("16384", 16384), ("16k", 16384), ("16K", 16384), ("32,768", 32768),
                                          ("4096", 4096)])
def test_sizes_are_read_as_tokens_or_kilotokens(typed, size):
    assert context_slider.parse_size(typed) == size


@pytest.mark.parametrize("typed", ["", "big", "-5", "0", "100", "4095", "99999999999", "1.5k", "16 k"])
def test_a_size_that_is_not_a_sensible_number_of_tokens_is_refused(typed):
    with pytest.raises(context_slider.SliderError):
        context_slider.parse_size(typed)


@pytest.mark.parametrize("typed", ["²", "１６k", "٣٢٧٦٨", "16k²"])
def test_a_size_in_digits_other_than_plain_ascii_is_refused_with_a_message(typed):
    with pytest.raises(context_slider.SliderError):
        context_slider.parse_size(typed)


def test_a_superscript_digit_is_explained_and_the_session_carries_on(project, saved_settings):
    session = session_for(project, WindowedBrain())
    assert session.command("/context ²") is True
    assert "is not a number of tokens" in shown(session)
    assert not saved_settings.exists()


@pytest.mark.parametrize("problem", [settings.SettingsError("the settings file is not valid JSON"),
                                     PermissionError("permission denied")])
def test_a_window_that_cannot_be_saved_is_explained_and_the_session_carries_on(project, saved_settings, monkeypatch,
                                                                               problem):
    def failing(*_given, **_changes):
        raise problem

    monkeypatch.setattr(settings, "remember", failing)
    session = session_for(project, WindowedBrain())
    assert session.command("/context 16k") is True
    assert "couldn't be saved" in shown(session) and str(problem) in shown(session)
    assert session.client.context_tokens() == 32768


def test_a_typed_size_above_the_reported_window_is_capped_with_a_message(project, saved_settings):
    session = session_for(project, WindowedBrain(reported=32768))
    session.command("/context 4096k")
    assert stored_value(saved_settings) == "32768"
    assert "4,194,304 is more than the 32,768 tokens the model reports" in shown(session)
    assert "Context window set to 32,768 tokens" in shown(session)


def test_a_typed_size_is_not_capped_when_no_window_is_reported(project, saved_settings):
    session = session_for(project, WindowedBrain(reported=None))
    session.command("/context 256k")
    assert stored_value(saved_settings) == "262144"


def test_the_slider_ends_at_the_reported_window_and_clamps_a_larger_saved_setting(project, saved_settings):
    slider = context_slider.slider_for(WindowedBrain(reported=32768, chosen="1000000"))
    assert slider.sizes[-1] == 32768 and slider.value == 32768
    assert "Now: 1,000,000 tokens" in slider.current_text()
    session = session_for(project, WindowedBrain(reported=32768, chosen="1000000"))
    session.terminal.console = SliderConsole([])
    session.command("/context")
    assert stored_value(saved_settings) == "32768"


def test_a_number_saves_the_window_to_the_settings_and_applies_it_now(project, saved_settings):
    session = session_for(project, WindowedBrain())
    session.command("/context 16k")
    assert stored_value(saved_settings) == "16384"
    assert session.client.context_tokens() == 16384
    assert "Context window set to 16,384 tokens" in shown(session)


def test_auto_clears_the_setting_and_goes_back_to_what_the_brain_reports(project, saved_settings):
    session = session_for(project, WindowedBrain(chosen="16384"))
    settings.remember(context_tokens="16384")
    session.command("/context auto")
    assert stored_value(saved_settings) in (None, "")
    assert session.client.context_tokens() == 32768
    assert "back to automatic: 32,768 tokens (reported by Arty's brain)" in shown(session)


def test_applying_a_window_resizes_what_a_tool_result_may_hold(project, saved_settings):
    session = session_for(project, WindowedBrain())
    before = session.workspace.result_chars
    session.command("/context 4096")
    assert session.workspace.result_chars < before


def test_a_bad_number_says_what_to_type_and_changes_nothing(project, saved_settings):
    session = session_for(project, WindowedBrain())
    session.command("/context lots")
    assert "Try /context 16384, /context 16k or /context auto." in shown(session)
    assert not saved_settings.exists()


def test_a_connection_with_no_settings_takes_no_manual_window(project, saved_settings):
    session = session_for(project, ScriptedBrain([]))
    session.command("/context 16k")
    assert "takes no manual context window" in shown(session)
    assert not saved_settings.exists()


def test_a_context_size_in_the_environment_is_said_to_win_next_time(project, saved_settings, monkeypatch):
    monkeypatch.setenv("ARTY_CLI_CONTEXT_TOKENS", "8192")
    session = session_for(project, WindowedBrain())
    session.command("/context 16k")
    assert "ARTY_CLI_CONTEXT_TOKENS is set, so it wins next time." in shown(session)


def test_without_a_terminal_the_command_only_shows_the_read_only_view(project, saved_settings):
    session = session_for(project, WindowedBrain())
    session.command("/context")
    assert "Context limit: 32,768 tokens (reported by Arty's brain)" in shown(session)
    assert "Enter saves" not in shown(session) and not saved_settings.exists()


def test_the_help_describes_the_slider_and_the_number_and_auto_forms():
    meaning = next(rows for _heading, rows in chat_session.HELP_GROUPS
                   for usage in rows if usage.startswith("/context"))
    usage = next(usage for usage in meaning if usage.startswith("/context"))
    assert usage == "/context [tokens|auto]" and "slider" in meaning[usage]


class SliderConsole:
    def __init__(self, keys):
        self.keys = keys
        self.slid = []

    def slide(self, slider):
        self.slid.append(slider)
        for key in self.keys:
            getattr(slider, key[0])(*key[1:])
        return self.keys != "cancel"


def test_saving_the_slider_applies_the_chosen_window(project, saved_settings):
    session = session_for(project, WindowedBrain())
    session.terminal.console = SliderConsole([("move", 1), ("move", 2)])
    session.command("/context")
    assert stored_value(saved_settings) == "8192"
    assert session.client.context_tokens() == 8192
    assert "Context limit: 32,768 tokens" in shown(session)


def test_leaving_the_slider_on_auto_clears_a_window_set_by_hand(project, saved_settings):
    session = session_for(project, WindowedBrain(chosen="16384"))
    settings.remember(context_tokens="16384")
    session.terminal.console = SliderConsole([("jump", True)])
    session.command("/context")
    assert stored_value(saved_settings) in (None, "")
    assert session.client.context_tokens() == 32768


def test_cancelling_the_slider_changes_nothing(project, saved_settings):
    session = session_for(project, WindowedBrain())
    session.terminal.console = type("Cancelled", (), {"slide": staticmethod(lambda slider: False)})()
    session.command("/context")
    assert not saved_settings.exists() and "Context window left as it was." in shown(session)


def test_saving_the_value_already_in_force_writes_nothing(project, saved_settings):
    session = session_for(project, WindowedBrain(chosen="16384"))
    session.terminal.console = SliderConsole([])
    session.command("/context")
    assert not saved_settings.exists()


def ask_with_keys(slider, typed):
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text(typed)
        return slider_prompt.ask(slider)


def test_the_plain_prompt_slider_moves_with_arrows_and_h_l_and_saves_on_enter():
    slider = context_slider.slider_for(WindowedBrain())
    assert ask_with_keys(slider, RIGHT + RIGHT + "l" + LEFT + "h" + "l" + ENTER) is True
    assert slider.value == 6144


def test_the_plain_prompt_slider_jumps_with_home_end_and_pages():
    slider = context_slider.slider_for(WindowedBrain())
    assert ask_with_keys(slider, END + ENTER) and slider.value == 32768
    assert ask_with_keys(slider, HOME + ENTER) and slider.value is None
    assert ask_with_keys(slider, PAGE_DOWN + ENTER) and slider.value == 12288


@pytest.mark.parametrize("leaving", ["\x1b", "\x03", "q"])
def test_the_plain_prompt_slider_cancels_on_escape_ctrl_c_and_q(leaving):
    slider = context_slider.slider_for(WindowedBrain())
    assert ask_with_keys(slider, RIGHT + leaving) is False


@pytest.mark.parametrize("typed", ["9" * 5000, "9" * 5000 + "k", "123456789"])
def test_a_size_with_more_digits_than_any_window_is_refused_with_a_message(typed):
    with pytest.raises(context_slider.SliderError):
        context_slider.parse_size(typed)


def test_a_reported_window_below_the_smallest_step_is_the_slider_s_only_stop(project, saved_settings):
    slider = context_slider.slider_for(WindowedBrain(reported=2048))
    assert slider.sizes == [2048]
    slider.jump(to_auto=False)
    assert slider.value == 2048
