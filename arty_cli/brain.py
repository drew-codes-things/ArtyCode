import hashlib
import hmac
import http.client
import json
import re
import secrets
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from arty_cli import __version__, capabilities, context, messages_api, origins, remote_model, repair, retry, speed
from arty_cli import settings as settings_module

CONNECT_SECONDS = 3
CHAT_CONNECT_SECONDS = 30
STREAM_IDLE_SECONDS = 120
STOPPED_ANSWERING = ("Arty's brain stopped answering: nothing came from {url} for {seconds:g} s, not even the line it "
                     "sends every 15 s to show it is still working. It may have restarted; send the request again "
                     "once it's back.")
BUSY_CODES = (429, 503)
GATEWAY_CODES = (502, 504)
FAULT_CODES = (500,)
FAULT_TRIES = 3
BRAIN_FAULT_NOTE = "(Arty's brain hit an error; the details are in its log.)"
LOST_REASON = "lost the connection to Arty's brain"
FAULT_REASON = "Arty's brain hit an error"
UNREACHABLE_REASON = "can't reach it"
UNREADABLE_REASON = "the server sent tool input that could not be read"
SERVER_FAULT_REASON = "the server hit an error"
DEVICE_KEY_PREFIX = "arty_dev_"
LIST_SECONDS = 30
QUICK_LIST_SECONDS = 5
MODEL_PREFIX = "arty/"
OWN_MODEL_PREFIX = "own/"
BRAIN_LABEL = re.compile(r"Arty \((.+)\)")
NO_TOOLS_TAIL = ", no tools"
LABEL_LIMIT = 60
AGENT_MODEL_PREFIXES = (MODEL_PREFIX, OWN_MODEL_PREFIX)
REMOTE_MODEL_PREFIX = MODEL_PREFIX + "remote/"
OUTSIDE_PREFIX = "outside/"
OUTSIDE_MODELS = "/models"
MESSAGES_PROTOCOL = messages_api.MESSAGES_PROTOCOL
OPENAI_PROTOCOL = "openai"
UNCHECKED_PROTOCOL = ""
UNDETECTED = ("Couldn't tell whether the server at {url} ({name}) speaks the Messages API or is OpenAI-compatible: "
              "{reason}. Nothing was saved; ArtyCode asks it again when it is used next. To set it yourself, {pin}.")
NAMED_PIN = ('add "protocol": "messages" or "protocol": "openai" to its entry in remote_servers in the settings '
             "file")
LEGACY_PIN = ('add "outside_protocol": "messages" or "outside_protocol": "openai" to the settings file, or set '
              "ARTY_OUTSIDE_PROTOCOL")
UNANSWERED_LISTING = {messages_api.BUSY: "is busy right now", messages_api.FAULT: "hit an error",
                      messages_api.CONNECTION: "can't be reached"}
MESSAGES_ENTRY_TYPE = "model"
UNSAVED_PROTOCOL = ("Found that this is {who}, but couldn't save that in the settings file ({reason}). It is used "
                    "until ArtyCode closes and checked again next time.")
OUTSIDE_NOT_SET = ("No server is set up for outside/ models. Run `arty-cli login outside` to give its name, "
                   "address and key.")
UNKNOWN_SERVER = ("{model} doesn't name one of your servers ({names}). /model lists the models of each; "
                  "`arty-cli login outside list` shows the servers.")
UNMATCHED_SERVER = " Or {first} is not one of your servers (yours: {names})."
UNREACHABLE_CHARS = 100
EMPTY_MODEL = ("{model} names a server, not a model. /model lists the models of each server that could be reached.")
DOWNLOADED_MODELS = "/models?all=1"
OFFERED_MODELS = "/models"
CODING_MARK = "coding"
CONTEXT_MARK = "context_tokens"
REPLY_MARK = "reply_tokens"
SETTINGS_ORIGIN, BRAIN_ORIGIN = "settings", "brain"
ENGINE_ORIGIN_PREFIX = "engine-"
SIZE_REFRESH_SECONDS = 60.0
LATEST_TAG = ":latest"
SKIPPED_GROUPS = "browser,screen,windows,computer,documents"
DATA_PREFIX = "data: "
DONE = "data: [DONE]"
CUT_OFF = "the reply stopped before its end, so it was not used"
OVERFLOW_TYPE = "context_length_exceeded"
OVERFLOW_WORDING = re.compile(r"context window", re.I)
OVERFLOW_FALLBACK = "The conversation is longer than the model's context window, so the model did not read it."
DEFAULT_PORTS = {"http": 80, "https": 443}
IDENTITY_PREFIX = "arty-identity:"
NONCE_BYTES = 16
MAX_IDENTITY_BYTES = 64_000
SAVED_KEY = ("Your saved Arty key", "ARTY_API_KEY")
SAVED_SECRET = ("Your saved Cloudflare Access secret", "ARTY_ACCESS_CLIENT_ID and ARTY_ACCESS_CLIENT_SECRET")
NOT_SAVED_FOR = ("{what} wasn't saved for {url}, so it isn't sent there: run `arty-cli login` to log in to that address, "
                 "or set {variables} for it yourself.")
OPEN_TO_READERS = ("{what} isn't sent to {url}, because that is plain http outside your home network: use its https "
                   "address, or its number on your home network (such as http://192.168.1.10:8081).")
UNPROVEN = ("Something answered at {urls} but couldn't prove it is your Arty brain, so the API key wasn't sent there. "
            "Away from home, use the address from anywhere (arty-cli setup); at home, make sure the brain is up to date.")
UNREACHED = "Can't reach Arty's brain (tried {urls}). Is the server on, and is this computer online?"
SEARCH_TOOL = "research__web_search"
DESKTOP_BROWSER_TOOL = "workspace__browser_open"
DESKTOP_SEARCH_PAGE = "https://html.duckduckgo.com/html/?q={query}"
DESKTOP_TROUBLE = ("BLOCKED", "browser error", "unknown tool", "tool error")
SEARCH_SECONDS = 60
NOT_FOUND = 404
REFUSED_KEY = 401
MISSING_MODEL_CODES = (400, 404)
LEARNING_CODES = (400, 404, 422)
UNAVAILABLE = 503
MODEL_UNAVAILABLE = "model_unavailable"
OFFLINE_MARK = "(offline)"
EXCEEDED_CONTEXT_TYPE = "exceed_context_size_error"
EXCEEDED_CONTEXT_WORDING = re.compile(r"exceeds? the available context size", re.I)
CONTEXT_WINDOW_FIELD = "n_ctx"
THINKING_OVERRAN = "The model thought past its limit of {cap} tokens, so this turn is asked again with thinking off."
BRAIN_OFFLINE_LEAD = "offline · "
MISSING_MODEL = re.compile(r"isn't downloaded|model\b.*\bnot found|no such model", re.I)
ERRNO_LEAD = re.compile(r"^\[Errno -?\d+\]\s*")


SHARED_TURN_KEYS = ("role", "content", "tool_calls", "tool_call_id")
FENCED_BLOCK = re.compile(r"```[a-zA-Z]*\s*\n?(.*?)```", re.S)
TAGGED_CALL = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)
LINE_START_JSON = re.compile(r"^[ \t]*([\[{])", re.M)
WRITTEN_CALL_ID = "written_call_{}"


UNREADABLE_REPLY = "Arty's brain sent something unreadable"
SHAPE_PROBLEM = "a reply chunk had the wrong shape"
PIECES_PROBLEM = "a tool call came in pieces that don't fit together"


class BrainError(Exception):
    pass


class ToolMissing(BrainError):
    pass


class SetupProblem(BrainError):
    pass


