import json
import queue
import threading
import time
from contextlib import contextmanager
from http.server import ThreadingHTTPServer

import pytest

from arty_cli import agent, brain, cli, conversation, input_queue, permissions, replay, settings, sessions, tools, wake
from tests.fake_openai import GOOD_KEY, OutsideServer, handler_for
from tests.scripted import project, session_for
from tests.test_agent import ScriptedBrain as AgentBrain
from tests.test_agent import Screen, hook_script, with_hooks
from tests.test_tui import ESCAPE, PATIENCE_SECONDS, plain, started, typed_text, until

assert project and started and cli

STEER_TEXT = "use b.txt instead"


def fresh_queue(root=None):
    return input_queue.InputQueue(lambda text: conversation.is_steering_text(text, root))


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "a.txt").write_text("alpha\n")
    (tmp_path / "src").mkdir()
    return tmp_path


def test_plain_text_typed_while_a_turn_runs_is_a_steer_for_that_turn():
    waiting = fresh_queue()
    waiting.put(STEER_TEXT, busy=True)
    assert waiting.take_steers() == [STEER_TEXT] and waiting.empty()


def test_text_typed_while_idle_is_never_a_steer():
    waiting = fresh_queue()
    waiting.put(STEER_TEXT, busy=False)
    assert waiting.take_steers() == [] and waiting.get_nowait() == STEER_TEXT


@pytest.mark.parametrize("text", ["/status", "!ls", "# remember this", "?", "look at @a.txt please", "@a.txt", "see @src",
                                  "   "])
def test_commands_files_and_mentions_wait_for_the_next_turn(text, folder):
    waiting = fresh_queue(folder)
    waiting.put(text, busy=True)
    assert waiting.take_steers() == [] and waiting.texts() == [text]


@pytest.mark.parametrize("text", ["mail drew@example.com when done", "use @dataclass for it", "ask @nobody.txt", "@../a.txt"])
def test_an_at_word_that_is_not_a_file_or_folder_here_is_still_a_steer(text, folder):
    waiting = fresh_queue(folder / "src")
    waiting.put(text, busy=True)
    assert waiting.take_steers() == [text]


def test_several_steers_come_out_together_in_the_order_they_were_typed():
    waiting = fresh_queue()
    for text in ("first", "/status", "second", "third"):
        waiting.put(text, busy=True)
    assert waiting.take_steers() == ["first", "second", "third"]
    assert waiting.texts() == ["/status"]


def test_a_message_that_arrives_after_the_turn_ended_is_not_left_marked_as_a_steer(started):
    interface, _typed = started
    entered = threading.Event()
    real_put = interface.messages.put

    def slow_put(text, busy=False):
        entered.set()
        time.sleep(0.3)
        real_put(text, busy)

    interface.messages.put = slow_put
    with interface.working():
        sender = threading.Thread(target=lambda: interface.submit("late"))
        sender.start()
        assert entered.wait(PATIENCE_SECONDS)
    sender.join(PATIENCE_SECONDS)
    assert interface.messages.take_steers() == [] and interface.messages.texts() == ["late"]


def test_a_steer_not_taken_before_its_turn_ends_becomes_an_ordinary_next_turn():
    waiting = fresh_queue()
    waiting.put("late", busy=True)
    waiting.end_turn()
    waiting.put("later still", busy=True)
    assert waiting.take_steers() == ["later still"]
    assert waiting.get_nowait() == "late"


def test_a_message_waiting_for_the_next_turn_is_not_taken_into_a_later_turn_as_a_steer():
    waiting = fresh_queue()
    waiting.put("/status", busy=True)
    waiting.put("then this", busy=True)
    waiting.end_turn()
    assert waiting.get_nowait() == "/status"
    assert waiting.take_steers() == []


def test_stopping_holds_what_was_queued_until_the_user_sends_it():
    waiting = fresh_queue()
    waiting.put("/status", busy=True)
    waiting.put("keep going", busy=True)
    waiting.hold()
    with pytest.raises(queue.Empty):
        waiting.get(timeout=0.05)
    assert waiting.texts() == ["/status", "keep going"] and waiting.take_steers() == []
    assert waiting.release()
    assert [waiting.get_nowait(), waiting.get_nowait()] == ["/status", "keep going"]


