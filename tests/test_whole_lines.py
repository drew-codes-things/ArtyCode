import io
import json
import os
import queue
import select
import signal
import subprocess
import sys
import threading
import time

import pytest

from arty_cli import acp_wire, api_session, mcp, remote, tools, whole_lines
from tests.acp_client import WAIT_SECONDS, raise_interrupt_in

needs_posix_signals = pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signal delivery")
WATCHED = {__file__, acp_wire.__file__, whole_lines.__file__}
FEWEST_STEPS = 50
CUT_AFTER_BYTES = 10
EDITOR_PAUSE_SECONDS = 0.5
BIG_TEXT = "x" * 500_000
BEFORE, INSIDE, RIGHT_AFTER, FLUSH_BEGINS, FLUSH_ENDS = "before", "inside", "right after", "flush begins", "flush ends"


def methods_of(sent: bytes) -> list[str]:
    assert sent.endswith(b"\n")
    return [json.loads(line)["method"] for line in sent[:-1].split(b"\n")]


def in_a_thread(work):
    found = []

    def run() -> None:
        try:
            found.append((work(), None))
        except BaseException as error:
            found.append((None, error))

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(WAIT_SECONDS)
    assert found, "the work did not end"
    result, error = found[0]
    if error is not None:
        raise error
    return result


class InTwoHalves(io.BytesIO):
    def write(self, data) -> int:
        half = len(data) // 2
        super().write(data[:half])
        super().write(data[half:])
        return len(data)

    def flush(self) -> None:
        super().flush()


def is_interrupted_at_step(wanted: int, work) -> bool:
    steps = 0

    def trace(frame, _event, _argument):
        nonlocal steps
        if frame.f_code.co_filename not in WATCHED:
            return None
        frame.f_trace_opcodes = True
        steps += 1
        if steps == wanted:
            raise KeyboardInterrupt
        return trace

    sys.settrace(trace)
    try:
        work()
    except KeyboardInterrupt:
        return True
    finally:
        sys.settrace(None)
    return False


def senders_named(name: str) -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == name]


@pytest.fixture
def writer_to():
    made = []

    def make(stream) -> acp_wire.FrameWriter:
        made.append(acp_wire.FrameWriter(stream))
        return made[-1]

    yield make
    for writer in made:
        writer.finish()
    for sender in senders_named(acp_wire.SENDER_NAME):
        sender.join(WAIT_SECONDS)


def sent_when_interrupted_at(step: int) -> tuple[bool, bytes]:
    writer = acp_wire.FrameWriter(InTwoHalves())
    interrupted = is_interrupted_at_step(step, lambda: writer.notify("first", {}))
    writer.limit_each_write_to(WAIT_SECONDS)
    writer.notify("after", {})
    writer.finish()
    return interrupted, writer.stream.getvalue()


def test_an_interrupt_at_any_single_step_of_a_write_leaves_only_whole_messages():
    def broken_steps() -> tuple[int, list]:
        step, broken = 1, []
        while True:
            interrupted, sent = sent_when_interrupted_at(step)
            if not interrupted:
                return step, broken
            try:
                whole = methods_of(sent) in (["first", "after"], ["after"])
            except ValueError:
                whole = False
            if not whole:
                broken.append((step, sent))
            step += 1

    steps, broken = in_a_thread(broken_steps)
    assert broken == []
    assert steps > FEWEST_STEPS


class InterruptingAt(io.BytesIO):
    def __init__(self, point: str, caller: threading.Thread):
        super().__init__()
        self.points = {point}
        self.caller = caller

    def reach(self, point: str) -> None:
        if point in self.points:
            self.points.clear()
            raise_interrupt_in(self.caller)()
            if threading.current_thread() is self.caller:
                run_until_interrupted()

    def write(self, data) -> int:
        half = len(data) // 2
        self.reach(BEFORE)
        super().write(data[:half])
        self.reach(INSIDE)
        super().write(data[half:])
        self.reach(RIGHT_AFTER)
        return len(data)

    def flush(self) -> None:
        self.reach(FLUSH_BEGINS)
        super().flush()
        self.reach(FLUSH_ENDS)