class WindowOverflow(BrainError):
    def __init__(self, message: str, model: str = "", window: int | None = None):
        super().__init__(message)
        self.model = model
        self.window = window


def window_overflow_in(found) -> WindowOverflow | None:
    if not isinstance(found, dict) or found.get("type") != OVERFLOW_TYPE:
        return None
    window = found.get(CONTEXT_MARK)
    return WindowOverflow(str(found.get("message") or OVERFLOW_FALLBACK), str(found.get("model") or ""),
                          window if is_token_count(window) else None)


class Dropped(BrainError):
    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


class BrainFault(BrainError):
    pass


class NoListing(BrainError):
    pass


MESSAGES_WORDING = {
    messages_api.REFUSED_KEY: (SetupProblem, "{who} refused the key. Run `arty-cli login outside` to give it again."),
    messages_api.MISSING_MODEL: (SetupProblem, "{who} doesn't have the model {model}. /model lists the ones it has.{hint}"),
    messages_api.DENIED: (BrainError, "{who} won't let this key use {model}: {detail}"),
    messages_api.BUSY: (BrainError, "{who} is busy or limiting requests right now ({detail}). "
                                    "Try again in a minute."),
    messages_api.TIMEOUT: (BrainError, "{who} stopped answering for {seconds:g} s."),
    messages_api.DECLINED: (BrainError, "{who} declined this request ({detail})."),
    messages_api.CUT_OFF: (BrainError, "{who} ended its reply with a tool call it did not finish properly, "
                                       "so it was not run. Ask again with a smaller step."),
    messages_api.UNREADABLE: (BrainError, "{who} kept sending tool input that could not be read ({detail}). "
                                          "Ask again."),
    messages_api.OTHER: (BrainError, "{who} hit an error: {detail}"),
}


