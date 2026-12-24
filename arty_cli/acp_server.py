import argparse
import contextlib
import itertools
import os
import queue
import re
import signal
import sys
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

from arty_cli import __version__, attachments, cli, permissions, remote, rules
from arty_cli.acp_mcp import editor_servers
from arty_cli.acp_sessions import Factory, RulesRefused, SetupFailed, mode_state, modes_up_to
from arty_cli.acp_terminal import AcpTerminal
from arty_cli.acp_wire import (AUTH_REQUIRED, INTERNAL_ERROR, INVALID_PARAMS, INVALID_REQUEST, MAX_FRAME_BYTES,
                               METHOD_NOT_FOUND, SESSION_NOT_FOUND, ClientGone, FrameReader, FrameTooLarge,
                               FrameWriter, RpcError, decoded, interrupts_held, is_response, is_valid_id)

PROTOCOL_VERSION = 1
AGENT_NAME = "arty-cli"
AGENT_TITLE = "ArtyCode"
POLL_SECONDS = 0.05
TEARDOWN_WRITE_SECONDS = 2.0
STOP_END_TURN, STOP_CANCELLED = "end_turn", "cancelled"
CLOSED = object()
FILE_SCHEME = "file"
DRIVE_IN_A_LINK = re.compile(r"/[A-Za-z]:/")
THIS_COMPUTER_IN_A_LINK = ("", "localhost")
NEEDS_INITIALIZE = "send initialize before anything else"
MAX_OPEN_SESSIONS = 8
SESSION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


class Cancelled(Exception):
    pass


@dataclass
class Flags:
    cancel: threading.Event = field(default_factory=threading.Event)
    running: bool = False
    interruptible: bool = False
    queued: int = 0


class TurnGate:
    def __init__(self, server: "Server", flags: Flags):
        self.server = server
        self.flags = flags

    def enter(self) -> None:
        if not self.server.uninterrupted(self.set_interruptible):
            raise KeyboardInterrupt

    def set_interruptible(self) -> bool:
        with self.server.flag_lock:
            if self.flags.cancel.is_set():
                return False
            self.flags.interruptible = True
            return True

    def leave(self) -> None:
        self.server.uninterrupted(self.clear_interruptible)

    def clear_interruptible(self) -> None:
        with self.server.flag_lock:
            self.flags.interruptible = False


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
        found = message.get("id")
        if type(found) is not int:
            return
        with self.lock:
            answers = self.waiting.get(found)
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
    parser.add_argument(permissions.SESSION_RULES, action="append", default=[], metavar="JSON",
                        help="extra ask and deny rules for these sessions, a JSON list written like permissions.rules in "
                             "settings.json: they only tighten the saved rules and are never saved")
    return parser.parse_args(argv)


def folder_from(params: dict) -> Path:
    cwd = params.get("cwd")
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        raise RpcError(INVALID_PARAMS, "cwd must be an absolute path")
    folder = Path(cwd)
    try:
        is_folder = folder.is_dir()
    except (OSError, ValueError):
        is_folder = False
    if not is_folder:
        raise RpcError(INVALID_PARAMS, f"cwd is not a folder: {cwd}")
    return folder


def session_id_from(params: dict) -> str:
    found = params.get("sessionId")
    if not isinstance(found, str) or not SESSION_NAME.fullmatch(found):
        raise RpcError(INVALID_PARAMS, "sessionId must be a plain name made of letters, digits, dots, dashes or underscores")
    return found


def path_in_link(parts) -> str | None:
    path = unquote(parts.path)
    if sys.platform != "win32":
        return path
    on_a_drive_here = parts.netloc.lower() in THIS_COMPUTER_IN_A_LINK and DRIVE_IN_A_LINK.match(path)
    return path[1:] if on_a_drive_here else None


def file_in_project(uri: str, root: Path) -> str | None:
    parts = urlparse(uri)
    if parts.scheme != FILE_SCHEME:
        return None
    named = path_in_link(parts)
    if named is None:
        return None
    try:
        return Path(named).resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return None


