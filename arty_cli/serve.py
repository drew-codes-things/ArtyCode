import argparse
import hmac
import ipaddress
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from arty_cli import link_safety, permissions, private_windows, settings, view

SERVE = "serve"
MODE_ORDER = (permissions.PLAN, permissions.DEFAULT, permissions.AUTO_EDIT, permissions.AUTO, permissions.ALLOW_ALL)
KEY_WORD = "key"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 7787
LOCALHOST = "localhost"
KEY_FILE = "serve.key"
KEY_BYTES = 32
MIN_KEY_CHARS = 32
KEY_CHARACTERS = re.compile(r"^[A-Za-z0-9._~+/=-]+$")
PRIVATE_FOLDER_MODE = 0o700
PRIVATE_FILE_MODE = 0o600
OTHERS_BITS = 0o077
MAX_BODY_BYTES = 262_144
MAX_PROMPT_CHARS = 200_000
DEFAULT_MAX_SESSIONS = 4
MAX_ALLOWED_SESSIONS = 32
MAX_CONNECTIONS = 32
MAX_CONNECTIONS_PER_CLIENT = 16
LOOPBACK_CLIENT = "this computer"
REQUEST_SECONDS = 15
BODY_CHUNK_BYTES = 65536
BUCKET_SIZE = 60
REFILL_PER_SECOND = 2.0
FAILED_KEY_COST = 10
FAILED_BUCKET, GOOD_BUCKET = "failed ", "good "
MAX_TRACKED_CLIENTS = 256
READ_SECONDS = 20
KEEP_ALIVE_SECONDS = 15
MAX_KEPT_EVENTS = 5000
MAX_ENDED_KEPT = 20
END_GRACE_SECONDS = 5
SESSION_MARK = "ARTY_API_SESSION"
PROCESS_FOLDER = Path("/proc")
STOP_SIGNALS = ("SIGTERM", "SIGHUP")
MAX_EVENT_LINE_BYTES = 4_194_304
MAX_NOTE_CHARS = 2000
API = "/v1"
SESSIONS = f"{API}/sessions"
SESSION_PATH = re.compile(r"^/v1/sessions/([A-Za-z0-9]{1,64})(?:/(events|prompt|approvals|interrupt))?$")
SESSION_ID_BYTES = 12
MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$")
CONVERSATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
CREATE_FIELDS = frozenset({"prompt", "mode", "model", "resume"})
JSON_TYPE = "application/json"
EVENT_STREAM_TYPE = "text/event-stream"
BROWSER_HEADERS = ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode")
STARTING, IDLE, WORKING, ENDED = "starting", "idle", "working", "ended"
NOT_SET_UP = 2
FAILED = 1
WINDOWS_NEW_GROUP = 0x00000200
PYTHON_PATH = "PYTHONPATH"
SHARED_TEMP_FOLDERS = ("/tmp", "/var/tmp", "/dev/shm")
TEMP_VARIABLES = ("TMPDIR", "TEMP", "TMP")


class ServeError(Exception):
    pass


