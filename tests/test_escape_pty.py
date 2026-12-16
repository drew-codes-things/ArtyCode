import fcntl
import json
import os
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import termios
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals are POSIX only")

ROOT = Path(__file__).resolve().parents[1]
ROWS, COLUMNS = 30, 110
WAIT_SECONDS = 25
ESCAPE, ENTER = b"\x1b", b"\r"
MODELS = [{"id": "arty/qwen3:14b", "description": "14B, all tools"}]
ESCAPE_SEQUENCE = re.compile(r"\x1b(\[[0-9;?]*[A-Za-z]|[()][0-9A-Za-z]|\][^\x07]*\x07|[=>])")
LONG_SECONDS = 120
STREAM_PAUSE_SECONDS = 0.2
READY_TEXT = "ANSWER-AFTER-STOP"
FIRST_QUESTION, FIRST_ANSWER = "first question", "FIRST-ANSWER"
SETTLE_SECONDS = 1.0
IDLE_PLACEHOLDER = "Ask Arty to fix, explain or build something"
STREAM_REQUEST, SLOW_REQUEST, TOOL_REQUEST, LOOP_REQUEST = "stream-forever", "slow-forever", "run-long-command", "loop-forever"


def event_line(delta: dict, finish: str | None = None) -> bytes:
    return f"data: {json.dumps({'choices': [{'delta': delta, 'finish_reason': finish}]})}\n\n".encode()