def pick_of_block(block, root: Path):
    resource = block.get("resource") if isinstance(block, dict) and block.get("type") == "resource" else None
    if not isinstance(resource, dict):
        return None
    uri = str(resource.get("uri") or "")
    inside = file_in_project(uri, root)
    return attachments.pick_from_resource(resource, inside, urlparse(uri).fragment) if inside else None


def prompt_picks(blocks, root: Path) -> list:
    if not isinstance(blocks, list):
        return []
    return [pick for pick in (pick_of_block(block, root) for block in blocks) if pick]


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
        if pick_of_block(block, root):
            return ""
        if isinstance(resource.get("text"), str):
            return f"Contents of {resource.get('uri') or 'an attachment'}:\n{resource['text']}"
    return ""


def prompt_text(blocks, root: Path) -> str:
    if not isinstance(blocks, list):
        raise RpcError(INVALID_PARAMS, "prompt must be a list of content blocks")
    text = "\n\n".join(part for part in (block_text(block, root) for block in blocks) if part).strip()
    if not text and not prompt_picks(blocks, root):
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
        self.flag_lock = threading.RLock()
        self.client_capabilities: dict = {}
        self.ending = False
        self.exit_code = 0
        self.handling_signals = False
        self.replied = True
        self.initialized = False
        self.methods = {"initialize": self.initialize, "session/new": self.new_session,
                        "session/load": self.load_session, "session/prompt": self.prompt,
                        "session/set_mode": self.set_mode, "session/close": self.close_session}

    def say(self, text: str) -> None:
        self.log.write(text + "\n")
        self.log.flush()

    def run(self) -> int:
        thread = threading.Thread(target=self.read_loop, name="acp-reader", daemon=True)
        thread.start()
        try:
            self.serve()
        finally:
            self.defer_ending_signals()
            self.writer.limit_each_write_to(TEARDOWN_WRITE_SECONDS)
            self.close_sessions()
            self.writer.finish()
        return 0

    def defer_ending_signals(self) -> None:
        if not self.handling_signals:
            return
        for name in cli.ENDING_SIGNALS:
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), self.record_signal)

    def record_signal(self, number, _frame) -> None:
        self.ending = True
        self.exit_code = self.exit_code or cli.SIGNAL_EXIT_BASE + number

    def exit_if_ending(self) -> None:
        if self.ending and self.exit_code:
            raise SystemExit(self.exit_code)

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
        elif message.get("method") == "session/close":
            self.cancel(message.get("params"))
            self.inbox.put(message)
        elif not isinstance(message.get("method"), str):
            self.reply_error(message.get("id") if is_valid_id(message.get("id")) else None,
                             RpcError(INVALID_REQUEST, "the message has no method"))
        else:
            with self.flag_lock:
                self.note_queued_prompt(message)
                self.inbox.put(message)

    def reply_error(self, request_id, error: RpcError) -> None:
        with contextlib.suppress(ClientGone):
            self.writer.error(request_id, error)

    def flags_for(self, session_id) -> Flags | None:
        with self.flag_lock:
            return self.flags.get(session_id) if isinstance(session_id, str) else None

    def queued_flags(self, message: dict) -> Flags | None:
        params = message.get("params")
        if message.get("method") == "session/prompt" and isinstance(params, dict):
            return self.flags_for(params.get("sessionId"))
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
        flags = self.flags_for(params.get("sessionId") if isinstance(params, dict) else None)
        if flags is not None:
            self.cancel_session(flags)

    def cancel_session(self, flags: Flags) -> None:
        with self.flag_lock:
            if not (flags.running or flags.queued):
                return
            flags.cancel.set()
            if flags.interruptible:
                self.interrupt()

    def uninterrupted(self, action):
        while True:
            outcome = []
            try:
                with interrupts_held():
                    outcome.append(action())
            except KeyboardInterrupt:
                self.exit_if_ending()
                if not outcome:
                    continue
            return outcome[0]

    def stop_everything(self) -> None:
        with self.flag_lock:
            known = list(self.flags.values())
        for flags in known:
            self.cancel_session(flags)

    def serve(self) -> None:
        while True:
            self.exit_if_ending()
            try:
                message = self.inbox.get()
            except KeyboardInterrupt:
                continue
            if message is CLOSED:
                return
            self.replied = "id" not in message
            try:
                self.handle(message)
            except KeyboardInterrupt:
                self.exit_if_ending()
                with contextlib.suppress(KeyboardInterrupt):
                    self.answer_interrupted(message)
            except ClientGone:
                return
            except Exception:
                self.say(traceback.format_exc())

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
                self.send_error(request_id, RpcError(METHOD_NOT_FOUND, f"unknown method: {method}"))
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
            result = handler(params)
            self.reply_once(lambda: self.writer.result(request_id, result))
        except RpcError as error:
            self.send_error(request_id, error)
        except Cancelled:
            self.send_error(request_id, RpcError(INTERNAL_ERROR, "cancelled"))
        except ClientGone:
            raise
        except Exception as error:
            self.say(traceback.format_exc())
            self.send_error(request_id, RpcError(INTERNAL_ERROR, f"ArtyCode hit an unexpected problem: {error}"))

    def reply_once(self, send) -> None:
        def action() -> None:
            if not self.replied:
                self.replied = True
                send()

        self.uninterrupted(action)

    def send_error(self, request_id, error: RpcError) -> None:
        self.reply_once(lambda: self.writer.error(request_id, error))

    def waiting_prompts(self, session_id: str) -> int:
        with self.inbox.mutex:
            waiting = list(self.inbox.queue)
        return sum(1 for message in waiting if isinstance(message, dict) and message.get("method") == "session/prompt"
                   and isinstance(message.get("params"), dict) and message["params"].get("sessionId") == session_id)

    def answer_interrupted(self, message: dict) -> None:
        flags = self.queued_flags(message)
        if flags is not None:
            self.uninterrupted(lambda: self.settle_after_interrupt(flags, message["params"]["sessionId"]))
        if not is_valid_id(message.get("id")):
            return
        if flags is not None:
            self.reply_once(lambda: self.writer.result(message["id"], {"stopReason": STOP_CANCELLED}))
        else:
            self.reply_once(lambda: self.writer.error(message["id"], RpcError(INTERNAL_ERROR, "the request was interrupted")))

    def settle_after_interrupt(self, flags: Flags, session_id: str) -> None:
        self.end_turn(flags)
        with self.flag_lock:
            flags.queued = self.waiting_prompts(session_id)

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
                                      "mcpCapabilities": {"http": True, "sse": False},
                                      "sessionCapabilities": {"close": {}}},
                "agentInfo": {"name": AGENT_NAME, "title": AGENT_TITLE, "version": __version__},
                "authMethods": []}

    def send_update(self, session_id: str, update: dict) -> None:
        self.writer.notify("session/update", {"sessionId": session_id, "update": update})

    def ask_client(self, session_id: str, tool_call: dict, options: list[dict]) -> str | None:
        if self.ending:
            return None
        flags = self.flags_for(session_id)
        cancelled = flags.cancel if flags is not None else None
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

    def make_room(self) -> None:
        while len(self.open) >= MAX_OPEN_SESSIONS:
            idle = [session_id for session_id, found in self.open.items() if not self.is_busy(found)]
            if not idle:
                raise RpcError(INTERNAL_ERROR, f"{MAX_OPEN_SESSIONS} sessions are busy; close one first")
            self.release(idle[0])

    def is_busy(self, found: Open) -> bool:
        with self.flag_lock:
            return (found.flags.running or found.flags.interruptible or found.flags.queued > 0
                    or found.terminal.is_asking())

    def used(self, session_id: str) -> None:
        if session_id in self.open:
            self.open[session_id] = self.open.pop(session_id)

    def release(self, session_id: str) -> None:
        found = self.open.pop(session_id, None)
        with self.flag_lock:
            self.flags.pop(session_id, None)
        if found is not None:
            self.tear_down(found)

    def tear_down(self, found: Open) -> None:
        try:
            found.closer.close()
        except Exception as error:
            self.say(f"couldn't close session {found.session.saved.id}: {error}")

    def require_room(self) -> None:
        if len(self.open) >= MAX_OPEN_SESSIONS and all(self.is_busy(found) for found in self.open.values()):
            raise RpcError(INTERNAL_ERROR, f"{MAX_OPEN_SESSIONS} sessions are busy; close one first")

    def opened(self, saved, folder: Path, servers: list) -> Open:
        self.require_room()
        terminal = AcpTerminal(saved.id, self.send_update, self.ask_client, err=self.log)
        try:
            session, closer = self.factory.assemble(folder, saved, terminal, servers)
        except SetupFailed as error:
            raise RpcError(AUTH_REQUIRED, str(error)) from None
        except RulesRefused as error:
            raise RpcError(INVALID_PARAMS, str(error)) from None
        flags = Flags()
        terminal.turn_gate = TurnGate(self, flags)
        found = Open(session, terminal, closer, flags)
        try:
            self.make_room()
        except RpcError:
            self.tear_down(found)
            raise
        with self.flag_lock:
            self.flags[saved.id] = flags
        self.open[saved.id] = found
        return found

    def new_session(self, params: dict) -> dict:
        folder = folder_from(params)
        servers = editor_servers(params)
        found = self.opened(self.factory.saved_for(folder, None), folder, servers)
        return {"sessionId": found.session.saved.id, "modes": self.modes_of(found)}

    def load_session(self, params: dict) -> dict:
        wanted = session_id_from(params)
        folder = folder_from(params)
        servers = editor_servers(params)
        found = self.open.get(wanted)
        if found is not None and found.session.workspace.root != folder.resolve():
            raise RpcError(INVALID_PARAMS, f"session {wanted} belongs to {found.session.workspace.root}, not {folder}")
        if found is None:
            saved = self.factory.saved_for(folder, wanted)
            if saved is None:
                raise RpcError(SESSION_NOT_FOUND, f"no saved conversation {wanted} in {folder}")
            found = self.opened(saved, folder, servers)
        self.used(wanted)
        self.replay(found)
        return {"modes": self.modes_of(found)}

    def close_session(self, params: dict) -> dict:
        self.session_named(params)
        self.release(session_id_from(params))
        return {}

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
            flags.interruptible = False
            was_cancelled = flags.cancel.is_set()
            flags.cancel.clear()
            return was_cancelled

    def prompt(self, params: dict) -> dict:
        wanted = session_id_from(params)
        found = self.open.get(wanted)
        if found is None:
            raise RpcError(SESSION_NOT_FOUND, f"no open session {wanted}")
        flags = found.flags
        self.used(wanted)
        try:
            text = prompt_text(params.get("prompt"), found.session.workspace.root)
            picks = prompt_picks(params.get("prompt"), found.session.workspace.root)
        except RpcError:
            self.uninterrupted(lambda: self.drop_queued_prompt({"method": "session/prompt", "params": params}))
            raise
        if not self.uninterrupted(lambda: self.start_turn(flags)):
            return {"stopReason": STOP_CANCELLED}
        try:
            found.session.ask(text, picks=picks)
        except KeyboardInterrupt:
            pass
        finally:
            was_cancelled = self.uninterrupted(lambda: self.end_turn(flags))
        self.exit_if_ending()
        return {"stopReason": STOP_CANCELLED if was_cancelled else STOP_END_TURN}

    def close_sessions(self) -> None:
        for session_id in list(self.open):
            self.release(session_id)

    def end_on_signal(self, number, _frame) -> None:
        for name in cli.ENDING_SIGNALS:
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_IGN)
        self.ending = True
        self.exit_code = cli.SIGNAL_EXIT_BASE + number
        self.writer.limit_each_write_to(TEARDOWN_WRITE_SECONDS)
        raise SystemExit(self.exit_code)

    def run_ending_on_signals(self) -> int:
        with cli.signals_end_cleanly(takes_interrupt_back=True):
            for name in cli.ENDING_SIGNALS:
                if hasattr(signal, name):
                    signal.signal(getattr(signal, name), self.end_on_signal)
            self.handling_signals = True
            returned = self.run()
        if self.exit_code:
            raise SystemExit(self.exit_code)
        return returned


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
    source, sink = private_streams()
    server = Server(source, sink, Factory(options))
    try:
        return server.run_ending_on_signals()
    except SystemExit as stop:
        if server.writer.abandoned:
            sys.stderr.flush()
            os._exit(stop.code if isinstance(stop.code, int) else 1)
        raise