def run_until_interrupted() -> None:
    while True:
        os.getpid()


@pytest.mark.parametrize("point", [BEFORE, INSIDE, RIGHT_AFTER, FLUSH_BEGINS, FLUSH_ENDS])
def test_a_caller_interrupted_while_its_message_goes_out_leaves_it_whole_and_first(writer_to, point):
    def sent() -> bytes:
        writer = writer_to(InterruptingAt(point, threading.current_thread()))
        with pytest.raises(KeyboardInterrupt):
            writer.notify("first", {})
            run_until_interrupted()
        writer.notify("after", {})
        return writer.stream.getvalue()

    assert methods_of(in_a_thread(sent)) == ["first", "after"]


class FailingOnce(io.BytesIO):
    def __init__(self):
        super().__init__()
        self.failures = [OSError("no room")]

    def write(self, data) -> int:
        if self.failures:
            super().write(data[:CUT_AFTER_BYTES])
            raise self.failures.pop()
        return super().write(data)


def test_a_message_the_stream_cut_short_makes_the_next_one_start_on_a_fresh_line(writer_to):
    writer = writer_to(FailingOnce())
    with pytest.raises(acp_wire.ClientGone):
        writer.notify("first", {})
    writer.notify("second", {})
    writer.notify("third", {})
    cut, _break, rest = writer.stream.getvalue().partition(b"\n")
    assert len(cut) == CUT_AFTER_BYTES
    assert methods_of(rest) == ["second", "third"]


def end_main_thread() -> None:
    signal.pthread_kill(threading.main_thread().ident, signal.SIGTERM)


class HeldHalfway(io.BytesIO):
    def __init__(self, interrupt=end_main_thread):
        super().__init__()
        self.go_on = threading.Event()
        self.interrupts = [interrupt]

    def write(self, data) -> int:
        super().write(data[:CUT_AFTER_BYTES])
        if self.interrupts:
            self.interrupts.pop()()
            assert self.go_on.wait(WAIT_SECONDS)
        super().write(data[CUT_AFTER_BYTES:])
        return len(data)


def test_an_interrupt_that_does_not_wake_the_waiting_caller_is_still_seen_while_the_editor_stalls(writer_to):
    def held_then_whole() -> tuple[bytes, list[str]]:
        writer = writer_to(HeldHalfway(raise_interrupt_in(threading.current_thread())))
        with pytest.raises(KeyboardInterrupt):
            writer.notify("first", {})
            run_until_interrupted()
        held = writer.stream.getvalue()
        writer.stream.go_on.set()
        writer.notify("after", {})
        return held, methods_of(writer.stream.getvalue())

    held, methods = in_a_thread(held_then_whole)
    assert len(held) == CUT_AFTER_BYTES
    assert methods == ["first", "after"]


@pytest.fixture
def leaving_on_terminate():
    def leave(_number, _frame):
        raise SystemExit(1)

    before = signal.signal(signal.SIGTERM, leave)
    yield
    signal.signal(signal.SIGTERM, before)


@needs_posix_signals
def test_the_last_messages_wait_for_one_whose_writer_was_told_to_end(writer_to, leaving_on_terminate):
    writer = writer_to(HeldHalfway())
    with pytest.raises(SystemExit):
        writer.notify("first", {})
    writer.stream.go_on.set()
    writer.limit_each_write_to(WAIT_SECONDS)
    writer.finish()
    assert methods_of(writer.stream.getvalue()) == ["first"]
    assert not writer.abandoned


def test_a_finished_writer_ends_its_sender_and_takes_no_more_messages(writer_to):
    others = senders_named(acp_wire.SENDER_NAME)
    writer = writer_to(io.BytesIO())
    writer.notify("first", {})
    waiting = [sender for sender in senders_named(acp_wire.SENDER_NAME) if sender not in others]
    writer.finish()
    for sender in waiting:
        sender.join(WAIT_SECONDS)
    assert [sender.is_alive() for sender in waiting] == [False]
    with pytest.raises(acp_wire.ClientGone):
        writer.notify("late", {})
    assert methods_of(writer.stream.getvalue()) == ["first"]