class RequestError(Exception):
    def __init__(self, status: int, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status = status
        self.headers = headers or {}


def is_within(mode: str, ceiling: str) -> bool:
    return MODE_ORDER.index(mode) <= MODE_ORDER.index(ceiling)


def handles(argv: list[str]) -> bool:
    return bool(argv) and argv[0] == SERVE


def key_path() -> Path:
    return settings.config_dir() / KEY_FILE


def read_command(path: Path) -> str:
    quoted = str(path).replace("'", "'\\''")
    return f'type "{path}"' if sys.platform == "win32" else f"cat '{quoted}'"


def created_key_file(path: Path) -> int:
    if sys.platform == "win32":
        return private_windows.created(path)
    return os.open(path, link_safety.flags("O_WRONLY", "O_CREAT", "O_EXCL", "O_NOFOLLOW"), PRIVATE_FILE_MODE)


def made_key(path: Path) -> bool:
    if path.exists() or path.is_symlink():
        return False
    path.parent.mkdir(parents=True, exist_ok=True, mode=PRIVATE_FOLDER_MODE)
    with os.fdopen(created_key_file(path), "w", encoding="utf-8") as handle:
        if hasattr(os, "fchmod"):
            os.fchmod(handle.fileno(), PRIVATE_FILE_MODE)
        handle.write(secrets.token_urlsafe(KEY_BYTES) + "\n")
    return True


def is_private(descriptor: int) -> bool:
    if sys.platform == "win32":
        return private_windows.is_private(descriptor)
    details = os.fstat(descriptor)
    return details.st_mode & OTHERS_BITS == 0 and details.st_uid == os.getuid()


def privacy_help(path: Path) -> str:
    if sys.platform == "win32":
        return f'icacls "{path}" shows who can read it'
    return f"chmod 600 '{path}'"


def read_key(path: Path) -> str:
    try:
        descriptor = link_safety.opened_to_read(path, waits=True)
    except OSError as error:
        raise ServeError(f"Couldn't open the API key file {path}: {error.strerror or error}") from None
    with os.fdopen(descriptor, "r", encoding="utf-8", errors="replace") as handle:
        if not is_private(handle.fileno()):
            raise ServeError(f"The API key file {path} can be read by others or isn't yours. Make it private "
                             f"({privacy_help(path)}) or remove it to get a new key.")
        key = handle.read().strip()
    if len(key) < MIN_KEY_CHARS or not KEY_CHARACTERS.fullmatch(key):
        raise ServeError(f"The API key in {path} is too short or has odd characters. Remove the file to get a new "
                         f"key, or put at least {MIN_KEY_CHARS} letters and digits in it.")
    return key


def is_same_key(given: str, key: str) -> bool:
    return hmac.compare_digest(given.encode("utf-8", errors="replace"), key.encode("utf-8"))


def listening_address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if host.lower() == LOCALHOST:
        return ipaddress.ip_address(DEFAULT_HOST)
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        raise ServeError(f"--host takes an IP address (such as {DEFAULT_HOST} or ::1), not {host!r}.") from None


def host_and_port(header: str) -> tuple[str, str]:
    if header.startswith("["):
        closing = header.find("]")
        if closing < 0:
            return "", ""
        return header[1:closing], header[closing + 1:].removeprefix(":")
    name, colon, port = header.rpartition(":")
    return (name, port) if colon and ":" not in name else (header, "")


def is_ip_literal(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def is_allowed_host(header: str | None, port: int, allow_remote: bool) -> bool:
    if not header:
        return False
    name, given_port = host_and_port(header.strip())
    if given_port and given_port != str(port):
        return False
    if name.lower() == LOCALHOST:
        return True
    if not is_ip_literal(name):
        return False
    return allow_remote or ipaddress.ip_address(name).is_loopback


class Bucket:
    def __init__(self, size: int, per_second: float, clock=time.monotonic):
        self.size = size
        self.per_second = per_second
        self.clock = clock
        self.tokens = float(size)
        self.updated = clock()

    def take(self, cost: float = 1.0) -> bool:
        now = self.clock()
        self.tokens = min(self.size, self.tokens + (now - self.updated) * self.per_second)
        self.updated = now
        if self.tokens < cost:
            return False
        self.tokens -= cost
        return True

    def seconds_until(self, cost: float = 1.0) -> int:
        return max(1, int((cost - self.tokens) / self.per_second) + 1)


class Limiter:
    def __init__(self, size: int = BUCKET_SIZE, per_second: float = REFILL_PER_SECOND, clock=time.monotonic):
        self.size = size
        self.per_second = per_second
        self.clock = clock
        self.buckets: dict[str, Bucket] = {}
        self.lock = threading.Lock()

    def bucket(self, client: str) -> Bucket:
        found = self.buckets.pop(client, None) or Bucket(self.size, self.per_second, self.clock)
        self.buckets[client] = found
        while len(self.buckets) > MAX_TRACKED_CLIENTS:
            self.buckets.pop(next(iter(self.buckets)))
        return found

    def allowed(self, client: str, cost: float = 1.0, failed: bool = False) -> tuple[bool, int]:
        with self.lock:
            found = self.bucket(f"{FAILED_BUCKET if failed else GOOD_BUCKET}{client}")
            return found.take(cost), found.seconds_until(cost)


def note_event(text: str) -> dict:
    return {"type": "note", "text": view.concealed(text)[:MAX_NOTE_CHARS]}


@dataclass
class ApiSession:
    id: str
    mode: str
    process: subprocess.Popen
    created: float = field(default_factory=time.time)
    state: str = STARTING
    model: str = ""
    conversation_id: str = ""
    exit_code: int | None = None
    events: list = field(default_factory=list)
    first_number: int = 1
    pending: set = field(default_factory=set)
    pidfd: int | None = None

    def __post_init__(self):
        self.changed = threading.Condition()
        self.writing = threading.Lock()
        self.signalling = threading.Lock()

    @property
    def ended(self) -> bool:
        return self.state == ENDED

    def add(self, event: dict) -> None:
        with self.changed:
            self.note_state(event)
            self.events.append(event)
            overflow = len(self.events) - MAX_KEPT_EVENTS
            if overflow > 0:
                del self.events[:overflow]
                self.first_number += overflow
            self.changed.notify_all()

    def note_state(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            self.state = IDLE
            self.model = str(event.get("model") or "")
            self.conversation_id = str(event.get("session_id") or "")
            self.mode = str(event.get("permission_mode") or self.mode)
        elif kind == "user":
            self.state = WORKING
        elif kind == "result" and self.state != ENDED:
            self.state = IDLE
        elif kind == "status" and isinstance(event.get("mode"), str):
            self.mode = event["mode"]
        elif kind == "permission" and isinstance(event.get("request_id"), str):
            self.pending.add(event["request_id"])
        elif kind == "permission_answered":
            self.pending.discard(event.get("request_id"))
        elif kind == "ended":
            self.state = ENDED
            self.pending.clear()

    def after(self, number: int, wait: float) -> tuple[list[tuple[int, dict]], bool]:
        with self.changed:
            last = self.first_number + len(self.events) - 1
            if number >= last and not self.ended:
                self.changed.wait(wait)
                last = self.first_number + len(self.events) - 1
            start = max(number + 1, self.first_number)
            found = [(index, self.events[index - self.first_number]) for index in range(start, last + 1)]
            return found, self.ended

    def send(self, item: dict) -> None:
        if self.ended or self.process.stdin is None:
            raise RequestError(409, "This session has ended.")
        line = (json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8")
        with self.writing:
            try:
                self.process.stdin.write(line)
                self.process.stdin.flush()
            except (OSError, ValueError):
                raise RequestError(409, "This session has ended.") from None

    def described(self) -> dict:
        with self.changed:
            return {"id": self.id, "state": self.state, "mode": self.mode, "model": self.model,
                    "conversation_id": self.conversation_id, "created": int(self.created),
                    "pending_approvals": sorted(self.pending), "exit_code": self.exit_code,
                    "events": self.first_number + len(self.events) - 1}

    def close_input(self) -> None:
        with self.writing:
            if self.process.stdin is not None and not self.process.stdin.closed:
                try:
                    self.process.stdin.close()
                except OSError as error:
                    self.add(note_event(f"Closing the session's input failed: {error}"))


def child_command(project: Path, mode: str, ceiling: str, model: str = "", resume: str = "",
                  mark: str = "") -> list[str]:
    words = [sys.executable, "-P", "-m", "arty_cli.api_session", "--project", str(project),
             "--permission-mode", mode, "--ceiling", ceiling]
    if mark:
        words.append(f"--mark={mark}")
    if model:
        words.append(f"--model={model}")
    if resume:
        words.append(f"--resume={resume}")
    return words


def own_group() -> dict:
    if sys.platform == "win32":
        return {"creationflags": WINDOWS_NEW_GROUP}
    return {"start_new_session": True}


def is_inside(place: str, folder: str) -> bool:
    try:
        return os.path.commonpath([place, folder]) == folder
    except ValueError:
        return False


def temp_folders(environ) -> list[str]:
    named = [environ.get(name, "") for name in TEMP_VARIABLES]
    return [os.path.realpath(folder) for folder in (*SHARED_TEMP_FOLDERS, tempfile.gettempdir(), *named) if folder]


def is_safe_import_folder(part: str, project: Path, unsafe: list[str]) -> bool:
    if not part or not os.path.isabs(part) or not os.path.isdir(part):
        return False
    found = os.path.realpath(part)
    return not any(is_inside(found, folder) for folder in (os.path.realpath(project), *unsafe))


def own_code_folder() -> Path:
    return Path(__file__).resolve().parent.parent


def child_environment(project: Path, environ=os.environ) -> dict:
    unsafe = temp_folders(environ)
    kept = [part for part in environ.get(PYTHON_PATH, "").split(os.pathsep)
            if is_safe_import_folder(part, project, unsafe)]
    return {**environ, PYTHON_PATH: os.pathsep.join([str(own_code_folder()), *kept])}


def own_code_warning(project: Path) -> str:
    own = own_code_folder()
    if not is_inside(str(own), os.path.realpath(project)):
        return ""
    return (f"ArtyCode's own code ({own}) is inside the project, so a session can change the code later sessions "
            "start with. Run the server from an installed copy to keep them apart.")


def started_process(command: list[str], project: Path) -> subprocess.Popen:
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=str(project), env=child_environment(project), **own_group())


class Hub:
    def __init__(self, project: Path, ceiling: str, max_sessions: int, start=started_process):
        self.project = project
        self.ceiling = ceiling
        self.max_sessions = max_sessions
        self.start_process = start
        self.sessions: dict[str, ApiSession] = {}
        self.lock = threading.Lock()

    def running(self) -> list[ApiSession]:
        return [session for session in self.sessions.values() if not session.ended]

    def forget_old(self) -> None:
        ended = [session for session in self.sessions.values() if session.ended]
        for session in ended[:max(0, len(ended) - MAX_ENDED_KEPT)]:
            self.sessions.pop(session.id, None)

    def start(self, mode: str, model: str, resume: str, prompt: str) -> ApiSession:
        with self.lock:
            if len(self.running()) >= self.max_sessions:
                raise RequestError(429, f"This server runs at most {self.max_sessions} sessions at once. End one "
                                        "(DELETE /v1/sessions/<id>) first.")
            self.forget_old()
            session_id = secrets.token_hex(SESSION_ID_BYTES)
            command = child_command(self.project, mode, self.ceiling, model, resume, session_id)
            try:
                process = self.start_process(command, self.project)
            except OSError as error:
                raise RequestError(500, f"The session couldn't start: {error}") from None
            session = ApiSession(session_id, mode, process, pidfd=opened_pidfd(process.pid))
            self.sessions[session.id] = session
        watch(session)
        if prompt:
            session.send({"type": "message", "text": prompt})
        return session

    def get(self, session_id: str) -> ApiSession:
        found = self.sessions.get(session_id)
        if found is None:
            raise RequestError(404, f"No session {session_id}.")
        return found

    def listed(self) -> list[dict]:
        with self.lock:
            found = list(self.sessions.values())
        return [session.described() for session in found]

    def end(self, session: ApiSession) -> threading.Thread | None:
        if session.ended:
            return None
        try:
            session.send({"type": "end"})
        except RequestError as error:
            session.add(note_event(f"The session couldn't be told to end first: {error}"))
        session.close_input()
        stopping = threading.Thread(target=stop_later, args=(session,), daemon=True, name="arty-api-stop")
        stopping.start()
        return stopping

    def end_all(self) -> None:
        sessions = list(self.sessions.values())
        stopping = [thread for thread in map(self.end, sessions) if thread is not None]
        try:
            wait_for_all(stopping)
        except KeyboardInterrupt:
            for session in sessions:
                stop_now(session)


def wait_for_all(threads: list[threading.Thread]) -> None:
    for thread in threads:
        thread.join()


def stop_later(session: ApiSession) -> None:
    try:
        session.process.wait(END_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        session.process.terminate()
        try:
            session.process.wait(END_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            stop_now(session)
            wait_for_exit(session)
    stop_left_behind(session.id)


def wait_for_exit(session: ApiSession) -> None:
    try:
        session.process.wait(END_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        session.add(note_event("The session did not exit after it was killed."))


def opened_pidfd(pid: int) -> int | None:
    if not hasattr(os, "pidfd_open"):
        return None
    try:
        return os.pidfd_open(pid)
    except OSError:
        return None


def is_still_running(session: ApiSession) -> bool:
    if session.process.returncode is not None:
        return False
    with session.signalling:
        if session.pidfd is None:
            return session.process.poll() is None
        try:
            signal.pidfd_send_signal(session.pidfd, 0)
        except ProcessLookupError:
            return False
        return True


def kill_leader(session: ApiSession) -> None:
    with session.signalling:
        if session.pidfd is None:
            session.process.kill()
            return
        try:
            signal.pidfd_send_signal(session.pidfd, signal.SIGKILL)
        except ProcessLookupError:
            return


def closed_pidfd(session: ApiSession) -> None:
    with session.signalling:
        if session.pidfd is not None:
            os.close(session.pidfd)
            session.pidfd = None


def stop_now(session: ApiSession) -> None:
    if is_still_running(session):
        if sys.platform != "win32":
            signal_group(session.process.pid)
        kill_leader(session)
    stop_left_behind(session.id)


def client_key(address: str) -> str:
    try:
        found = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return address
    found = getattr(found, "ipv4_mapped", None) or found
    return LOOPBACK_CLIENT if found.is_loopback else str(found)


def signal_group(group: int) -> None:
    if group == os.getpgrp():
        return
    try:
        os.killpg(group, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def is_marked(environ_path: Path, wanted: bytes) -> bool:
    try:
        return wanted in environ_path.read_bytes().split(b"\0")
    except OSError:
        return False


def processes_marked(session_id: str) -> list[int]:
    wanted = f"{SESSION_MARK}={session_id}".encode()
    try:
        entries = [entry for entry in os.scandir(PROCESS_FOLDER) if entry.name.isdigit()]
    except OSError:
        return []
    return [int(entry.name) for entry in entries if is_marked(Path(entry.path) / "environ", wanted)]


def stop_left_behind(session_id: str) -> None:
    for pid in processes_marked(session_id):
        try:
            signal_group(os.getpgid(pid))
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            continue


def watch(session: ApiSession) -> None:
    readers = [threading.Thread(target=read_events, args=(session,), daemon=True, name="arty-api-events"),
               threading.Thread(target=read_notes, args=(session,), daemon=True, name="arty-api-notes")]
    for reader in readers:
        reader.start()
    threading.Thread(target=wait_for_end, args=(session, readers), daemon=True, name="arty-api-end").start()


def read_events(session: ApiSession) -> None:
    stream = session.process.stdout
    while True:
        line = stream.readline(MAX_EVENT_LINE_BYTES)
        if not line:
            return
        if not line.endswith(b"\n") and len(line) >= MAX_EVENT_LINE_BYTES:
            while line and not line.endswith(b"\n"):
                line = stream.readline(MAX_EVENT_LINE_BYTES)
            session.add(note_event("An event too large to pass on was left out."))
            continue
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        session.add(event if isinstance(event, dict) and isinstance(event.get("type"), str)
                    else note_event("The session wrote a line that wasn't an event; it was left out."))


def read_notes(session: ApiSession) -> None:
    for line in session.process.stderr:
        text = line.decode("utf-8", errors="replace").rstrip()
        if text:
            session.add(note_event(text))


def wait_for_end(session: ApiSession, readers: list[threading.Thread]) -> None:
    code = session.process.wait()
    closed_pidfd(session)
    stop_left_behind(session.id)
    for reader in readers:
        reader.join()
    session.exit_code = code
    session.add({"type": "ended", "exit_code": code})


def body_length(handler) -> int:
    lengths = handler.headers.get_all("Content-Length") or []
    if not lengths:
        raise RequestError(411, "Send a Content-Length.")
    text = lengths[0].strip()
    if len(lengths) > 1 or not (text.isascii() and text.isdigit()):
        raise RequestError(400, "Send one Content-Length, as a number.")
    length = int(text)
    if length > MAX_BODY_BYTES:
        raise RequestError(413, f"The body is larger than {MAX_BODY_BYTES} bytes.")
    return length


def body_bytes(handler, length: int) -> bytes:
    deadline = handler.started + REQUEST_SECONDS
    chunks, left = [], length
    while left:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RequestError(408, "The request took too long to arrive.")
        handler.connection.settimeout(min(READ_SECONDS, remaining))
        try:
            chunk = handler.rfile.read1(min(left, BODY_CHUNK_BYTES))
        except TimeoutError:
            raise RequestError(408, "The request took too long to arrive.") from None
        if not chunk:
            raise RequestError(400, "The body ended before its Content-Length.")
        chunks.append(chunk)
        left -= len(chunk)
    handler.connection.settimeout(READ_SECONDS)
    return b"".join(chunks)


def body_of(handler) -> dict:
    if "Transfer-Encoding" in handler.headers:
        raise RequestError(400, "Send the body with a Content-Length, not in chunks.")
    content_type = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if content_type != JSON_TYPE:
        raise RequestError(415, f"Send the body as {JSON_TYPE}.")
    raw = body_bytes(handler, body_length(handler))
    try:
        found = json.loads(raw or b"{}")
    except (ValueError, RecursionError):
        raise RequestError(400, "The body isn't JSON (or is nested too deeply).") from None
    if not isinstance(found, dict):
        raise RequestError(400, "The body must be a JSON object.")
    return found


def text_field(body: dict, name: str, required: bool = False) -> str:
    value = body.get(name)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise RequestError(400, f"{name} must be text.")
    if len(value) > MAX_PROMPT_CHARS:
        raise RequestError(413, f"{name} is longer than {MAX_PROMPT_CHARS} characters.")
    return value


def checked_start(body: dict, ceiling: str) -> tuple[str, str, str, str]:
    unknown = sorted(set(body) - CREATE_FIELDS)
    if unknown:
        raise RequestError(400, f"Unknown fields: {', '.join(unknown)}.")
    mode = body.get("mode", ceiling)
    if mode not in MODE_ORDER:
        raise RequestError(400, f"mode must be one of {', '.join(MODE_ORDER)}.")
    if not is_within(mode, ceiling):
        raise RequestError(403, f"This server lets sessions go no further than {ceiling}, so {mode} isn't allowed.")
    model = text_field(body, "model")
    if model and not MODEL_NAME.fullmatch(model):
        raise RequestError(400, "model isn't a model name.")
    resume = text_field(body, "resume")
    if resume and not CONVERSATION_ID.fullmatch(resume):
        raise RequestError(400, "resume isn't a conversation id.")
    return mode, model, resume, text_field(body, "prompt")


def sse_lines(number: int, event: dict) -> bytes:
    data = json.dumps(event, ensure_ascii=False)
    return f"id: {number}\nevent: {event['type']}\ndata: {data}\n\n".encode("utf-8")


def first_event_wanted(handler, query: dict) -> int:
    given = (query.get("after") or [handler.headers.get("Last-Event-ID") or "0"])[0]
    if not given.isdigit():
        raise RequestError(400, "after must be an event number.")
    return int(given)


def handler_for(state: "Served"):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ArtyCode"
        sys_version = ""
        timeout = READ_SECONDS

        def log_message(self, form, *values):
            return None

        def log_request(self, code="-", size="-"):
            state.log(f"{self.command} {urlsplit(self.path).path} {code}")

        def reply(self, status: int, body: dict, headers: dict | None = None) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", JSON_TYPE)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def refused(self, error: RequestError) -> None:
            self.reply(error.status, {"error": str(error)}, error.headers)

        def admitted(self) -> None:
            if not is_allowed_host(self.headers.get("Host"), state.port, state.allow_remote):
                raise RequestError(421, "This server only answers to its own address (Host header refused).")
            if any(self.headers.get(name) for name in BROWSER_HEADERS):
                raise RequestError(403, "Requests from web pages are refused.")
            client = client_key(self.client_address[0])
            scheme, _, given = (self.headers.get("Authorization") or "").partition(" ")
            has_key = scheme.lower() == "bearer" and is_same_key(given.strip(), state.key)
            allowed, wait = state.limiter.allowed(client, 1.0 if has_key else FAILED_KEY_COST, failed=not has_key)
            if not allowed:
                raise RequestError(429, "Too many requests; slow down.", {"Retry-After": str(wait)})
            if not has_key:
                raise RequestError(401, "A valid key is needed: Authorization: Bearer <key>.",
                                   {"WWW-Authenticate": "Bearer"})

        def setup(self):
            super().setup()
            self.started = time.monotonic()
            self.cutoff = threading.Timer(REQUEST_SECONDS, self.cut_off)
            self.cutoff.daemon = True
            self.cutoff.start()

        def cut_off(self) -> None:
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                return

        def finish(self):
            self.cutoff.cancel()
            super().finish()

        def handled(self, route) -> None:
            self.cutoff.cancel()
            try:
                self.admitted()
                route()
            except RequestError as error:
                self.refused_quietly(error)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                self.went_away()

        def refused_quietly(self, error: RequestError) -> None:
            try:
                self.refused(error)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                self.went_away()

        def went_away(self) -> None:
            state.log(f"{self.command} {urlsplit(self.path).path}: the client went away")

        def do_GET(self):
            self.handled(self.get_route)

        def do_POST(self):
            self.handled(self.post_route)

        def do_DELETE(self):
            self.handled(self.delete_route)

        def do_PUT(self):
            self.handled(self.not_allowed)

        def do_PATCH(self):
            self.handled(self.not_allowed)

        def do_OPTIONS(self):
            self.refused(RequestError(405, "Not allowed."))

        def do_HEAD(self):
            self.refused(RequestError(405, "Not allowed."))

        def not_allowed(self) -> None:
            raise RequestError(405, "Not allowed.")

        def target(self) -> tuple[ApiSession | None, str]:
            path = urlsplit(self.path).path
            if path == SESSIONS:
                return None, ""
            found = SESSION_PATH.fullmatch(path)
            if not found:
                raise RequestError(404, "No such endpoint.")
            return state.hub.get(found.group(1)), found.group(2) or ""

        def get_route(self) -> None:
            session, action = self.target()
            if session is None:
                self.reply(200, {"sessions": state.hub.listed()})
            elif action == "":
                self.reply(200, session.described())
            elif action == "events":
                self.stream(session)
            else:
                raise RequestError(405, "Not allowed.")

        def post_route(self) -> None:
            session, action = self.target()
            body = body_of(self)
            if session is None:
                mode, model, resume, prompt = checked_start(body, state.hub.ceiling)
                made = state.hub.start(mode, model, resume, prompt)
                self.reply(201, {"id": made.id, "mode": mode, "events": f"{SESSIONS}/{made.id}/events"})
            elif action == "prompt":
                session.send({"type": "message", "text": text_field(body, "text", required=True)})
                self.reply(202, {"queued": True})
            elif action == "approvals":
                self.approve(session, body)
            elif action == "interrupt":
                session.send({"type": "interrupt"})
                self.reply(202, {"interrupting": True})
            else:
                raise RequestError(405, "Not allowed.")

        def approve(self, session: ApiSession, body: dict) -> None:
            request_id, allow = body.get("request_id"), body.get("allow")
            if not isinstance(request_id, str) or not isinstance(allow, bool):
                raise RequestError(400, "Send request_id (text) and allow (true or false).")
            if request_id not in session.pending:
                raise RequestError(404, f"No open question {request_id} in this session.")
            session.send({"type": "answer", "request_id": request_id, "allow": allow})
            self.reply(202, {"answered": True})

        def delete_route(self) -> None:
            session, action = self.target()
            if session is None or action:
                raise RequestError(405, "Not allowed.")
            state.hub.end(session)
            self.reply(202, {"ending": True})

        def stream(self, session: ApiSession) -> None:
            number = first_event_wanted(self, parse_qs(urlsplit(self.path).query))
            self.send_response(200)
            self.send_header("Content-Type", EVENT_STREAM_TYPE)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            while True:
                found, ended = session.after(number, KEEP_ALIVE_SECONDS)
                for number, event in found:
                    self.wfile.write(sse_lines(number, event))
                if not found and ended:
                    return
                if not found:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()

    return Handler


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, address: tuple, family: int, handler, connections: int = MAX_CONNECTIONS,
                 per_client: int = MAX_CONNECTIONS_PER_CLIENT):
        self.address_family = family
        self.slots = threading.BoundedSemaphore(connections)
        self.per_client = per_client
        self.open_by_client: dict[str, int] = {}
        self.counting = threading.Lock()
        super().__init__(address, handler)

    def took_client_slot(self, client: str) -> bool:
        with self.counting:
            if self.open_by_client.get(client, 0) >= self.per_client:
                return False
            self.open_by_client[client] = self.open_by_client.get(client, 0) + 1
            return True

    def gave_back_client_slot(self, client: str) -> None:
        with self.counting:
            left = self.open_by_client.get(client, 1) - 1
            if left > 0:
                self.open_by_client[client] = left
            else:
                self.open_by_client.pop(client, None)

    def process_request(self, request, client_address):
        client = client_key(client_address[0])
        if not self.took_client_slot(client):
            self.turn_away(request)
            self.shutdown_request(request)
            return
        if not self.slots.acquire(blocking=False):
            self.gave_back_client_slot(client)
            self.turn_away(request)
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            self.gave_back_client_slot(client)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()
            self.gave_back_client_slot(client_key(client_address[0]))

    def turn_away(self, request) -> None:
        body = b'{"error": "Too many connections at once."}'
        head = (f"HTTP/1.0 503 Service Unavailable\r\nContent-Type: {JSON_TYPE}\r\nContent-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n").encode("ascii")
        try:
            request.sendall(head + body)
        except OSError as error:
            sys.stderr.write(f"Couldn't turn a connection away cleanly: {error}\n")


@dataclass
class Served:
    key: str
    hub: Hub
    port: int
    allow_remote: bool
    limiter: Limiter = field(default_factory=Limiter)
    quiet: bool = False

    def log(self, line: str) -> None:
        if not self.quiet:
            sys.stderr.write(f"{line}\n")
            sys.stderr.flush()


def started_server(served: Served, host: str) -> ApiServer:
    address = listening_address(host)
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    try:
        server = ApiServer((str(address), served.port), family, handler_for(served))
    except OSError as error:
        raise ServeError(f"Couldn't listen on {host} port {served.port}: {error.strerror or error}") from None
    served.port = server.server_address[1]
    return server


def parse_arguments(argv: list[str]):
    parser = argparse.ArgumentParser(prog="arty-cli serve", description="Let other programs on this computer drive "
                                     "ArtyCode over a local HTTP API with a key. `arty-cli serve key` shows where the "
                                     "key is kept.")
    parser.add_argument("what", nargs="?", choices=(KEY_WORD,), help="key: say where the key is and how to read it")
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"address to listen on (default {DEFAULT_HOST}; "
                        "anything that isn't this computer needs --allow-remote)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port (default {DEFAULT_PORT}; 0 picks one)")
    parser.add_argument("--allow-remote", action="store_true",
                        help="allow listening on an address other computers can reach")
    parser.add_argument("--project", type=Path, default=None, help="project folder the sessions work in "
                        "(default: here)")
    parser.add_argument("--permission-mode", choices=MODE_ORDER, default=permissions.DEFAULT,
                        help="the most a session may do; a session may ask for this mode or a narrower one")
    parser.add_argument("--max-sessions", type=int, default=DEFAULT_MAX_SESSIONS,
                        help=f"sessions running at once (default {DEFAULT_MAX_SESSIONS}, at most "
                             f"{MAX_ALLOWED_SESSIONS})")
    return parser.parse_args(argv)


def checked_host(found) -> None:
    address = listening_address(found.host)
    if not address.is_loopback and not found.allow_remote:
        raise ServeError(f"{found.host} can be reached from other computers. Listen on {DEFAULT_HOST} (the "
                         "default), or add --allow-remote if you really mean it.")
    if not 1 <= found.max_sessions <= MAX_ALLOWED_SESSIONS:
        raise ServeError(f"--max-sessions must be between 1 and {MAX_ALLOWED_SESSIONS}.")
    if not 0 <= found.port <= 65535:
        raise ServeError("--port must be between 0 and 65535.")


def tell_key(path: Path, made: bool) -> None:
    lead = "Made a new API key" if made else "The API key is"
    sys.stderr.write(f"{lead} in {path} (private to you). Read it with: {read_command(path)}\n"
                     "Send it with every request as: Authorization: Bearer <key>\n")


def key_ready(path: Path) -> tuple[str, bool]:
    try:
        made = made_key(path)
    except OSError as error:
        raise ServeError(f"The API key couldn't be made in {path}: {error.strerror or error}") from None
    try:
        return read_key(path), made
    except OSError as error:
        raise ServeError(f"The API key in {path} couldn't be read: {error.strerror or error}") from None


def show_key(path: Path) -> int:
    _key, made = key_ready(path)
    tell_key(path, made)
    return 0


def serve_until_stopped(server: ApiServer, served: Served, host: str, project: Path) -> int:
    shown = f"[{host}]" if ":" in host else host
    served.log(f"ArtyCode API on http://{shown}:{served.port}{API} for {project} (sessions may go up to "
               f"{served.hub.ceiling} mode, {served.hub.max_sessions} at once). Ctrl-C stops it.")
    previous = stop_on_signals(server)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        served.log("Stopping.")
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        served.hub.end_all()
        server.server_close()
    return 0


def stop_on_signals(server: ApiServer) -> dict:
    def shut_down(_number, _frame) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()
    numbers = [getattr(signal, name) for name in STOP_SIGNALS if hasattr(signal, name)]
    return {number: signal.signal(number, shut_down) for number in numbers}


def run(argv: list[str]) -> int:
    found = parse_arguments(argv[1:])
    path = key_path()
    try:
        if found.what == KEY_WORD:
            return show_key(path)
        checked_host(found)
        if not settings.load().is_ready():
            sys.stderr.write("ArtyCode isn't logged in yet. Run `arty-cli login` first.\n")
            return NOT_SET_UP
        project = (found.project or Path.cwd()).resolve()
        if not project.is_dir():
            raise ServeError(f"The project folder {project} doesn't exist.")
        key, made = key_ready(path)
        tell_key(path, made)
        warning = own_code_warning(project)
        if warning:
            sys.stderr.write(f"{warning}\n")
        if found.allow_remote and not listening_address(found.host).is_loopback:
            sys.stderr.write("Listening beyond this computer: anyone who can reach it and has the key can run "
                             "commands here, and the traffic isn't encrypted (an SSH tunnel is safer).\n")
        served = Served(key, Hub(project, found.permission_mode, found.max_sessions), found.port, found.allow_remote)
        server = started_server(served, found.host)
        return serve_until_stopped(server, served, found.host, project)
    except (ServeError, settings.SettingsError) as error:
        sys.stderr.write(f"{error}\n")
        return FAILED
    except OSError as error:
        sys.stderr.write(f"The server stopped: {error}\n")
        return FAILED
