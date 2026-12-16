import difflib
import json
import re
import threading
from dataclasses import dataclass, field

NEAR_MISS_RATIO = 0.85
MAX_UNWRAPS = 3
TEXT_FORMAT_AFTER_FAILURES = 3
MAX_EMPTY_RETRIES = 2
MAX_LENGTH_RETRIES = 3
MAX_TEXT_FORMAT_RETRIES = 3
TEXT_FORMAT = "text"
LENGTH = "length"
OPENING_FENCE = re.compile(r"^```[A-Za-z0-9_-]*[ \t]*\n?")
OPENING = re.compile(r"```[ \t]*(?P<tag>[A-Za-z0-9_-]*)[ \t]*\n?")
CLOSING = "```"
TOOL_TAG = "tool"
TOOL_OPENING = re.compile(r"```[ \t]*tool(?=[^A-Za-z0-9_-])", re.IGNORECASE)
TOOL_OPENING_AT_END = re.compile(r"```[ \t]*tool$", re.IGNORECASE)
MAX_HELD_OPENING = 64
PARAMETER_KEY = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_\-. ]*[A-Za-z0-9])?")
PARAMETER_SEPARATORS = re.compile(r"[_\-. ]")
CALL_NAME_PREFIX = re.compile(r"^(?:functions|default_api)\.")
CALL_INDEX_SUFFIX = re.compile(r":\d+$")
TEXT_CALL_ID = "text_call_{}"
CLOSERS = {"{": "}", "[": "]"}
QUOTES = "\"'"
SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "/": "/", "\\": "\\", '"': '"', "'": "'"}
UNICODE_ESCAPE_DIGITS = 4
JSON_KINDS = {"string": "text", "integer": "a whole number", "number": "a number", "boolean": "true or false",
              "array": "a list", "object": "an object"}
UNKNOWN_TOOL_LEAD = "Error: there is no tool called"
UNKNOWN_TOOL_HELP = "The tools you have are: {names}. Use one of these names exactly."
SHAPE_NOTE = "Expected arguments for {name}: {shape}."
NUDGE_AFTER_EMPTY = ("Your last reply was empty. Carry on with the request: use a tool, or answer in words if you "
                     "are done.")
EMPTY_STOPPED = ("I stopped because the model sent an empty reply {count} times in a row, so nothing more was done. "
                 "Ask again or pick another model with /model.")
LENGTH_STOPPED = ("I stopped because the model's reply hit its length limit {count} times in a row and was cut off "
                  "each time, so the last step was not done. Ask for a smaller step or pick another model with /model.")
FORMAT_STOPPED = ("I stopped because the model kept writing its tool calls in a form I could not read, so the job is "
                  "not finished. Last problem: {problem}")
NOT_FINISHED = ("I did not finish: my last step failed ({failure}). Treat anything above that says the job is done "
                "as unconfirmed.")
FAILURE_CHARS = 160
TEXT_SWITCH_NOTICE = ("This model keeps getting its tool calls wrong, so this session now uses a simple text format "
                      "for tools. ArtyCode remembers that for this model.")
TEXT_UNSUPPORTED_NOTICE = ("The server says this model doesn't take tools, so this session uses a simple text format "
                           "for tools. ArtyCode remembers that for this model.")
TEXT_REMEMBERED_NOTICE = "This model needed the text format for tools before, so this session starts in it."
TEXT_PROMPT_MARK = "How to use tools in this session:"
TEXT_PROMPT = (TEXT_PROMPT_MARK + " your tools are called by writing text, not through the tool-call feature. "
               "To use a tool, write a fenced block tagged tool that holds one JSON object with the tool's name and "
               "its arguments, and nothing else:\n```tool\n{{\"name\": \"read_file\", \"arguments\": {{\"path\": "
               "\"app.py\"}}}}\n```\nWrite one block for each call, use double quotes and no trailing commas, then "
               "stop and wait: the result arrives in the next message as 'Result of <tool>:'. When you are done, "
               "answer in plain words without a tool block.\nThe tools:\n{tools}")
TEXT_FORMAT_PROBLEM = ("Error: I could not use your tool block ({problem}). Write it again as a fenced block tagged "
                       "tool holding one JSON object: {{\"name\": <tool name>, \"arguments\": {{...}}}}.")


