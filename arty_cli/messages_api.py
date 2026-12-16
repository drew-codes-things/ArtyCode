import json
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass

from anthropic import Anthropic as MessagesClient
from anthropic import Omit
from anthropic import AnthropicError as ClientError
from anthropic import (APIConnectionError, APIStatusError, APITimeoutError, AuthenticationError, DefaultHttpxClient,
                       NotFoundError, PermissionDeniedError, RateLimitError)

from arty_cli import __version__, origins, repair, retry
from arty_cli.remote_model import (CACHE_FIELD, EAGER_FIELD, NO_IMAGE_NOTE, RemoteModel, from_messages_info,
                                   refused_field)

PROXY_PATTERNS = ("http://", "https://", "all://")
ENVIRONMENT_HEADERS = f"{MessagesClient.__module__.split('.')[0].upper()}_CUSTOM_HEADERS"
CREDENTIAL_HEADERS = ("authorization", "x-api-key")
NO_KEY_PLACEHOLDER = "none"
MESSAGES_PROTOCOL = "messages"
MAX_TOKENS = "max_tokens"
UNREPORTED_OUTPUT_TOKENS = 16_000
LISTED_AT_ONCE = 100
CACHE_CONTROL = {"type": "ephemeral"}
ADAPTIVE_THINKING = {"type": "adaptive", "display": "summarized"}
THINKING_BLOCKS = ("thinking", "redacted_thinking")
ERROR_LEAD = "Error"
NO_REASON = "no reason given"
CUT_STREAM = "the reply stopped before its end, so it was not used"
DATA_URL = re.compile(r"^data:([^;,]+);base64,(.+)$", re.S)
EMPTY_SCHEMA = {"type": "object", "properties": {}}
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
REPLACEMENT_ID = "toolu_arty_{}"
JSON_TYPES = {"string": str, "boolean": bool, "array": list, "object": dict}
NUMBER_TYPES = {"integer": int, "number": (int, float)}
BUSY_STATUSES = (502, 503, 504, 529)
FAULT_STATUS = 500
OVERFLOW_WORDING = re.compile(r"prompt is too long|context window|context length|context limit", re.I)
TRACKED_HISTORIES = 8
UNREADABLE_TRIES = 3
UNREADABLE_LIST = "its model list could not be read (it may be a web page, such as a sign-in page)"
UNREADABLE_ANSWER = (AttributeError, TypeError, KeyError, RecursionError)

REFUSED_KEY, DENIED, MISSING_MODEL, BUSY, FAULT = "refused_key", "denied", "missing_model", "busy", "fault"
CONNECTION, TIMEOUT, OVERFLOW, UNREADABLE, CUT_OFF, DECLINED, OTHER = (
    "connection", "timeout", "overflow", "unreadable", "cut_off", "declined", "other")


class MessagesProblem(Exception):
    def __init__(self, kind: str, detail: str = "", retry_after: float | None = None, in_messages_form: bool = False):
        super().__init__(detail)
        self.in_messages_form = in_messages_form
        self.kind = kind
        self.detail = detail
        self.retry_after = retry_after


def root_of(url: str) -> str:
    return url.rstrip("/").removesuffix("/v1").rstrip("/")


def without_credentials(request) -> None:
    for name in CREDENTIAL_HEADERS:
        request.headers.pop(name, None)


def environment_header_names() -> list[str]:
    names = []
    for line in os.environ.get(ENVIRONMENT_HEADERS, "").split("\n"):
        name, colon, _ = line.partition(":")
        if colon and name.strip():
            names.append(name.strip())
    return names


def make_client(url: str, key: str, seconds: float) -> MessagesClient:
    hooks = [origins.origin_guard(root_of(url))] + ([] if key else [without_credentials])
    direct = {pattern: None for pattern in PROXY_PATTERNS} if origins.is_on_this_computer(url) else {}
    guarded = DefaultHttpxClient(event_hooks={"request": hooks}, trust_env=not direct, mounts=direct)
    omitted = {name: Omit() for name in environment_header_names()} if direct else {}
    headers = {**omitted, "User-Agent": f"arty-cli/{__version__}", **({"x-api-key": key} if key else {})}
    return MessagesClient(api_key=key or NO_KEY_PLACEHOLDER, base_url=root_of(url), max_retries=0,
                          timeout=seconds, http_client=guarded, default_headers=headers)


def plain_reason(error: Exception) -> str:
    cause = error.__cause__ or error
    return str(cause) or type(cause).__name__


def body_message(error: APIStatusError) -> str:
    found = error.body.get("error") if isinstance(error.body, dict) else None
    return str(found.get("message") or "") if isinstance(found, dict) else ""


