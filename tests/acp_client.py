import argparse
import ctypes
import io
import json
import os
import queue
import threading
import time

from arty_cli import acp_sessions, acp_server, settings
from tests.scripted import ScriptedBrain

WAIT_SECONDS = 20
READY = settings.Settings(api_key="k", base_url="http://brain.test")


class StreamingBrain(ScriptedBrain):
    def reply(self, messages, tools, on_text):
        found = super().reply(messages, tools, on_text)
        if found.get("content"):
            on_text(found["content"])
        return found


def hang_forever(_messages):
    while True:
        time.sleep(0.01)


def options(**chosen) -> argparse.Namespace:
    given = {"model": None, "permission_mode": "default", "auto_edit": False, "rules": "off", "sandbox": False,
             "session_rules": []}
    return argparse.Namespace(**{**given, **chosen})


def raise_interrupt_in(thread: threading.Thread):
    def interrupt() -> None:
        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread.ident), ctypes.py_object(KeyboardInterrupt))

    return interrupt


class FakeClient:
    def __init__(self, brain, mode: str = "default", answers=None, frame_limit: int = acp_server.MAX_FRAME_BYTES,
                 load_settings=lambda: READY, interrupt=None, session_rules=()):
        self.brain = brain
        self.answers = answers if answers is not None else {}
        self.received = queue.Queue()
        self.requests_seen = []
        self.updates = []
        self.responses = {}
        self.numbers = 0
        self.lock = threading.Condition()
        to_server_read, self.to_server = os.pipe()
        from_server, to_client_write = os.pipe()
        self.stdin_of_server = os.fdopen(self.to_server, "wb", buffering=0)
        self.log = io.StringIO()
        factory = acp_sessions.Factory(options(permission_mode=mode, session_rules=list(session_rules)),
                                       load_settings=load_settings,
                                       make_client=lambda config: brain)
        holder = {}
        self.server = acp_server.Server(os.fdopen(to_server_read, "rb"), os.fdopen(to_client_write, "wb"), factory,
                                        interrupt=interrupt or (lambda: holder["interrupt"]()), log=self.log, frame_limit=frame_limit)
        self.exit_code = None
        self.thread = threading.Thread(target=self.serve, daemon=True)
        holder["interrupt"] = raise_interrupt_in(self.thread)
        self.listener = threading.Thread(target=self.listen, args=(os.fdopen(from_server, "rb"),), daemon=True)
        self.listener.start()
        if interrupt is None:
            self.thread.start()

    def serve(self) -> None:
        self.exit_code = self.server.run()

    def listen(self, stream) -> None:
        for line in stream:
            message = json.loads(line)
            if "method" in message and "id" in message:
                self.answer_request(message)
            elif "method" in message:
                with self.lock:
                    self.updates.append(message)
                    self.lock.notify_all()
            else:
                with self.lock:
                    self.responses[message.get("id")] = message
                    self.lock.notify_all()

    def answer_request(self, message: dict) -> None:
        self.requests_seen.append(message)
        reply = self.answers.get(message["method"], lambda params: {"outcome": {"outcome": "cancelled"}})
        if reply is None:
            return
        self.send({"jsonrpc": "2.0", "id": message["id"], "result": reply(message["params"])})

    def send_raw(self, data: bytes) -> None:
        self.stdin_of_server.write(data)

    def send(self, message: dict) -> None:
        self.send_raw((json.dumps(message) + "\n").encode())

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def start(self, method: str, params: dict) -> int:
        self.numbers += 1
        self.send({"jsonrpc": "2.0", "id": self.numbers, "method": method, "params": params})
        return self.numbers

    def wait_for(self, request_id) -> dict:
        deadline = time.monotonic() + WAIT_SECONDS
        with self.lock:
            while request_id not in self.responses:
                if time.monotonic() > deadline:
                    raise AssertionError(f"no answer to {request_id}; log: {self.log.getvalue()}")
                self.lock.wait(0.05)
            return self.responses[request_id]

    def call(self, method: str, params: dict) -> dict:
        return self.wait_for(self.start(method, params))

    def wait_until(self, check) -> None:
        deadline = time.monotonic() + WAIT_SECONDS
        while not check():
            if time.monotonic() > deadline:
                raise AssertionError(f"waited in vain; log: {self.log.getvalue()}")
            time.sleep(0.01)

    def initialize(self, **capabilities) -> dict:
        return self.call("initialize", {"protocolVersion": 1, "clientCapabilities": capabilities})

    def new_session(self, folder) -> str:
        return self.call("session/new", {"cwd": str(folder), "mcpServers": []})["result"]["sessionId"]

    def prompt(self, session_id: str, text: str) -> dict:
        return self.call("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]})

    def kinds(self, session_id: str | None = None) -> list[str]:
        with self.lock:
            return [item["params"]["update"]["sessionUpdate"] for item in self.updates
                    if item["method"] == "session/update"]

    def updates_of(self, kind: str) -> list[dict]:
        with self.lock:
            return [item["params"]["update"] for item in self.updates
                    if item["method"] == "session/update" and item["params"]["update"]["sessionUpdate"] == kind]

    def close(self) -> None:
        self.stdin_of_server.close()
        self.thread.join(WAIT_SECONDS)
