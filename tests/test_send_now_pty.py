import os
import subprocess
import sys

import pytest

from tests.test_escape_pty import (ENTER, ESCAPE, STREAM_REQUEST, TOOL_REQUEST, FakeBrain, Terminal, event_line,
                                   is_running, reached_the_brain, send_line, wait_until)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals are POSIX only")

CTRL_X = b"\x18"
COMMIT_REQUEST = "commit-slowly"
SLOW_HOOK = "#!/bin/sh\ntouch started\nsleep 3\n"
COMMIT = "git add a.txt && git -c user.name=t -c user.email=t@example.com commit -qm slow-commit"


class CommittingBrain(FakeBrain):
    def answer(self, handler, body: dict) -> None:
        last_role = (body.get("messages") or [{}])[-1].get("role")
        if COMMIT_REQUEST in self.last_user_text(body) and last_role != "tool":
            handler.wfile.write(event_line(self.tool_call(COMMIT)))
            handler.wfile.write(event_line({}, "tool_calls"))
            return
        super().answer(handler, body)


@pytest.fixture
def chat(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    brain = CommittingBrain(folder)
    terminal = Terminal(brain, tmp_path, ["--permission-mode", "allow-all"])
    assert terminal.sees("Ask Arty"), terminal.shown
    yield terminal, brain
    terminal.close()
    brain.stop()


def queue_two(terminal):
    send_line(terminal, "second thing")
    assert terminal.sees("queued: second thing · ctrl+x to send now"), terminal.shown[-800:]
    terminal.type(b"third thing")
    terminal.read_for(0.4)


def request_after_the_send(terminal, brain):
    assert wait_until(terminal, reached_the_brain(brain, "second thing\n\nthird thing")), terminal.shown[-1500:]
    return next(body for body in brain.requests if "second thing" in brain.last_user_text(body))


def leave(terminal):
    send_line(terminal, "/exit")
    assert wait_until(terminal, lambda: terminal.process.poll() is not None), terminal.shown[-800:]
    assert terminal.process.returncode == 0


def test_ctrl_x_stops_a_streaming_reply_and_sends_everything_typed(chat):
    terminal, brain = chat
    send_line(terminal, STREAM_REQUEST)
    assert terminal.sees("tick tick")
    queue_two(terminal)
    terminal.type(CTRL_X)
    sent = request_after_the_send(terminal, brain)
    assert wait_until(terminal, brain.dropped.is_set), terminal.shown[-1200:]
    assert any(STREAM_REQUEST in text for text in brain.user_texts(sent))
    assert terminal.sees("ANSWER-AFTER-STOP")
    leave(terminal)


def test_ctrl_x_stops_a_running_command_with_its_processes(chat):
    terminal, brain = chat
    send_line(terminal, TOOL_REQUEST)
    pidfile = brain.folder / "child.pid"
    assert wait_until(terminal, lambda: pidfile.exists() and pidfile.read_text().strip()), terminal.shown[-1500:]
    child = int(pidfile.read_text())
    os.kill(child, 0)
    queue_two(terminal)
    terminal.type(CTRL_X)
    request_after_the_send(terminal, brain)
    assert wait_until(terminal, lambda: not is_running(child)), terminal.shown[-1200:]
    leave(terminal)


def test_ctrl_x_lets_a_commit_finish_and_says_so(chat):
    terminal, brain = chat
    subprocess.run(["git", "init", "-q"], cwd=brain.folder, check=True)
    (brain.folder / "a.txt").write_text("alpha\n")
    hook = brain.folder / ".git" / "hooks" / "pre-commit"
    hook.write_text(SLOW_HOOK)
    hook.chmod(0o755)
    send_line(terminal, COMMIT_REQUEST)
    assert wait_until(terminal, (brain.folder / "started").exists), terminal.shown[-1500:]
    terminal.type(b"second thing" + ENTER)
    terminal.read_for(0.4)
    terminal.type(b"third thing" + CTRL_X + CTRL_X)
    assert terminal.sees("sending after this git step"), terminal.shown[-1500:]
    request_after_the_send(terminal, brain)
    logged = subprocess.run(["git", "log", "--format=%s"], cwd=brain.folder, capture_output=True, text=True).stdout
    assert logged.split() == ["slow-commit"]
    assert sum("second thing" in brain.last_user_text(body) for body in brain.requests) == 1
    leave(terminal)


def test_ctrl_x_sends_a_queue_held_by_escape(chat):
    terminal, brain = chat
    send_line(terminal, STREAM_REQUEST)
    assert terminal.sees("tick tick")
    send_line(terminal, "second thing")
    assert terminal.sees("queued: second thing")
    terminal.type(ESCAPE)
    assert terminal.sees("held after the stop"), terminal.shown[-800:]
    terminal.type(b"third thing")
    terminal.read_for(0.4)
    terminal.type(CTRL_X)
    request_after_the_send(terminal, brain)
    leave(terminal)


def test_a_command_that_only_shows_something_opens_while_the_reply_streams_on(chat):
    terminal, brain = chat
    send_line(terminal, STREAM_REQUEST)
    assert terminal.sees("tick tick")
    send_line(terminal, "/status")
    assert terminal.sees("Mode: allow-all"), terminal.shown[-1500:]
    terminal.type(ESCAPE)
    terminal.read_for(1.0)
    assert not brain.dropped.is_set()
    send_line(terminal, "/mode auto-edit")
    assert terminal.sees("queued: /mode auto-edit · runs after this request"), terminal.shown[-800:]
    terminal.type(CTRL_X)
    assert wait_until(terminal, brain.dropped.is_set)
    assert terminal.sees("Mode: auto-edit"), terminal.shown[-800:]
    leave(terminal)