@dataclass
class Reliability:
    failures: int = 0
    text_mode: bool = False
    announced: bool = False
    checked: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, unusable: bool) -> None:
        with self.lock:
            self.failures = self.failures + 1 if unusable else 0

    def has_failed_enough(self) -> bool:
        with self.lock:
            return self.failures >= TEXT_FORMAT_AFTER_FAILURES

    def enter_text_mode(self) -> bool:
        with self.lock:
            first = not self.text_mode
            self.text_mode = True
            return first

    def announce_once(self) -> bool:
        with self.lock:
            first = not self.announced
            self.announced = True
            return first


def state_of(workspace, model: str = "", is_helper: bool = False) -> Reliability:
    states = getattr(workspace, "tool_repair", None)
    if states is None:
        states = workspace.tool_repair = {}
    return states.setdefault((model, is_helper), Reliability())


def unfenced(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = OPENING_FENCE.sub("", stripped, count=1)
    return stripped.removesuffix("```").strip()


def read_escape(text: str, position: int) -> tuple[str, int]:
    following = text[position + 1] if position + 1 < len(text) else ""
    if following == "u":
        digits = text[position + 2:position + 2 + UNICODE_ESCAPE_DIGITS]
        if len(digits) == UNICODE_ESCAPE_DIGITS and all(each in "0123456789abcdefABCDEF" for each in digits):
            return chr(int(digits, 16)), position + 2 + UNICODE_ESCAPE_DIGITS
    if following in SIMPLE_ESCAPES:
        return SIMPLE_ESCAPES[following], position + 2
    return "\\" + following, position + 2


def read_string(text: str, start: int) -> tuple[str, int]:
    quote, position, pieces = text[start], start + 1, []
    while position < len(text):
        character = text[position]
        if character == quote:
            return json.dumps("".join(pieces)), position + 1
        if character == "\\":
            piece, position = read_escape(text, position)
            pieces.append(piece)
            continue
        pieces.append(character)
        position += 1
    raise ValueError("the text value is cut off before its closing quote")


def drop_trailing_comma(out: list[str]) -> None:
    for index in range(len(out) - 1, -1, -1):
        if out[index].isspace():
            continue
        if out[index] == ",":
            del out[index]
        return


def last_significant(out: list[str]) -> str:
    return next((piece for piece in reversed(out) if not piece.isspace()), "")


def normalised(text: str) -> str:
    out, stack, position = [], [], 0
    while position < len(text):
        character = text[position]
        if character in QUOTES:
            string, position = read_string(text, position)
            out.append(string)
            continue
        if character in CLOSERS:
            stack.append(character)
        elif character in CLOSERS.values():
            drop_trailing_comma(out)
            if not stack or CLOSERS[stack.pop()] != character:
                raise ValueError(f"the {character} does not match what was opened")
        out.append(character)
        position += 1
    if stack:
        drop_trailing_comma(out)
        if last_significant(out) == ":":
            raise ValueError("the last value is missing")
        out.extend(CLOSERS[opened] for opened in reversed(stack))
    return "".join(out)


def parsed_text(text: str):
    cleaned = unfenced(text)
    try:
        return json.loads(cleaned)
    except ValueError:
        return json.loads(normalised(cleaned))


def loose_value(raw):
    value = raw
    for _ in range(MAX_UNWRAPS):
        if not isinstance(value, str):
            return value
        value = parsed_text(value)
    if isinstance(value, str):
        raise ValueError("the arguments are text inside text")
    return value


def loose_json(raw) -> dict:
    value = loose_value(raw)
    if not isinstance(value, dict):
        raise ValueError("the arguments should be a JSON object")
    return value


def squashed(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def bare_call_name(name: str) -> str:
    return CALL_INDEX_SUFFIX.sub("", CALL_NAME_PREFIX.sub("", name))


def matched_name(name, known) -> str | None:
    known = list(known)
    if name in known:
        return name
    if isinstance(name, str) and bare_call_name(name) in known:
        return bare_call_name(name)
    if not isinstance(name, str) or not squashed(name):
        return None
    same = [each for each in known if squashed(each) == squashed(name)]
    if same:
        return same[0] if len(same) == 1 else None
    if any(wraps_name(name, each) for each in known):
        return None
    close = [each for each in known
             if difflib.SequenceMatcher(None, name.lower(), each.lower()).ratio() >= NEAR_MISS_RATIO]
    return close[0] if len(close) == 1 else None


def wraps_name(name: str, known: str) -> bool:
    return squashed(known) in squashed(name) and squashed(known) != squashed(name)


def separator_folded(name: str) -> str:
    return PARAMETER_SEPARATORS.sub("", name).lower()


def folded_match(name: str, candidates) -> str | None:
    if not PARAMETER_KEY.fullmatch(name):
        return None
    same = [each for each in candidates if separator_folded(each) == separator_folded(name)]
    return same[0] if len(same) == 1 else None


def definition_named(name: str, definitions: list[dict]) -> dict | None:
    return next((found["function"] for found in definitions if found.get("function", {}).get("name") == name), None)


def properties_of(definition: dict | None) -> dict:
    return ((definition or {}).get("parameters") or {}).get("properties") or {}


def repaired_keys(arguments: dict, properties: dict) -> dict:
    if not properties:
        return arguments
    unknown = [key for key in arguments if key not in properties]
    free = [name for name in properties if name not in arguments]
    chosen = {key: folded_match(key, free) for key in unknown}
    targets = [target for target in chosen.values() if target]
    renamed = {key: target for key, target in chosen.items() if target and targets.count(target) == 1}
    return {renamed.get(key, key): value for key, value in arguments.items()}


def repaired_call(call: dict, definitions: list[dict]) -> dict:
    function = call.get("function") or {}
    name = function.get("name")
    known = [found["function"]["name"] for found in definitions if found.get("function", {}).get("name")]
    right_name = matched_name(name, known) if isinstance(name, str) and known else None
    if right_name is None:
        return call
    try:
        arguments = loose_json(function.get("arguments") or "{}")
    except ValueError:
        return call if right_name == name else {**call, "function": {**function, "name": right_name}}
    arguments = repaired_keys(arguments, properties_of(definition_named(right_name, definitions)))
    return {**call, "function": {**function, "name": right_name, "arguments": json.dumps(arguments)}}


def repaired_calls(calls: list[dict], definitions: list[dict]) -> list[dict]:
    return [repaired_call(call, definitions) for call in calls]


def shape_of(definition: dict) -> str:
    properties = properties_of(definition)
    needed = set((definition.get("parameters") or {}).get("required") or [])
    parts = [f'"{key}": {JSON_KINDS.get((schema or {}).get("type"), "a value")}'
             f"{' (required)' if key in needed else ''}" for key, schema in properties.items()]
    return "{" + ", ".join(parts) + "}"


def shape_note(name: str, definitions: list[dict]) -> str:
    definition = definition_named(name, definitions)
    return f" {SHAPE_NOTE.format(name=name, shape=shape_of(definition))}" if definition else ""


def tool_names(definitions: list[dict]) -> list[str]:
    return [found["function"]["name"] for found in definitions if found.get("function", {}).get("name")]


def unknown_tool_help(definitions: list[dict]) -> str:
    return UNKNOWN_TOOL_HELP.format(names=", ".join(tool_names(definitions)))


def tool_listing(definitions: list[dict]) -> str:
    lines = []
    for found in definitions:
        function = found.get("function") or {}
        needed = set((function.get("parameters") or {}).get("required") or [])
        parameters = ", ".join(key if key in needed else f"{key}?" for key in properties_of(function))
        lines.append(f"- {function.get('name')}({parameters})")
    return "\n".join(lines)


def text_prompt(definitions: list[dict]) -> str:
    return TEXT_PROMPT.format(tools=tool_listing(definitions))


def with_text_prompt(messages: list[dict], definitions: list[dict]) -> None:
    if not messages or messages[0].get("role") != "system":
        return
    content = messages[0].get("content")
    if isinstance(content, str) and TEXT_PROMPT_MARK not in content:
        messages[0] = {**messages[0], "content": f"{content}\n\n{text_prompt(definitions)}"}


def text_block(call: dict) -> str:
    function = call.get("function") or {}
    try:
        arguments = loose_json(function.get("arguments") or "{}")
    except ValueError:
        arguments = {}
    body = json.dumps({"name": function.get("name"), "arguments": arguments})
    return f"```{TOOL_TAG}\n{body}\n```"


def as_text_messages(messages: list[dict]) -> list[dict]:
    names, sent = {}, []
    for message in messages:
        calls = message.get("tool_calls") if message.get("role") == "assistant" else None
        if calls:
            for call in calls:
                names[call.get("id")] = (call.get("function") or {}).get("name")
            written = [str(message.get("content") or ""), *[text_block(call) for call in calls]]
            sent.append({"role": "assistant", "content": "\n".join(part for part in written if part)})
        elif message.get("role") == "tool":
            sent.append({"role": "user", "content": f"Result of {names.get(message.get('tool_call_id')) or 'the tool'}:"
                                                    f"\n{message.get('content') or ''}"})
        else:
            sent.append(message)
    return sent


def entry_call(entry, definitions: list[dict], number: int) -> tuple[dict | None, str]:
    if not isinstance(entry, dict) or "name" not in entry:
        return None, 'the block should hold {"name": ..., "arguments": {...}}'
    name = matched_name(entry["name"], tool_names(definitions))
    if name is None:
        return None, f"there is no tool called {entry['name']}. {unknown_tool_help(definitions)}"
    try:
        arguments = loose_json(entry.get("arguments", entry.get("parameters", {})) or {})
    except ValueError as error:
        return None, f"the arguments for {name} were not valid JSON ({error})"
    arguments = repaired_keys(arguments, properties_of(definition_named(name, definitions)))
    return {"id": TEXT_CALL_ID.format(number), "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}, ""


def block_entries(body: str) -> list:
    value = loose_value(body)
    return value if isinstance(value, list) else [value]


def is_plain_call(entry, known: list[str]) -> bool:
    return isinstance(entry, dict) and entry.get("name") in known and ("arguments" in entry or "parameters" in entry)


def decoded_end(text: str, start: int) -> int | None:
    begun = start
    while begun < len(text) and text[begun].isspace():
        begun += 1
    if begun >= len(text) or text[begun] not in "[{":
        return None
    try:
        return json.JSONDecoder().raw_decode(text, begun)[1]
    except ValueError:
        return None


def closing_after(text: str, position: int) -> int | None:
    rest = text[position:]
    stripped = rest.lstrip()
    if stripped.startswith(CLOSING):
        return position + len(rest) - len(stripped) + len(CLOSING)
    return None


def next_block(content: str, position: int) -> tuple[str, str, int] | None:
    opening = OPENING.search(content, position)
    if opening is None:
        return None
    start = opening.end()
    json_end = decoded_end(content, start)
    closed = closing_after(content, json_end) if json_end is not None else None
    if closed is not None:
        return opening.group("tag"), content[start:json_end], closed
    found = content.find(CLOSING, start)
    stop = found if found >= 0 else len(content)
    return opening.group("tag"), content[start:stop], min(stop + len(CLOSING), len(content))


def text_blocks(content: str) -> list[tuple[str, str]]:
    blocks, position = [], 0
    while position < len(content):
        found = next_block(content, position)
        if found is None:
            break
        tag, body, position = found
        blocks.append((tag, body))
    return blocks


def could_open_a_tool_block(tail: str) -> bool:
    if len(tail) < len(CLOSING):
        return CLOSING.startswith(tail)
    if not tail.startswith(CLOSING):
        return False
    return TOOL_TAG.startswith(tail[len(CLOSING):].lstrip(" \t").lower())


class TextCallHider:
    def __init__(self, show):
        self.show = show
        self.held = ""
        self.hiding = False

    def write(self, text: str) -> None:
        if self.hiding:
            return
        self.held += text
        opening = TOOL_OPENING.search(self.held)
        if opening:
            self.hiding = True
            visible, self.held = self.held[:opening.start()], ""
        else:
            start = next((place for place in range(max(0, len(self.held) - MAX_HELD_OPENING), len(self.held))
                          if could_open_a_tool_block(self.held[place:])), len(self.held))
            visible, self.held = self.held[:start], self.held[start:]
        if visible:
            self.show(visible)

    def finish(self) -> None:
        if self.held and not self.hiding:
            opening = TOOL_OPENING_AT_END.search(self.held)
            self.show(self.held[:opening.start()] if opening else self.held)
        self.held = ""


def text_calls(content: str, definitions: list[dict]) -> tuple[list[dict], list[str]]:
    calls, problems, known = [], [], tool_names(definitions)
    for tag, body in text_blocks(content or ""):
        tagged = tag.lower() == TOOL_TAG
        try:
            entries = block_entries(body)
        except ValueError as error:
            if tagged:
                problems.append(f"it was not valid JSON ({error})")
            continue
        if not tagged and not all(is_plain_call(entry, known) for entry in entries):
            continue
        for entry in entries:
            call, problem = entry_call(entry, definitions, len(calls) + 1)
            if call:
                calls.append(call)
            else:
                problems.append(problem)
    return calls, problems


def failure_text(result: str) -> str:
    first = result.strip().splitlines()[0] if result.strip() else result
    return first if len(first) <= FAILURE_CHARS else first[:FAILURE_CHARS] + "..."


def not_finished_note(failed: list[tuple[str, str]]) -> str:
    name, result = failed[-1]
    return NOT_FINISHED.format(failure=f"{name}: {failure_text(result)}")
