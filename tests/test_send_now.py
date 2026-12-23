import random
import subprocess
import threading
import time
from contextlib import contextmanager

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from arty_cli import agent, chat_session, cli, conversation, input_queue, look, remote, tools, tui, view
from tests.scripted import ScriptedBrain, project, session_for
from tests.test_tui import CTRL_C, ESCAPE, PATIENCE_SECONDS, Host, plain, started, typed_text, until

assert project and started
CTRL_X, CTRL_E, CTRL_O = "\x18", "\x05", "\x0f"
HINT = "ctrl+x to send now"
RACES = 150


@pytest.fixture(autouse=True)
def waiting_for_a_message_ends(monkeypatch):
    real_next = tui.Interface.next_message

    def next_or_nothing(interface, ready=None):
        deadline = time.monotonic() + PATIENCE_SECONDS
        return real_next(interface, ready=lambda: (ready is not None and ready()) or time.monotonic() > deadline)

    monkeypatch.setattr(tui.Interface, "next_message", next_or_nothing)


def fresh_queue():
    return input_queue.InputQueue(conversation.is_steering_text, conversation.is_plain_text)


@contextmanager
def live_interface(root):
    with create_pipe_input() as typed, create_app_session(input=typed, output=DummyOutput()):
        interface = tui.Interface(Host(root), commit=lambda line: None, interrupt=remote.interrupt_main_thread)
        interface.start()
        try:
            yield interface, typed
        finally:
            interface.stop()


def queue_up(interface, typed, *texts):
    for text in texts:
        before = len(interface.queued)
        typed.send_text(f"{text}\r")
        assert until(lambda: len(interface.queued) == before + 1)


def quiet_for(interface, seconds=0.3):
    return not until(lambda: interface.interrupted, seconds)


def wait_to_be_stopped():
    time.sleep(PATIENCE_SECONDS)
    raise AssertionError("nothing stopped this step")


def test_messages_sent_now_go_in_as_one_message_in_the_order_typed():
    waiting = fresh_queue()
    waiting.put("first", busy=True)
    waiting.put("second", busy=True)
    waiting.send_now("third")
    assert waiting.take_steers() == [] and waiting.texts() == ["first", "second", "third"]
    assert waiting.get_nowait() == "first\n\nsecond\n\nthird" and waiting.empty()


def test_commands_sent_now_keep_their_place_and_stay_on_their_own():
    waiting = fresh_queue()
    for text in ("first", "/undo", "second", "third"):
        waiting.put(text, busy=True)
    waiting.send_now()
    waiting.put("typed afterwards")
    assert [waiting.get_nowait() for _ in range(4)] == ["first", "/undo", "second\n\nthird", "typed afterwards"]


def test_messages_held_and_then_released_with_enter_still_run_one_by_one():
    waiting = fresh_queue()
    waiting.put("first", busy=True)
    waiting.put("second", busy=True)
    waiting.send_now()
    waiting.hold()
    waiting.release()
    assert [waiting.get_nowait(), waiting.get_nowait()] == ["first", "second"]


