import threading
import time
from dataclasses import dataclass

from arty_cli import brain, capabilities, view

STALE_SECONDS = 60
WAIT_POLL_SECONDS = 0.02
CURRENT_MARK = "●"
CURRENT_WORD = "current"
OUTSIDE_LEAD = brain.OUTSIDE_PREFIX
NO_MODELS = "Arty's brain listed no models. /model <name> still switches to one by name."


@dataclass(frozen=True)
class Choice:
    model: str
    about: str
    facts: capabilities.ModelFacts | None = None
    unreachable: bool = False

    def tag_text(self) -> str:
        return self.facts.tag_text() if self.facts else ""


class Choices:
    def __init__(self, listed: list[Choice]):
        self.listed = [choice for choice in listed if not choice.unreachable]
        self.unreachable = [choice for choice in listed if choice.unreachable]

    def pick(self, number: str) -> Choice | None:
        if not number.isdigit() or not 1 <= int(number) <= len(self.listed):
            return None
        return self.listed[int(number) - 1]

    def lines(self, model: str) -> list[str]:
        shown, width = [], len(str(len(self.listed)))
        for number, choice in enumerate(self.listed, 1):
            mark = "●" if choice.model == model else " "
            about = f"  {shown_about(choice)}" if shown_about(choice) and choice.about != choice.model else ""
            shown.append(f"{mark} {number:>{width}}. {choice.model}{about}{tagged(choice)}")
        return shown + [f"  {unreachable_text(choice)}" for choice in self.unreachable]


def listed_for(client, current_model: str = "") -> list[Choice]:
    listed = client.available_models()
    known = getattr(client, "listed_model_facts", lambda: {})()
    cleaned = [Choice(one_line(model), one_line(about), known.get(model)) for model, about in listed]
    found = [choice for choice in cleaned if choice.model]
    down = [Choice(one_line(f"{OUTSIDE_LEAD}{name}"), one_line(reason), unreachable=True)
            for name, reason in getattr(client, "unreachable_servers", dict)().items()]
    if not found and not down:
        raise brain.BrainError(NO_MODELS)
    if found and current_model and all(choice.model != current_model for choice in found):
        found.insert(0, Choice(current_model, "current"))
    return found + down


def unreachable_text(choice: Choice) -> str:
    return f"{choice.model}: unreachable ({choice.about})"


def unreachable_note(listed: Choices) -> str:
    return "; ".join(unreachable_text(choice) for choice in listed.unreachable)


def one_line(text) -> str:
    return " ".join(view.readable(str(text)).split())


def shown_about(choice: Choice) -> str:
    if choice.facts and choice.facts.tags():
        return capabilities.without_capability_words(choice.about)
    return choice.about


def tagged(choice: Choice) -> str:
    return f"  [{choice.tag_text()}]" if choice.tag_text() else ""


def described(choice: Choice) -> str:
    about = shown_about(choice)
    return about if about not in (choice.model, CURRENT_WORD) else ""


def picker_text(choice: Choice, current: str) -> str:
    marked = f"({CURRENT_WORD})" if choice.model == current else ""
    return "  ".join(part for part in (choice.model, described(choice), tagged(choice).strip(), marked) if part)


def menu_meanings(listed: Choices, current: str) -> dict[str, str]:
    meanings = {}
    for choice in listed.listed:
        about = ", ".join(part for part in (described(choice), choice.tag_text()) if part)
        if choice.model == current:
            about = ", ".join(part for part in (f"{CURRENT_MARK} {CURRENT_WORD}", about) if part)
        meanings[choice.model] = about
    return meanings


class Listing:
    def __init__(self, fetch, clock=time.monotonic):
        self.fetch = fetch
        self.clock = clock
        self.choices: Choices | None = None
        self.failure: Exception | None = None
        self.loaded_at: float | None = None
        self.attempted_at: float | None = None
        self.loading = threading.Lock()
        self.refreshing = False
        self.listeners = []

    def when_loaded(self, listener) -> None:
        self.listeners.append(listener)

    def is_current(self, moment: float | None) -> bool:
        return moment is not None and self.clock() - moment < STALE_SECONDS

    def fresh(self) -> Choices | None:
        return self.choices if self.is_current(self.loaded_at) else None

    def load(self) -> Choices:
        with self.loading:
            loaded = self.fresh()
            if loaded is not None:
                return loaded
            self.attempted_at = self.clock()
            listed = Choices(self.fetch())
            self.choices, self.loaded_at, self.failure = listed, self.clock(), None
        for listener in list(self.listeners):
            listener()
        return listed

    def available(self) -> Choices | None:
        if not self.is_current(self.attempted_at) and not self.refreshing:
            self.refreshing = True
            threading.Thread(target=self.refresh, daemon=True).start()
        return self.choices

    def wait(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while self.refreshing and self.choices is None and time.monotonic() < deadline:
            time.sleep(WAIT_POLL_SECONDS)

    def refresh(self) -> None:
        try:
            self.load()
        except Exception as error:
            self.failure = error
        finally:
            self.refreshing = False
