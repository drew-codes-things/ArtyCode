import argparse
import contextlib
import itertools
import os
import queue
import signal
import sys
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

from arty_cli import __version__, permissions, remote, rules
from arty_cli.acp_sessions import Factory, SetupFailed, mode_state, modes_up_to
from arty_cli.acp_terminal import AcpTerminal
from arty_cli.acp_wire import (AUTH_REQUIRED, INTERNAL_ERROR, INVALID_PARAMS, INVALID_REQUEST, MAX_FRAME_BYTES,
                               METHOD_NOT_FOUND, SESSION_NOT_FOUND, ClientGone, FrameReader, FrameTooLarge,
                               FrameWriter, RpcError, decoded, is_response, is_valid_id)

PROTOCOL_VERSION = 1
AGENT_NAME = "arty-cli"
AGENT_TITLE = "ArtyCode"
POLL_SECONDS = 0.05
STOP_END_TURN, STOP_CANCELLED = "end_turn", "cancelled"
CLOSED = object()
FILE_SCHEME = "file"
NEEDS_INITIALIZE = "send initialize before anything else"


class Cancelled(Exception):
    pass


@dataclass
class Flags:
    cancel: threading.Event = field(default_factory=threading.Event)
    running: bool = False
    queued: int = 0


@dataclass
class Open:
    session: object
    terminal: AcpTerminal
    closer: object
    flags: Flags


class Connection:
    def __init__(self, writer: FrameWriter):
        self.writer = writer
        self.numbers = itertools.count(1)
        self.waiting: dict[int, queue.Queue] = {}
        self.lock = threading.Lock()
        self.closed = False

    def request(self, method: str, params: dict, cancelled: threading.Event | None = None) -> dict:
        number = next(self.numbers)
        answers: queue.Queue = queue.Queue()
        with self.lock:
            if self.closed:
                raise ClientGone("the client closed the connection")
            self.waiting[number] = answers
        try:
            self.writer.write({"id": number, "method": method, "params": params})
            while True:
                if cancelled is not None and cancelled.is_set():
                    raise Cancelled()
                try:
                    message = answers.get(timeout=POLL_SECONDS)
                except queue.Empty:
                    continue
                if message is CLOSED:
                    raise ClientGone("the client closed the connection")
                if "error" in message:
                    raise RpcError(INTERNAL_ERROR, f"the client refused {method}: {message['error']}")
                return message.get("result") or {}
        finally:
            with self.lock:
                self.waiting.pop(number, None)

    def resolve(self, message: dict) -> None:
        with self.lock:
            answers = self.waiting.get(message.get("id"))
        if answers is not None:
            answers.put(message)

    def close(self) -> None:
        with self.lock:
            self.closed = True
            pending = list(self.waiting.values())
        for answers in pending:
            answers.put(CLOSED)


def parsed_options(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="arty-cli acp", description="Speak the Agent Client Protocol on stdin and stdout "
                                     "so an editor can use ArtyCode as its coding agent.")
    parser.add_argument("--model", help="model for these sessions, e.g. arty/qwen3:14b")
    parser.add_argument("--permission-mode", choices=permissions.MODES, default=permissions.DEFAULT,
                        help="the most the editor can ever allow: it can narrow this, never widen it")
    parser.add_argument("--auto-edit", action="store_true", help="same as --permission-mode auto-edit")
    parser.add_argument("--rules", choices=rules.LEVELS, default=None,
                        help="built-in working rules: on (told and checked), tell-only or off")
    parser.add_argument("--sandbox", action="store_true",
                        help="run commands in a sandbox: only the project folder is writable, no network")
    return parser.parse_args(argv)


def folder_from(params: dict) -> Path:
    cwd = params.get("cwd")
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        raise RpcError(INVALID_PARAMS, "cwd must be an absolute path")
    folder = Path(cwd)
    if not folder.is_dir():
        raise RpcError(INVALID_PARAMS, f"cwd is not a folder: {cwd}")
    return folder


def session_id_from(params: dict) -> str:
    found = params.get("sessionId")
    if not isinstance(found, str) or not found:
        raise RpcError(INVALID_PARAMS, "sessionId must be a non-empty string")
    return found


