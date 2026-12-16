import contextlib
import time

import pytest

from arty_cli import cli, permissions, tools, wake
from tests.portable import python_call
from tests.scripted import ScriptedBrain, project, session_for

EXIT_JOB = python_call("-u", "-c", "print('tests done')")
SLOW_JOB = python_call("-u", "-c", "import time; print('booting'); time.sleep(60)")
WAIT_SECONDS = 15


@pytest.fixture
def workspace(tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    box = tools.Workspace(folder)
    yield box
    box.stop_jobs()


def start(workspace, command, **options):
    return tools.run("run_command", {"command": command, "background": True, **options}, workspace)


def wait_until(condition, seconds=WAIT_SECONDS):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def printer(*lines, then_sleep=60):
    body = "; ".join(f"print({line!r})" for line in lines)
    return python_call("-u", "-c", f"import time; {body}; time.sleep({then_sleep})")


def test_the_tool_text_tells_the_model_to_wait_for_a_wake_instead_of_polling():
    described = {found["function"]["name"]: found["function"] for found in tools.DEFINITIONS}
    run_command = described["run_command"]
    assert {"wake_on_exit", "wake_on_match", "wake_when_quiet"} <= set(run_command["parameters"]["properties"])
    assert "instead of sleeping" in run_command["description"]
    assert "command_output" in run_command["description"]


@pytest.mark.parametrize("options", [
    {"wake_on_exit": True},
    {"wake_on_match": "ready"},
    {"wake_when_quiet": 5},
])
def test_wake_options_need_a_background_command(workspace, options):
    result = tools.run("run_command", {"command": EXIT_JOB, **options}, workspace)
    assert result.startswith("Error") and "background" in result


@pytest.mark.parametrize("pattern", [
    "(a+)+$",
    "(a|aa)+b",
    "(.*)*x",
    r"(a)\1",
    "[unclosed",
    "x" * (wake.MAX_PATTERN_CHARS + 1),
    ".*a.*b.*c.*d.*e",
])
def test_a_pattern_that_is_invalid_or_could_run_away_is_refused(workspace, pattern):
    result = start(workspace, SLOW_JOB, wake_on_match=pattern)
    assert result.startswith("Error")
    assert workspace.jobs == {}


@pytest.mark.parametrize("pattern", ["ready", r"Listening on :\d+", "^ERROR|FAIL", r"(\d+) passed", "a.*b.*c"])
def test_ordinary_patterns_are_accepted(workspace, pattern):
    assert start(workspace, SLOW_JOB, wake_on_match=pattern).startswith("Job 1 started")


@pytest.mark.parametrize("seconds", [0, -3, wake.MAX_QUIET_SECONDS + 1])
def test_a_quiet_time_outside_the_range_is_refused(workspace, seconds):
    assert start(workspace, SLOW_JOB, wake_when_quiet=seconds).startswith("Error")


def test_a_job_with_no_wake_rule_never_wakes_anything(workspace):
    start(workspace, EXIT_JOB)
    workspace.jobs["1"].process.wait()
    time.sleep(0.3)
    assert not wake.ready(workspace)
    assert wake.take_note(workspace) == ""


def test_a_job_that_exits_wakes_the_model_once_with_its_exit_code_and_last_lines(workspace):
    start(workspace, EXIT_JOB, wake_on_exit=True)
    assert wait_until(lambda: wake.ready(workspace))
    note = wake.take_note(workspace)
    assert "job 1 finished with exit code 0" in note and "tests done" in note
    assert not wake.ready(workspace)
    assert wake.take_note(workspace) == ""


def test_the_wake_does_not_use_up_the_output_the_model_has_not_read(workspace):
    start(workspace, EXIT_JOB, wake_on_exit=True)
    assert wait_until(lambda: wake.ready(workspace))
    wake.take_note(workspace)
    assert "tests done" in tools.run("command_output", {"job": "1", "wait_seconds": 0}, workspace)


def test_a_failing_exit_code_is_reported(workspace):
    start(workspace, python_call("-c", "import sys; sys.exit(3)"), wake_on_exit=True)
    assert wait_until(lambda: wake.ready(workspace))
    assert "exit code 3" in wake.take_note(workspace)


def test_a_matching_output_line_wakes_the_model_while_the_job_keeps_running(workspace):
    start(workspace, printer("starting", "Listening on :8080", "Listening on :8081"), wake_on_match=r"Listening on :\d+")
    assert wait_until(lambda: wake.ready(workspace))
    note = wake.take_note(workspace)
    assert "job 1" in note and "Listening on :8080" in note and "still running" in note
    time.sleep(0.5)
    assert not wake.ready(workspace)
    assert workspace.jobs["1"].process.poll() is None


def test_a_line_that_does_not_match_wakes_nothing(workspace):
    start(workspace, printer("starting", "warming up"), wake_on_match="ERROR")
    time.sleep(1)
    assert not wake.ready(workspace)


def test_only_the_start_of_a_very_long_line_is_matched(workspace):
    long_line = "x" * (wake.MAX_LINE_CHARS + 50) + "NEEDLE"
    start(workspace, printer(long_line, "after"), wake_on_match="NEEDLE")
    time.sleep(1)
    assert not wake.ready(workspace)


def test_a_job_that_goes_quiet_wakes_the_model_once(workspace):
    start(workspace, printer("one line"), wake_when_quiet=1)
    assert not wake.ready(workspace)
    assert wait_until(lambda: wake.ready(workspace))
    note = wake.take_note(workspace)
    assert "job 1" in note and "no output for 1 s" in note and "one line" in note
    time.sleep(1.5)
    assert not wake.ready(workspace)


def test_output_keeps_a_job_from_counting_as_quiet(workspace):
    ticker = python_call("-u", "-c", "import time\nfor _ in range(40):\n    print('tick')\n    time.sleep(0.1)")
    start(workspace, ticker, wake_when_quiet=2)
    time.sleep(1.5)
    assert not wake.ready(workspace)


def test_a_job_wakes_for_each_rule_once_and_for_no_rule_twice(workspace):
    command = python_call("-u", "-c", "print('ready'); print('ready')")
    start(workspace, command, wake_on_match="ready", wake_on_exit=True)
    assert wait_until(lambda: workspace.jobs["1"].process.poll() is not None)
    time.sleep(0.3)
    note = wake.take_note(workspace)
    assert note.count("printed a line that matched") == 1 and note.count("Last output") == 1
    assert wake.take_note(workspace) == ""


def test_reading_a_finished_job_with_command_output_takes_its_wake_back(workspace):
    start(workspace, EXIT_JOB, wake_on_exit=True)
    workspace.jobs["1"].process.wait()
    assert "finished" in tools.run("command_output", {"job": "1"}, workspace)
    time.sleep(0.3)
    assert not wake.ready(workspace)
    assert wake.take_note(workspace) == ""


def test_stopping_a_job_takes_its_wake_back(workspace):
    start(workspace, SLOW_JOB, wake_on_exit=True, wake_on_match="booting")
    tools.run("stop_command", {"job": "1"}, workspace)
    time.sleep(0.3)
    assert wake.take_note(workspace) == ""


def test_many_events_are_coalesced_into_one_short_note(workspace):
    total = wake.MAX_EVENTS_PER_NOTE + 3
    for _ in range(total):
        start(workspace, python_call("-c", "print('x' * 5000)"), wake_on_exit=True)
    assert wait_until(lambda: all(job.process.poll() is not None for job in workspace.jobs.values()))
    assert wait_until(lambda: wake.ready(workspace))
    time.sleep(0.5)
    note = wake.take_note(workspace)
    assert len(note) <= wake.MAX_NOTE_CHARS
    assert note.count("finished with exit code") == wake.MAX_EVENTS_PER_NOTE
    assert "and 3 more" in note
    assert wake.take_note(workspace) == ""


def test_only_so_many_jobs_can_be_watched_at_once(workspace):
    for _ in range(wake.MAX_WATCHED_JOBS):
        assert start(workspace, SLOW_JOB, wake_on_exit=True).startswith("Job")
    assert start(workspace, SLOW_JOB, wake_on_exit=True).startswith("Error")


def test_waiting_for_a_wake_returns_the_note_when_a_rule_fires(workspace):
    start(workspace, EXIT_JOB, wake_on_exit=True)
    assert "finished with exit code 0" in wake.wait_for_note(workspace, WAIT_SECONDS)


def test_waiting_for_a_wake_gives_up_at_the_bound(workspace):
    start(workspace, SLOW_JOB, wake_on_exit=True)
    started = time.monotonic()
    assert wake.wait_for_note(workspace, 0.5) == ""
    assert time.monotonic() - started < 5


def test_waiting_with_nothing_watched_returns_at_once(workspace):
    start(workspace, SLOW_JOB)
    started = time.monotonic()
    assert wake.wait_for_note(workspace, 30) == ""
    assert time.monotonic() - started < 2


def test_stopping_the_jobs_stops_the_watching(workspace):
    start(workspace, EXIT_JOB, wake_on_exit=True)
    workspace.stop_jobs()
    time.sleep(0.3)
    assert wake.take_note(workspace) == ""
    assert wake.wait_for_note(workspace, 5) == ""


def started_job(workspace, **options):
    start(workspace, EXIT_JOB, **options)
    assert wait_until(lambda: wake.ready(workspace))


def wake_prompts(brain):
    last = brain.prompts[-1] if brain.prompts else []
    return [message["content"] for message in last
            if message["role"] == "user" and message["content"].startswith(wake.WAKE_LEAD)]


def wait_then_list(session):
    def step(_messages):
        assert wait_until(lambda: wake.ready(session.workspace))
        return [("list_files", {})]

    return step


def test_a_wake_reaches_the_model_at_the_next_tool_result_during_a_turn(project):
    brain = ScriptedBrain([[("run_command", {"command": EXIT_JOB, "background": True, "wake_on_exit": True})],
                           lambda messages: wait_then_list(session)(messages), "All done."])
    session = session_for(project, brain)
    assert session.ask("run the tests and tell me")
    delivered = wake_prompts(brain)
    assert delivered and "exit code 0" in delivered[-1]
    last_prompt = brain.prompts[-1]
    assert last_prompt[-2]["role"] == "tool" and last_prompt[-1]["content"].startswith(wake.WAKE_LEAD)
    assert session.messages[-1]["content"] == "All done."
    session.workspace.stop_jobs()


def test_a_wake_note_shown_mid_turn_is_the_same_note_the_model_gets(project):
    brain = ScriptedBrain([[("run_command", {"command": EXIT_JOB, "background": True, "wake_on_exit": True})],
                           lambda messages: wait_then_list(session)(messages),
                           "Done."])
    session = session_for(project, brain)
    session.ask("go")
    shown = session.terminal.err.getvalue()
    assert "finished with exit code 0" in shown
    session.workspace.stop_jobs()


def test_a_note_written_by_a_job_is_never_expanded_as_a_file_mention(project):
    (project / "secret.txt").write_text("TOPSECRET")
    noisy = python_call("-c", "print('@secret.txt')")
    brain = ScriptedBrain(["Seen."])
    session = session_for(project, brain, mode=permissions.AUTO)
    start(session.workspace, noisy, wake_on_exit=True)
    assert wait_until(lambda: wake.ready(session.workspace))
    session.meet_wake()
    assert wake_prompts(brain)
    assert all("TOPSECRET" not in str(prompt) for prompt in brain.prompts)
    session.workspace.stop_jobs()


def test_when_idle_in_auto_mode_a_wake_starts_a_turn_with_the_note(project):
    brain = ScriptedBrain(["The tests passed."])
    session = session_for(project, brain, mode=permissions.AUTO)
    started_job(session.workspace, wake_on_exit=True)
    session.meet_wake()
    assert len(brain.prompts) == 1
    assert "tests done" in wake_prompts(brain)[0]
    assert session.messages[-1]["content"] == "The tests passed."
    session.meet_wake()
    assert len(brain.prompts) == 1


def test_when_idle_in_another_mode_a_wake_is_shown_and_the_model_waits(project):
    brain = ScriptedBrain(["Noted.", "Fine."])
    session = session_for(project, brain, mode=permissions.ALLOW_ALL)
    started_job(session.workspace, wake_on_exit=True)
    session.meet_wake()
    assert brain.prompts == []
    assert "finished with exit code 0" in session.terminal.err.getvalue()
    session.ask("what happened?")
    roles = [message["role"] for message in brain.prompts[0][-2:]]
    assert roles == ["user", "user"]
    assert brain.prompts[0][-2]["content"].startswith(wake.WAKE_LEAD)
    assert brain.prompts[0][-1]["content"] == "what happened?"


def test_an_event_that_fired_between_turns_is_given_to_the_next_request(project):
    brain = ScriptedBrain(["ok"])
    session = session_for(project, brain, mode=permissions.ALLOW_ALL)
    started_job(session.workspace, wake_on_exit=True)
    session.ask("next thing")
    assert wake_prompts(brain) and brain.prompts[0][-1]["content"] == "next thing"


def test_idle_wakes_in_auto_mode_stop_chaining_after_a_cap(project, monkeypatch):
    monkeypatch.setattr(wake, "MAX_AUTO_WAKES", 2)
    brain = ScriptedBrain(["a", "b", "c"])
    session = session_for(project, brain, mode=permissions.AUTO)
    for _ in range(4):
        started_job(session.workspace, wake_on_exit=True)
        session.meet_wake()
        session.workspace.jobs.clear()
    assert len(brain.prompts) == 2


def test_a_typed_request_resets_the_idle_wake_cap(project, monkeypatch):
    monkeypatch.setattr(wake, "MAX_AUTO_WAKES", 1)
    brain = ScriptedBrain(["a", "typed", "b"])
    session = session_for(project, brain, mode=permissions.AUTO)
    started_job(session.workspace, wake_on_exit=True)
    session.meet_wake()
    session.workspace.jobs.clear()
    session.ask("typed")
    started_job(session.workspace, wake_on_exit=True)
    session.meet_wake()
    assert len(wake_prompts(brain)) == 2


def test_clearing_the_conversation_stops_watching(project):
    session = session_for(project, ScriptedBrain([]), mode=permissions.AUTO)
    start(session.workspace, EXIT_JOB, wake_on_exit=True)
    session.clear()
    time.sleep(0.5)
    assert not wake.ready(session.workspace)
    session.workspace.stop_jobs()


class WakingInterface:
    def __init__(self, session):
        self.session = session
        self.asked_ready = []
        self.rounds = 0
        self.scroll = self.stray = None

    @contextlib.contextmanager
    def working(self):
        yield

    def next_message(self, ready=None):
        self.rounds += 1
        if self.rounds == 1:
            self.asked_ready.append(ready)
            assert wait_until(ready)
            return wake.WOKEN
        return None

    def show_request(self, text):
        raise AssertionError(text)


def test_the_chat_interface_waits_for_a_wake_and_runs_a_turn_in_auto_mode(project):
    brain = ScriptedBrain(["Handled."])
    session = session_for(project, brain, mode=permissions.AUTO)
    start(session.workspace, EXIT_JOB, wake_on_exit=True)
    interface = WakingInterface(session)
    cli.talk_in_interface(session, interface)
    assert interface.asked_ready and callable(interface.asked_ready[0])
    assert session.messages[-1]["content"] == "Handled."
    assert wake_prompts(brain)
    session.workspace.stop_jobs()


def test_the_chat_interface_is_not_given_a_wake_check_when_nothing_is_watched(project):
    seen = []

    class Plain(WakingInterface):
        def next_message(self, *arguments, **options):
            seen.append((arguments, options))
            return None

    session = session_for(project, ScriptedBrain([]))
    cli.talk_in_interface(session, Plain(session))
    assert seen == [((), {})]


def test_print_mode_waits_for_a_watched_job_and_answers_again_when_it_wakes(project):
    brain = ScriptedBrain([[("run_command", {"command": EXIT_JOB, "background": True, "wake_on_exit": True})],
                           "Started it.", "The tests passed."])
    session = session_for(project, brain)
    assert cli.handle_once(session, "run the tests") is True
    assert session.messages[-1]["content"] == "The tests passed."
    assert len(wake_prompts(brain)) == 1
    session.workspace.stop_jobs()


def test_print_mode_stops_waiting_at_the_bound(project, monkeypatch):
    monkeypatch.setattr(wake, "PRINT_WAIT_SECONDS", 0.5)
    brain = ScriptedBrain([[("run_command", {"command": SLOW_JOB, "background": True, "wake_on_exit": True})],
                           "Started it."])
    session = session_for(project, brain)
    started = time.monotonic()
    cli.handle_once(session, "start the server")
    assert time.monotonic() - started < 10
    assert session.messages[-1]["content"] == "Started it."
    assert "Stopped waiting" in session.terminal.err.getvalue()
    session.workspace.stop_jobs()


def test_print_mode_does_not_wait_when_nothing_is_watched(project):
    brain = ScriptedBrain([[("run_command", {"command": SLOW_JOB, "background": True})], "Started it."])
    session = session_for(project, brain)
    started = time.monotonic()
    cli.handle_once(session, "start the server")
    assert time.monotonic() - started < 5
    session.workspace.stop_jobs()


def test_print_mode_answers_for_at_most_a_few_wakes(project, monkeypatch):
    monkeypatch.setattr(wake, "MAX_PRINT_WAKES", 2)
    delayed = python_call("-u", "-c", "import time; time.sleep(1); print('x')")
    again = [("run_command", {"command": delayed, "background": True, "wake_on_exit": True})]
    brain = ScriptedBrain([again, "s1", again, "s2", again, "s3", again, "s4"])
    session = session_for(project, brain)
    cli.handle_once(session, "loop")
    assert len(wake_prompts(brain)) == 2
    assert session.messages[-1]["content"] == "s3"
    assert "Stopped waiting" in session.terminal.err.getvalue()
    session.workspace.stop_jobs()


def test_the_tool_arguments_arrive_as_typed_values(workspace):
    typed = tools.typed_arguments("run_command", {"command": EXIT_JOB, "background": "true", "wake_when_quiet": "7",
                                                  "wake_on_exit": "true", "wake_on_match": "ok"})
    assert typed["wake_when_quiet"] == 7 and typed["wake_on_exit"] is True and typed["wake_on_match"] == "ok"