def is_in_messages_form(error: APIStatusError) -> bool:
    return isinstance(error.body, dict) and error.body.get("type") == "error"


def problem_of(error: Exception) -> MessagesProblem:
    if isinstance(error, MessagesProblem):
        return error
    if isinstance(error, ValueError):
        return MessagesProblem(UNREADABLE, str(error))
    if isinstance(error, APITimeoutError):
        return MessagesProblem(TIMEOUT)
    if isinstance(error, APIConnectionError):
        return MessagesProblem(CONNECTION, plain_reason(error))
    if not isinstance(error, APIStatusError):
        return MessagesProblem(OTHER, str(error))
    detail = body_message(error) or str(error.message or error.status_code)
    after = retry.retry_after_of(getattr(error.response, "headers", None))
    if isinstance(error, AuthenticationError):
        return MessagesProblem(REFUSED_KEY, detail, in_messages_form=is_in_messages_form(error))
    if isinstance(error, PermissionDeniedError):
        return MessagesProblem(DENIED, detail)
    if isinstance(error, NotFoundError):
        return MessagesProblem(MISSING_MODEL, detail)
    if isinstance(error, RateLimitError) or error.status_code in BUSY_STATUSES:
        return MessagesProblem(BUSY, detail, after)
    if error.status_code == FAULT_STATUS:
        return MessagesProblem(FAULT, detail)
    if OVERFLOW_WORDING.search(detail):
        return MessagesProblem(OVERFLOW, detail)
    return MessagesProblem(OTHER, detail)


def listed_models(client: MessagesClient) -> list:
    try:
        return list(client.models.list(limit=LISTED_AT_ONCE).data)
    except (ClientError, ValueError) as error:
        raise problem_of(error) from None
    except UNREADABLE_ANSWER:
        raise MessagesProblem(UNREADABLE, UNREADABLE_LIST) from None


def is_model_entry(entry) -> bool:
    return getattr(entry, "type", None) == "model" and isinstance(getattr(entry, "id", None), str) and bool(entry.id)


def model_entries(client: MessagesClient) -> list[tuple[str, RemoteModel]]:
    listed = listed_models(client)
    if not listed or not all(is_model_entry(entry) for entry in listed):
        raise MessagesProblem(OTHER, "its model list is not in the Messages API form")
    return [(entry.id, from_messages_info(entry)) for entry in listed]


def model_ids(client: MessagesClient) -> list[str]:
    return [model for model, _ in model_entries(client)]


def retrieved_model(client: MessagesClient, model: str) -> RemoteModel:
    try:
        return from_messages_info(client.models.retrieve(model))
    except (ClientError, ValueError, *UNREADABLE_ANSWER):
        return RemoteModel()


def tool_definitions(tools: list[dict]) -> list[dict]:
    definitions = []
    for tool in tools or []:
        function = tool.get("function") or {}
        definitions.append({"name": function.get("name", ""), "description": function.get("description", ""),
                            "input_schema": function.get("parameters") or EMPTY_SCHEMA,
                            EAGER_FIELD: True})
    return definitions


def sent_definitions(definitions: list[dict], facts: RemoteModel) -> list[dict]:
    if not facts.takes_tools():
        return []
    if EAGER_FIELD not in facts.rejected:
        return definitions
    return [{name: value for name, value in definition.items() if name != EAGER_FIELD} for definition in definitions]


def system_text(messages: list[dict]) -> str:
    return "\n\n".join(str(message.get("content") or "") for message in messages
                       if message.get("role") == "system" and message.get("content"))