class PatientConnection(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        self.sock.settimeout(STREAM_IDLE_SECONDS)


class PatientSecureConnection(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        self.sock.settimeout(STREAM_IDLE_SECONDS)


class PatientHttp(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(PatientConnection, request)


class PatientHttps(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(PatientSecureConnection, request, context=self._context)


def patient_opener(url: str = ""):
    return origins.same_origin_opener(PatientHttp, PatientHttps, url=url)


def missing_model_message(model: str) -> str:
    return (f"Arty's brain doesn't have the model {model}. /model lists the ones it has; arty-cli --model <name> "
            "picks one for a single run.")


def plain_reason(error: Exception) -> str:
    reason = getattr(error, "reason", None) or error
    return ERRNO_LEAD.sub("", str(getattr(reason, "strerror", None) or reason)) or type(reason).__name__


@dataclass(frozen=True)
class Route:
    url: str
    headers: dict
    must_prove: bool = False
    outside: bool = False
    key: str = ""
    withheld: str = ""


def not_saved_problem(url: str, addresses: tuple[str, ...] | None, saved: tuple[str, str]) -> str:
    if addresses is None or any(origins.is_same_address(url, address) for address in addresses):
        return ""
    what, variables = saved
    return NOT_SAVED_FOR.format(what=what, url=origins.without_userinfo(url), variables=variables)


def open_network_problem(url: str, addresses: tuple[str, ...] | None, saved: tuple[str, str]) -> str:
    if addresses is None or not origins.is_plain_http(url) or origins.is_on_home_network(url):
        return ""
    return OPEN_TO_READERS.format(what=saved[0], url=origins.without_userinfo(url))


def route_problem(settings, route: Route) -> str:
    return (open_network_problem(route.url, settings.key_addresses, SAVED_KEY)
            or (open_network_problem(route.url, settings.secret_addresses, SAVED_SECRET) if route.headers else ""))


def remote_route(settings) -> Route:
    url, places = settings.remote_url.rstrip("/"), settings.secret_addresses
    if not settings.access_client_id:
        return Route(url, {})
    withheld = not_saved_problem(url, places, SAVED_SECRET) or open_network_problem(url, places, SAVED_SECRET)
    if withheld:
        return Route(url, {}, withheld=withheld)
    return Route(url, {"CF-Access-Client-Id": settings.access_client_id,
                       "CF-Access-Client-Secret": settings.access_client_secret})


def routes(settings) -> list[Route]:
    found = []
    if settings.base_url:
        home = settings.base_url.rstrip("/")
        found.append(Route(home, {}, must_prove=origins.is_plain_http(home)))
    if settings.remote_url:
        found.append(remote_route(settings))
    return found


def is_reachable(url: str) -> bool:
    parsed = urlparse(url)
    port = parsed.port or DEFAULT_PORTS.get(parsed.scheme, 80)
    try:
        with socket.create_connection((parsed.hostname, port), timeout=CONNECT_SECONDS):
            return True
    except OSError:
        return False


def identity_secret(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest() if key.startswith(DEVICE_KEY_PREFIX) else key


def expected_proof(key: str, nonce: str) -> str:
    return hmac.new(identity_secret(key).encode(), f"{IDENTITY_PREFIX}{nonce}".encode(), hashlib.sha256).hexdigest()


def proves_identity(url: str, key: str) -> bool:
    nonce = secrets.token_hex(NONCE_BYTES)
    request = urllib.request.Request(f"{url}/identity?nonce={nonce}",
                                     headers={"Accept": "application/json", "User-Agent": f"arty-cli/{__version__}"})
    try:
        with origins.open_at_origin(request, timeout=CONNECT_SECONDS) as response:
            proofs = json.loads(response.read(MAX_IDENTITY_BYTES)).get("proofs")
    except (urllib.error.URLError, OSError, ValueError, AttributeError):
        return False
    if not isinstance(proofs, list):
        return False
    expected = expected_proof(key, nonce)
    return any(isinstance(proof, str) and proof.isascii() and hmac.compare_digest(proof, expected) for proof in proofs)


def is_arty_model(name: str) -> bool:
    return name.startswith(AGENT_MODEL_PREFIXES)


def is_outside_model(name: str) -> bool:
    return name.startswith(OUTSIDE_PREFIX)


def is_known_model(name: str) -> bool:
    return is_arty_model(name) or is_outside_model(name)


def outside_label(url: str, protocol: str = OPENAI_PROTOCOL, name: str = "") -> str:
    kinds = {MESSAGES_PROTOCOL: "Messages API server", UNCHECKED_PROTOCOL: "server"}
    return f"the {kinds.get(protocol, 'OpenAI-compatible server')} at {origins.without_userinfo(url)}" + (f" ({name})" if name else "")


def server_label(server: settings_module.RemoteServer) -> str:
    return outside_label(server.url.rstrip("/"), server.protocol, server.name)


@dataclass(frozen=True)
class Target:
    server: settings_module.RemoteServer
    model: str


def outside_target(config, model: str) -> Target:
    servers, rest = config.servers(), model.removeprefix(OUTSIDE_PREFIX)
    if not servers:
        raise SetupProblem(OUTSIDE_NOT_SET)
    if config.uses_only_the_legacy_server():
        return Target(servers[0], rest)
    named = sorted((server for server in servers if rest.startswith(f"{server.name}/")),
                   key=lambda server: len(server.name), reverse=True)
    if named:
        return Target(named[0], rest[len(named[0].name) + 1:])
    migrated = [server for server in servers if server.name == settings_module.LEGACY_SERVER_NAME]
    if migrated or len(servers) == 1:
        return Target((migrated or servers)[0], rest)
    raise SetupProblem(UNKNOWN_SERVER.format(model=model, names=", ".join(server.name for server in servers)))


def masked(text: str, key: str) -> str:
    return text.replace(key, "***") if key else text


def short_reason(error: Exception, key: str) -> str:
    first = masked(str(error), key).split(". ")[0].rstrip(".")
    return first if len(first) <= UNREACHABLE_CHARS else first[:UNREACHABLE_CHARS - 1] + "…"


def undetected_problem(error: BrainError, server: settings_module.RemoteServer, pin: str) -> BrainError:
    kind = SetupProblem if isinstance(error, SetupProblem) else BrainError
    return kind(UNDETECTED.format(url=server.url.rstrip("/"), name=server.name, pin=pin,
                                  reason=masked(str(error), server.key).rstrip(".")))


def override_names(model: str) -> list[str]:
    legacy = f"{OUTSIDE_PREFIX}{settings_module.LEGACY_SERVER_NAME}/"
    if model.startswith(legacy):
        return [model, f"{OUTSIDE_PREFIX}{model.removeprefix(legacy)}"]
    return [model, f"{legacy}{model.removeprefix(OUTSIDE_PREFIX)}"]


def override_of(config, model: str):
    found = [config.override_for(name) for name in override_names(model)]
    return next((override for override in found if override), None)


def outside_model_id(config, server: settings_module.RemoteServer, model: str) -> str:
    if config.uses_only_the_legacy_server():
        return f"{OUTSIDE_PREFIX}{model}"
    return f"{OUTSIDE_PREFIX}{server.name}/{model}"


def outside_model_ids(url: str, key: str, seconds: float = LIST_SECONDS, name: str = "") -> list[str]:
    return [model for model, _ in outside_model_entries(url, key, seconds, name)]


def messages_model_ids(url: str, key: str, seconds: float = LIST_SECONDS) -> list[str]:
    return messages_api.model_ids(messages_api.make_client(url, key, seconds))


def detected_outside(url: str, key: str, seconds: float = LIST_SECONDS) -> tuple[str, list[str]]:
    try:
        return MESSAGES_PROTOCOL, messages_model_ids(url, key, seconds)
    except messages_api.MessagesProblem as problem:
        if problem.kind == messages_api.TIMEOUT:
            raise SetupProblem(f"{outside_label(url, MESSAGES_PROTOCOL)} did not list its models within "
                               f"{seconds:g} s. Try again when it answers.") from None
        if problem.kind in UNANSWERED_LISTING:
            raise BrainError(f"{outside_label(url, UNCHECKED_PROTOCOL)} {UNANSWERED_LISTING[problem.kind]} "
                             f"({problem.detail or problem.kind}). Try again when it answers.") from None
        return openai_kind_after(problem, url, key, seconds)


def is_messages_refusal(problem: messages_api.MessagesProblem) -> bool:
    return problem.kind == messages_api.REFUSED_KEY and problem.in_messages_form


def messages_refusal(url: str) -> SetupProblem:
    return SetupProblem(f"{outside_label(url, MESSAGES_PROTOCOL)} refused the key. Run `arty-cli login outside` to "
                        "give it again.")


def openai_kind_after(problem: messages_api.MessagesProblem, url: str, key: str,
                      seconds: float) -> tuple[str, list[str]]:
    try:
        entries = outside_listing(url, key, seconds)
    except NoListing:
        if is_messages_refusal(problem):
            raise messages_refusal(url) from None
        return UNCHECKED_PROTOCOL, []
    except SetupProblem:
        if is_messages_refusal(problem):
            raise messages_refusal(url) from None
        raise
    listed = [str(entry["id"]) for entry in entries]
    sure = listed and not any(entry.get("type") == MESSAGES_ENTRY_TYPE for entry in entries)
    return (OPENAI_PROTOCOL if sure else UNCHECKED_PROTOCOL), listed


def outside_model_entries(url: str, key: str, seconds: float = LIST_SECONDS,
                          name: str = "") -> list[tuple[str, bool]]:
    return [(str(entry["id"]), entry.get("available") is not False)
            for entry in outside_listing(url, key, seconds, name)]


def key_header(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"} if key else {}


def outside_listing(url: str, key: str, seconds: float = LIST_SECONDS, name: str = "") -> list[dict]:
    request = urllib.request.Request(f"{url.rstrip('/')}{OUTSIDE_MODELS}", headers={
        **key_header(key), "Accept": "application/json", "User-Agent": f"arty-cli/{__version__}"})
    try:
        with origins.open_at_origin(request, timeout=seconds) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        if error.code == REFUSED_KEY:
            raise SetupProblem(f"{outside_label(url, name=name)} refused the key. Run `arty-cli login outside` to give it "
                               "again.") from None
        raise NoListing(f"{outside_label(url, name=name)} couldn't list its models: "
                        f"{masked(error_message(error), key) or error.code}") from None
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, ValueError,
            AttributeError) as error:
        raise BrainError(f"Couldn't get the models of {outside_label(url, name=name)}: "
                         f"{masked(plain_reason(error), key)}") from None
    try:
        listed = json.loads(body or b"{}").get("data") or []
    except (ValueError, AttributeError, RecursionError):
        raise NoListing(f"{outside_label(url, name=name)} couldn't list its models: its answer was not a model list "
                        "(it may be a web page, such as a sign-in page)") from None
    if not isinstance(listed, list):
        return []
    return [entry for entry in listed if isinstance(entry, dict) and entry.get("id")]




def shared_messages(messages: list[dict]) -> list[dict]:
    return [{key: value for key, value in message.items() if key in SHARED_TURN_KEYS} for message in messages]


def json_values(text: str) -> list | None:
    decoder, values, position, text = json.JSONDecoder(), [], 0, text.strip()
    while position < len(text):
        try:
            value, position = decoder.raw_decode(text, position)
        except ValueError:
            return None
        values.append(value)
        while position < len(text) and text[position].isspace():
            position += 1
    return values


def ends_its_line(content: str, position: int) -> bool:
    line_end = content.find("\n", position)
    return not content[position:line_end if line_end >= 0 else len(content)].strip()


def json_on_own_lines(content: str) -> list[str]:
    decoder, found, position = json.JSONDecoder(), [], 0
    for opening in LINE_START_JSON.finditer(content):
        start = opening.start(1)
        if start < position:
            continue
        try:
            _value, end = decoder.raw_decode(content, start)
        except ValueError:
            continue
        if ends_its_line(content, end):
            found.append(content[start:end])
            position = end
    return found


def written_blocks(content: str) -> list[str]:
    return FENCED_BLOCK.findall(content) + TAGGED_CALL.findall(content) or json_on_own_lines(content)


def written_call(entry, offered_names: set[str]) -> dict | None:
    if not isinstance(entry, dict) or entry.get("name") not in offered_names:
        return None
    arguments = entry.get("arguments", entry.get("parameters", {}))
    try:
        arguments = repair.loose_json(arguments) if isinstance(arguments, str) else arguments
    except ValueError:
        return None
    if not isinstance(arguments, dict):
        return None
    return {"name": entry["name"], "arguments": json.dumps(arguments)}


def calls_in_block(block: str, offered_names: set[str]) -> list[dict] | None:
    values = json_values(block)
    if not values:
        return None
    entries = [entry for value in values for entry in (value if isinstance(value, list) else [value])]
    found = [written_call(entry, offered_names) for entry in entries]
    return found if entries and all(found) else None


def written_tool_calls(content: str, offered_names: set[str]) -> list[dict]:
    found = []
    for block in written_blocks(content or ""):
        calls = calls_in_block(block, offered_names)
        if calls is None:
            return []
        found += calls
    return [{"id": WRITTEN_CALL_ID.format(number), "type": "function", "function": call}
            for number, call in enumerate(found, 1)]


def with_written_calls(reply: dict, tools: list[dict]) -> dict:
    if reply.get("tool_calls") or not tools:
        return reply
    offered_names = {tool.get("function", {}).get("name") for tool in tools}
    calls = written_tool_calls(reply.get("content") or "", offered_names)
    return {**reply, "content": "", "tool_calls": calls} if calls else reply


def is_brain_fault(content: str) -> bool:
    return content.rstrip().endswith(BRAIN_FAULT_NOTE)


REASONING_FIELDS = ("reasoning", "reasoning_content", "thinking")


def reasoning_in(delta: dict) -> str:
    return "".join(delta[field] for field in REASONING_FIELDS if isinstance(delta.get(field), str))


def unreadable(detail: str) -> BrainError:
    return BrainError(f"{UNREADABLE_REPLY}: {detail}")


def is_call_index(index) -> bool:
    return index is None or isinstance(index, int) and not isinstance(index, bool)


def is_readable_function(function) -> bool:
    if function is None:
        return True
    return (isinstance(function, dict) and isinstance(function.get("name"), (str, type(None)))
            and isinstance(function.get("arguments"), (str, dict, type(None))))


def is_readable_call(call) -> bool:
    return isinstance(call, dict) and is_call_index(call.get("index")) and is_readable_function(call.get("function"))


def has_readable_shape(delta) -> bool:
    if not isinstance(delta, dict) or not isinstance(delta.get("content"), (str, type(None))):
        return False
    calls = delta.get("tool_calls")
    return calls is None or isinstance(calls, list) and all(is_readable_call(call) for call in calls)


def first_choice(chunk: dict) -> dict:
    choices = chunk.get("choices") or [{}]
    if not isinstance(choices, list) or not isinstance(choices[0], dict):
        raise unreadable(SHAPE_PROBLEM)
    return choices[0]


def checked_delta(choice: dict) -> dict:
    delta = choice.get("delta") or {}
    if not has_readable_shape(delta):
        raise unreadable(SHAPE_PROBLEM)
    return delta


def starts_a_call(call: dict) -> bool:
    return bool(call.get("id")) or bool((call.get("function") or {}).get("name"))


def slot_for(calls: dict, call: dict):
    if "index" not in call:
        return len(calls)
    index = call.pop("index")
    if index is not None:
        return index
    return next(reversed(calls)) if calls and not starts_a_call(call) else len(calls)


def merged_calls(calls: dict, delta: dict) -> None:
    try:
        for call in delta.get("tool_calls") or []:
            index = slot_for(calls, call)
            calls[index] = joined_call(calls[index], call) if index in calls else call
    except (AttributeError, TypeError, ValueError) as error:
        raise unreadable(str(error)) from None


def read_reply(lines, on_text, on_thinking=None, on_token=None) -> dict:
    content, calls, finished, usage, held, finish_reason = [], {}, False, None, "", None
    for line in lines:
        if not line.startswith(DATA_PREFIX):
            continue
        if line == DONE:
            finished = True
            break
        try:
            chunk = json.loads(line[len(DATA_PREFIX):])
            choice = first_choice(chunk)
        except (ValueError, AttributeError) as error:
            raise unreadable(str(error)) from None
        overflow = window_overflow_in(chunk.get("error"))
        if overflow:
            raise overflow
        if chunk.get("error"):
            raise BrainError(f"Arty's brain hit an error: {error_detail(chunk['error'])}")
        if held:
            on_text(held)
            held = ""
        usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else usage
        finished = finished or bool(choice.get("finish_reason"))
        finish_reason = choice.get("finish_reason") or finish_reason
        delta = checked_delta(choice)
        if on_token and (delta.get("content") or reasoning_in(delta) or delta.get("tool_calls")):
            on_token()
        if on_thinking and reasoning_in(delta):
            on_thinking(reasoning_in(delta))
        if delta.get("content"):
            content.append(delta["content"])
            held = delta["content"] if OVERFLOW_WORDING.search(delta["content"]) else ""
            if not held:
                on_text(delta["content"])
        merged_calls(calls, delta)
    if held:
        on_text(held)
    if not finished:
        raise ConnectionError(CUT_OFF)
    if is_brain_fault("".join(content)):
        raise BrainFault(f"{FAULT_REASON}; the details are in its log")
    reply = {"role": "assistant", "content": "".join(content), "tool_calls": [calls[i] for i in sorted(calls)]}
    reply = {**reply, "usage": usage} if usage else reply
    return {**reply, "finish_reason": repair.LENGTH} if finish_reason == repair.LENGTH else reply


def brain_label(entry: dict) -> str:
    named = BRAIN_LABEL.fullmatch(str(entry.get("name") or ""))
    if not named:
        return ""
    label = named.group(1).removesuffix(NO_TOOLS_TAIL).strip()
    shown_as_id = label == str(entry.get("id") or "").removeprefix(MODEL_PREFIX)
    return "" if shown_as_id or len(label) > LABEL_LIMIT else label


def arty_model_about(entry: dict) -> str:
    about = ", ".join(part for part in (brain_label(entry), str(entry.get("description") or "")) if part)
    if entry.get("available") is not False:
        return about
    return f"{about.removeprefix(BRAIN_OFFLINE_LEAD)} {OFFLINE_MARK}".strip()


def size_of(entry: dict, mark: str):
    return entry.get(mark)


def own_size_of(entry: dict, mark: str):
    if mark == CONTEXT_MARK:
        return capabilities.engine_window(entry) or entry.get(mark)
    return entry.get(mark)


def model_facts(entry: dict) -> capabilities.ModelFacts:
    label = str(entry.get("label") or "") or brain_label(entry)
    return capabilities.facts_of(entry, label)


def joined_arguments(earlier, more) -> str | dict:
    if not more:
        return earlier or ""
    if not earlier:
        return more
    if not isinstance(earlier, str) or not isinstance(more, str):
        raise unreadable(PIECES_PROBLEM)
    return earlier + more


def joined_call(earlier: dict, piece: dict) -> dict:
    function, more = dict(earlier.get("function") or {}), piece.get("function") or {}
    function["arguments"] = joined_arguments(function.get("arguments"), more.get("arguments"))
    if more.get("name") and not function.get("name"):
        function["name"] = more["name"]
    return {**{key: value for key, value in piece.items() if value}, **earlier, "function": function}


def error_detail(found) -> str:
    if isinstance(found, dict):
        return str(found.get("message") or found.get("code") or found.get("type") or found)
    return str(found)


def error_object(error: urllib.error.HTTPError) -> dict:
    try:
        found = json.loads(error.read() or b"{}").get("error")
    except (ValueError, AttributeError, OSError):
        return {}
    return found if isinstance(found, dict) else {}


def error_message(error: urllib.error.HTTPError) -> str:
    try:
        found = json.loads(error.read() or b"{}").get("error", "")
    except (ValueError, AttributeError, OSError):
        return ""
    return found.get("message", "") if isinstance(found, dict) else str(found)


def busy_of(error):
    if isinstance(error, urllib.error.HTTPError):
        if error.code in BUSY_CODES + GATEWAY_CODES:
            return retry.Busy(retry.retry_after_of(error.headers))
        if error.code in FAULT_CODES:
            return retry.Busy(reason=FAULT_REASON, tries=FAULT_TRIES)
        return None
    if isinstance(error, Dropped):
        return retry.Busy(reason=f"{LOST_REASON} ({error.reason})")
    if isinstance(error, BrainFault):
        return retry.Busy(reason=FAULT_REASON, tries=FAULT_TRIES)
    return None


def messages_busy_of(error):
    if not isinstance(error, messages_api.MessagesProblem):
        return None
    if error.kind == messages_api.BUSY:
        return retry.Busy(error.retry_after)
    if error.kind == messages_api.FAULT:
        return retry.Busy(reason=SERVER_FAULT_REASON, tries=FAULT_TRIES)
    if error.kind == messages_api.CONNECTION:
        return retry.Busy(reason=f"lost the connection ({error.detail})")
    if error.kind == messages_api.UNREADABLE:
        return retry.Busy(reason=UNREADABLE_REASON, tries=messages_api.UNREADABLE_TRIES)
    return None


def decoded_lines(response):
    for raw in response:
        yield raw.decode("utf-8", errors="replace").rstrip("\r\n")


def is_same_model(listed: str, model: str) -> bool:
    return listed.removesuffix(LATEST_TAG) == model.removesuffix(LATEST_TAG)


def is_token_count(value) -> bool:
    return capabilities.is_token_count(value)


class ThinkingOverrun(Exception):
    pass


class ThinkingMeter:
    def __init__(self, cap: int, forward):
        self.cap = cap
        self.forward = forward
        self.characters = 0

    def feed(self, text: str) -> None:
        if self.forward is not None:
            self.forward(text)
        self.characters += len(text)
        if self.characters / context.CHARS_PER_TOKEN > self.cap:
            raise ThinkingOverrun

    def cut_while_thinking(self, reply: dict) -> bool:
        is_empty = not reply.get("content") and not reply.get("tool_calls")
        return reply.get("finish_reason") == repair.LENGTH and is_empty and self.characters > 0


@dataclass(frozen=True)
class Turn:
    on_thinking: object = None
    thinking_suppressed: bool = False


class Brain:
    name = "arty"

    def __init__(self, settings, config_file: Path | None = None):
        self.settings = settings
        self.config_file = config_file
        self.undetected: dict[tuple[str, str], tuple[BrainError, float, float]] = {}
        self.on_notice = None
        self.notices: list[str] = []
        self.told: set[str] = set()
        self.model = settings.model
        self.route = None
        self.reached = ""
        self.on_thinking = None
        self.sized_models: list[dict] | None = None
        self.sized_at: float | None = None
        self.listed_facts: dict[str, capabilities.ModelFacts] = {}
        self.requests: list[speed.Request] = []
        self.clock = time.monotonic
        self.effort = ""
        self.messages_connections: dict[tuple[str, str], object] = {}
        self.detected: dict[tuple[str, str], tuple[remote_model.RemoteModel, float]] = {}
        self.lessons: dict[tuple[str, str], remote_model.Lessons] = {}
        self.unreachable: dict[str, str] = {}
        self.replays = messages_api.Replays()

    def address(self) -> str:
        return self.route.url if self.route else ""

    def adopt_project_profiles(self, root: Path, trusted: bool) -> None:
        self.settings = settings_module.with_project_profiles(self.settings, root, trusted)

    def pick_route(self) -> Route:
        if self.route and not route_problem(self.settings, self.route):
            self.reached = self.route.url
            return self.route
        self.route = None
        candidates = routes(self.settings)
        if not candidates:
            raise BrainError("No brain address is set. Run `arty-cli login`.")
        places = self.settings.key_addresses
        refused, unproven, unreached = [], [], []
        for candidate in candidates:
            unsaved = not_saved_problem(candidate.url, places, SAVED_KEY)
            if unsaved:
                refused.append(unsaved)
                continue
            if not is_reachable(candidate.url):
                unreached.append(candidate.url)
                continue
            readable = open_network_problem(candidate.url, places, SAVED_KEY)
            if readable:
                refused.append(readable)
                continue
            if candidate.must_prove and not proves_identity(candidate.url, self.settings.api_key):
                unproven.append(candidate.url)
                continue
            self.route = candidate
            self.reached = candidate.url
            self.tell_once([*refused, candidate.withheld])
            return candidate
        if unproven:
            raise BrainError(" ".join([*refused, UNPROVEN.format(urls=", ".join(unproven))]))
        if unreached:
            raise BrainError(" ".join([*refused, UNREACHED.format(urls=", ".join(unreached))]))
        raise SetupProblem(" ".join(refused))

    def tell_once(self, notices: list[str]) -> None:
        for notice in notices:
            if notice and notice not in self.told:
                self.told.add(notice)
                self.tell(notice)

    def outside_route(self) -> Route:
        server = self.outside_target().server
        return Route(server.url.rstrip("/"), {}, outside=True, key=server.key)

    def outside_target(self, seconds: float = LIST_SECONDS) -> Target:
        target = outside_target(self.settings, self.model)
        if not target.model:
            raise SetupProblem(EMPTY_MODEL.format(model=self.model))
        return Target(self.with_protocol(target.server, seconds), target.model)

    def known_target(self) -> Target | None:
        try:
            return self.outside_target(QUICK_LIST_SECONDS)
        except BrainError:
            return None

    def with_protocol(self, server: settings_module.RemoteServer,
                      seconds: float = LIST_SECONDS) -> settings_module.RemoteServer:
        if server.protocol:
            return server
        protocol = self.detected_protocol(server, seconds)
        found = replace(server, protocol=protocol or OPENAI_PROTOCOL)
        self.settings = self.settings.with_server(found)
        if protocol:
            self.saved_protocol(found)
        return found

    def saved_protocol(self, server: settings_module.RemoteServer) -> None:
        try:
            settings_module.remember_protocol(server, self.config_file)
        except (settings_module.SettingsError, OSError) as error:
            self.tell(UNSAVED_PROTOCOL.format(who=server_label(server), reason=masked(str(error), server.key)))

    def tell(self, notice: str) -> None:
        if self.on_notice is None:
            self.notices.append(notice)
            return
        self.on_notice(notice)

    def pin_hint(self, server: settings_module.RemoteServer) -> str:
        return LEGACY_PIN if self.settings.is_legacy(server) else NAMED_PIN

    def detected_protocol(self, server: settings_module.RemoteServer, seconds: float) -> str:
        identity = (server.name, server.url)
        failed = self.undetected.get(identity)
        if failed and self.clock() - failed[1] <= SIZE_REFRESH_SECONDS and failed[2] >= seconds:
            raise failed[0]
        try:
            return detected_outside(server.url.rstrip("/"), server.key, seconds)[0]
        except BrainError as error:
            problem = undetected_problem(error, server, self.pin_hint(server))
            self.undetected[identity] = (problem, self.clock(), seconds)
            raise problem from None

    def outside_request(self, route: Route, body: dict) -> urllib.request.Request:
        headers = {**key_header(route.key), "Content-Type": "application/json",
                   "Accept": "text/event-stream", "User-Agent": f"arty-cli/{__version__}"}
        sent = {**body, "model": self.outside_target().model}
        return urllib.request.Request(f"{route.url}/chat/completions", data=json.dumps(sent).encode(), headers=headers,
                                      method="POST")

    def request(self, route: Route, body: dict) -> urllib.request.Request:
        if route.outside:
            return self.outside_request(route, body)
        headers = {"Authorization": f"Bearer {self.settings.api_key}", "Content-Type": "application/json",
                   "Accept": "text/event-stream", "User-Agent": f"arty-cli/{__version__}",
                   "X-Arty-Client-Tools": "1", "X-Arty-Agent": "1", "X-Arty-Any-Model": "1", "X-Arty-Skip-Groups": SKIPPED_GROUPS,
                   "X-Arty-Reasoning": "1",
                   **route.headers}
        return urllib.request.Request(f"{route.url}/chat/completions", data=json.dumps(body).encode(),
                                      headers=headers, method="POST")

    def available_models(self) -> list[tuple[str, str]]:
        if not self.settings.has_outside():
            return self.arty_models()
        arty = []
        if self.settings.has_arty():
            try:
                arty = self.arty_models()
            except BrainError:
                arty = []
        return arty + self.outside_models()

    def outside_models(self) -> list[tuple[str, str]]:
        servers = self.settings.servers()
        listed = []
        self.unreachable = {}
        for server in servers:
            try:
                listed += self.server_models(self.with_protocol(server))
            except BrainError as error:
                if len(servers) == 1:
                    raise
                self.unreachable[server.name] = short_reason(error, server.key)
        return listed

    def unreachable_servers(self) -> dict[str, str]:
        return dict(self.unreachable)

    def server_models(self, server: settings_module.RemoteServer) -> list[tuple[str, str]]:
        url = server.url.rstrip("/")
        host = urlparse(url).hostname or url
        if server.protocol == MESSAGES_PROTOCOL:
            listed = [(model, facts, True) for model, facts in self.messages_model_entries(server)]
        else:
            entries = outside_listing(url, server.key, LIST_SECONDS, server.name)
            listed = [(str(entry["id"]), remote_model.from_openai_entry(entry), entry.get("available") is not False)
                      for entry in entries]
        about = []
        for model, facts, available in listed:
            self.detected[(server.name, model)] = (facts, self.clock())
            shown = remote_model.combined(facts, self.lessons.get((server.name, model)),
                                          override_of(self.settings, outside_model_id(self.settings, server, model)))
            parts = [f"on {host}" if available else f"on {host} {OFFLINE_MARK}", shown.tag_text()]
            about.append((outside_model_id(self.settings, server, model), capabilities.TAG_JOIN.join(
                part for part in parts if part)))
        return about

    def speaks_messages(self) -> bool:
        return self.outside_target().server.protocol == MESSAGES_PROTOCOL

    def messages_model_entries(self, server: settings_module.RemoteServer) -> list[tuple[str, remote_model.RemoteModel]]:
        try:
            return messages_api.model_entries(messages_api.make_client(server.url, server.key, LIST_SECONDS))
        except messages_api.MessagesProblem as problem:
            raise self.messages_failure(problem, server) from None

    def arty_models(self) -> list[tuple[str, str]]:
        entries = {}
        downloaded = self.model_entries(DOWNLOADED_MODELS)
        self.sized_models, self.sized_at = downloaded, self.clock()
        for entry in downloaded + self.model_entries(OFFERED_MODELS):
            entries.setdefault(str(entry.get("id", "")), entry)
        marks_coding = any(CODING_MARK in entry for entry in entries.values())
        shown = {model: entry for model, entry in entries.items()
                 if is_arty_model(model) and (entry.get(CODING_MARK) is True or not marks_coding
                                              or model.startswith(REMOTE_MODEL_PREFIX))}
        self.listed_facts = {model: model_facts(entry) for model, entry in shown.items()}
        return [(model, arty_model_about(entry)) for model, entry in shown.items()]

    def listed_model_facts(self) -> dict[str, capabilities.ModelFacts]:
        return dict(self.listed_facts)

    def facts_for_current(self) -> capabilities.ModelFacts | None:
        if is_outside_model(self.model):
            return None
        if self.model in self.listed_facts:
            return self.listed_facts[self.model]
        self.reported_size(CONTEXT_MARK)
        found = [model_facts(entry) for entry in self.sized_models or []
                 if is_same_model(str(entry.get("id", "")), self.model)]
        return found[0] if found else None

    def start_turn(self) -> None:
        self.requests.clear()

    def coding_model(self) -> str | None:
        try:
            entries = self.model_entries(DOWNLOADED_MODELS, QUICK_LIST_SECONDS)
        except BrainError:
            return None
        marked = (str(entry.get("id", "")) for entry in entries if entry.get(CODING_MARK) is True)
        return next((model for model in marked if model.startswith(MODEL_PREFIX)), None)

    def model_entries(self, path: str, seconds: float = LIST_SECONDS) -> list[dict]:
        route = self.pick_route()
        request = urllib.request.Request(f"{route.url}{path}", headers={
            "Authorization": f"Bearer {self.settings.api_key}", "User-Agent": f"arty-cli/{__version__}", **route.headers})
        try:
            with origins.open_at_origin(request, timeout=seconds) as response:
                listed = json.loads(response.read() or b"{}").get("data") or []
        except urllib.error.HTTPError as error:
            raise BrainError(f"Arty's brain couldn't list its models: {error_message(error) or error.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as error:
            raise BrainError(f"Couldn't get Arty's models from {route.url}: {error}") from None
        return [entry for entry in listed if isinstance(entry, dict)]

    def search_web(self, query: str, results: int) -> str:
        page = self.desktop_search(query)
        if page is not None:
            return page
        return self.brain_tool(SEARCH_TOOL, {"query": query, "results": results})

    def desktop_search(self, query: str) -> str | None:
        address = DESKTOP_SEARCH_PAGE.format(query=quote_plus(query))
        try:
            page = self.brain_tool(DESKTOP_BROWSER_TOOL, {"url": address})
        except ToolMissing:
            return None
        return None if page.startswith(DESKTOP_TROUBLE) else page

    def brain_tool(self, name: str, arguments: dict) -> str:
        route = self.pick_route()
        body = json.dumps({"arguments": arguments}).encode()
        request = urllib.request.Request(f"{route.url}/tools/{name}", data=body, method="POST", headers={
            "Authorization": f"Bearer {self.settings.api_key}", "Content-Type": "application/json",
            "Accept": "application/json", "User-Agent": f"arty-cli/{__version__}", **route.headers})
        try:
            with origins.open_at_origin(request, timeout=SEARCH_SECONDS) as response:
                found = json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            if error.code == NOT_FOUND:
                raise ToolMissing(f"This Arty brain has no web search ({name} isn't one of its tools).") from None
            raise BrainError(f"Arty's brain couldn't search: {error_message(error) or error.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as error:
            raise BrainError(f"Couldn't search through Arty's brain at {route.url}: {error}") from None
        result = found.get("result") if isinstance(found, dict) else None
        if not isinstance(result, str):
            raise BrainError("Arty's brain didn't send search results.")
        return result

    def messages_client(self, server: settings_module.RemoteServer, seconds: float = STREAM_IDLE_SECONDS):
        identity = (server.url, server.key, seconds)
        if identity not in self.messages_connections:
            self.messages_connections[identity] = messages_api.make_client(server.url, server.key, seconds)
        return self.messages_connections[identity]

    def detected_facts(self, target: Target) -> remote_model.RemoteModel:
        key = (target.server.name, target.model)
        known = self.detected.get(key)
        if known and self.clock() - known[1] <= SIZE_REFRESH_SECONDS:
            return known[0]
        found = self.looked_up(target, known[0] if known else remote_model.RemoteModel())
        self.detected[key] = (found, self.clock())
        return found

    def looked_up(self, target: Target, earlier: remote_model.RemoteModel) -> remote_model.RemoteModel:
        server = target.server
        if server.protocol == MESSAGES_PROTOCOL:
            return messages_api.retrieved_model(self.messages_client(server, QUICK_LIST_SECONDS), target.model)
        try:
            listed = outside_listing(server.url.rstrip("/"), server.key, QUICK_LIST_SECONDS, server.name)
        except BrainError:
            return earlier
        found = {str(entry["id"]): remote_model.from_openai_entry(entry) for entry in listed}
        for model, facts in found.items():
            self.detected[(server.name, model)] = (facts, self.clock())
        return found.get(target.model, remote_model.RemoteModel())

    def facts_for(self, target: Target) -> remote_model.RemoteModel:
        return remote_model.combined(self.detected_facts(target), self.lessons.get((target.server.name, target.model)),
                                     override_of(self.settings, self.model))

    def unmatched_server_hint(self) -> str:
        servers, rest = self.settings.servers(), self.model.removeprefix(OUTSIDE_PREFIX)
        first, slash, _ = rest.partition("/")
        if self.settings.uses_only_the_legacy_server() or not slash or any(server.name == first for server in servers):
            return ""
        return UNMATCHED_SERVER.format(first=first, names=", ".join(server.name for server in servers))

    def learn_from_refusal(self, detail: str) -> bool:
        target = self.known_target()
        if target is None:
            return False
        key = (target.server.name, target.model)
        before = self.lessons.get(key, remote_model.Lessons())
        self.lessons[key] = remote_model.learned_from(detail, before)
        return self.lessons[key].needs_a_new_request(before)

    def model_features(self) -> str:
        target = self.known_target()
        return self.facts_for(target).tag_text() if target else ""

    def outside_size(self, mark: str) -> int | None:
        target = self.known_target()
        if target is None:
            return None
        facts = self.facts_for(target)
        return facts.max_input_tokens if mark == CONTEXT_MARK else facts.output_tokens()

    def context_tokens(self) -> int | None:
        if not is_outside_model(self.model):
            return self.sent_window() or self.reported_size(CONTEXT_MARK)
        chosen = settings_module.positive_number(self.settings, "context_tokens")
        return chosen or self.reported_size(CONTEXT_MARK)

    def sent_window(self) -> int | None:
        chosen = settings_module.positive_number(self.settings, "context_tokens")
        if not chosen or is_outside_model(self.model):
            return None
        reported = self.reported_size(CONTEXT_MARK)
        return min(chosen, reported) if reported else chosen

    def reply_tokens(self) -> int | None:
        return self.reported_size(REPLY_MARK)

    def saved_window_is_used(self) -> bool:
        chosen = settings_module.positive_number(self.settings, "context_tokens")
        return bool(chosen) and (is_outside_model(self.model) or self.sent_window() == chosen)

    def context_origin(self) -> str:
        if self.saved_window_is_used():
            return SETTINGS_ORIGIN
        if not self.reported_size(CONTEXT_MARK):
            return ""
        if is_outside_model(self.model):
            origin = self.facts_for(self.outside_target()).context_origin
            return remote_model.ORIGIN_PROJECT if origin == remote_model.ORIGIN_SETTINGS \
                and self.profile_window_is_the_projects() else origin
        engine = self.engine_context_origin()
        return f"{ENGINE_ORIGIN_PREFIX}{engine}" if engine else BRAIN_ORIGIN

    def profile_window_is_the_projects(self) -> bool:
        return any(self.settings.context_comes_from_project(name) for name in override_names(self.model))

    def engine_context_origin(self) -> str:
        own = [capabilities.engine_origin_of(entry) for entry in self.sized_models or []
               if is_same_model(str(entry.get("id", "")), self.model) and capabilities.engine_window_is_the_limit(entry)]
        return own[0] if own else ""

    def sizes_are_stale(self) -> bool:
        return self.sized_at is None or self.clock() - self.sized_at > SIZE_REFRESH_SECONDS

    def refreshed_sizes(self) -> list[dict] | None:
        try:
            return self.model_entries(DOWNLOADED_MODELS, QUICK_LIST_SECONDS)
        except BrainError:
            return self.sized_models

    def reported_size(self, mark: str) -> int | None:
        if is_outside_model(self.model):
            return self.outside_size(mark)
        if self.sizes_are_stale():
            self.sized_models, self.sized_at = self.refreshed_sizes(), self.clock()
        if self.sized_models is None:
            return None
        sizes = [size_of(entry, mark) for entry in self.sized_models if is_token_count(size_of(entry, mark))]
        own = [own_size_of(entry, mark) for entry in self.sized_models
               if is_same_model(str(entry.get("id", "")), self.model) and is_token_count(own_size_of(entry, mark))]
        return own[0] if own else min(sizes, default=None)

    def streamed_reply(self, route: Route, body: dict, on_text, on_thinking=None) -> dict:
        timing = speed.Request(started_at=self.clock())

        def note_first_token() -> None:
            if timing.first_token_seconds is None:
                timing.first_token_seconds = self.clock() - timing.started_at

        with patient_opener(route.url).open(self.request(route, body), timeout=CHAT_CONNECT_SECONDS) as response:
            if "html" in (response.headers.get("Content-Type") or ""):
                raise BrainError("The remote address answered with a web page: Cloudflare Access turned the "
                                 "request away. Check access_client_id and access_client_secret.")
            reply = read_reply(decoded_lines(response), on_text, on_thinking, note_first_token)
        timing.total_seconds = self.clock() - timing.started_at
        timing.usage = reply.get("usage")
        self.requests.append(timing)
        return reply

    def answered_once(self, body: dict, on_text, on_thinking=None) -> dict:
        if is_outside_model(self.model):
            return self.outside_answer(body, on_text, on_thinking)
        try:
            route = self.pick_route()
        except SetupProblem:
            raise
        except BrainError:
            if self.reached:
                raise Dropped(f"Lost the connection to Arty's brain at {self.reached} and couldn't reach it "
                              "again. Is the server still on?", UNREACHABLE_REASON) from None
            raise
        try:
            return self.streamed_reply(route, body, on_text, on_thinking)
        except urllib.error.HTTPError:
            raise
        except TimeoutError:
            self.route = None
            raise BrainError(STOPPED_ANSWERING.format(url=route.url, seconds=STREAM_IDLE_SECONDS)) from None
        except (OSError, http.client.HTTPException) as error:
            self.route = None
            raise Dropped(f"Lost the connection to Arty's brain at {route.url} ({plain_reason(error)}). "
                          "Is the server still on?", plain_reason(error)) from None

    def outside_answer(self, body: dict, on_text, on_thinking=None) -> dict:
        route = self.outside_route()
        label = server_label(self.outside_target().server)
        try:
            return self.streamed_reply(route, body, on_text, on_thinking)
        except urllib.error.HTTPError as error:
            if error.code == UNAVAILABLE and error_object(error).get("code") == MODEL_UNAVAILABLE:
                raise BrainError(f"{self.model} is offline right now on {label}. Pick another model "
                                 "with /model or try again later.") from None
            raise
        except TimeoutError:
            raise BrainError(f"{label} stopped answering for {STREAM_IDLE_SECONDS:g} s.") from None
        except (OSError, http.client.HTTPException) as error:
            raise Dropped(f"Lost the connection to {label} ({plain_reason(error)}).",
                          plain_reason(error)) from None

    def outside_refusal(self, error: urllib.error.HTTPError, found: dict) -> BrainError:
        server = self.outside_target().server
        who = server_label(server)
        detail = masked(str(found.get("message") or ""), server.key)
        if error.code == REFUSED_KEY:
            return SetupProblem(f"{who} refused the key. Run `arty-cli login outside` to give it again.")
        if error.code in MISSING_MODEL_CODES and MISSING_MODEL.search(detail):
            return SetupProblem(f"{who} doesn't have the model {self.model}. /model lists the ones it has."
                                f"{self.unmatched_server_hint()}")
        if error.code in BUSY_CODES:
            return BrainError(f"{who} is busy or limiting requests right now ({detail or error.code}). "
                              "Try again in a minute.")
        return BrainError(f"{who} hit an error: {detail or error.code}")

    def messages_failure(self, problem: messages_api.MessagesProblem,
                         server: settings_module.RemoteServer | None = None) -> BrainError:
        chosen = server or self.outside_target().server
        who, detail = server_label(chosen), masked(problem.detail, chosen.key)
        if problem.kind == messages_api.CONNECTION:
            return Dropped(f"Lost the connection to {who} ({detail}).", detail)
        if problem.kind == messages_api.OVERFLOW:
            return WindowOverflow(detail or OVERFLOW_FALLBACK, self.model)
        failure, wording = MESSAGES_WORDING.get(problem.kind, MESSAGES_WORDING[messages_api.OTHER])
        return failure(wording.format(who=who, model=self.model, detail=detail or problem.kind,
                                      seconds=STREAM_IDLE_SECONDS, hint=self.unmatched_server_hint()))

    def messages_answer(self, target: Target, body: dict, definitions: list[dict], on_text, on_thinking=None) -> tuple:
        timing = speed.Request(started_at=self.clock())

        def note_first_token() -> None:
            if timing.first_token_seconds is None:
                timing.first_token_seconds = self.clock() - timing.started_at

        message = messages_api.streamed_message(self.messages_client(target.server), body, on_text, on_thinking,
                                                note_first_token)
        calls = messages_api.checked_message(message, definitions)
        timing.total_seconds = self.clock() - timing.started_at
        timing.usage = messages_api.usage_of(message)
        self.requests.append(timing)
        return message, calls

    def messages_reply(self, messages, tools, on_text, may_learn: bool = True, turn: Turn = Turn()) -> dict:
        target = self.outside_target()
        facts = self.facts_for(target)
        facts = replace(facts, thinking=False) if turn.thinking_suppressed else facts
        definitions, system = messages_api.sent_definitions(messages_api.tool_definitions(tools), facts), \
            messages_api.system_text(messages)
        replay = self.replays.of(messages)
        converted = replay.prepared(self.model, system, definitions, facts.sees_images())
        body = messages_api.request_body(target.model, system, converted, definitions, facts, self.effort)
        try:
            message, calls = retry.with_retries(lambda: self.messages_answer(target, body, definitions, on_text, turn.on_thinking),
                                                messages_busy_of)
        except messages_api.MessagesProblem as problem:
            learned = problem.kind in (messages_api.OTHER, messages_api.OVERFLOW) and \
                self.learn_from_refusal(problem.detail)
            if learned and may_learn and problem.kind != messages_api.OVERFLOW:
                return self.messages_reply(messages, tools, on_text, may_learn=False, turn=turn)
            raise self.messages_failure(problem, target.server) from None
        reply = messages_api.reply_from(message, calls)
        replay.remember(message, reply)
        return with_written_calls(reply, tools)

    def tools_refused(self) -> bool:
        if not is_outside_model(self.model):
            return False
        target = self.known_target()
        return target is not None and not self.facts_for(target).takes_tools()

    def uses_text_tool_format(self) -> bool:
        found = override_of(self.settings, self.model)
        return found is not None and found.tool_format == remote_model.TEXT_TOOL_FORMAT

    def uses_code_mode(self) -> bool:
        stated = [self.settings.code_mode_for(name) for name in override_names(self.model)]
        return next((found for found in stated if found is not None), False)

    def remember_text_tool_format(self, model: str = "") -> None:
        model = model or self.model
        settings_module.remember_text_tool_format(model)
        stored = {each.model: each for each in self.settings.model_overrides}
        current = stored.get(model, remote_model.ModelOverride(model))
        stored[model] = replace(current, tool_format=remote_model.TEXT_TOOL_FORMAT)
        self.settings = replace(self.settings, model_overrides=tuple(stored.values()))

    def chat_body(self, messages, tools, thinking_suppressed: bool = False) -> dict:
        body = {"model": self.model, "messages": shared_messages(messages), "stream": True}
        facts = self.facts_for(self.outside_target()) if is_outside_model(self.model) else remote_model.RemoteModel()
        if tools and facts.takes_tools():
            body["tools"] = tools
        if not facts.sees_images():
            body["messages"] = remote_model.text_only(body["messages"])
        chosen = facts.effort_to_send(self.effort, when_unreported=True) if is_outside_model(self.model) else None
        if chosen and not thinking_suppressed:
            body["reasoning_effort"] = chosen
        if thinking_suppressed and facts.takes_thinking_switch():
            body["chat_template_kwargs"] = {"enable_thinking": False}
        if facts.sends_temperature():
            body["temperature"] = facts.temperature
        chosen_window = self.sent_window()
        if chosen_window:
            body["options"] = {"num_ctx": chosen_window}
        return body

    def reply(self, messages, tools, on_text) -> dict:
        cap = self.thinking_cap()
        shown = self.on_thinking
        if not cap:
            return self.single_reply(messages, tools, on_text, Turn(shown))
        meter = ThinkingMeter(cap, shown)
        try:
            reply = self.single_reply(messages, tools, on_text, Turn(meter.feed))
            overran = meter.cut_while_thinking(reply)
        except ThinkingOverrun:
            overran = True
        if not overran:
            return reply
        self.tell(THINKING_OVERRAN.format(cap=cap))
        return self.single_reply(messages, tools, on_text, Turn(shown, thinking_suppressed=True))

    def single_reply(self, messages, tools, on_text, turn: Turn = Turn()) -> dict:
        if is_outside_model(self.model) and self.speaks_messages():
            return self.messages_reply(messages, tools, on_text, turn=turn)
        return self.chat_reply(messages, tools, on_text, may_learn=is_outside_model(self.model), turn=turn)

    def thinking_cap(self) -> int | None:
        found = override_of(self.settings, self.model) if is_outside_model(self.model) else None
        return found.thinking_tokens if found else None

    def chat_reply(self, messages, tools, on_text, may_learn: bool, turn: Turn = Turn()) -> dict:
        body = self.chat_body(messages, tools, turn.thinking_suppressed)
        try:
            reply = retry.with_retries(lambda: self.answered_once(body, on_text, turn.on_thinking), busy_of)
        except urllib.error.HTTPError as error:
            found = error_object(error)
            if may_learn and error.code in LEARNING_CODES and self.learn_from_refusal(str(found.get("message") or "")):
                return self.chat_reply(messages, tools, on_text, may_learn=False, turn=turn)
            overflow = self.learned_overflow(found) if is_outside_model(self.model) else None
            if overflow:
                raise overflow from None
            raise self.refusal_error(error, found) from None
        return with_written_calls(reply, tools)

    def learned_overflow(self, found: dict) -> WindowOverflow | None:
        message = str(found.get("message") or "")
        if found.get("type") != EXCEEDED_CONTEXT_TYPE and not EXCEEDED_CONTEXT_WORDING.search(message):
            return None
        window = found.get(CONTEXT_WINDOW_FIELD)
        target = self.known_target()
        if target is not None and is_token_count(window):
            key = (target.server.name, target.model)
            self.lessons[key] = replace(self.lessons.get(key, remote_model.Lessons()), context_tokens=window)
        return WindowOverflow(message or OVERFLOW_FALLBACK, self.model, window if is_token_count(window) else None)

    def refusal_error(self, error: urllib.error.HTTPError, found: dict) -> BrainError:
        if is_outside_model(self.model):
            return self.outside_refusal(error, found)
        if error.code == REFUSED_KEY:
            return SetupProblem("Arty's brain refused the API key. Run `arty-cli login` to log in again.")
        overflow = window_overflow_in(found)
        if overflow:
            return overflow
        detail = str(found.get("message") or "")
        if error.code in MISSING_MODEL_CODES and MISSING_MODEL.search(detail):
            return SetupProblem(missing_model_message(self.model))
        if error.code in BUSY_CODES:
            return BrainError(f"Arty's brain is busy right now ({detail or error.code}). Try again in a minute.")
        return BrainError(f"Arty's brain hit an error: {detail or error.code}")
