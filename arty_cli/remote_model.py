import re
from dataclasses import dataclass, field, replace

from arty_cli import capabilities

MAX_OUTPUT_TOKENS = 64_000
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
THINKING_ON, THINKING_OFF = "on", "off"
THINKING_CHOICES = (THINKING_ON, THINKING_OFF) + EFFORT_LEVELS
TEXT_TOOL_FORMAT = "text"
TOOL_FORMAT_CHOICES = (TEXT_TOOL_FORMAT,)
WINDOW_FIELDS = ("context_length", "context_window", "max_context_length", "max_model_len", "max_context_tokens",
                 "context_size", "n_ctx")
NESTED_FACTS = "meta"
RUNTIME_WINDOW, TRAINING_LENGTH = "n_ctx", "n_ctx_train"
OUTPUT_FIELDS = ("max_completion_tokens", "max_output_tokens", "max_tokens")
FLAG_WORDS = {"vision": ("vision", "image", "images"), "tools": ("tools", "tool_use", "function_calling"),
              "thinking": ("thinking", "reasoning")}
EFFORT_FIELD, THINKING_FIELD, CACHE_FIELD, EAGER_FIELD = "effort", "thinking", "cache_control", "eager_input_streaming"
SWITCH_FIELD, TEMPERATURE_FIELD = "chat_template_kwargs", "temperature"
TOOLS_FIELD, VISION_FIELD = "tools", "vision"
REJECTED_FIELD_WORDS = {EFFORT_FIELD: ("reasoning_effort", "output_config", "effort"),
                        THINKING_FIELD: ("thinking", "reasoning"),
                        SWITCH_FIELD: ("chat_template_kwargs",), TEMPERATURE_FIELD: ("temperature",),
                        CACHE_FIELD: ("cache_control",), EAGER_FIELD: ("eager_input_streaming",),
                        TOOLS_FIELD: ("tools", "tool_choice", "function"),
                        VISION_FIELD: ("image", "vision", "multimodal")}
REFUSAL_WORDING = re.compile(r"unknown|unrecogni[sz]ed|unsupported|not supported|does not support|doesn't support|"
                             r"invalid|extra|unexpected|not allowed|not permitted|forbidden", re.I)
MIN_OUTPUT_TOKENS = 256
CONTEXT_WORDING = re.compile(r"context|prompt is too long|input is too long|too many tokens", re.I)
OUTPUT_WORDING = re.compile(r"max_tokens|max_completion_tokens|output tokens", re.I)
WINDOW_IN_ERROR = re.compile(r"(?:maximum|max)\D{0,40}?(\d[\d,]{3,})\s*tokens|>\s*(\d[\d,]{3,})", re.I)
OUTPUT_IN_ERROR = re.compile(r">\s*(\d[\d,]*)|(?:at most|up to|limited to|maximum(?: of)?(?: is)?)\s*(\d[\d,]*)", re.I)
MESSAGE_PATH = re.compile(r"messages\[\d+\][\w.\[\]]*", re.I)
DOTTED_MESSAGE_PATH = re.compile(r"messages\.\d+\.", re.I)
DOTTED_TOOL_PATH = re.compile(r"^\s*(?:body\.)?tools\.\d+[.:]", re.I)
TUPLE_TOOL_PATH = re.compile(r"\(\s*(?:['\"]body['\"]\s*,\s*)?['\"]tools['\"]\s*,\s*\d+[^)]*\)", re.I)
LOCATION_TUPLE = re.compile(r"\(\s*((?:['\"]\w+['\"]|\d+)(?:\s*,\s*(?:['\"]\w+['\"]|\d+))*)\s*,?\s*\)")
ENTRY_MESSAGE = re.compile(r"['\"]msg['\"]\s*:\s*(['\"])(.*?)\1")
REQUEST_BODY = "body"
MESSAGES_PART = "messages"
TOOL_FIELDS = (EAGER_FIELD, CACHE_FIELD)
NO_IMAGE_NOTE = "(an image was here; this model cannot see images)"
ORIGIN_SERVER, ORIGIN_SETTINGS, ORIGIN_LEARNED = "server", "model-settings", "learned"
ORIGIN_PROJECT = "project-settings"


