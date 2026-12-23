import contextlib
import json
import math
import operator
import re
import signal
import threading
from collections import deque
from functools import partial

from arty_cli import view

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
AUTH_REQUIRED = -32000
SESSION_NOT_FOUND = -32002
JSONRPC_VERSION = "2.0"
MAX_FRAME_BYTES = 8 * 1024 * 1024
DISCARD_CHUNK_BYTES = 65_536
ENCODING = "utf-8"
LONE_SURROGATE = re.compile("[\ud800-\udfff]")
REPLACEMENT = "\ufffd"


class RpcError(Exception):
    def __init__(self, code: int, message: str, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def body(self) -> dict:
        found = {"code": self.code, "message": view.readable(self.message)}
        if self.data is not None:
            found["data"] = self.data
        return found


class FrameTooLarge(Exception):
    pass


class ClientGone(Exception):
    pass


class FrameReader:
    def __init__(self, stream, limit: int = MAX_FRAME_BYTES):
        self.stream = stream
        self.limit = limit

    def discard_rest_of_line(self) -> None:
        while True:
            chunk = self.stream.readline(DISCARD_CHUNK_BYTES)
            if not chunk or chunk.endswith(b"\n"):
                return

    def next_line(self) -> bytes | None:
        while True:
            line = self.stream.readline(self.limit + 1)
            if not line:
                return None
            if len(line) > self.limit and not line.endswith(b"\n"):
                self.discard_rest_of_line()
                raise FrameTooLarge(f"a message was larger than {self.limit} bytes")
            if line.strip():
                return line


def decoded(line: bytes) -> dict:
    try:
        message = json.loads(line.decode(ENCODING))
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise RpcError(PARSE_ERROR, f"the message was not valid JSON: {error}") from None
    if not isinstance(message, dict):
        raise RpcError(INVALID_REQUEST, "a message must be one JSON object")
    if message.get("jsonrpc") != JSONRPC_VERSION:
        raise RpcError(INVALID_REQUEST, 'the message is missing "jsonrpc": "2.0"')
    return message


def is_valid_id(value) -> bool:
    return type(value) in (str, int)


def is_response(message: dict) -> bool:
    return "method" not in message and ("result" in message or "error" in message)


@contextlib.contextmanager
def interrupts_held():
    holds = hasattr(signal, "pthread_sigmask") and threading.current_thread() is threading.main_thread()
    before = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT}) if holds else None
    try:
        yield
    finally:
        if holds:
            signal.pthread_sigmask(signal.SIG_SETMASK, before)


def sendable(value):
    if isinstance(value, str):
        return LONE_SURROGATE.sub(REPLACEMENT, value)
    if isinstance(value, float) and not math.isfinite(value):
        return json.dumps(value)
    if isinstance(value, dict):
        return {sendable(key): sendable(inner) for key, inner in value.items()}
    if isinstance(value, (list, tuple)):
        return [sendable(inner) for inner in value]
    return value


def run_unbroken(*steps) -> None:
    deque(map(operator.call, steps), maxlen=0)


class FrameWriter:
    def __init__(self, stream):
        self.stream = stream
        self.lock = threading.Lock()
        self.unfinished: list[bool] = []
        self.limit_seconds: float | None = None
        self.abandoned = False

    def limit_each_write_to(self, seconds: float) -> None:
        self.limit_seconds = seconds

    def write(self, message: dict) -> None:
        data = (json.dumps(sendable({"jsonrpc": JSONRPC_VERSION, **message}), ensure_ascii=True) + "\n").encode(ENCODING)
        if self.abandoned:
            raise ClientGone("the client stopped reading")
        if self.limit_seconds is None:
            self.send(data)
            return
        failure = []
        sender = threading.Thread(target=self.send_noting, args=(data, failure), daemon=True)
        sender.start()
        sender.join(self.limit_seconds)
        if sender.is_alive():
            self.abandoned = True
            raise ClientGone("the client did not read a message in time")
        if failure:
            raise failure[0]

    def send_noting(self, data: bytes, failure: list) -> None:
        try:
            self.send(data)
        except ClientGone as error:
            failure.append(error)

    def send(self, data: bytes) -> None:
        with self.lock, interrupts_held():
            try:
                lead = b"\n" if self.unfinished else b""
                run_unbroken(partial(self.unfinished.append, True), partial(self.stream.write, lead + data),
                             self.unfinished.clear, self.stream.flush)
            except (BrokenPipeError, ValueError, OSError) as error:
                raise ClientGone(f"the client closed the connection: {error}") from None

    def result(self, request_id, result: dict) -> None:
        self.write({"id": request_id, "result": result})

    def error(self, request_id, error: RpcError) -> None:
        self.write({"id": request_id, "error": error.body()})

    def notify(self, method: str, params: dict) -> None:
        self.write({"method": method, "params": params})