class FakeBrain:
    def __init__(self, folder: Path):
        self.folder = folder
        self.requests = []
        self.release = threading.Event()
        self.loop_steps = 0
        self.dropped = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *arguments):
                pass

            def do_GET(self):
                body = json.dumps({"object": "list", "data": MODELS}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.requests.append(body)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    outer.answer(self, body)
                except OSError:
                    outer.dropped.set()
                    return
                self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def user_texts(self, body: dict) -> list[str]:
        return [str(message.get("content")) for message in body.get("messages", []) if message.get("role") == "user"]

    def last_user_text(self, body: dict) -> str:
        texts = self.user_texts(body)
        return texts[-1] if texts else ""

    def tool_call(self, command: str) -> dict:
        arguments = json.dumps({"command": command})
        return {"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                "function": {"name": "run_command", "arguments": arguments}}]}

    def client_left(self, handler) -> bool:
        ready, _, _ = select.select([handler.connection], [], [], 0)
        if not ready:
            return False
        try:
            return handler.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def answer(self, handler, body: dict) -> None:
        text = self.last_user_text(body)
        last_role = (body.get("messages") or [{}])[-1].get("role")
        if STREAM_REQUEST in text:
            while not self.client_left(handler):
                handler.wfile.write(event_line({"content": "tick "}))
                handler.wfile.flush()
                time.sleep(STREAM_PAUSE_SECONDS)
            self.dropped.set()
            return
        if SLOW_REQUEST in text:
            end = time.monotonic() + LONG_SECONDS
            while time.monotonic() < end and not self.release.is_set():
                if self.client_left(handler):
                    self.dropped.set()
                    return
                time.sleep(STREAM_PAUSE_SECONDS)
            return
        if TOOL_REQUEST in text and last_role != "tool":
            program = f"import os, time; open('child.pid', 'w').write(str(os.getpid())); time.sleep({LONG_SECONDS})"
            handler.wfile.write(event_line(self.tool_call(f'{sys.executable} -c "{program}"')))
            handler.wfile.write(event_line({}, "tool_calls"))
            return
        if LOOP_REQUEST in text:
            self.loop_steps += 1
            handler.wfile.write(event_line(self.tool_call("sleep 1")))
            handler.wfile.write(event_line({}, "tool_calls"))
            return
        said = FIRST_ANSWER if FIRST_QUESTION in text else READY_TEXT
        handler.wfile.write(event_line({"content": said}))
        handler.wfile.write(event_line({}, "stop"))
        handler.wfile.write(b"data: [DONE]\n\n")

    def stop(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


def ignore_interrupt() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)


class Terminal:
    def __init__(self, brain: FakeBrain, tmp_path: Path, arguments: list[str], interrupt_ignored: bool = False):
        import pty
        self.shown = ""
        environment = {**os.environ, "ARTY_REMOTE_URL": brain.url, "ARTY_API_KEY": "stand-in-key",
                       "XDG_CONFIG_HOME": str(tmp_path / "config"), "APPDATA": str(tmp_path / "config"),
                       "XDG_STATE_HOME": str(tmp_path / "state"), "TERM": "xterm-256color", "PYTHONPATH": str(ROOT)}
        for name in ("ARTY_URL", "ARTY_CLI_MODEL", "NO_COLOR"):
            environment.pop(name, None)
        self.descriptor, screen_end = pty.openpty()
        fcntl.ioctl(screen_end, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLUMNS, 0, 0))
        self.process = subprocess.Popen([sys.executable, "-m", "arty_cli", *arguments], cwd=brain.folder,
                                        env=environment, stdin=screen_end, stdout=screen_end, stderr=screen_end,
                                        start_new_session=True,
                                        preexec_fn=ignore_interrupt if interrupt_ignored else None)
        os.close(screen_end)

    def read_for(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            ready, _, _ = select.select([self.descriptor], [], [], 0.05)
            if not ready:
                continue
            try:
                data = os.read(self.descriptor, 65536)
            except OSError:
                return
            self.shown += ESCAPE_SEQUENCE.sub("", data.decode("utf-8", "replace"))

    def sees(self, text: str, seconds: float = WAIT_SECONDS) -> bool:
        squeezed = re.sub(r"\s+", "", text)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if squeezed in re.sub(r"\s+", "", self.shown):
                return True
            self.read_for(0.1)
        return False

    def type(self, data: bytes) -> None:
        os.write(self.descriptor, data)

    def close(self) -> None:
        self.process.kill()
        self.process.wait()
        os.close(self.descriptor)


SESSION_KINDS = {"interface": ([], False), "plain": (["--plain"], False), "interrupt-ignored": ([], True)}


@pytest.fixture(params=list(SESSION_KINDS))
def session(request, tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    brain = FakeBrain(folder)
    extra, interrupt_ignored = SESSION_KINDS[request.param]
    terminal = Terminal(brain, tmp_path, ["--permission-mode", "allow-all", *extra], interrupt_ignored)
    assert wait_until(terminal, lambda: "Mode" in terminal.shown or "Ask Arty" in terminal.shown), terminal.shown
    terminal.read_for(1.0)
    send_line(terminal, FIRST_QUESTION)
    assert terminal.sees(FIRST_ANSWER), terminal.shown[-800:]
    yield terminal, brain
    terminal.close()
    brain.stop()


def wait_until(terminal: Terminal, condition, seconds: float = WAIT_SECONDS) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        terminal.read_for(0.1)
    return False


def reached_the_brain(brain: FakeBrain, text: str):
    return lambda: any(text in brain.last_user_text(body) for body in brain.requests)


def send_line(terminal: Terminal, text: str) -> None:
    terminal.read_for(SETTLE_SECONDS)
    terminal.type(text.encode())
    terminal.read_for(0.4)
    terminal.type(ENTER)


def back_at_the_prompt_and_working(terminal: Terminal, brain: FakeBrain) -> None:
    send_line(terminal, "hello again")
    assert wait_until(terminal, reached_the_brain(brain, "hello again")), terminal.shown[-800:]
    final = next(body for body in reversed(brain.requests) if "hello again" in brain.last_user_text(body))
    assert any(FIRST_QUESTION in text for text in brain.user_texts(final))
    send_line(terminal, "/exit")
    assert wait_until(terminal, lambda: terminal.process.poll() is not None), terminal.shown[-800:]
    assert terminal.process.returncode == 0


def test_escape_stops_a_reply_that_is_streaming(session):
    terminal, brain = session
    send_line(terminal, STREAM_REQUEST)
    assert wait_until(terminal, reached_the_brain(brain, STREAM_REQUEST)), terminal.shown[-1500:]
    terminal.read_for(1.5)
    terminal.type(ESCAPE)
    assert wait_until(terminal, brain.dropped.is_set), terminal.shown[-1200:]
    back_at_the_prompt_and_working(terminal, brain)


def test_escape_stops_a_request_the_server_is_slow_to_answer(session):
    terminal, brain = session
    send_line(terminal, SLOW_REQUEST)
    assert wait_until(terminal, reached_the_brain(brain, SLOW_REQUEST)), terminal.shown[-1500:]
    terminal.read_for(1.0)
    terminal.type(ESCAPE)
    assert wait_until(terminal, brain.dropped.is_set), terminal.shown[-1200:]
    back_at_the_prompt_and_working(terminal, brain)


def test_escape_stops_a_running_command_and_its_child_process(session):
    terminal, brain = session
    send_line(terminal, TOOL_REQUEST)
    pidfile = brain.folder / "child.pid"
    assert wait_until(terminal, lambda: pidfile.exists() and pidfile.read_text().strip()), terminal.shown[-1500:]
    child = int(pidfile.read_text())
    os.kill(child, 0)
    terminal.type(ESCAPE)
    assert wait_until(terminal, lambda: not is_running(child)), terminal.shown[-1200:]
    back_at_the_prompt_and_working(terminal, brain)


def test_escape_stops_a_multi_step_loop_between_and_during_steps(session):
    terminal, brain = session
    send_line(terminal, LOOP_REQUEST)
    assert wait_until(terminal, lambda: brain.loop_steps >= 2), terminal.shown[-1500:]
    terminal.type(ESCAPE)
    terminal.read_for(1.5)
    steps_when_stopped = brain.loop_steps
    terminal.read_for(3.0)
    assert brain.loop_steps == steps_when_stopped
    back_at_the_prompt_and_working(terminal, brain)


def is_running(pid: int) -> bool:
    found = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(found) and not found.startswith("Z")