@dataclass(frozen=True)
class RemoteModel:
    max_input_tokens: int | None = None
    max_tokens: int | None = None
    thinking: bool | None = None
    effort_levels: tuple[str, ...] = ()
    vision: bool | None = None
    tools: bool | None = None
    rejected: frozenset[str] = field(default_factory=frozenset)
    effort_override: str = ""
    output_override: int | None = None
    temperature: float | None = None
    context_origin: str = ORIGIN_SERVER

    def output_tokens(self) -> int | None:
        if self.output_override:
            return self.output_override
        return min(self.max_tokens, MAX_OUTPUT_TOKENS) if capabilities.is_token_count(self.max_tokens) else None

    def thinks(self) -> bool:
        return self.thinking is True and THINKING_FIELD not in self.rejected

    def effort_to_send(self, requested: str, when_unreported: bool = False) -> str | None:
        if EFFORT_FIELD in self.rejected or self.thinking is False:
            return None
        if self.effort_override:
            return self.effort_override
        is_listed = requested in self.effort_levels
        return requested if is_listed or (when_unreported and not self.effort_levels and requested in EFFORT_LEVELS) \
            else None

    def takes_thinking_switch(self) -> bool:
        return SWITCH_FIELD not in self.rejected

    def sends_temperature(self) -> bool:
        return self.temperature is not None and TEMPERATURE_FIELD not in self.rejected

    def takes_tools(self) -> bool:
        return self.tools is not False and TOOLS_FIELD not in self.rejected

    def sees_images(self) -> bool:
        return self.vision is not False and VISION_FIELD not in self.rejected

    def tags(self) -> list[str]:
        found = ["vision" if self.vision else "", "tools" if self.tools else "no tools" if self.tools is False else "",
                 "thinking" if self.thinking else "", capabilities.window_tag(self.max_input_tokens)]
        return [tag for tag in found if tag]

    def tag_text(self) -> str:
        return capabilities.TAG_JOIN.join(self.tags())


@dataclass(frozen=True)
class ModelOverride:
    model: str
    context_tokens: int | None = None
    output_tokens: int | None = None
    thinking: str = ""
    tool_format: str = ""
    temperature: float | None = None
    thinking_tokens: int | None = None
    code_mode: bool | None = None


PROFILE_FIELDS = ("context_tokens", "output_tokens", "thinking", "tool_format", "temperature", "thinking_tokens")


def merged_profile(model: str, entries: list[ModelOverride]) -> ModelOverride:
    chosen = {}
    for name in PROFILE_FIELDS:
        stated = [getattr(entry, name) for entry in entries if getattr(entry, name) not in (None, "")]
        if stated:
            chosen[name] = stated[0]
    return ModelOverride(model, **chosen)


@dataclass(frozen=True)
class Lessons:
    rejected: frozenset[str] = field(default_factory=frozenset)
    context_tokens: int | None = None
    output_tokens: int | None = None

    def needs_a_new_request(self, earlier: "Lessons") -> bool:
        return self.rejected != earlier.rejected or sent_output(self.output_tokens) != sent_output(earlier.output_tokens)


def sent_output(learned: int | None) -> int | None:
    return min(learned, MAX_OUTPUT_TOKENS) if learned else None


def text_only(messages: list[dict]) -> list[dict]:
    return [{**message, "content": [{"type": "text", "text": NO_IMAGE_NOTE} if is_image(part) else part
                                    for part in message["content"]]} if isinstance(message.get("content"), list)
            else message for message in messages]


def is_image(part) -> bool:
    return isinstance(part, dict) and part.get("type") == "image_url"


def supported(found) -> bool:
    return getattr(found, "supported", False) is True