def file_in_project(uri: str, root: Path) -> str | None:
    parts = urlparse(uri)
    if parts.scheme != FILE_SCHEME:
        return None
    path = Path(unquote(parts.path))
    try:
        return path.resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return None


def block_text(block, root: Path) -> str:
    if not isinstance(block, dict):
        raise RpcError(INVALID_PARAMS, "each prompt block must be an object")
    kind = block.get("type")
    if kind == "text":
        return str(block.get("text") or "")
    if kind == "resource_link":
        uri = str(block.get("uri") or "")
        inside = file_in_project(uri, root)
        return f"@{inside}" if inside else f"{block.get('name') or uri} ({uri})"
    if kind == "resource":
        resource = block.get("resource") if isinstance(block.get("resource"), dict) else {}
        if isinstance(resource.get("text"), str):
            return f"Contents of {resource.get('uri') or 'an attachment'}:\n{resource['text']}"
    return ""


def prompt_text(blocks, root: Path) -> str:
    if not isinstance(blocks, list):
        raise RpcError(INVALID_PARAMS, "prompt must be a list of content blocks")
    text = "\n\n".join(part for part in (block_text(block, root) for block in blocks) if part).strip()
    if not text:
        raise RpcError(INVALID_PARAMS, "the prompt has no text ArtyCode can read")
    return text


def message_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part["text"] for part in content if isinstance(part, dict) and isinstance(part.get("text"), str))
    return ""


