from dataclasses import dataclass

TAG_JOIN = " · "
KIBI = 1024
THOUSAND = 1000
DESCRIPTION_PARTS = {"all tools": ("tools", True), "chat only, no tools": ("tools", False),
                     "sees images": ("vision", True), "thinks when needed": ("thinking", True)}
FLAG_NAMES = ("tools", "vision", "audio", "thinking")
WINDOW_FIELDS = ("context_tokens", "context_length")
ENGINE_ORIGINS = ("request", "setting", "model", "auto", "default")
MOST_WINDOW_TOKENS = 2_097_152


@dataclass(frozen=True)
class ModelFacts:
    label: str = ""
    tools: bool | None = None
    vision: bool | None = None
    audio: bool | None = None
    thinking: bool | None = None
    context_tokens: int | None = None

    def tags(self) -> list[str]:
        found = ["vision" if self.vision else "", "audio" if self.audio else ""]
        found.append("tools" if self.tools else "no tools" if self.tools is False else "")
        found.append("thinking" if self.thinking else "")
        found.append(window_tag(self.context_tokens))
        return [tag for tag in found if tag]

    def tag_text(self) -> str:
        return TAG_JOIN.join(self.tags())


def window_tag(tokens: int | None) -> str:
    if not tokens:
        return ""
    if tokens % THOUSAND == 0:
        return f"{tokens // THOUSAND}K"
    return f"{tokens // KIBI}K" if tokens % KIBI == 0 else f"{tokens // THOUSAND}K"


def is_token_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= MOST_WINDOW_TOKENS


def flags_from_description(description: str) -> dict:
    parts = [part.strip() for part in description.split(TAG_JOIN.strip())]
    return dict(DESCRIPTION_PARTS[part] for part in parts if part in DESCRIPTION_PARTS)


def flags_of(entry: dict) -> dict:
    stated = {name: entry[name] for name in FLAG_NAMES if isinstance(entry.get(name), bool)}
    return {**flags_from_description(str(entry.get("description") or "")), **stated}


def engine_origin_of(entry: dict) -> str:
    origin = entry.get("context_origin")
    return origin if origin in ENGINE_ORIGINS and is_token_count(entry.get("context_length")) else ""


def engine_window(entry: dict) -> int | None:
    if not engine_origin_of(entry):
        return None
    brain_window = entry.get("context_tokens")
    return min(entry["context_length"], brain_window) if is_token_count(brain_window) else entry["context_length"]


def engine_window_is_the_limit(entry: dict) -> bool:
    return bool(engine_origin_of(entry)) and engine_window(entry) == entry["context_length"]


def window_of(entry: dict) -> int | None:
    return engine_window(entry) or next((entry[name] for name in WINDOW_FIELDS if is_token_count(entry.get(name))), None)


def facts_of(entry: dict, label: str = "") -> ModelFacts:
    return ModelFacts(label=label, context_tokens=window_of(entry), **flags_of(entry))


def without_capability_words(about: str) -> str:
    parts = [part.strip() for part in about.split(TAG_JOIN)]
    return TAG_JOIN.join(part for part in parts if part and part not in DESCRIPTION_PARTS)