def test_ctrl_x_ends_the_running_step_once_and_sends_what_is_queued(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        queue_up(interface, typed, "first", "second")
        typed.send_text(CTRL_X)
        assert until(lambda: interface.interrupted == [True])
        typed.send_text(CTRL_X)
        assert not until(lambda: len(interface.interrupted) > 1, 0.3)
        assert not interface.messages.held
    assert interface.next_message() == "first\n\nsecond" and interface.queued == []


def test_ctrl_x_sends_the_text_in_the_box_behind_what_was_waiting(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        queue_up(interface, typed, "first")
        typed.send_text(f"and this{CTRL_X}")
        assert until(lambda: interface.interrupted == [True])
        assert until(lambda: typed_text(interface) == "")
    assert interface.next_message() == "first\n\nand this"


def test_ctrl_x_sends_the_text_in_the_box_when_nothing_was_waiting(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        typed.send_text(f"only this{CTRL_X}")
        assert until(lambda: interface.interrupted == [True])
    assert interface.next_message() == "only this"


def test_text_typed_while_a_send_is_waiting_joins_it_without_a_second_stop(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        with interface.finishing(agent.EDIT):
            typed.send_text(f"first{CTRL_X}")
            assert until(lambda: interface.queued == ["first"])
            typed.send_text(f"second{CTRL_X}")
            assert until(lambda: interface.queued == ["first", "second"])
            assert interface.interrupted == []
        assert interface.interrupted == [True]
    assert interface.next_message() == "first\n\nsecond"


@pytest.mark.parametrize("text", ["", "half a thought"])
def test_ctrl_x_does_nothing_while_arty_is_idle(started, text):
    interface, typed = started
    typed.send_text(f"{text}{CTRL_X}")
    assert until(lambda: typed_text(interface) == text)
    assert quiet_for(interface) and interface.messages.empty() and typed_text(interface) == text


def test_ctrl_x_does_nothing_with_nothing_queued_and_an_empty_box(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        typed.send_text(CTRL_X)
        assert quiet_for(interface)
        assert interface.messages.empty() and not interface.sending


@pytest.mark.parametrize("follow", ["", " then this"])
def test_ctrl_x_sends_a_queue_that_was_held_after_escape(started, follow):
    interface, typed = started
    with interface.working():
        queue_up(interface, typed, "first", "second")
        typed.send_text(ESCAPE)
        assert until(lambda: interface.messages.held)
    typed.send_text(f"{follow}{CTRL_X}")
    assert interface.next_message() == "\n\n".join(["first", "second", *([follow] if follow else [])])


def test_ctrl_x_is_not_an_answer_and_sends_nothing_while_a_question_is_open(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        queue_up(interface, typed, "first")
        interface.open_question("Run it?", [("y", "yes"), ("n", "no")])
        interface.test_clock.advance(tui.ANSWER_PAUSE_SECONDS)
        assert HINT not in plain(interface.queued_text())
        typed.send_text(CTRL_X)
        assert quiet_for(interface)
        assert not interface.question.answered.is_set() and interface.queued == ["first"]
        interface.close_question()
        assert HINT in plain(interface.queued_text())


def test_ctrl_x_does_not_send_a_typed_answer(started):
    interface, typed = started
    answers = []
    with interface.working(), interface.interruptible():
        asker = threading.Thread(target=lambda: answers.append(interface.line("What instead?")))
        asker.start()
        assert until(lambda: interface.wants_line)
        typed.send_text(f"use b.txt{CTRL_X}")
        assert until(lambda: typed_text(interface) == "use b.txt")
        assert quiet_for(interface) and answers == [] and interface.queued == []
        typed.send_text("\r")
        asker.join(PATIENCE_SECONDS)
    assert answers == ["use b.txt"]


def test_ctrl_x_does_not_wait_for_a_second_key(started):
    interface, typed = started
    interface.app.timeoutlen = None
    with interface.working(), interface.interruptible():
        queue_up(interface, typed, "first")
        typed.send_text(CTRL_X)
        assert until(lambda: interface.interrupted == [True])
        typed.send_text(f"{CTRL_E}(e")
        assert until(lambda: typed_text(interface) == "(e")


def test_a_write_finishes_before_the_step_is_ended_and_the_line_says_so(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        queue_up(interface, typed, "first")
        with interface.finishing(agent.EDIT):
            typed.send_text(CTRL_X)
            assert until(lambda: "finishing the edit, then sending" in plain(interface.queued_text()))
            assert interface.interrupted == []
        assert interface.interrupted == [True]


def test_every_write_under_way_finishes_first(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        queue_up(interface, typed, "first")
        with interface.finishing(agent.EDIT):
            with interface.finishing(agent.GIT_STEP):
                typed.send_text(CTRL_X)
                assert until(lambda: interface.sending)
            assert interface.interrupted == []
        assert interface.interrupted == [True]


def test_work_outside_a_turn_is_never_cut_by_ctrl_x(started):
    interface, typed = started
    with interface.working():
        queue_up(interface, typed, "first")
        typed.send_text(CTRL_X)
        assert until(lambda: "finishing the step, then sending" in plain(interface.queued_text()))
        assert interface.interrupted == []
    assert interface.next_message() == "first"


def test_a_turn_that_starts_while_a_send_waits_is_stopped_at_once(started):
    interface, typed = started
    with pytest.raises(KeyboardInterrupt), interface.working():
        queue_up(interface, typed, "first")
        typed.send_text(CTRL_X)
        assert until(lambda: interface.sending)
        with interface.interruptible():
            raise AssertionError("the turn went on")
    assert interface.next_message() == "first"


def test_escape_while_a_send_waits_stops_at_once_and_holds_the_queue(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        queue_up(interface, typed, "first")
        with interface.finishing(agent.EDIT):
            typed.send_text(CTRL_X)
            assert until(lambda: interface.sending)
            typed.send_text(ESCAPE)
            assert until(lambda: interface.interrupted == [True] and interface.messages.held)
        assert interface.interrupted == [True]
    assert interface.queued == ["first"] and interface.messages.held


def test_the_hint_shows_only_while_something_is_queued_and_goes_first_when_narrow(started, monkeypatch):
    interface, typed = started
    with interface.working():
        assert not interface.queued
        queue_up(interface, typed, "run the linter")
        assert plain(interface.queued_text()) == f"  queued: run the linter · {HINT}"
        monkeypatch.setattr(interface, "room", lambda: 30)
        assert plain(interface.queued_text()) == "  queued: run the linter"
        monkeypatch.setattr(interface, "room", lambda: 18)
        assert plain(interface.queued_text()) == "  queued: run the "


def test_a_long_queued_message_leaves_room_for_the_hint_on_a_wide_window(started, monkeypatch):
    interface, typed = started
    monkeypatch.setattr(interface, "room", lambda: 100)
    with interface.working():
        queue_up(interface, typed, "word " * 60)
        shown = plain(interface.queued_text())
    assert shown.endswith(f"{look.ELLIPSIS} · {HINT}") and len(shown) <= 100


def test_the_key_is_in_the_shortcuts_and_in_the_help():
    assert "ctrl+x" in dict(look.SHORTCUTS)
    assert "Ctrl-X" in dict(chat_session.HELP_GROUPS)["Keys"]


def on_the_ui_thread(interface, action):
    over = threading.Event()

    def act():
        action()
        over.set()

    interface.in_loop(act)
    assert over.wait(PATIENCE_SECONDS)


def queue_and_type(interface, queued, typed):
    interface.submit(queued)
    interface.buffer.text = typed


def test_nothing_typed_is_lost_when_the_request_ends_as_ctrl_x_arrives(tmp_path):
    chance = random.Random(7)
    with live_interface(tmp_path) as (interface, _typed):
        for number in range(RACES):
            texts = [f"{number} one", f"{number} two"]
            pressed = threading.Event()

            def press():
                on_the_ui_thread(interface, lambda: queue_and_type(interface, *texts))
                pressed.set()
                time.sleep(chance.random() / 1000)
                on_the_ui_thread(interface, interface.send_now)

            presser = threading.Thread(target=press)
            try:
                with interface.working():
                    presser.start()
                    with interface.interruptible():
                        pressed.wait(PATIENCE_SECONDS)
                        time.sleep(chance.random() / 1000)
            except KeyboardInterrupt:
                pass
            presser.join(PATIENCE_SECONDS)
            got = [interface.next_message()] if interface.queued else []
            left = interface.buffer.text
            on_the_ui_thread(interface, interface.buffer.reset)
            assert "\n\n".join([*got, *([left] if left else [])]) == "\n\n".join(texts)


def test_no_write_is_ever_cut_however_the_press_falls(tmp_path):
    chance = random.Random(11)
    with live_interface(tmp_path) as (interface, _typed):
        for _ in range(RACES):
            begun, finished = [], []

            def press():
                time.sleep(chance.random() / 500)
                interface.messages.put("next")
                interface.send_now()

            presser = threading.Thread(target=press)
            stopped = False
            try:
                with interface.working(), interface.interruptible():
                    presser.start()
                    for number in range(1000):
                        with interface.finishing(agent.EDIT):
                            begun.append(number)
                            time.sleep(0.0002)
                            finished.append(number)
            except KeyboardInterrupt:
                stopped = True
            presser.join(PATIENCE_SECONDS)
            assert stopped and begun == finished
            assert interface.next_message() == "next"


def test_a_step_that_asks_again_can_be_ended_before_the_second_question():
    writes = []
    ask = agent.confirmed_first(lambda question: None if question == "commit?" else "no", writes.append, agent.GIT_STEP)
    assert ask("commit?") is None and writes == ["", agent.GIT_STEP]
    assert ask("publish?") == "no" and writes == ["", agent.GIT_STEP, ""]


def leave_in_the_end(interface):
    interface.leaving = True


def talk(session, interface):
    session.terminal.console = interface
    watchdog = threading.Timer(2 * PATIENCE_SECONDS, leave_in_the_end, [interface])
    watchdog.start()
    try:
        cli.talk_in_interface(session, interface)
    finally:
        watchdog.cancel()


def leave_after(interface, answer):
    def step(_messages):
        interface.leaving = True
        return answer

    return step


def test_a_request_stopped_to_send_stays_in_the_conversation_with_its_finished_steps(project):
    (project / "a.txt").write_text("alpha\n")
    with live_interface(project) as (interface, typed):
        def type_and_send(_messages):
            queue_up(interface, typed, "use b.txt", "and c.txt")
            typed.send_text(CTRL_X)
            wait_to_be_stopped()

        brain = ScriptedBrain([[("read_file", {"path": "a.txt"})], type_and_send, leave_after(interface, "Done.")])
        session = session_for(project, brain)
        interface.submit("read a.txt")
        talk(session, interface)
    sent = brain.prompts[-1]
    assert [message["role"] for message in sent[1:]] == ["user", "assistant", "tool", "assistant", "user"]
    assert sent[1]["content"] == "read a.txt" and sent[-1]["content"] == "use b.txt\n\nand c.txt"


def test_a_request_stopped_before_its_first_step_is_not_dropped(project):
    with live_interface(project) as (interface, typed):
        def type_and_send(_messages):
            typed.send_text(f"in Python{CTRL_X}")
            wait_to_be_stopped()

        brain = ScriptedBrain([type_and_send, leave_after(interface, "Done.")])
        session = session_for(project, brain)
        interface.submit("write a parser")
        talk(session, interface)
    assert [message["content"] for message in brain.prompts[-1][1:]] == [
        "write a parser", conversation.STOPPED, "in Python"]


def pressed_during(interface, typed, begun, seen):
    real_send = interface.send_now

    def send_and_look():
        real_send()
        seen.append(plain(interface.queued_text()))

    def press():
        assert begun.wait(PATIENCE_SECONDS)
        interface.send_now = send_and_look
        typed.send_text(f"next thing{CTRL_X}")
        assert until(lambda: seen)

    presser = threading.Thread(target=press)
    presser.start()
    return presser


def test_an_edit_being_written_is_finished_before_the_message_goes_in(project, monkeypatch):
    begun, seen = threading.Event(), []
    real_write = tools.write_text_beneath

    def slow_write(path, text, root=None):
        begun.set()
        assert until(lambda: seen)
        real_write(path, text, root)

    monkeypatch.setattr(tools, "write_text_beneath", slow_write)
    with live_interface(project) as (interface, typed):
        presser = pressed_during(interface, typed, begun, seen)
        steps = [("write_file", {"path": "a.txt", "content": "whole\n"}),
                 ("write_file", {"path": "b.txt", "content": "never\n"})]
        brain = ScriptedBrain([steps, leave_after(interface, "Done.")])
        session = session_for(project, brain)
        interface.submit("write them")
        talk(session, interface)
        presser.join(PATIENCE_SECONDS)
    assert "finishing the edit, then sending" in seen[0]
    assert (project / "a.txt").read_text() == "whole\n" and not (project / "b.txt").exists()
    assert sorted(path.name for path in project.iterdir()) == ["a.txt"]
    assert "a.txt" in brain.prompts[-1][-2]["content"] and brain.prompts[-1][-1]["content"] == "next thing"


def git(folder, *words):
    return subprocess.run(["git", *words], cwd=folder, capture_output=True, text=True, check=True).stdout


def test_a_git_step_is_finished_before_the_message_goes_in(project):
    git(project, "init", "-q")
    (project / "a.txt").write_text("alpha\n")
    hook = project / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\ntouch started\nsleep 1\n")
    hook.chmod(0o755)
    begun, seen = threading.Event(), []
    watcher = threading.Thread(target=lambda: until((project / "started").exists) and begun.set())
    watcher.start()
    commit = "git add a.txt && git -c user.name=t -c user.email=t@example.com commit -qm one"
    with live_interface(project) as (interface, typed):
        presser = pressed_during(interface, typed, begun, seen)
        brain = ScriptedBrain([[("run_command", {"command": commit})], leave_after(interface, "Done.")])
        session = session_for(project, brain)
        interface.submit("commit it")
        talk(session, interface)
        presser.join(PATIENCE_SECONDS)
    assert "finishing the commit, then sending" in seen[0]
    assert git(project, "log", "--format=%s").split() == ["one"]
    assert not (project / ".git" / "index.lock").exists()


def test_a_plain_command_is_stopped_with_its_processes(project):
    begun, seen = threading.Event(), []
    watcher = threading.Thread(target=lambda: until((project / "started").exists) and begun.set())
    watcher.start()
    with live_interface(project) as (interface, typed):
        presser = pressed_during(interface, typed, begun, seen)
        brain = ScriptedBrain([[("run_command", {"command": "touch started; sleep 3; touch finished"})],
                               leave_after(interface, "Done.")])
        session = session_for(project, brain)
        interface.submit("run it")
        talk(session, interface)
        presser.join(PATIENCE_SECONDS)
    time.sleep(3)
    assert not (project / "finished").exists() and brain.prompts[-1][-1]["content"] == "next thing"


@pytest.mark.parametrize("command, waits_for", [
    ("git commit -m one", agent.COMMIT), ("cd src && git merge topic", agent.GIT_STEP),
    ('git commit -m "$(cat note)"', agent.COMMIT), ("git add a.txt > log", agent.GIT_STEP),
    ("bash -c 'git commit -m one'", agent.COMMIT), ('sh -c "git merge topic"', agent.GIT_STEP),
    ("env A=1 bash -c 'git commit -m one'", agent.COMMIT), ("sudo -u me sh -c 'git commit -m one'", agent.COMMIT),
    ("sudo git commit -m one", agent.COMMIT), ("ls && bash -c 'git commit -m one'", agent.COMMIT),
    ("ls; sh -c 'cd src && git add . && git commit -m one'", agent.COMMIT),
    ("bash -c 'git status'", ""), ("sudo git log", ""), ("bash -c 'echo git'", ""), ("git --version", ""),
    ("git status", ""), ("git log --oneline | head", ""), ("pytest -q", ""), ("echo digit > a.txt", "")])
def test_only_commands_that_write_with_git_count_as_a_git_step(command, waits_for):
    assert agent.command_under_way(command) == waits_for


def test_a_correction_taken_into_the_request_is_kept_when_a_send_arrives_with_it(project):
    with live_interface(project) as (interface, typed):
        real_show = interface.show_request

        def show_and_press(text):
            real_show(text)
            if text == "correction":
                typed.send_text(f"send this{CTRL_X}")
                assert until(lambda: interface.sending)
                time.sleep(0.05)

        interface.show_request = show_and_press

        def type_a_correction(_messages):
            queue_up(interface, typed, "correction")
            return "First answer."

        brain = ScriptedBrain([type_a_correction, leave_after(interface, "Done.")])
        session = session_for(project, brain)
        interface.submit("go")
        talk(session, interface)
    said = [str(message["content"]) for message in brain.prompts[-1] if message["role"] == "user"]
    assert said[0] == "go" and said[1].endswith("correction") and said[2] == "send this"


def test_a_local_send_goes_before_requests_waiting_from_another_device(project):
    session = session_for(project, ScriptedBrain([]))
    asked = []

    class Bridge:
        ended = False
        waiting = ["from the phone"]

        def take_notices(self):
            return []

        def next_message(self):
            asked.append(self.waiting[0])

    class Console:
        def sends_first(self):
            return True

    session.remote, session.terminal.console = Bridge(), Console()
    session.run_remote_requests()
    assert asked == []


def test_the_plain_prompt_has_nothing_to_send_and_cuts_nothing(project):
    terminal = session_for(project, ScriptedBrain([])).terminal
    with terminal.finishing(agent.EDIT), terminal.stoppable():
        pass
    assert terminal.stopped_to_send() is False and terminal.sends_first() is False


def test_ctrl_x_in_the_steps_view_sends_nothing(started):
    interface, typed = started
    interface.host.logged = [view.Step("Read a.py", "read_file", {"path": "a.py"}, "1\tx = 1")]
    with interface.working(), interface.interruptible():
        queue_up(interface, typed, "first")
        typed.send_text(CTRL_O)
        assert until(lambda: interface.browser is not None)
        typed.send_text(CTRL_X)
        assert quiet_for(interface) and interface.queued == ["first"]
        typed.send_text(CTRL_C)
        assert until(lambda: interface.browser is None)