def test_a_message_sent_after_stopping_is_a_normal_next_turn_behind_what_was_held():
    waiting = fresh_queue()
    waiting.put("held one", busy=True)
    waiting.hold()
    waiting.put("fresh", busy=False)
    assert [waiting.get_nowait(), waiting.get_nowait()] == ["held one", "fresh"]


def test_holding_an_empty_queue_holds_nothing():
    waiting = fresh_queue()
    waiting.hold()
    waiting.put("hello", busy=False)
    assert waiting.get_nowait() == "hello"


def test_the_newest_queued_message_can_be_taken_back_for_editing():
    waiting = fresh_queue()
    waiting.put("one", busy=True)
    waiting.put("two", busy=True)
    waiting.hold()
    assert waiting.pop_last() == "two" and waiting.pop_last() == "one" and waiting.pop_last() is None
    waiting.put("next", busy=False)
    assert waiting.get_nowait() == "next"


def test_a_blocked_get_wakes_when_a_message_arrives():
    waiting = fresh_queue()
    got = []
    reader = threading.Thread(target=lambda: got.append(waiting.get(timeout=PATIENCE_SECONDS)))
    reader.start()
    waiting.put("wake up")
    reader.join(PATIENCE_SECONDS)
    assert got == ["wake up"]


def test_the_box_queues_a_plain_line_as_a_steer_and_takes_it_for_the_running_turn(started):
    interface, typed = started
    with interface.working():
        typed.send_text(f"{STEER_TEXT}\r")
        assert until(lambda: interface.queued == [STEER_TEXT])
        assert interface.take_queued(conversation.is_steering_text) == [STEER_TEXT]
    assert interface.queued == [] and interface.messages.empty()


def test_a_slash_command_typed_while_a_turn_runs_is_not_taken_as_a_steer(started):
    interface, typed = started
    with interface.working():
        typed.send_text("/status\r")
        assert until(lambda: interface.queued == ["/status"])
        assert interface.take_queued(conversation.is_steering_text) == []
    assert interface.next_message() == "/status"


def test_text_typed_while_a_permission_question_is_open_is_not_the_answer_and_not_a_steer(started):
    interface, typed = started
    answers = []
    with interface.working():
        asker = threading.Thread(target=lambda: answers.append(interface.choose("Run it?", [("y", "yes"), ("n", "no")])))
        asker.start()
        assert until(interface.is_choosing)
        typed.send_text("zzz\r")
        assert not until(lambda: answers or interface.queued, 0.5)
        assert interface.take_queued(conversation.is_steering_text) == []
        typed.send_text(ESCAPE)
        asker.join(PATIENCE_SECONDS)
    assert answers == ["n"] and interface.queued == []


def test_stopping_with_escape_holds_the_queue_and_enter_on_an_empty_box_sends_it(started):
    interface, typed = started
    with interface.working():
        typed.send_text("/status\r")
        assert until(lambda: interface.queued == ["/status"])
        typed.send_text(ESCAPE)
        assert until(lambda: interface.interrupted == [True] and interface.messages.held)
    with pytest.raises(queue.Empty):
        interface.messages.get(timeout=0.1)
    assert "held" in plain(interface.queued_text())
    typed.send_text("\r")
    assert interface.messages.get(timeout=PATIENCE_SECONDS) == "/status"
    assert interface.queued == []


def test_escape_on_an_idle_box_takes_the_newest_held_message_back_to_edit_it(started):
    interface, typed = started
    with interface.working():
        typed.send_text("/status\r")
        assert until(lambda: interface.queued == ["/status"])
        typed.send_text("/mode\r")
        assert until(lambda: interface.queued == ["/status", "/mode"])
        typed.send_text(ESCAPE)
        assert until(lambda: interface.messages.held)
    typed.send_text(ESCAPE)
    assert until(lambda: typed_text(interface) == "/mode" and interface.queued == ["/status"])
    assert interface.interrupted == [True]


class Hooked(list):
    def __init__(self, on_post):
        super().__init__()
        self.on_post = on_post

    def append(self, entry):
        super().append(entry)
        if entry["body"] and "messages" in entry["body"]:
            self.on_post(len(self.posts()))

    def posts(self):
        return [entry for entry in self if entry["body"] and "messages" in entry["body"]]


def content_event(text):
    return {"choices": [{"delta": {"content": text}}]}


def call_event(number, name, arguments):
    start = {"index": 0, "id": f"call_{number}", "type": "function",
             "function": {"name": name, "arguments": json.dumps(arguments)}}
    return {"choices": [{"delta": {"tool_calls": [start]}}]}