class Server:
    def __init__(self, source, sink, factory: Factory, interrupt=remote.interrupt_main_thread, log=None,
                 frame_limit: int = MAX_FRAME_BYTES):
        self.reader = FrameReader(source, frame_limit)
        self.writer = FrameWriter(sink)
        self.connection = Connection(self.writer)
        self.factory = factory
        self.interrupt = interrupt
        self.log = log or sys.stderr
        self.inbox: queue.Queue = queue.Queue()
        self.open: dict[str, Open] = {}
        self.flags: dict[str, Flags] = {}
        self.flag_lock = threading.Lock()
        self.client_capabilities: dict = {}
        self.initialized = False
        self.methods = {"initialize": self.initialize, "session/new": self.new_session,
                        "session/load": self.load_session, "session/prompt": self.prompt,
                        "session/set_mode": self.set_mode}

    def say(self, text: str) -> None:
        self.log.write(text + "\n")
        self.log.flush()

    def run(self) -> int:
        thread = threading.Thread(target=self.read_loop, name="acp-reader", daemon=True)
        thread.start()
        try:
            self.serve()
        finally:
            self.close_sessions()
        return 0

    def read_loop(self) -> None:
        try:
            while True:
                try:
                    line = self.reader.next_line()
                except FrameTooLarge as error:
                    self.reply_error(None, RpcError(INVALID_REQUEST, str(error)))
                    continue
                if line is None:
                    return
                self.take(line)
        except ClientGone:
            return
        finally:
            self.connection.close()
            self.stop_everything()
            self.inbox.put(CLOSED)

    def take(self, line: bytes) -> None:
        try:
            message = decoded(line)
        except RpcError as error:
            self.reply_error(None, error)
            return
        if is_response(message):
            self.connection.resolve(message)
        elif message.get("method") == "session/cancel":
            self.cancel(message.get("params"))
        elif not isinstance(message.get("method"), str):
            self.reply_error(message.get("id") if is_valid_id(message.get("id")) else None,
                             RpcError(INVALID_REQUEST, "the message has no method"))
        else:
            self.note_queued_prompt(message)
            self.inbox.put(message)

    def reply_error(self, request_id, error: RpcError) -> None:
        with contextlib.suppress(ClientGone):
            self.writer.error(request_id, error)

    def flags_for(self, session_id: str) -> Flags:
        with self.flag_lock:
            return self.flags.setdefault(session_id, Flags())

    def queued_flags(self, message: dict) -> Flags | None:
        params = message.get("params")
        if message.get("method") == "session/prompt" and isinstance(params, dict) and isinstance(
                params.get("sessionId"), str):
            return self.flags_for(params["sessionId"])
        return None

    def note_queued_prompt(self, message: dict) -> None:
        flags = self.queued_flags(message)
        if flags is not None:
            with self.flag_lock:
                flags.queued += 1

    def drop_queued_prompt(self, message: dict) -> None:
        flags = self.queued_flags(message)
        if flags is not None:
            with self.flag_lock:
                flags.queued = max(flags.queued - 1, 0)

    def cancel(self, params) -> None:
        found = params.get("sessionId") if isinstance(params, dict) else None
        if isinstance(found, str):
            self.cancel_session(self.flags_for(found))

    def cancel_session(self, flags: Flags) -> None:
        with self.flag_lock:
            if not (flags.running or flags.queued):
                return
            flags.cancel.set()
            if flags.running:
                self.interrupt()

    def stop_everything(self) -> None:
        for session_id in list(self.flags):
            self.cancel_session(self.flags[session_id])

    def serve(self) -> None:
        while True:
            try:
                message = self.inbox.get()
            except KeyboardInterrupt:
                continue
            if message is CLOSED:
                return
            try:
                self.handle(message)
            except KeyboardInterrupt:
                continue
            except ClientGone:
                return

    def handle(self, message: dict) -> None:
        method, request_id = message["method"], message.get("id")
        is_request = "id" in message
        if is_request and not is_valid_id(request_id):
            self.drop_queued_prompt(message)
            self.reply_error(None, RpcError(INVALID_REQUEST, "the request id must be a string or a number"))
            return
        handler = self.methods.get(method)
        if handler is None:
            self.drop_queued_prompt(message)
            if is_request:
                self.writer.error(request_id, RpcError(METHOD_NOT_FOUND, f"unknown method: {method}"))
            return
        if not is_request:
            self.drop_queued_prompt(message)
            self.say(f"ignored the notification {method}: this method is a request")
            return
        params = message.get("params")
        try:
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            if method != "initialize" and not self.initialized:
                self.drop_queued_prompt(message)
                raise RpcError(INVALID_REQUEST, NEEDS_INITIALIZE)
            self.writer.result(request_id, handler(params))
        except RpcError as error:
            self.writer.error(request_id, error)
        except Cancelled:
            self.writer.error(request_id, RpcError(INTERNAL_ERROR, "cancelled"))
        except ClientGone:
            raise
        except Exception as error:
            self.say(traceback.format_exc())
            self.writer.error(request_id, RpcError(INTERNAL_ERROR, f"ArtyCode hit an unexpected problem: {error}"))

    def initialize(self, params: dict) -> dict:
        asked = params.get("protocolVersion")
        if not isinstance(asked, int) or isinstance(asked, bool) or asked < 0:
            raise RpcError(INVALID_PARAMS, "protocolVersion must be a whole number")
        capabilities = params.get("clientCapabilities")
        self.client_capabilities = capabilities if isinstance(capabilities, dict) else {}
        self.initialized = True
        return {"protocolVersion": min(asked, PROTOCOL_VERSION) or PROTOCOL_VERSION,
                "agentCapabilities": {"loadSession": True,
                                      "promptCapabilities": {"image": False, "audio": False, "embeddedContext": True},
                                      "mcpCapabilities": {"http": False, "sse": False}},
                "agentInfo": {"name": AGENT_NAME, "title": AGENT_TITLE, "version": __version__},
                "authMethods": []}

    def send_update(self, session_id: str, update: dict) -> None:
        self.writer.notify("session/update", {"sessionId": session_id, "update": update})

    def ask_client(self, session_id: str, tool_call: dict, options: list[dict]) -> str | None:
        cancelled = self.flags_for(session_id).cancel
        try:
            result = self.connection.request("session/request_permission", {
                "sessionId": session_id, "toolCall": tool_call, "options": options}, cancelled)
        except (Cancelled, RpcError):
            return None
        outcome = result.get("outcome")
        if not isinstance(outcome, dict) or outcome.get("outcome") != "selected":
            return None
        chosen = outcome.get("optionId")
        return chosen if chosen in {option["optionId"] for option in options} else None

    def opened(self, saved, folder: Path) -> Open:
        terminal = AcpTerminal(saved.id, self.send_update, self.ask_client, err=self.log)
        try:
            session, closer = self.factory.assemble(folder, saved, terminal)
        except SetupFailed as error:
            raise RpcError(AUTH_REQUIRED, str(error)) from None
        found = Open(session, terminal, closer, self.flags_for(saved.id))
        self.open[saved.id] = found
        return found

    def new_session(self, params: dict) -> dict:
        folder = folder_from(params)
        found = self.opened(self.factory.saved_for(folder, None), folder)
        return {"sessionId": found.session.saved.id, "modes": self.modes_of(found)}

    def load_session(self, params: dict) -> dict:
        wanted = session_id_from(params)
        folder = folder_from(params)
        found = self.open.get(wanted)
        if found is None:
            saved = self.factory.saved_for(folder, wanted)
            if saved is None:
                raise RpcError(SESSION_NOT_FOUND, f"no saved conversation {wanted} in {folder}")
            found = self.opened(saved, folder)
        self.replay(found)
        return {"modes": self.modes_of(found)}

    def replay(self, found: Open) -> None:
        for message in found.session.messages:
            text = message_text(message)
            if message.get("role") == "user" and text:
                found.terminal.message(text, "user_message_chunk")
            elif message.get("role") == "assistant" and text:
                found.terminal.message(text)

    def modes_of(self, found: Open) -> dict:
        return mode_state(found.session.gate.mode, self.factory.ceiling)

    def session_named(self, params: dict) -> Open:
        wanted = session_id_from(params)
        found = self.open.get(wanted)
        if found is None:
            raise RpcError(SESSION_NOT_FOUND, f"no open session {wanted}")
        return found

    def set_mode(self, params: dict) -> dict:
        found = self.session_named(params)
        wanted = params.get("modeId")
        if wanted not in modes_up_to(self.factory.ceiling):
            raise RpcError(INVALID_PARAMS, f"mode {wanted!r} is not available; this session allows "
                           f"{', '.join(modes_up_to(self.factory.ceiling))}")
        found.session.gate.mode = wanted
        found.session.tell_mode()
        return {}

    def start_turn(self, flags: Flags) -> bool:
        with self.flag_lock:
            flags.queued = max(flags.queued - 1, 0)
            if flags.cancel.is_set():
                flags.cancel.clear()
                return False
            flags.running = True
            return True

    def end_turn(self, flags: Flags) -> bool:
        with self.flag_lock:
            flags.running = False
            was_cancelled = flags.cancel.is_set()
            flags.cancel.clear()
            return was_cancelled

    def prompt(self, params: dict) -> dict:
        wanted = session_id_from(params)
        flags = self.flags_for(wanted)
        found = self.open.get(wanted)
        if found is None:
            with self.flag_lock:
                flags.queued = max(flags.queued - 1, 0)
            raise RpcError(SESSION_NOT_FOUND, f"no open session {wanted}")
        try:
            text = prompt_text(params.get("prompt"), found.session.workspace.root)
        except RpcError:
            with self.flag_lock:
                flags.queued = max(flags.queued - 1, 0)
            raise
        if not self.start_turn(flags):
            return {"stopReason": STOP_CANCELLED}
        try:
            found.session.ask(text)
        except KeyboardInterrupt:
            pass
        finally:
            was_cancelled = self.end_turn(flags)
        return {"stopReason": STOP_CANCELLED if was_cancelled else STOP_END_TURN}

    def close_sessions(self) -> None:
        for found in self.open.values():
            try:
                found.closer.close()
            except Exception as error:
                self.say(f"couldn't close session {found.session.saved.id}: {error}")
        self.open.clear()


def private_streams():
    protocol_out = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    protocol_in = os.fdopen(os.dup(sys.stdin.fileno()), "rb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, sys.stdin.fileno())
    os.close(nothing)
    sys.stdout = sys.stderr
    return protocol_in, protocol_out


def run(argv: list[str]) -> int:
    options = parsed_options(argv[1:])
    if hasattr(signal, "SIGINT"):
        signal.signal(signal.SIGINT, signal.default_int_handler)
    source, sink = private_streams()
    return Server(source, sink, Factory(options)).run()