def from_messages_info(info) -> RemoteModel:
    capabilities_found = getattr(info, "capabilities", None)
    thinking = getattr(capabilities_found, "thinking", None)
    effort = getattr(capabilities_found, "effort", None)
    adaptive = supported(getattr(getattr(thinking, "types", None), "adaptive", None))
    levels = tuple(level for level in EFFORT_LEVELS if supported(effort) and supported(getattr(effort, level, None)))
    sized = getattr(info, "max_input_tokens", None)
    vision = getattr(capabilities_found, "image_input", None)
    return RemoteModel(sized if capabilities.is_token_count(sized) else None, getattr(info, "max_tokens", None),
                       adaptive if thinking is not None else None, levels,
                       supported(vision) if vision is not None else None)


def words_in(entry: dict, name: str) -> set[str]:
    found = entry.get(name)
    if isinstance(found, list):
        return {str(word) for word in found}
    return set(found) if isinstance(found, dict) else set()


def stated_flag(entry: dict, flag: str) -> bool | None:
    words = FLAG_WORDS[flag]
    stated = [entry[word] for word in words if isinstance(entry.get(word), bool)]
    if stated:
        return stated[0]
    listed = words_in(entry, "capabilities") | words_in(entry, "supported_parameters")
    if flag == "vision":
        listed |= {"vision"} & words_in(entry, "input_modalities") | {"image"} & words_in(entry, "input_modalities")
    if listed & set(words):
        return True
    return False if listed and flag == "tools" and "completion" in listed else None


def first_count(entry: dict, names: tuple[str, ...]) -> int | None:
    found = [entry[name] for name in names if capabilities.is_token_count(entry.get(name))]
    return found[0] if found else None


def with_nested_facts(entry: dict) -> dict:
    nested = entry.get(NESTED_FACTS)
    return {**nested, **entry} if isinstance(nested, dict) else entry


def reported_window(entry: dict) -> int | None:
    nested = entry.get(NESTED_FACTS)
    runtime = first_count(nested if isinstance(nested, dict) else {}, (RUNTIME_WINDOW,))
    window = runtime or first_count(entry, WINDOW_FIELDS)
    ceiling = first_count(with_nested_facts(entry), (TRAINING_LENGTH,))
    return min(window, ceiling) if window and ceiling else window


def from_openai_entry(entry: dict) -> RemoteModel:
    window = reported_window(entry)
    entry = with_nested_facts(entry)
    flags = capabilities.flags_of(entry)
    return RemoteModel(window, first_count(entry, OUTPUT_FIELDS),
                       stated_flag(entry, "thinking") if "thinking" not in flags else flags["thinking"],
                       tuple(level for level in entry.get("reasoning_efforts") or () if level in EFFORT_LEVELS)
                       if isinstance(entry.get("reasoning_efforts"), list) else (),
                       stated_flag(entry, "vision") if "vision" not in flags else flags["vision"],
                       stated_flag(entry, "tools") if "tools" not in flags else flags["tools"])


def field_position(detail: str, word: str) -> int:
    found = list(re.finditer(rf"(?:^|[:'\"`.]\s*){re.escape(word)}(?=\s*(?::|['\"`.,]|$))", detail, re.I))
    return found[-1].start() if found else -1


def names_a_tool(detail: str) -> bool:
    return bool(DOTTED_TOOL_PATH.match(detail) or TUPLE_TOOL_PATH.search(detail))


def refused_field(detail: str) -> str:
    if not REFUSAL_WORDING.search(detail) or DOTTED_MESSAGE_PATH.search(detail):
        return ""
    if names_a_tool(detail):
        return min(per_tool_fields(detail), default="")
    shown = MESSAGE_PATH.sub("", detail).strip()
    positions = {name: max(field_position(shown, word) for word in words)
                 for name, words in REJECTED_FIELD_WORDS.items()}
    named = {name: position for name, position in positions.items() if position >= 0}
    return max(named, key=named.get) if named else ""