@needs_posix_signals
def test_finishing_gives_up_on_an_editor_that_stopped_reading(writer_to, leaving_on_terminate):
    writer = writer_to(HeldHalfway())
    with pytest.raises(SystemExit):
        writer.notify("first", {})
    writer.limit_each_write_to(0.05)
    writer.finish()
    assert writer.abandoned
    writer.stream.go_on.set()


SLOW_READER = """
import json, sys, time
from pathlib import Path
folder = Path(sys.argv[1])
TOOLS = {"tools": [{"name": "echo", "inputSchema": {"type": "object"}}]}
for line in sys.stdin:
    with (folder / "lines").open("a") as lines:
        lines.write(line)
    message = json.loads(line)
    if "id" not in message:
        continue
    result = {"initialize": {}, "tools/list": TOOLS}.get(message["method"],
                                                         {"content": [{"type": "text", "text": "heard"}]})
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
    while message["method"] == "tools/list" and not (folder / "go").exists():
        time.sleep(0.01)
"""


@pytest.fixture
def mcp_senders_before():
    return senders_named(mcp.SENDER_NAME)


@pytest.fixture
def slow_reader(tmp_path):
    script = tmp_path / "slow_reader.py"
    script.write_text(SLOW_READER)
    hub = mcp.Hub(tools.Workspace(tmp_path), call_seconds=WAIT_SECONDS)
    assert hub.start([mcp.ServerConfig("slow", sys.executable, [str(script), str(tmp_path)], {}, "yours")]) == []
    yield hub
    (tmp_path / "go").touch()
    hub.close()


def interrupt_once_the_pipe_is_full(descriptor: int) -> None:
    while select.select([], [descriptor], [], 0)[1]:
        time.sleep(0.001)
    remote.interrupt_main_thread()


def call_interrupted_halfway(hub) -> None:
    descriptor = hub.servers["slow"].process.stdin.fileno()
    threading.Thread(target=interrupt_once_the_pipe_is_full, args=(descriptor,), daemon=True).start()
    with pytest.raises(KeyboardInterrupt):
        hub.run("mcp__slow__echo", {"text": BIG_TEXT})


@needs_posix_signals
def test_a_call_after_an_interrupted_one_reaches_the_mcp_server_as_a_message_of_its_own(slow_reader, tmp_path):
    call_interrupted_halfway(slow_reader)
    (tmp_path / "go").touch()
    assert slow_reader.run("mcp__slow__echo", {"text": "small"}) == "heard"
    texts = [json.loads(line)["params"]["arguments"]["text"] for line in (tmp_path / "lines").read_text().splitlines()[-2:]]
    assert texts == [BIG_TEXT, "small"]


def test_a_message_for_a_sender_that_was_told_to_stop_fails_at_once():
    sender = whole_lines.LineSender(io.BytesIO(), "stopped")
    sender.stop()
    with pytest.raises(BrokenPipeError):
        in_a_thread(lambda: sender.send(b"late\n"))


class SlowStream(io.BytesIO):
    def write(self, data) -> int:
        time.sleep(3 * whole_lines.INTERRUPT_SEEN_WITHIN_SECONDS)
        return super().write(data)


def test_a_live_sender_whose_thread_is_wrongly_marked_as_ended_still_delivers():
    sender = whole_lines.LineSender(SlowStream(), "marked")
    sender.sender.is_alive = lambda: False
    in_a_thread(lambda: sender.send(b"slow\n"))
    assert sender.stream.getvalue() == b"slow\n"
    sender.stop()


def ended_sender() -> whole_lines.LineSender:
    sender = whole_lines.LineSender(io.BytesIO(), "ended")
    sender.stop()
    sender.sender.join(WAIT_SECONDS)
    return sender


