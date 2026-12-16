import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from arty_cli import __version__, brain, origins, settings

LOCAL_HOST = "127.0.0.1"
LOCAL_PORTS = (1234, 1337, 5001, 8000, 8080, 11434)
PROBE_SECONDS = 1.5
SCAN_SECONDS = 4.0
READ_CHUNK_BYTES = 8192
MAX_MODELS_KEPT = 500
MAX_MODEL_NAME_CHARS = 200
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
MAX_LISTING_BYTES = 2_000_000
MODELS_PATH = "/v1/models"
NEEDS_A_KEY = (401, 403)
LOCAL_NAME_PREFIX = "local-"
NO_LOCAL_SERVER = "No model server answered on this computer (ports {ports})."


@dataclass(frozen=True)
class LocalServer:
    port: int
    protocol: str
    models: tuple[str, ...]
    needs_key: bool = False

    @property
    def url(self) -> str:
        return f"http://{LOCAL_HOST}:{self.port}/v1"

    @property
    def name(self) -> str:
        return f"{LOCAL_NAME_PREFIX}{self.port}"

    def remote_server(self) -> settings.RemoteServer:
        return settings.RemoteServer(self.name, self.url, "", self.protocol)


def is_messages_listing(body: dict, entries: list[dict]) -> bool:
    return bool(entries) and all(entry.get("type") == brain.MESSAGES_ENTRY_TYPE and "object" not in entry
                                 for entry in entries) and ("has_more" in body or "first_id" in body)


def is_plain_name(name) -> bool:
    return (isinstance(name, str) and 0 < len(name) <= MAX_MODEL_NAME_CHARS and not CONTROL_CHARACTERS.search(name))


def read_within(response, deadline: float) -> bytes:
    received = b""
    while len(received) <= MAX_LISTING_BYTES:
        if time.monotonic() >= deadline:
            raise TimeoutError("the server was too slow to finish its answer")
        chunk = response.read1(READ_CHUNK_BYTES)
        if not chunk:
            break
        received += chunk
    return received


def listing_from(port: int, text: bytes) -> LocalServer | None:
    try:
        body = json.loads(text or b"{}")
    except (ValueError, RecursionError):
        return None
    listed = body.get("data") if isinstance(body, dict) else None
    if not isinstance(listed, list):
        return None
    entries = [entry for entry in listed if isinstance(entry, dict) and is_plain_name(entry.get("id"))]
    if not entries:
        return None
    protocol = brain.MESSAGES_PROTOCOL if is_messages_listing(body, entries) else brain.OPENAI_PROTOCOL
    return LocalServer(port, protocol, tuple(entry["id"] for entry in entries[:MAX_MODELS_KEPT]))


def probe(port: int, seconds: float = PROBE_SECONDS) -> LocalServer | None:
    request = urllib.request.Request(f"http://{LOCAL_HOST}:{port}{MODELS_PATH}", headers={
        "Accept": "application/json", "User-Agent": f"arty-cli/{__version__}"})
    try:
        with origins.open_at_origin(request, timeout=seconds) as response:
            text = read_within(response, time.monotonic() + seconds)
    except urllib.error.HTTPError as error:
        return LocalServer(port, brain.OPENAI_PROTOCOL, (), needs_key=True) if error.code in NEEDS_A_KEY else None
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return listing_from(port, text)


def scan(ports=LOCAL_PORTS, seconds: float = PROBE_SECONDS, probe_port=probe,
         total_seconds: float = SCAN_SECONDS) -> list[LocalServer]:
    answers: dict = {}

    def ask(port: int) -> None:
        answers[port] = probe_port(port, seconds)

    threads = [threading.Thread(target=ask, args=(port,), daemon=True) for port in ports]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + total_seconds
    for thread in threads:
        thread.join(max(deadline - time.monotonic(), 0))
    return [answers[port] for port in ports if answers.get(port) is not None]