def per_tool_fields(detail: str) -> set[str]:
    tupled = [re.findall(r"['\"](\w+)['\"]", found.group())[-1] for found in TUPLE_TOOL_PATH.finditer(detail)]
    dotted = [detail.split(":")[0].strip().rsplit(".", 1)[-1]] if DOTTED_TOOL_PATH.match(detail) else []
    return {name for name in TOOL_FIELDS for last in (*tupled, *dotted) if name == last.lower()}


def field_named(word: str) -> str:
    return next((name for name, words in REJECTED_FIELD_WORDS.items() if word.lower() in words), "")


def entry_refuses(entry_text: str) -> bool:
    stated = ENTRY_MESSAGE.search(entry_text)
    return bool(REFUSAL_WORDING.search(stated.group(2) if stated else entry_text))


def request_level_fields(detail: str) -> set[str]:
    found = set()
    locations = list(LOCATION_TUPLE.finditer(detail))
    for index, location in enumerate(locations):
        parts = [part.strip("'\" ") for part in location.group(1).split(",")]
        parts = parts[1:] if parts[0].lower() == REQUEST_BODY else parts
        entry_end = locations[index + 1].start() if index + 1 < len(locations) else len(detail)
        if (parts and parts[0].lower() != MESSAGES_PART and not any(part.isdigit() for part in parts)
                and entry_refuses(detail[location.end():entry_end])):
            found.add(field_named(parts[-1]))
    return found - {""}


def refused_fields(detail: str) -> set[str]:
    if not names_a_tool(detail):
        return {refused_field(detail)} - {""}
    if not REFUSAL_WORDING.search(detail) or DOTTED_MESSAGE_PATH.search(detail):
        return set()
    return per_tool_fields(detail) | request_level_fields(detail)


def count_in(found: re.Match | None) -> int | None:
    stated = next((group for group in found.groups() if group), None) if found else None
    counted = int(stated.replace(",", "")) if stated else None
    return counted if capabilities.is_token_count(counted) else None


def window_in_error(detail: str) -> int | None:
    return count_in(WINDOW_IN_ERROR.search(detail)) if CONTEXT_WORDING.search(detail) else None


def output_cap_in_error(detail: str) -> int | None:
    cap = count_in(OUTPUT_IN_ERROR.search(detail)) if OUTPUT_WORDING.search(detail) else None
    return cap if cap and cap >= MIN_OUTPUT_TOKENS else None


def learned_from(detail: str, lessons: Lessons) -> Lessons:
    cap, window, refused = output_cap_in_error(detail), window_in_error(detail), refused_fields(detail)
    if window:
        return replace(lessons, context_tokens=window)
    if cap:
        return replace(lessons, output_tokens=cap)
    return replace(lessons, rejected=lessons.rejected | refused) if refused else lessons


def override_applied(model: RemoteModel, override: ModelOverride | None) -> RemoteModel:
    if override is None:
        return model
    changes = {}
    if override.context_tokens:
        changes.update(max_input_tokens=override.context_tokens, context_origin=ORIGIN_SETTINGS)
    if override.output_tokens:
        changes["output_override"] = override.output_tokens
    if override.temperature is not None:
        changes["temperature"] = override.temperature
    if override.thinking == THINKING_OFF:
        changes.update(thinking=False, effort_override="")
    elif override.thinking == THINKING_ON:
        changes["thinking"] = True
    elif override.thinking in EFFORT_LEVELS:
        changes.update(thinking=True, effort_override=override.thinking)
    return replace(model, **changes)


def combined(detected: RemoteModel, lessons: Lessons | None, override: ModelOverride | None) -> RemoteModel:
    learned = lessons or Lessons()
    model = replace(detected, rejected=detected.rejected | learned.rejected)
    if learned.context_tokens:
        model = replace(model, max_input_tokens=learned.context_tokens, context_origin=ORIGIN_LEARNED)
    if learned.output_tokens:
        model = replace(model, max_tokens=learned.output_tokens)
    return override_applied(model, override)
