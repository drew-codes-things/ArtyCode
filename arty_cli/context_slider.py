import os
import re
from dataclasses import dataclass, replace

from arty_cli import context, settings as settings_module

MIN_TOKENS = 4_096
FALLBACK_CEILING_TOKENS = 131_072
LARGEST_ACCEPTED_TOKENS = 4_194_304
STEP_FACTORS = (1, 1.5)
PAGE_STEPS = 4
BAR_CELLS = 40
AUTO_LABEL = "Auto"
SETTING_NAME = "context_tokens"
KILO = 1024
HINT = "left/right or h/l move, PageUp/PageDown jump, Home is Auto, End is the most, Enter saves, Esc cancels"
SETTINGS_ORIGIN = "set by you with /context"
ENVIRONMENT_WINS = f" {settings_module.ENVIRONMENT_NAMES[SETTING_NAME]} is set, so it wins next time."
CAPPED_NOTE = "{asked:,} is more than the {reported:,} tokens the model reports, so the window is set to {reported:,}."
PLAIN_DIGITS = re.compile(r"[0-9]+")
MAX_SIZE_DIGITS = 8


class SliderError(Exception):
    pass


def stops_between(smallest: int, largest: int, extra: tuple[int, ...] = ()) -> list[int]:
    found = {int(smallest * factor * 2 ** power) for power in range(32) for factor in STEP_FACTORS}
    wanted = {size for size in found if smallest <= size <= largest}
    return sorted(wanted | {largest} | set(extra))


@dataclass
class Slider:
    sizes: list[int]
    index: int
    automatic: int | None
    automatic_origin: str
    current: int | None

    @property
    def value(self) -> int | None:
        return None if self.index == 0 else self.sizes[self.index - 1]

    @property
    def positions(self) -> int:
        return len(self.sizes) + 1

    def move(self, step: int) -> None:
        self.index = max(0, min(self.positions - 1, self.index + step))

    def jump(self, to_auto: bool) -> None:
        self.index = 0 if to_auto else self.positions - 1

    def value_text(self) -> str:
        return AUTO_LABEL if self.value is None else f"{self.value:,} tokens"

    def automatic_text(self) -> str:
        if self.automatic is None:
            return f"Auto: no size reported, {context.DEFAULT_WINDOW_TOKENS:,} tokens assumed ({self.automatic_origin})"
        return f"Auto: {self.automatic:,} tokens ({self.automatic_origin})"

    def current_text(self) -> str:
        if self.current is None:
            return "Now: automatic"
        return f"Now: {self.current:,} tokens ({SETTINGS_ORIGIN})"

    def bar(self, cells: int = BAR_CELLS) -> str:
        last = self.positions - 1
        spot = 0 if last == 0 else round(self.index * (cells - 1) / last)
        return "".join("●" if cell == spot else "─" for cell in range(cells))

    def lines(self, cells: int = BAR_CELLS) -> list[str]:
        return [f"{AUTO_LABEL} {self.bar(cells)} {self.sizes[-1]:,}",
                f"Window: {self.value_text()}", self.current_text(), self.automatic_text(), HINT]


def automatic_window(client) -> int | None:
    asking = getattr(client, "reported_size", None)
    if not callable(asking):
        return context.reported_number(client, "context_tokens")
    found = asking(SETTING_NAME)
    return found if isinstance(found, int) and not isinstance(found, bool) and found > 0 else None


def automatic_origin(client) -> str:
    engine_origin = getattr(client, "engine_context_origin", None)
    engine = engine_origin() if callable(engine_origin) else ""
    if engine and f"engine-{engine}" in context.ORIGIN_WORDS:
        return context.ORIGIN_WORDS[f"engine-{engine}"]
    if automatic_window(client):
        return context.ORIGIN_WORDS[context.REPORTED_ORIGIN]
    return context.GUESSED_ORIGIN


def chosen_window(client) -> int | None:
    held = getattr(client, "settings", None)
    if held is None:
        return None
    try:
        return settings_module.positive_number(held, SETTING_NAME)
    except settings_module.SettingsError:
        return None


def takes_a_chosen_window(client) -> bool:
    return getattr(client, "settings", None) is not None


def largest_size(automatic: int | None, current: int | None) -> int:
    if automatic:
        return automatic
    return max(FALLBACK_CEILING_TOKENS, current or 0)


def slider_for(client) -> Slider:
    automatic, current = automatic_window(client), chosen_window(client)
    largest = largest_size(automatic, current)
    starting = min(current, largest) if current else None
    sizes = stops_between(MIN_TOKENS, largest, (starting,) if starting else ())
    index = 0 if starting is None else sizes.index(starting) + 1
    return Slider(sizes, index, automatic, automatic_origin(client), current)


def parse_size(text: str) -> int:
    word = text.strip().lower().replace(",", "").replace("_", "")
    multiplier = KILO if word.endswith("k") else 1
    digits = word.removesuffix("k")
    if not PLAIN_DIGITS.fullmatch(digits):
        raise SliderError(f"{text!r} is not a number of tokens. Try /context 16384, /context 16k or /context auto.")
    if len(digits) > MAX_SIZE_DIGITS:
        raise SliderError(f"A context window has to be between {MIN_TOKENS:,} and {LARGEST_ACCEPTED_TOKENS:,} "
                          f"tokens, not a number with {len(digits):,} digits.")
    size = int(digits) * multiplier
    if not MIN_TOKENS <= size <= LARGEST_ACCEPTED_TOKENS:
        raise SliderError(f"A context window has to be between {MIN_TOKENS:,} and {LARGEST_ACCEPTED_TOKENS:,} "
                          f"tokens, not {size:,}.")
    return size


def within_reported(client, size: int) -> tuple[int, str]:
    reported = automatic_window(client)
    if reported is None or size <= reported:
        return size, ""
    return reported, CAPPED_NOTE.format(asked=size, reported=reported)


def apply_window(client, size: int | None) -> str:
    if not takes_a_chosen_window(client):
        raise SliderError("This connection takes no manual context window.")
    settings_module.remember(**{SETTING_NAME: "" if size is None else str(size)})
    client.settings = replace(client.settings, **{SETTING_NAME: "" if size is None else str(size)})
    saying = (f"Context window back to automatic: {context.window_tokens(client):,} tokens "
              f"({context.window_origin(client)})." if size is None else
              f"Context window set to {size:,} tokens ({SETTINGS_ORIGIN}), saved for next time.")
    return saying + ENVIRONMENT_WINS if settings_module.ENVIRONMENT_NAMES[SETTING_NAME] in os.environ else saying