STOP_EVENT = {"choices": [{"delta": {}, "finish_reason": "stop"}]}


@contextmanager
def model_server(replies, on_post):
    state = OutsideServer(models=["steer-model"], replies=replies)
    state.requests = Hooked(on_post)
    http = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(state))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{http.server_address[1]}/v1", state
    finally:
        http.shutdown()
        http.server_close()


class TypingConsole:
    def __init__(self):
        self.waiting = fresh_queue()
        self.taken = []

    @contextmanager
    def showing(self, label, started_at, tokens):
        yield self

    def take_queued(self, wanted):
        steers = self.waiting.take_steers(wanted)
        self.taken.extend(steers)
        return steers


def user_texts(body):
    return [message["content"] for message in body["messages"] if message["role"] == "user"]


def talk_to(url):
    return brain.Brain(settings.Settings(outside_url=url, outside_key=GOOD_KEY, model="outside/steer-model"))


def test_a_steer_typed_during_a_model_request_reaches_the_next_request_of_the_same_turn(project):
    (project / "a.txt").write_text("alpha\n")
    (project / "b.txt").write_text("beta\n")
    console = TypingConsole()
    sent_during = {1: lambda: console.waiting.put(STEER_TEXT, busy=True)}
    replies = [[call_event(1, "read_file", {"path": "a.txt"}), STOP_EVENT],
               [content_event("Read b.txt as asked."), STOP_EVENT]]
    with model_server(replies, lambda number: sent_during.get(number, lambda: None)()) as (url, state):
        session = session_for(project, talk_to(url))
        session.terminal.console = console
        assert session.ask("read a.txt")
        bodies = [entry["body"] for entry in state.requests.posts()]
    assert len(bodies) == 2
    assert not any(STEER_TEXT in text for text in user_texts(bodies[0]))
    last = bodies[1]["messages"][-1]
    assert last["role"] == "user" and STEER_TEXT in last["content"] and conversation.STEER_LEAD in last["content"]
    assert bodies[1]["messages"][-2]["role"] == "tool"
    assert console.taken == [STEER_TEXT]


def test_a_steer_typed_while_the_model_writes_its_last_answer_is_acted_on_in_the_same_turn(project):
    console = TypingConsole()
    replies = [[content_event("All done."), STOP_EVENT], [content_event("Changed course."), STOP_EVENT]]
    with model_server(replies, lambda number: console.waiting.put(STEER_TEXT, busy=True) if number == 1 else None) as (url, state):
        session = session_for(project, talk_to(url))
        session.terminal.console = console
        assert session.ask("say hi")
        bodies = [entry["body"] for entry in state.requests.posts()]
    assert len(bodies) == 2 and STEER_TEXT in user_texts(bodies[1])[-1]
    assert session.messages[-1]["content"] == "Changed course."


def test_several_steers_in_one_step_reach_the_model_as_one_message_in_order(project):
    (project / "a.txt").write_text("alpha\n")
    console = TypingConsole()

    def type_both(number):
        if number == 1:
            console.waiting.put("first thing", busy=True)
            console.waiting.put("second thing", busy=True)

    replies = [[call_event(1, "read_file", {"path": "a.txt"}), STOP_EVENT], [content_event("Ok."), STOP_EVENT]]
    with model_server(replies, type_both) as (url, state):
        session = session_for(project, talk_to(url))
        session.terminal.console = console
        assert session.ask("read a.txt")
        bodies = [entry["body"] for entry in state.requests.posts()]
    steered = [message for message in bodies[1]["messages"] if conversation.STEER_LEAD in str(message["content"])]
    assert len(steered) == 1
    assert steered[0]["content"].index("first thing") < steered[0]["content"].index("second thing")


def test_a_steer_is_saved_in_the_conversation_and_survives_a_resume(project):
    (project / "a.txt").write_text("alpha\n")
    console = TypingConsole()
    replies = [[call_event(1, "read_file", {"path": "a.txt"}), STOP_EVENT], [content_event("Ok."), STOP_EVENT]]
    with model_server(replies, lambda number: console.waiting.put(STEER_TEXT, busy=True) if number == 1 else None) as (url, _):
        session = session_for(project, talk_to(url))
        session.terminal.console = console
        assert session.ask("read a.txt")
    resumed = sessions.Store(project.parent / "sessions").load(project, session.saved.id)
    assert any(STEER_TEXT in str(message.get("content")) and conversation.STEER_LEAD in str(message.get("content"))
               for message in resumed.messages)
    carried_on = session_for(project, talk_to("http://127.0.0.1:9"), saved=resumed)
    assert any(STEER_TEXT in str(message.get("content")) for message in carried_on.messages)