def call_arguments(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


class IdMap:
    def __init__(self):
        self.known: dict[str, str] = {}

    def safe(self, original: str) -> str:
        if original not in self.known:
            self.known[original] = original if SAFE_ID.match(original or "") else REPLACEMENT_ID.format(len(self.known))
        return self.known[original]


def is_thinking(block: dict) -> bool:
    return block.get("type") in THINKING_BLOCKS


@dataclass(frozen=True)
class NativeTurn:
    fingerprint: str
    blocks: list
    model: str


def fingerprint_of(message: dict) -> str:
    return json.dumps([message.get("content") or "", message.get("tool_calls") or []], sort_keys=True, default=str)


def native_blocks_for(turn: NativeTurn | None, message: dict, model: str, ids: IdMap) -> list[dict]:
    if turn is None or turn.fingerprint != fingerprint_of(message):
        return []
    return [{**block, "id": ids.safe(block["id"])} if block.get("type") == "tool_use" else block
            for block in turn.blocks if turn.model == model or not is_thinking(block)]


def assistant_blocks(message: dict, ids: IdMap, model: str, turn: NativeTurn | None = None) -> list[dict]:
    native = native_blocks_for(turn, message, model, ids)
    if native:
        return native
    blocks = []
    if message.get("content"):
        blocks.append({"type": "text", "text": str(message["content"])})
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        blocks.append({"type": "tool_use", "id": ids.safe(call.get("id") or ""), "name": function.get("name", ""),
                       "input": call_arguments(function.get("arguments"))})
    return blocks


def tool_result_block(message: dict, ids: IdMap) -> dict:
    content = str(message.get("content") or "")
    block = {"type": "tool_result", "tool_use_id": ids.safe(message.get("tool_call_id") or ""), "content": content}
    return {**block, "is_error": True} if content.startswith(ERROR_LEAD) else block


def add_blocks(converted: list[dict], role: str, blocks: list[dict]) -> None:
    if not blocks:
        return
    if converted and converted[-1]["role"] == role:
        converted[-1]["content"].extend(blocks)
        return
    converted.append({"role": role, "content": list(blocks)})


def image_block(part: dict) -> dict | None:
    found = DATA_URL.match(str((part.get("image_url") or {}).get("url") or ""))
    if not found:
        return None
    return {"type": "image", "source": {"type": "base64", "media_type": found.group(1), "data": found.group(2)}}


def part_block(part, sees_images: bool) -> dict | None:
    if not isinstance(part, dict):
        return {"type": "text", "text": str(part)}
    if part.get("type") == "image_url":
        return image_block(part) if sees_images else {"type": "text", "text": NO_IMAGE_NOTE}
    return {"type": "text", "text": str(part.get("text") or "")} if part.get("text") else None


def user_blocks(content, sees_images: bool) -> list[dict]:
    if not isinstance(content, list):
        return [{"type": "text", "text": str(content)}]
    return [block for block in (part_block(part, sees_images) for part in content) if block]


def converted_messages(messages: list[dict], model: str, sees_images: bool = True,
                       turns: dict[int, NativeTurn] | None = None) -> list[dict]:
    converted, ids = [], IdMap()
    for position, message in enumerate(messages):
        role = message.get("role")
        if role == "assistant":
            add_blocks(converted, "assistant", assistant_blocks(message, ids, model, (turns or {}).get(position)))
        elif role == "tool":
            add_blocks(converted, "user", [tool_result_block(message, ids)])
        elif role == "user" and message.get("content"):
            add_blocks(converted, "user", user_blocks(message["content"], sees_images))
    return converted


def request_body(model: str, system: str, converted: list[dict], definitions: list[dict], facts: RemoteModel,
                effort: str = "") -> dict:
    body = {"model": model, "max_tokens": facts.output_tokens() or UNREPORTED_OUTPUT_TOKENS, "messages": converted}
    if CACHE_FIELD not in facts.rejected:
        body[CACHE_FIELD] = dict(CACHE_CONTROL)
    if system:
        body["system"] = system
    if sent_definitions(definitions, facts):
        body["tools"] = sent_definitions(definitions, facts)
    if facts.thinks():
        body["thinking"] = dict(ADAPTIVE_THINKING)
    chosen = facts.effort_to_send(effort)
    if chosen:
        body["output_config"] = {"effort": chosen}
    return body


def refused_fields(problem: MessagesProblem) -> str:
    return refused_field(problem.detail) if problem.kind == OTHER else ""


def input_problem(schema: dict, value) -> str:
    if not isinstance(value, dict):
        return "the input is not an object"
    missing = [name for name in schema.get("required") or [] if name not in value]
    if missing:
        return f"missing {', '.join(missing)}"
    for name, setting in (schema.get("properties") or {}).items():
        wanted = setting.get("type") if isinstance(setting, dict) else None
        if name in value and not has_type(value[name], wanted):
            return f"{name} should be a {wanted}"
    return ""


def has_type(value, wanted) -> bool:
    if wanted in NUMBER_TYPES:
        return isinstance(value, NUMBER_TYPES[wanted]) and not isinstance(value, bool)
    return wanted not in JSON_TYPES or isinstance(value, JSON_TYPES[wanted])


def tool_calls_of(message, definitions: list[dict]) -> list[dict]:
    schemas = {definition["name"]: definition["input_schema"] for definition in definitions}
    calls = []
    for block in message.content:
        if getattr(block, "type", "") != "tool_use":
            continue
        problem = input_problem(schemas.get(block.name, EMPTY_SCHEMA), block.input)
        if problem:
            raise MessagesProblem(UNREADABLE, f"tool input for {block.name}: {problem}")
        calls.append({"id": block.id, "type": "function",
                      "function": {"name": block.name, "arguments": json.dumps(block.input)}})
    return calls


def declined_detail(message) -> str:
    details = getattr(message, "stop_details", None)
    return str(getattr(details, "explanation", None) or getattr(details, "category", None) or NO_REASON)


def checked_message(message, definitions: list[dict]) -> list[dict]:
    reason = message.stop_reason
    if reason is None:
        raise MessagesProblem(CONNECTION, CUT_STREAM)
    if reason == "refusal":
        raise MessagesProblem(DECLINED, declined_detail(message))
    if reason == "model_context_window_exceeded":
        raise MessagesProblem(OVERFLOW, "the conversation does not fit the model's context window")
    asks_for_tools = any(getattr(block, "type", "") == "tool_use" for block in message.content)
    if asks_for_tools and reason != "tool_use":
        raise MessagesProblem(CUT_OFF)
    return tool_calls_of(message, definitions)


def native_blocks(message) -> list[dict]:
    return [block.model_dump(mode="json", exclude_none=True) for block in message.content]


def usage_of(message) -> dict | None:
    usage = getattr(message, "usage", None)
    if usage is None:
        return None
    fresh, cached = usage.input_tokens or 0, getattr(usage, "cache_read_input_tokens", None) or 0
    written = getattr(usage, "cache_creation_input_tokens", None) or 0
    return {"prompt_tokens": fresh + cached + written, "completion_tokens": usage.output_tokens or 0,
            "prompt_tokens_details": {"cached_tokens": cached}}


def reply_from(message, calls: list[dict]) -> dict:
    text = "".join(block.text for block in message.content if getattr(block, "type", "") == "text")
    reply = {"role": "assistant", "content": text, "tool_calls": calls}
    usage = usage_of(message)
    reply = {**reply, "usage": usage} if usage else reply
    return {**reply, "finish_reason": repair.LENGTH} if message.stop_reason == MAX_TOKENS else reply


def streamed_message(client: MessagesClient, body: dict, on_text, on_thinking=None, on_token=None):
    try:
        with client.messages.stream(**body) as stream:
            for event in stream:
                kind = getattr(event, "type", "")
                if on_token and kind in ("text", "thinking", "input_json"):
                    on_token()
                if kind == "text":
                    on_text(event.text)
                elif kind == "thinking" and on_thinking is not None:
                    on_thinking(event.thinking)
            return stream.get_final_message()
    except (ClientError, ValueError) as error:
        raise problem_of(error) from None


class Replay:
    def __init__(self, history: list[dict]):
        self.history = history
        self.sent: list[dict] | None = None
        self.shape: tuple | None = None
        self.pending: tuple | None = None
        self.turns: dict[int, NativeTurn] = {}

    def keep_last_reply(self, model: str) -> None:
        if self.pending is None:
            return
        position, fingerprint, blocks = self.pending
        self.pending = None
        found = self.history[position] if position < len(self.history) else {}
        if found.get("role") == "assistant" and fingerprint_of(found) == fingerprint:
            self.turns[position] = NativeTurn(fingerprint, blocks, model)

    def holds_thinking(self) -> bool:
        return any(is_thinking(block) for turn in self.turns.values() for block in turn.blocks)

    def continues(self, converted: list[dict], shape: tuple) -> bool:
        if not self.holds_thinking():
            return True
        return self.sent is not None and self.shape == shape and converted[:len(self.sent)] == self.sent

    def prepared(self, model: str, system: str, definitions: list[dict], sees_images: bool = True) -> list[dict]:
        self.keep_last_reply(model)
        shape = (model, system, json.dumps(sorted(definitions, key=lambda each: each["name"]), sort_keys=True))
        converted = converted_messages(self.history, model, sees_images, self.turns)
        if not self.continues(converted, shape):
            self.turns.clear()
            converted = converted_messages(self.history, model, sees_images)
        self.sent, self.shape = converted, shape
        return converted

    def remember(self, message, reply: dict) -> None:
        blocks = native_blocks(message)
        self.sent = self.sent + [{"role": "assistant", "content": blocks}]
        self.pending = (len(self.history), fingerprint_of(reply), blocks)


class Replays:
    def __init__(self):
        self.tracked: OrderedDict[int, Replay] = OrderedDict()
        self.lock = threading.Lock()

    def of(self, history: list[dict]) -> Replay:
        with self.lock:
            found = self.tracked.get(id(history))
            if found is None:
                found = self.tracked[id(history)] = Replay(history)
            self.tracked.move_to_end(id(history))
            while len(self.tracked) > TRACKED_HISTORIES:
                self.tracked.popitem(last=False)
            return found