class LostQueue(queue.SimpleQueue):
    def get(self, block=True, timeout=None):
        raise RuntimeError("lost")


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_sender_that_breaks_down_is_named_as_ended(monkeypatch):
    monkeypatch.setattr(whole_lines.queue, "SimpleQueue", LostQueue)
    sender = whole_lines.LineSender(io.BytesIO(), "broken")
    monkeypatch.undo()
    with pytest.raises(BrokenPipeError):
        in_a_thread(lambda: sender.send(b"late\n"))


def test_an_ended_sender_is_named_even_when_the_time_is_up_as_well():
    with pytest.raises(BrokenPipeError):
        ended_sender().send(b"late\n", 0)


class ResultAfterTheFirstLook(queue.SimpleQueue):
    def get(self, block=True, timeout=None):
        self.put(None)
        raise queue.Empty


def test_a_result_that_comes_as_the_sender_ends_counts():
    assert whole_lines.outcome_within(ResultAfterTheFirstLook(), None, ended_sender().ended) is None


def test_a_call_to_a_closed_mcp_server_says_that_it_has_stopped(slow_reader, tmp_path):
    (tmp_path / "go").touch()
    slow_reader.close()
    assert "has stopped" in in_a_thread(lambda: slow_reader.run("mcp__slow__echo", {"text": "late"}))


ENDED_WHILE_THE_EDITOR_IS_SLOW = """
import io, json, os, select, signal, sys, threading, time
from arty_cli import acp_server, remote

asked, ask = os.pipe()
server = acp_server.Server(os.fdopen(asked, "rb"), sys.stdout.buffer, None, interrupt=remote.interrupt_main_thread, log=io.StringIO())
server.methods["initialize"] = lambda *_: {"text": "x" * 500_000}

def drive():
    os.write(ask, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode() + b"\\n")
    while select.select([], [1], [], 0)[1]:
        time.sleep(0.001)
    os.kill(os.getpid(), signal.SIGTERM)
    print("told to end", file=sys.stderr, flush=True)

threading.Thread(target=drive, daemon=True).start()
server.run_ending_on_signals()
"""


@needs_posix_signals
def test_a_message_the_editor_is_still_reading_arrives_whole_when_arty_is_told_to_end():
    child = subprocess.Popen([sys.executable, "-c", ENDED_WHILE_THE_EDITOR_IS_SLOW], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert child.stderr.readline() == b"told to end\n"
        time.sleep(EDITOR_PAUSE_SECONDS)
        sent, _ = child.communicate(timeout=WAIT_SECONDS)
    finally:
        child.kill()
    assert json.loads(sent)["result"]["text"] == BIG_TEXT
    assert child.returncode == 128 + signal.SIGTERM


@needs_posix_signals
def test_closing_an_mcp_server_that_never_read_a_message_ends_it_and_its_sender(mcp_senders_before, slow_reader, monkeypatch):
    monkeypatch.setattr(mcp, "CLOSE_SECONDS", 0.05)
    server = slow_reader.servers["slow"]
    call_interrupted_halfway(slow_reader)
    waiting = [sender for sender in senders_named(mcp.SENDER_NAME) if sender not in mcp_senders_before]
    server.close()
    assert server.process.poll() is not None
    for sender in waiting:
        sender.join(WAIT_SECONDS)
    assert [sender.is_alive() for sender in waiting] == [False]


class InterruptedPipe(io.RawIOBase):
    def __init__(self):
        self.sent = b""
        self.interrupts = [remote.interrupt_main_thread]

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        taken = bytes(data[:CUT_AFTER_BYTES]) if self.interrupts else bytes(data)
        self.sent += taken
        if self.interrupts:
            self.interrupts.pop()()
        return len(taken)


@needs_posix_signals
def test_an_event_of_an_api_session_goes_out_whole_when_its_turn_is_stopped_during_the_write():
    pipe = InterruptedPipe()
    channel = api_session.Channel(io.TextIOWrapper(io.BufferedWriter(pipe), encoding="utf-8"), None, "default")
    with pytest.raises(KeyboardInterrupt):
        channel.emit({"method": "first", "text": BIG_TEXT})
    channel.emit({"method": "after"})
    assert methods_of(pipe.sent) == ["first", "after"]