@pytest.mark.parametrize("lead", [conversation.STEER_LEAD, conversation.EARLIER_STEER_LEAD])
def test_replay_does_not_take_a_saved_steer_for_a_request(lead):
    assert replay.is_program_note(f"{lead}\n{STEER_TEXT}", ())


WAKE_NOTE = "A background job finished: exit 0."


def test_a_background_wake_during_the_last_answer_does_not_continue_the_turn(project, monkeypatch):
    firing = threading.Event()
    taken = []

    def take_note(workspace):
        if not firing.is_set() or taken:
            return ""
        taken.append(WAKE_NOTE)
        return WAKE_NOTE

    monkeypatch.setattr(wake, "take_note", take_note)
    replies = [[content_event("All done."), STOP_EVENT], [content_event("Unexpected second request."), STOP_EVENT]]
    with model_server(replies, lambda number: firing.set()) as (url, state):
        session = session_for(project, talk_to(url), mode=permissions.DEFAULT)
        assert session.ask("say hi")
        requests = len(state.requests.posts())
    assert requests == 1 and session.held_wakes == []


def test_a_wake_and_a_steer_at_one_safe_point_go_as_a_single_user_message(project, monkeypatch):
    console = TypingConsole()
    session = session_for(project, talk_to("http://127.0.0.1:9"))
    session.terminal.console = console
    console.waiting.put(STEER_TEXT, busy=True)
    notes = [WAKE_NOTE]
    monkeypatch.setattr(wake, "take_note", lambda workspace: notes.pop() if notes else "")
    sent = session.steering_messages()
    assert len(sent) == 1 and sent[0]["role"] == "user"
    content = sent[0]["content"]
    assert content.startswith(conversation.STEER_LEAD) and content.index(STEER_TEXT) < content.index(WAKE_NOTE)
    assert wake.user_text(content).endswith(STEER_TEXT)


def test_an_answer_a_steer_replaces_does_not_run_the_stop_hook(tmp_path):
    workspace = tools.Workspace(tmp_path)
    log = tmp_path / "stops.txt"
    counter = hook_script(tmp_path, "count", f"open({str(log)!r}, 'a').write('stop\\n')\n")
    typed = [[{"role": "user", "content": STEER_TEXT}], []]
    scripted = AgentBrain(("Done.", []), ("Redone.", []))
    answer = agent.run_turn([{"role": "user", "content": "go"}], scripted, workspace,
                            permissions.Gate(workspace, permissions.refuse), Screen(),
                            extras=with_hooks(workspace, ("Stop", "", counter)), late_steer=lambda: typed.pop(0))
    assert answer == "Redone." and len(scripted.sent) == 2
    assert log.read_text().split() == ["stop"]


def test_steers_taken_when_an_interrupt_lands_in_the_prompt_hook_go_back_to_the_queue(project):
    console = TypingConsole()
    console.restored = []
    console.restore_queued = console.restored.extend
    session = session_for(project, talk_to("http://127.0.0.1:9"))
    session.terminal.console = console
    console.waiting.put("first", busy=True)
    console.waiting.put("second", busy=True)

    def interrupted(text):
        raise KeyboardInterrupt

    session.prompt_hook = interrupted
    with pytest.raises(KeyboardInterrupt):
        session.typed_steering()
    assert console.restored == ["first", "second"]


def test_restoring_steers_puts_them_back_in_front_and_keeps_them_held():
    waiting = fresh_queue()
    waiting.put("/later", busy=True)
    waiting.restore(["one", "two"])
    assert waiting.texts() == ["one", "two", "/later"] and waiting.held
    assert waiting.take_steers() == []


def test_a_looping_symlink_in_an_at_word_does_not_escape_the_input_thread(folder, monkeypatch):
    def looping(self, *arguments, **keywords):
        raise RuntimeError("Symlink loop from 'a.txt'")

    monkeypatch.setattr(type(folder), "resolve", looping)
    assert conversation.is_steering_text("use @a.txt", folder)
