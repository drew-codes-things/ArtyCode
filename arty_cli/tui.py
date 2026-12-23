import asyncio
import bisect
import codecs
import contextlib
import contextvars
import hashlib
import os
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from prompt_toolkit.application import Application, run_in_terminal
from prompt_toolkit.application.current import set_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import Completer, Completion, ThreadedCompleter
from prompt_toolkit.filters import Condition, is_searching
from prompt_toolkit.data_structures import Point
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.history import FileHistory, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout.containers import ConditionalContainer, HSplit, VSplit, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl, UIContent, UIControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.layout.processors import Processor, Transformation
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import SearchToolbar

from arty_cli import agent, at_once, context, context_slider, conversation, docked, input_queue, look, own_files, permissions, prompt_line, remote, suggest, tools, view, wake, waiting, wrap

HISTORY_FOLDER = "history"
PROJECT_KEY_CHARS = 16
PRIVATE_FILE_MODE = 0o600
PIECES = re.compile(r"(\n|\x08|\r|\033\[K)")
IGNORED_PIECES = ("\r", wrap.CLEAR_TO_LINE_END)
MENTION = re.compile(r"(?:^|\s)@(\S*)$")
MOST_PATHS = 50
MODEL_WAIT_SECONDS = 5.0
MENU_ROWS = 8
CHOICE_ROWS = 10
CHOICE_FRAME_ROWS = 10
BROWSER_ROWS = 18
MAX_EXPANDED_ROWS = 5000
MAX_ROW_CHARS = 2000
TAB_COLUMNS = 4
COLLAPSED_MARK, EXPANDED_MARK = "▸", "▾"
STEPS_TITLE = " Steps "
CONTEXT_TITLE = " Context window "
NO_OUTPUT = "(no output)"
OUTPUT_INDENT = "      "
BROWSER_HINT = "  ↑↓ or j k to move · enter to expand or collapse · pgup pgdn to scroll · esc or q to go back"
SHORT_BROWSER_HINT = "  ↑↓ · enter · pgup pgdn · esc"
LEAST_CHOICE_ROWS = 3
REFRESH_SECONDS = 0.15
POLL_SECONDS = 0.2
START_SECONDS = 5.0
WHEEL_ROWS = 3
PAGE_OVERLAP_ROWS = 2
TAB_STOP = 8
MAX_KEPT_ENTRIES = 10_000
ZERO_WIDTH_ESCAPE = "[ZeroWidthEscape]"
SCROLLED_HINT = "  ↓ {} more lines below · pgdn or the mouse wheel to scroll down"
JOIN_SECONDS = 2.0
HUGGING_FACE_MODEL = re.compile(r"(?P<prefix>(?:arty/)?)hf\.co/[^/:]+/(?P<repo>[^/:]+):[^/]+")
GGUF_TAIL = re.compile(r"-gguf$", re.IGNORECASE)
QUIT_SECONDS = 2.0
KEY_PREFIX_SECONDS = 0.15
ESCAPE_SECONDS = 0.05
FRAMES_PER_SECOND = 8
REFUSAL_KEY = "n"
ANSWER_PAUSE_SECONDS = 0.5
LINE_CONTINUES = "\\"
QUEUED_LEAD = "  queued: "
SEND_HINT = "ctrl+x to send now"
SENDING_AFTER = "finishing {}, then sending"
WRITES_JOIN = " and "
SENDING_NOW = "sending now"
LEAST_QUEUED_CELLS = 40
WAITS_HINT = "runs after this request"
PANEL_HINT = "  ↑↓ or pgup pgdn to scroll · esc or q to go back · Arty works on"
SHORT_PANEL_HINT = "  ↑↓ · esc to go back"
MORE_BELOW = "↓ {} more below"
HELD_HINT = "  held after the stop · enter sends them · esc takes the last one back to edit"
POINTER = "❯"
QUIT_HINT = "  Press Ctrl-C again to quit"
CHOICE_HINT = "  ↑↓ or its letter to choose · enter to confirm · esc to refuse"
LINE_HINT = "  enter to answer · esc to skip"
SHORTCUTS_HINT = "  enter for every command (/help) · esc or ? to close"
PLACEHOLDER = "Ask Arty to fix, explain or build something"
SHORT_PLACEHOLDER = "Ask Arty anything"
SHORT_CHOICE_HINT = "  ↑↓ · enter to confirm · esc to refuse"
SEARCH_HINT = "  ↑↓ home end to move · type to filter · enter to switch · esc to cancel"
SHORT_SEARCH_HINT = "  ↑↓ · type to filter · enter · esc"
FILTER_LABEL = "Filter: "
NOTHING_MATCHES = "  nothing matches; backspace to widen the filter"
CANCEL_LETTER = "q"
READ_ONLY_SEARCH_KEYS = ("n", "N", "/", "?")
DRAFT_EDITING_KEYS = (("delete",), ("backspace",), ("c-h",), ("c-d",), ("c-w",), ("c-u",), ("c-k",), ("c-y",), ("c-t",),
                      ("c-_",), ("c-z",), ("c-q",), ("c-r",), ("c-s",))
DRAFT_HISTORY_KEYS = (("c-p",), ("c-n",), ("escape", "<"), ("escape", ">"), ("c-up",), ("c-down",))
SHORT_SHORTCUTS_HINT = "  enter for /help · esc to close"
CHOICE_HANG = 4
SHORTEST_LABEL = 16
BUSY_PLACEHOLDER = "Type to steer this job, or a /command to run after it"
SHORTCUTS_MARK = "?"
SHORTCUTS_LABEL = "? for shortcuts"
MODE_HINT = "(shift+tab to cycle)"
CONTEXT_LEFT = "{}% context left"
CONTEXT_USED = "{} / {}"
BRANCH_MARK = "⎇ "
FOOTER_GAP = "  "
JOIN = " · "
QUESTION_TITLE = " Arty asks "
TERMINAL_TITLE = " Terminal {number} · {state} · {command} "
TERMINAL_ROWS = 8
TERMINAL_HINT = "ctrl+t takes the keyboard, esc gives it back"
PANEL_PADDING = 1
PANEL_LEAST_ROWS = 4
ACCENT = "#e5383b"
MODE_STYLES = {permissions.DEFAULT: "class:dim", permissions.AUTO_EDIT: "class:accent", permissions.PLAN: "class:accent",
               permissions.AUTO: "class:warning", permissions.ALLOW_ALL: "class:warning"}
STYLE = Style.from_dict({"rule": "fg:ansibrightblack", "dim": "fg:ansibrightblack", "prompt": f"fg:{ACCENT} bold",
                         "question": "bold", "selected": "reverse", "meaning": "fg:ansibrightblack",
                         "accent": f"fg:{ACCENT}", "border": "fg:ansibrightblack", "panel-border": f"fg:{ACCENT}",
                         "placeholder": "fg:ansibrightblack italic", "spinner": f"fg:{ACCENT} bold",
                         "status-label": "bold", "key": "bold", "warning": "fg:ansiyellow bold"})


class InterfaceError(Exception):
    pass


class Scroll:
    def __init__(self, commit, changed=lambda: None):
        self.commit = commit
        self.changed = changed
        self.pending = ""
        self.last_line = None
        self.lock = threading.Lock()

    def isatty(self) -> bool:
        return True

    def write(self, text: str) -> int:
        with self.lock:
            for piece in PIECES.split(text):
                if piece == "\n":
                    self.commit(self.pending)
                    self.last_line = self.pending
                    self.pending = ""
                elif piece == "\b":
                    self.pending = self.pending[:-1]
                elif piece not in IGNORED_PIECES:
                    self.pending += piece
        self.changed()
        return len(text)

    def flush(self) -> None:
        pass

    def finish(self) -> None:
        if self.pending:
            self.write("\n")


def history_path(personal_folder: Path, project_root: Path) -> Path:
    key = hashlib.sha256(str(Path(project_root).resolve()).encode()).hexdigest()[:PROJECT_KEY_CHARS]
    path = Path(personal_folder) / HISTORY_FOLDER / f"{key}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, PRIVATE_FILE_MODE))
    return path


def is_inside(folder: Path, root: Path) -> bool:
    return folder == root or root in folder.parents


def project_paths(root: Path, partial: str) -> list[str]:
    inside, _slash, start = partial.rpartition("/")
    folder = (root / inside).resolve() if inside else root
    if not is_inside(folder, root) or own_files.is_locked(folder) or not folder.is_dir():
        return []
    found = []
    for entry in sorted(folder.iterdir(), key=lambda entry: entry.name):
        hidden = entry.name.startswith(".") and not start.startswith(".")
        if hidden or entry.name in tools.SKIPPED_FOLDERS or not entry.name.startswith(start):
            continue
        shown = f"{inside}/{entry.name}" if inside else entry.name
        found.append(shown + "/" if os.path.isdir(entry) else shown)
    return found[:MOST_PATHS]


class Suggestions(Completer):
    def __init__(self, host):
        self.host = host

    def models_listed(self) -> dict:
        listed = self.host.models()
        waits_for_models = getattr(self.host, "await_models", None)
        if listed or waits_for_models is None:
            return listed
        waits_for_models(MODEL_WAIT_SECONDS)
        return self.host.models()

    def get_completions(self, document, complete_event):
        typed = document.text_before_cursor
        if typed.startswith("/") and "\n" not in document.text:
            found, meanings, partial = suggest.suggestions(typed, self.host.commands, self.models_listed)
            lead = suggest.argument_lead(typed, partial)
            for name in found:
                yield Completion(lead + name, start_position=-len(partial), display=name,
                                 display_meta=meanings.get(name) or "")
            return
        mention = MENTION.search(typed)
        if mention is None:
            return
        for path in project_paths(Path(self.host.root), mention.group(1)):
            yield Completion(f"@{path}", start_position=-(len(mention.group(1)) + 1))


@dataclass
class Question:
    text: str
    choices: list
    opened_at: float = 0.0
    selected: int | None = None
    heeding: bool = False
    searchable: bool = False
    typed_filter: str = ""
    answer: str | None = None
    answered: threading.Event = field(default_factory=threading.Event)

    def keys(self) -> list[str]:
        return [key for key, _meaning in self.choices]

    def shown(self) -> list[int]:
        wanted = self.typed_filter.lower()
        listed = self.numbered(wanted)
        found = [index for index, (key, meaning) in enumerate(self.choices)
                 if wanted in f"{key} {meaning}".lower() or index == listed]
        return found

    def numbered(self, wanted: str) -> int | None:
        keys = self.keys()
        return keys.index(wanted) if wanted.isdigit() and wanted in keys else None

    def named(self, wanted: str) -> int | None:
        return next((index for index, (_key, meaning) in enumerate(self.choices)
                     if meaning.lower().split()[:1] == [wanted]), None)

    def refilter(self, typed_filter: str) -> None:
        self.typed_filter = typed_filter
        shown, wanted = self.shown(), typed_filter.lower()
        preferred = self.numbered(wanted)
        if preferred is None:
            preferred = self.named(wanted)
        if preferred in shown:
            self.selected = preferred
        elif self.selected not in shown:
            self.selected = shown[0] if shown else None

    def settle(self, answer: str) -> None:
        self.answer = answer
        self.answered.set()


@dataclass
class SliderState:
    slider: context_slider.Slider
    saved: bool = False
    answered: threading.Event = field(default_factory=threading.Event)

    def settle(self, saved: bool) -> None:
        self.saved = saved
        self.answered.set()


class StepEntry:
    def __init__(self, step):
        outcome, _failed = agent.outcome_line(step.name, step.result)
        self.step = step
        self.label = f"{view.concealed(step.label)}  {view.concealed(outcome)}".rstrip()
        self.rows = None

    def output_rows(self) -> list[str]:
        if self.rows is None:
            output, _failed = view.output_of(self.step.name, self.step.result)
            kept = [line[:MAX_ROW_CHARS] for line in output.splitlines()[:MAX_EXPANDED_ROWS]]
            shown = view.concealed("\n".join(kept)).splitlines()
            self.rows = [line.expandtabs(TAB_COLUMNS) for line in shown] or [NO_OUTPUT]
        return self.rows


class TextPanel:
    hints = (PANEL_HINT, SHORT_PANEL_HINT)

    def __init__(self, title: str, lines: list[str], width):
        self.title = f" {title} "
        self.lines = [line[:MAX_ROW_CHARS].expandtabs(TAB_COLUMNS) for line in lines[:MAX_EXPANDED_ROWS]] or [NO_OUTPUT]
        self.width = width
        self.wrapped = {}
        self.top = 0

    def rows(self) -> list[str]:
        width = self.width()
        if width not in self.wrapped:
            self.wrapped = {width: [row for line in self.lines for row in wrap.wrapped_line(line, width)]}
        return self.wrapped[width]

    def move(self, step: int) -> None:
        self.top += step

    def jump(self, first: bool) -> None:
        self.top = 0 if first else len(self.rows())

    def toggle(self) -> None:
        return

    def scroll(self, direction: int, rows: int) -> None:
        self.top += direction * max(rows - 1, 1)

    def window(self, rows: int) -> list[tuple[str, int]]:
        everything = self.rows()
        self.top = min(max(self.top, 0), max(len(everything) - rows, 0))
        shown = [(row, self.top + place) for place, row in enumerate(everything[self.top:self.top + rows])]
        below = len(everything) - self.top - len(shown)
        return [*shown[:-1], (MORE_BELOW.format(below + 1), shown[-1][1])] if below else shown


class StepBrowser:
    title = STEPS_TITLE
    hints = (BROWSER_HINT, SHORT_BROWSER_HINT)

    def __init__(self, source, selected: int | None = None):
        self.source = source
        self.entries: dict[int, StepEntry] = {}
        self.opened_ids: set[int] = set()
        self.picked_id: int | None = None
        self.top = 0
        self.follow = True
        if selected is not None:
            self.selected = selected

    @property
    def steps(self) -> list:
        return self.source() if callable(self.source) else self.source

    @property
    def selected(self) -> int:
        steps = self.steps
        for index, step in enumerate(steps):
            if id(step) == self.picked_id:
                return index
        return max(len(steps) - 1, 0)

    @selected.setter
    def selected(self, index: int) -> None:
        steps = self.steps
        self.picked_id = id(steps[min(max(index, 0), len(steps) - 1)]) if steps else None

    @property
    def opened(self) -> set[int]:
        return {index for index, step in enumerate(self.steps) if id(step) in self.opened_ids}

    @opened.setter
    def opened(self, indexes: set[int]) -> None:
        steps = self.steps
        self.opened_ids = {id(steps[index]) for index in indexes if 0 <= index < len(steps)}

    def entry(self, step) -> StepEntry:
        found = self.entries.get(id(step))
        if found is None:
            found = self.entries[id(step)] = StepEntry(step)
        return found

    def forget_gone(self, steps: list) -> None:
        present = {id(step) for step in steps}
        self.entries = {key: kept for key, kept in self.entries.items() if key in present}
        self.opened_ids &= present
        if self.picked_id is not None and self.picked_id not in present:
            self.picked_id = None

    def move(self, step: int) -> None:
        self.selected = self.selected + step
        self.follow = True

    def jump(self, first: bool) -> None:
        self.selected = 0 if first else len(self.steps) - 1
        self.follow = True

    def toggle(self) -> None:
        steps = self.steps
        if steps:
            self.opened_ids ^= {id(steps[self.selected])}
            self.follow = True

    def scroll(self, direction: int, rows: int) -> None:
        self.top += direction * max(rows - 1, 1)
        self.follow = False

    def window(self, rows: int) -> list[tuple[str, int]]:
        steps = self.steps
        self.forget_gone(steps)
        picked = self.selected
        starts, total = [], 0
        for step in steps:
            starts.append(total)
            total += 1 + (len(self.entry(step).output_rows()) if id(step) in self.opened_ids else 0)
        if self.follow and steps:
            self.top = min(max(self.top, starts[picked] - rows + 1), starts[picked])
        self.top = min(max(self.top, 0), max(total - rows, 0))
        return [self.row_at(steps, starts, picked, place) for place in range(self.top, min(self.top + rows, total))]

    def row_at(self, steps: list, starts: list[int], picked: int, place: int) -> tuple[str, int]:
        number = bisect.bisect_right(starts, place) - 1
        entry = self.entry(steps[number])
        offset = place - starts[number]
        if offset:
            return f"{OUTPUT_INDENT}{entry.output_rows()[offset - 1]}", number
        mark = EXPANDED_MARK if id(steps[number]) in self.opened_ids else COLLAPSED_MARK
        return f"{POINTER if number == picked else ' '} {mark} {entry.label}", number


@dataclass(frozen=True)
class Status:
    label: str
    started_at: float
    tokens: object


class Answers:
    def __init__(self, interface):
        self.interface = interface

    def line(self, seconds: float) -> str | None:
        return self.interface.wait_answer(seconds)

    def discard(self) -> None:
        pass


def nothing_written(_text: str) -> None:
    pass


def window_around(selected: int, count: int, rows: int) -> range:
    start = min(max(selected - rows + 1, 0), max(count - rows, 0))
    return range(start, min(start + rows, count))


def with_text_added(row: list, style: str, text: str) -> None:
    if row and row[-1][0] == style:
        row[-1] = (style, row[-1][1] + text)
    else:
        row.append((style, text))


def screen_rows(line: str, width: int) -> list[list]:
    width = max(width, 1)
    rows, row, used = [], [], 0
    for style, text, *_rest in to_formatted_text(ANSI(line)):
        if ZERO_WIDTH_ESCAPE in style:
            continue
        for character in text:
            shown = " " * (TAB_STOP - used % TAB_STOP) if character == "\t" else character
            size = len(shown) if character == "\t" else get_cwidth(character)
            if row and used + size > width:
                rows.append(row)
                row, used = [], 0
            with_text_added(row, style, shown)
            used += size
    rows.append(row)
    return rows


class Transcript:
    def __init__(self):
        self.entries = []
        self.lock = threading.Lock()
        self.width = None
        self.rows = []
        self.entry_rows = []
        self.drawn = 0
        self.top = None
        self.height = 1
        self.total = 0

    def add_line(self, line: str) -> None:
        with self.lock:
            self.entries.append(line)
            self.forget_the_oldest()

    def add_block(self, render) -> None:
        with self.lock:
            self.entries.append(render)
            self.forget_the_oldest()

    def forget_the_oldest(self) -> None:
        extra = len(self.entries) - MAX_KEPT_ENTRIES
        if extra <= 0:
            return
        del self.entries[:extra]
        drawn_gone = min(extra, self.drawn)
        rows_gone = sum(self.entry_rows[:drawn_gone])
        del self.entry_rows[:drawn_gone]
        del self.rows[:rows_gone]
        self.drawn -= drawn_gone
        if self.top is not None:
            self.top = max(self.top - rows_gone, 0)

    def rows_for(self, width: int) -> list[list]:
        with self.lock:
            if width != self.width:
                self.width, self.rows, self.entry_rows, self.drawn = width, [], [], 0
            for entry in self.entries[self.drawn:]:
                made = [row for line in (entry(width) if callable(entry) else [entry])
                        for row in screen_rows(line, width)]
                self.rows.extend(made)
                self.entry_rows.append(len(made))
            self.drawn = len(self.entries)
            return list(self.rows)

    def last_top(self) -> int:
        return max(self.total - self.height, 0)

    def shown(self, rows: list[list], height: int) -> list[list]:
        self.height, self.total = max(height, 1), len(rows)
        if self.top is not None and self.top >= self.last_top():
            self.top = None
        top = self.last_top() if self.top is None else self.top
        return rows[top:top + self.height]

    def scroll(self, step: int) -> None:
        current = self.last_top() if self.top is None else self.top
        wanted = min(max(current + step, 0), self.last_top())
        self.top = None if wanted >= self.last_top() else wanted

    def page(self, direction: int) -> None:
        self.scroll(direction * max(self.height - PAGE_OVERLAP_ROWS, 1))

    def follow(self) -> None:
        self.top = None

    def is_scrolled(self) -> bool:
        return self.top is not None

    def rows_below(self) -> int:
        return 0 if self.top is None else max(self.total - self.top - self.height, 0)


class TranscriptControl(UIControl):
    def __init__(self, transcript: Transcript, live_lines):
        self.transcript = transcript
        self.live_lines = live_lines

    def create_content(self, width: int, height: int) -> UIContent:
        rows = self.transcript.rows_for(width)
        for line in self.live_lines():
            rows.extend(screen_rows(line, width))
        shown = self.transcript.shown(rows, height)
        return UIContent(get_line=lambda number: shown[number], line_count=len(shown),
                         cursor_position=Point(x=0, y=max(len(shown) - 1, 0)), show_cursor=False)

    def mouse_handler(self, mouse_event):
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self.transcript.scroll(-WHEEL_ROWS)
            return None
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self.transcript.scroll(WHEEL_ROWS)
            return None
        return NotImplemented


class Placeholder(Processor):
    def __init__(self, text):
        self.text = text

    def apply_transformation(self, transformation_input):
        fragments = transformation_input.fragments
        if transformation_input.document.text or transformation_input.lineno:
            return Transformation(fragments)
        wanted = self.text()
        room = max(transformation_input.width - 1, 0)
        shown = wanted if len(wanted) <= room else SHORT_PLACEHOLDER if len(SHORT_PLACEHOLDER) <= room else ""
        return Transformation(fragments + [("class:placeholder", shown)])


def fitted_hint(full: str, short: str, room: int) -> str:
    return full if len(full) <= room else short[:room]


def queued_row(text: str, hints: list[str], room: int, keeps_first: bool) -> str:
    row = f"{QUEUED_LEAD}{text.splitlines()[0] if text.strip() else ''}"
    for count in range(len(hints), 0, -1):
        tail = "".join(JOIN + hint for hint in hints[:count])
        left = room - get_cwidth(tail)
        if get_cwidth(row) <= left or left >= LEAST_QUEUED_CELLS or (keeps_first and count == 1):
            return f"{clipped_cells(row, max(left, 1))}{tail}"[:room]
    return row[:room]


def status_parts(frame: int, seconds: float, label: str, tokens: int, room: int) -> tuple[str, str, str]:
    spinner = waiting.FRAMES[frame % len(waiting.FRAMES)]
    elapsed = waiting.elapsed_text(seconds)
    counted = f" · {waiting.TOKEN_MARK} {waiting.tokens_text(tokens)} tokens" if tokens > 0 else ""
    choices = (f" ({elapsed}{counted} · {waiting.STOP_HINT})", f" ({elapsed} · {waiting.STOP_HINT})", f" ({elapsed})")
    space = room - len(spinner) - 1
    for details in choices:
        if space - len(details) >= min(len(label), SHORTEST_LABEL):
            return spinner, look.clipped(label, space - len(details)), details
    return spinner, look.clipped(label, space - len(choices[-1])), choices[-1]


def context_used_text(room: context.ContextRoom) -> str:
    return CONTEXT_USED.format(waiting.tokens_text(room.used), waiting.tokens_text(room.limit))


def footer_model(model: str) -> str:
    named = HUGGING_FACE_MODEL.fullmatch(model)
    if not named:
        return model
    return named.group("prefix") + re.sub(GGUF_TAIL, "", named.group("repo"))


def footer_pieces(mode: str, shared: bool, model: str, branch: str, room: context.ContextRoom | None, width: int,
                  slow: str = ""):
    mode_part = [(MODE_STYLES.get(mode, "class:accent"), f"{mode} mode")]
    hint = [("class:dim", f" {MODE_HINT}")]
    remote_part = [("class:accent", prompt_line.REMOTE_MARK)] if shared else []
    shortcuts = [("class:dim", JOIN + SHORTCUTS_LABEL)]
    context_part = [("class:dim", CONTEXT_LEFT.format(room.left_percent))] if room else []
    used_part = [("class:dim", context_used_text(room))] if room else []
    branch_part = [("class:dim", BRANCH_MARK + branch)] if branch else []
    model_part = [("class:dim", footer_model(model))] if model else []
    slow_part = [("class:warning", slow)] if slow else []
    optional = {"slow": slow_part, "model": model_part, "branch": branch_part, "used": used_part,
                "shortcuts": shortcuts, "hint": hint}
    for dropped in (None, "slow", "hint", "model", "branch", "used", "shortcuts"):
        if dropped:
            optional[dropped] = []
        left = [("", prompt_line.BAR_INDENT), *mode_part, *optional["hint"], *remote_part, *optional["shortcuts"]]
        right = joined([optional["slow"], optional["model"], optional["branch"], optional["used"], context_part])
        if fragment_width(left) + len(FOOTER_GAP) + fragment_width(right) <= width:
            return left, right
    return left, []


def joined(parts: list[list]) -> list:
    pieces = []
    for part in (part for part in parts if part):
        if pieces:
            pieces.append(("class:dim", JOIN))
        pieces.extend(part)
    return pieces


def fragment_width(fragments) -> int:
    return sum(get_cwidth(text) for _style, text, *_rest in fragments)


def clipped_cells(text: str, room: int) -> str:
    if get_cwidth(text) <= room:
        return text
    kept, used = [], 0
    for character in text:
        width = get_cwidth(character)
        if used + width > room - 1:
            break
        kept.append(character)
        used += width
    return "".join(kept) + look.ELLIPSIS


def panel_lines(title: str, body: list, width: int) -> list:
    inner = max(width - 2 - 2 * PANEL_PADDING, 1)
    head = look.clipped(title, inner)
    rows = [[("class:panel-border", f"{look.BOX['top_left']}{look.BOX['line']}{head}"
              f"{look.BOX['line'] * max(inner + 2 * PANEL_PADDING - len(head) - 1, 0)}{look.BOX['top_right']}")]]
    pad = " " * PANEL_PADDING
    for row in body:
        used = fragment_width(row)
        clipped_row = row if used <= inner else clipped_fragments(row, inner)
        filler = " " * max(inner - fragment_width(clipped_row), 0)
        rows.append([("class:panel-border", look.BOX["side"]), ("", pad), *clipped_row, ("", filler + pad),
                     ("class:panel-border", look.BOX["side"])])
    rows.append([("class:panel-border",
                  f"{look.BOX['bottom_left']}{look.BOX['line'] * (inner + 2 * PANEL_PADDING)}{look.BOX['bottom_right']}")])
    return rows


def clipped_fragments(fragments, room: int) -> list:
    kept, used = [], 0
    for style, text, *_rest in fragments:
        if used + len(text) >= room:
            kept.append((style, text[:max(room - used - 1, 0)] + look.ELLIPSIS))
            return kept
        kept.append((style, text))
        used += len(text)
    return kept


def lines_to_fragments(rows: list) -> list:
    fragments = []
    for number, row in enumerate(rows):
        if number:
            fragments.append(("", "\n"))
        fragments.extend(row)
    return fragments


class Interface:
    def __init__(self, host, history_file: Path | None = None, commit=None, interrupt=remote.interrupt_main_thread,
                 clock=time.monotonic):
        self.host = host
        self.history_file = history_file
        self.interrupt = interrupt
        self.clock = clock
        self.messages = input_queue.InputQueue(self.is_steering, conversation.is_plain_text)
        self.lock = threading.Lock()
        self.busy = False
        self.sending = self.can_cut = self.cut_sent = False
        self.writes = {}
        self.leaving = False
        self.status = None
        self.question = None
        self.browser = None
        self.sliding = None
        self.pauses = []
        self.status_starts = []
        self.pause_began = None
        self.wants_line = False
        self.draft = ""
        self.quit_armed_at = None
        self.last_key_at = None
        self.failure = None
        self.started = threading.Event()
        self.commit_line = commit
        self.transcript = Transcript()
        self.scroll = Scroll(self.committed, self.redraw)
        self.stray = Scroll(self.committed, self.redraw)
        self.partial = ""
        self.shortcuts_open = False
        self.app = None
        self.thread = None

    def committed(self, line: str) -> None:
        self.transcript.add_line(line)
        if self.commit_line is not None:
            self.commit_line(line)

    def show_block(self, render) -> None:
        self.scroll.finish()
        self.transcript.add_block(render)
        self.redraw()

    def redraw(self) -> None:
        if self.app is not None and self.app.is_running:
            self.app.invalidate()

    def in_loop(self, action) -> None:
        if self.app is not None and self.app.is_running:
            self.app.loop.call_soon_threadsafe(action)

    def build(self) -> None:
        history = FileHistory(str(self.history_file)) if self.history_file else InMemoryHistory()
        self.buffer = Buffer(multiline=True, completer=ThreadedCompleter(Suggestions(self.host)),
                             complete_while_typing=True, history=history,
                             read_only=Condition(self.holds_the_draft))
        self.buffer.on_text_changed += lambda _buffer: self.close_shortcuts()
        self.buffer.on_completions_changed += lambda _buffer: self.drop_completions_under_question()
        search = SearchToolbar()
        typed = BufferControl(buffer=self.buffer, search_buffer_control=search.control,
                              input_processors=[Placeholder(self.placeholder)])
        menu_open = Condition(self.menu_is_open)
        choosing = Condition(lambda: self.is_choosing() or self.sliding is not None)
        shortcuts_open = Condition(lambda: self.shortcuts_open)
        rows = [
            Window(TranscriptControl(self.transcript, self.live_lines)),
            self.shown_when(self.scrolled_text, self.transcript.is_scrolled),
            self.shown_when(self.queued_text, lambda: bool(self.queued)),
            self.shown_when(self.terminal_text, self.shows_terminal),
            self.shown_when(self.status_text, lambda: self.status is not None),
            self.shown_when(self.question_text, lambda: self.question is not None, wraps=True),
            self.shown_when(self.browser_text, lambda: self.browser is not None, wraps=True),
            self.shown_when(self.slider_text, lambda: self.sliding is not None, wraps=True),
            ConditionalContainer(self.input_box(typed), filter=~choosing),
            ConditionalContainer(Window(FormattedTextControl(self.menu_text), dont_extend_height=True),
                                 filter=menu_open),
            ConditionalContainer(Window(FormattedTextControl(self.shortcuts_text), dont_extend_height=True),
                                 filter=shortcuts_open & ~menu_open),
            search,
            ConditionalContainer(Window(FormattedTextControl(self.bar_text), height=1),
                                 filter=~menu_open & ~is_searching),
        ]
        self.app = Application(layout=Layout(HSplit(rows), focused_element=typed), key_bindings=self.bindings(),
                               style=STYLE, full_screen=True, mouse_support=True,
                               enable_page_navigation_bindings=False, refresh_interval=REFRESH_SECONDS)
        self.app.timeoutlen = KEY_PREFIX_SECONDS
        self.app.ttimeoutlen = ESCAPE_SECONDS
        self.app.key_processor.after_key_press += self.note_key_press

    def note_key_press(self, _processor) -> None:
        self.last_key_at = self.clock()

    def input_box(self, typed):
        side = look.BOX["side"]
        edge = "class:border"
        return HSplit([
            VSplit([Window(char=look.BOX["top_left"], width=1, height=1, style=edge),
                    Window(char=look.BOX["line"], height=1, style=edge),
                    Window(char=look.BOX["top_right"], width=1, height=1, style=edge)]),
            VSplit([Window(char=side, width=1, style=edge),
                    Window(FormattedTextControl(self.prompt_text), width=len(prompt_line.PROMPT_MARK) + 1,
                           dont_extend_height=True),
                    Window(typed, wrap_lines=True, dont_extend_height=True, height=Dimension(min=1)),
                    Window(width=1),
                    Window(char=side, width=1, style=edge)]),
            VSplit([Window(char=look.BOX["bottom_left"], width=1, height=1, style=edge),
                    Window(char=look.BOX["line"], height=1, style=edge),
                    Window(char=look.BOX["bottom_right"], width=1, height=1, style=edge)]),
        ])

    def shown_when(self, text, wanted, wraps: bool = False):
        return ConditionalContainer(Window(FormattedTextControl(text), wrap_lines=wraps, dont_extend_height=True),
                                    filter=Condition(wanted))

    def bindings(self) -> KeyBindings:
        keys = KeyBindings()
        asking = Condition(self.is_choosing)
        browsing = Condition(lambda: self.browser is not None)
        sliding = Condition(lambda: self.sliding is not None)
        typing = ~is_searching & ~asking & ~browsing & ~sliding
        menu_open = Condition(self.menu_is_open)
        nothing_typed = Condition(lambda: not self.buffer.text)
        keys.add("enter", filter=typing)(lambda event: self.enter())
        keys.add("escape", "enter", filter=typing)(lambda event: self.buffer.insert_text("\n"))
        keys.add("c-j", filter=typing)(lambda event: self.buffer.insert_text("\n"))
        keys.add("tab", filter=typing)(lambda event: self.complete())
        keys.add("s-tab", filter=typing)(lambda event: self.host.cycle_mode())
        keys.add("up", filter=typing & menu_open)(lambda event: self.move_menu(-1))
        keys.add("down", filter=typing & menu_open)(lambda event: self.move_menu(1))
        keys.add("escape", filter=~is_searching)(lambda event: self.escape())
        keys.add("c-x", filter=~is_searching, eager=True)(lambda event: self.send_now())
        keys.add("c-c", filter=~is_searching)(lambda event: self.control_c())
        keys.add("c-d", filter=typing & nothing_typed)(lambda event: self.quit())
        keys.add("c-o", filter=~is_searching)(lambda event: self.expand())
        keys.add("c-t", filter=typing & Condition(self.shows_terminal))(lambda event: self.take_keyboard())
        keys.add("pageup", filter=~is_searching & ~browsing)(lambda event: self.transcript.page(-1))
        keys.add("pagedown", filter=~is_searching & ~browsing)(lambda event: self.transcript.page(1))
        shortcuts_open = Condition(lambda: self.shortcuts_open)
        composing = typing & Condition(lambda: not self.wants_line)
        keys.add(SHORTCUTS_MARK, filter=composing & nothing_typed & ~shortcuts_open)(lambda event: self.open_shortcuts())
        keys.add(SHORTCUTS_MARK, filter=typing & shortcuts_open)(lambda event: self.close_shortcuts())
        keys.add("escape", filter=typing & shortcuts_open)(lambda event: self.close_shortcuts())
        keys.add("enter", filter=typing & shortcuts_open)(lambda event: self.ask_for_help())
        for editing_key in (*DRAFT_EDITING_KEYS, *DRAFT_HISTORY_KEYS):
            keys.add(*editing_key, filter=asking | browsing)(lambda event: None)
        keys.add("c-]", filter=asking | browsing, eager=True)(lambda event: None)
        keys.add("escape", Keys.Any, filter=asking | browsing | sliding)(lambda event: None)
        for names, step in ((("left", "h"), -1), (("right", "l"), 1), (("pageup",), -context_slider.PAGE_STEPS),
                            (("pagedown",), context_slider.PAGE_STEPS)):
            for name in names:
                keys.add(name, filter=sliding)(lambda event, step=step: self.move_slider(step))
        keys.add("home", filter=sliding)(lambda event: self.jump_slider(to_auto=True))
        keys.add("end", filter=sliding)(lambda event: self.jump_slider(to_auto=False))
        keys.add("enter", filter=sliding)(lambda event: self.settle_slider(True))
        keys.add(Keys.Any, filter=sliding)(lambda event: None)
        keys.add("escape", "escape", filter=asking | browsing)(lambda event: self.escape())
        keys.add("up", filter=browsing)(lambda event: self.move_step(-1))
        keys.add("down", filter=browsing)(lambda event: self.move_step(1))
        keys.add("home", filter=browsing)(lambda event: self.jump_step(first=True))
        keys.add("end", filter=browsing)(lambda event: self.jump_step(first=False))
        keys.add("enter", filter=browsing)(lambda event: self.toggle_step())
        keys.add("pageup", filter=browsing)(lambda event: self.scroll_steps(-1))
        keys.add("pagedown", filter=browsing)(lambda event: self.scroll_steps(1))
        keys.add(Keys.Any, filter=browsing)(lambda event: self.browser_letter(event.data))
        keys.add("up", filter=asking)(lambda event: self.heeds_key() and self.move_choice(-1))
        keys.add("down", filter=asking)(lambda event: self.heeds_key() and self.move_choice(1))
        keys.add("enter", filter=asking)(lambda event: self.heeds_key() and self.confirm_choice())
        keys.add("home", filter=asking)(lambda event: self.heeds_key() and self.jump_choice(first=True))
        keys.add("end", filter=asking)(lambda event: self.heeds_key() and self.jump_choice(first=False))
        keys.add("backspace", filter=asking)(lambda event: self.heeds_key() and self.erase_filter())
        keys.add("c-h", filter=asking)(lambda event: self.heeds_key() and self.erase_filter())
        keys.add("c-u", filter=asking)(lambda event: self.heeds_key() and self.clear_filter())
        keys.add("c-w", filter=asking)(lambda event: self.heeds_key() and self.erase_filter_word())
        keys.add(Keys.BracketedPaste, filter=asking)(lambda event: self.heeds_key() and self.paste_into_filter(event.data))
        keys.add(Keys.BracketedPaste, filter=browsing)(lambda event: None)
        for search_key in READ_ONLY_SEARCH_KEYS:
            keys.add(search_key, filter=asking)(lambda event: self.heeds_key() and self.pick_choice(event.data))
            keys.add(search_key, filter=browsing)(lambda event: None)
        keys.add(Keys.Any, filter=asking)(lambda event: self.heeds_key() and self.pick_choice(event.data))
        return keys

    def start(self) -> None:
        try:
            self.build()
        except Exception as error:
            raise InterfaceError(str(error) or type(error).__name__) from None
        context = contextvars.copy_context()
        self.thread = threading.Thread(target=lambda: context.run(self.run_app), daemon=True)
        self.thread.start()
        if not self.started.wait(START_SECONDS):
            raise InterfaceError("it took too long to start")
        if self.failure is not None:
            raise InterfaceError(str(self.failure) or type(self.failure).__name__)

    def run_app(self) -> None:
        try:
            self.app.run(pre_run=self.started.set, handle_sigint=False)
        except Exception as error:
            self.failure = error
        finally:
            self.leaving = True
            self.started.set()

    def stop(self) -> None:
        self.leaving = True
        self.in_loop(self.leave)
        if self.thread is not None:
            self.thread.join(JOIN_SECONDS)
            if self.thread.is_alive():
                self.put_terminal_back()
        self.scroll.finish()
        self.stray.finish()

    def put_terminal_back(self) -> None:
        output = self.app.output
        output.disable_mouse_support()
        output.quit_alternate_screen()
        output.reset_attributes()
        output.show_cursor()
        output.flush()

    def leave(self) -> None:
        if self.app.is_running and not self.app.is_done:
            self.app.exit()

    def is_choosing(self) -> bool:
        question = self.question
        return question is not None and bool(question.choices)

    def menu_is_open(self) -> bool:
        state = self.buffer.complete_state
        return state is not None and bool(state.completions) and not self.wants_line

    def enter(self) -> None:
        if self.menu_is_open() and self.accepts_completion():
            return
        text = self.buffer.text
        if self.buffer.document.text_before_cursor.endswith(LINE_CONTINUES):
            self.buffer.delete_before_cursor(1)
            self.buffer.insert_text("\n")
            return
        if self.wants_line:
            self.answer_line(text)
            return
        if not text.strip():
            if self.messages.release():
                self.redraw()
            return
        self.buffer.reset(append_to_history=True)
        self.transcript.follow()
        self.submit(text)

    def accepts_completion(self) -> bool:
        state = self.buffer.complete_state
        if state.current_completion is None and (self.typed_is_listed(state) or self.typed_awaits_a_choice()):
            return False
        self.buffer.apply_completion(state.current_completion or state.completions[0])
        return True

    def refresh_menu(self) -> None:
        self.in_loop(self.reopen_menu)

    def reopen_menu(self) -> None:
        text = self.buffer.text
        menu_is_shut = self.buffer.complete_state is None or not self.buffer.complete_state.completions
        if self.question is None and not self.wants_line and menu_is_shut and text.startswith("/") and "\n" not in text:
            self.buffer.start_completion(select_first=False)

    def typed_awaits_a_choice(self) -> bool:
        return suggest.takes_a_choice(self.buffer.document.text_before_cursor)

    def typed_is_listed(self, state) -> bool:
        before = self.buffer.document.text_before_cursor
        return any(before.endswith(completion.text) and len(completion.text) == -completion.start_position
                   for completion in state.completions)

    def complete(self) -> None:
        state = self.buffer.complete_state
        if state is not None and state.completions:
            self.buffer.apply_completion(state.current_completion or state.completions[0])
        else:
            self.buffer.start_completion(select_first=True)

    def move_menu(self, step: int) -> None:
        state = self.buffer.complete_state
        self.buffer.go_to_completion(((state.complete_index or 0) + step) % len(state.completions))

    def open_shortcuts(self) -> None:
        self.shortcuts_open = True

    def close_shortcuts(self) -> None:
        self.shortcuts_open = False

    def ask_for_help(self) -> None:
        self.close_shortcuts()
        self.submit(at_once.HELP_COMMAND)

    def holds_the_draft(self) -> bool:
        return self.is_choosing() or self.browser is not None or self.sliding is not None

    def slide(self, slider: context_slider.Slider) -> bool:
        self.begin_pause()
        state = SliderState(slider)
        self.sliding = state
        self.buffer.complete_state = None
        self.in_loop(self.drop_typed_ahead)
        self.transcript.follow()
        self.redraw()
        try:
            while not state.answered.wait(POLL_SECONDS):
                if self.leaving:
                    return False
            return state.saved
        finally:
            self.sliding = None
            self.end_pause()
            self.redraw()

    def move_slider(self, step: int) -> None:
        if self.sliding is not None:
            self.sliding.slider.move(step)
            self.redraw()

    def jump_slider(self, to_auto: bool) -> None:
        if self.sliding is not None:
            self.sliding.slider.jump(to_auto)
            self.redraw()

    def settle_slider(self, saved: bool) -> None:
        if self.sliding is not None:
            self.sliding.settle(saved)

    def open_browser(self) -> bool:
        source = getattr(self.host, "steps", None)
        if source is None or not source() or self.question is not None or self.wants_line:
            return False
        self.browser = StepBrowser(source)
        self.transcript.follow()
        self.redraw()
        return True

    def put_up(self, title: str, lines: list[str]) -> None:
        panel = TextPanel(title, lines, lambda: max(self.room() - 2 - 2 * PANEL_PADDING, 1))
        while not self.leaving:
            if self.question is None and self.sliding is None:
                self.browser = panel
                self.redraw()
                return
            time.sleep(POLL_SECONDS)

    def close_browser(self) -> None:
        self.browser = None
        self.redraw()

    def move_step(self, step: int) -> None:
        if self.browser is not None:
            self.browser.move(step)

    def jump_step(self, first: bool) -> None:
        if self.browser is not None:
            self.browser.jump(first)

    def toggle_step(self) -> None:
        if self.browser is not None:
            self.browser.toggle()

    def scroll_steps(self, direction: int) -> None:
        if self.browser is not None:
            self.browser.scroll(direction, self.choice_rows(BROWSER_ROWS))

    def browser_letter(self, typed: str) -> None:
        moves = {"j": lambda: self.move_step(1), "k": lambda: self.move_step(-1), " ": self.toggle_step,
                 CANCEL_LETTER: self.close_browser}
        moves.get(typed, lambda: None)()

    def expand(self) -> None:
        if self.browser is not None:
            self.close_browser()
            return
        if self.open_browser():
            return
        shown = getattr(self.host, "expand", None)
        if shown is not None:
            threading.Thread(target=shown, daemon=True).start()

    def docked_terminal(self) -> docked.DockedTerminal | None:
        found = getattr(self.host, "docked_terminal", None)
        return found() if found is not None else None

    def shows_terminal(self) -> bool:
        return self.docked_terminal() is not None

    def terminal_text(self):
        terminal = self.docked_terminal()
        if terminal is None:
            return []
        width = self.room()
        inner = max(width - 2 - 2 * PANEL_PADDING, 1)
        title = TERMINAL_TITLE.format(number=terminal.number, command=docked.printable(terminal.command),
                                      state=terminal.state())
        body = [[("", clipped_cells(row, inner))] for row in terminal.screen_rows(TERMINAL_ROWS)]
        body.append([("class:dim", clipped_cells(TERMINAL_HINT, inner))])
        return lines_to_fragments(panel_lines(title, body, width))

    def shown_raw(self):
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        output = self.app.output

        def show(data: bytes) -> None:
            output.write_raw(decoder.decode(data))
            output.flush()

        return show

    async def handed_over(self, terminal: docked.DockedTerminal, reason: str) -> str:
        keys = self.app.input.fileno()
        with set_app(self.app):
            return await run_in_terminal(lambda: docked.hand_over(terminal, keys, self.shown_raw(), reason),
                                         in_executor=True)

    def hand_over(self, terminal: docked.DockedTerminal, reason: str) -> str:
        if self.app is None or not self.app.is_running or self.leaving:
            raise docked.DockedError(docked.NO_KEYBOARD)
        handing = asyncio.run_coroutine_threadsafe(self.handed_over(terminal, reason), self.app.loop)
        try:
            return handing.result()
        except KeyboardInterrupt:
            terminal.give_back.set()
            raise

    async def taken_by_user(self, terminal: docked.DockedTerminal) -> None:
        try:
            await self.handed_over(terminal, "")
        except docked.DockedError as error:
            self.transcript.add_line(str(error))
            self.redraw()

    def take_keyboard(self) -> None:
        terminal = self.docked_terminal()
        if terminal is not None:
            self.app.create_background_task(self.taken_by_user(terminal))

    def ring(self) -> None:
        self.in_loop(self.bell)

    def bell(self) -> None:
        self.app.output.bell()
        self.app.output.flush()

    def show_partial(self, text: str) -> None:
        self.partial = text
        self.redraw()

    def is_steering(self, text: str) -> bool:
        return conversation.is_steering_text(text, getattr(self.host, "root", None))

    @property
    def queued(self) -> list[str]:
        return self.messages.texts()

    def submit(self, text: str) -> None:
        shown_lines = getattr(self.host, "shown_lines", None)
        if self.busy and shown_lines is not None and at_once.is_shown_at_once(text):
            threading.Thread(target=lambda: self.put_up(text, shown_lines(text)), daemon=True).start()
            return
        with self.lock:
            self.messages.put(text, busy=self.busy)

    def escape(self) -> None:
        if self.sliding is not None:
            self.settle_slider(False)
        elif self.browser is not None:
            self.close_browser()
        elif self.wants_line:
            self.answer_line("")
        elif self.question is not None:
            self.refuse()
        elif self.busy:
            self.buffer.cancel_completion()
            self.hold_queue()
            self.interrupt_request()
        elif self.buffer.complete_state is not None:
            self.buffer.cancel_completion()
        elif not self.buffer.text:
            self.edit_last_queued()

    def interrupt_request(self) -> None:
        with self.lock:
            self.sending = self.cut_sent = False
            if self.busy:
                self.interrupt()

    def takes_sends(self) -> bool:
        return self.question is None and not self.holds_the_draft()

    def send_now(self) -> None:
        typed = self.buffer.text if self.buffer.text.strip() else ""
        with self.lock:
            has_work = not self.messages.empty() or (self.busy and bool(typed))
            if not has_work or not self.takes_sends():
                return
            self.messages.send_now(typed)
            self.sending = self.busy
            self.cut_when_free()
        if typed:
            self.buffer.reset(append_to_history=True)
        self.transcript.follow()
        self.redraw()

    def cut_when_free(self) -> None:
        if self.sending and self.can_cut and not self.writes and not self.cut_sent:
            self.cut_sent = True
            self.interrupt()

    def let_a_send_go_first(self) -> None:
        while self.sending and threading.current_thread() is not threading.main_thread():
            time.sleep(POLL_SECONDS)

    @contextlib.contextmanager
    def finishing(self, what: str):
        write = object()
        self.let_a_send_go_first()
        try:
            with self.lock:
                self.writes[write] = what
            self.redraw()
            yield
        finally:
            with self.lock:
                self.writes.pop(write, None)
                self.cut_when_free()
            self.redraw()

    @contextlib.contextmanager
    def interruptible(self):
        try:
            with self.lock:
                self.can_cut = True
                is_due = self.sending
            if is_due:
                raise KeyboardInterrupt
            yield
        finally:
            self.close_to_cuts()

    def close_to_cuts(self) -> None:
        while True:
            try:
                with self.lock:
                    self.can_cut = False
                self.redraw()
                self.cut_sent = False
                return
            except KeyboardInterrupt:
                self.can_cut = False
                if not self.cut_sent:
                    raise
                self.cut_sent = False

    def stopped_to_send(self) -> bool:
        with self.lock:
            stopped, self.sending = self.sending, False
            return stopped

    def sends_first(self) -> bool:
        return self.messages.sends_first()

    def edit_last_queued(self) -> None:
        text = self.messages.pop_last()
        if text is not None:
            self.buffer.reset()
            self.buffer.insert_text(text)
            self.redraw()

    def hold_queue(self) -> None:
        self.messages.hold()
        self.redraw()

    def control_c(self) -> None:
        if self.sliding is not None:
            self.settle_slider(False)
        elif self.browser is not None:
            self.close_browser()
        elif self.wants_line:
            self.answer_line("")
        elif self.question is not None:
            self.refuse()
        elif self.buffer.text:
            self.buffer.reset()
            self.quit_armed_at = None
        elif self.quit_is_armed():
            self.quit()
        else:
            self.quit_armed_at = self.clock()

    def quit_is_armed(self) -> bool:
        return self.quit_armed_at is not None and self.clock() - self.quit_armed_at <= QUIT_SECONDS

    def quit(self) -> None:
        self.leaving = True
        self.refuse()
        self.interrupt_request()
        self.leave()

    def refuse(self) -> None:
        question = self.question
        if question is not None:
            question.settle(REFUSAL_KEY if REFUSAL_KEY in question.keys() else "")

    def heeds_key(self) -> bool:
        question, now = self.question, self.clock()
        if question is None:
            return False
        settled = now - question.opened_at >= ANSWER_PAUSE_SECONDS
        if question.searchable:
            return settled
        paused = self.last_key_at is None or now - self.last_key_at >= ANSWER_PAUSE_SECONDS
        question.heeding = settled and (question.heeding or paused)
        return question.heeding

    def move_choice(self, step: int) -> None:
        question = self.question
        if question is None or not question.choices:
            return
        shown = question.shown()
        if not shown:
            return
        if question.selected not in shown:
            question.selected = shown[0] if step > 0 else shown[-1]
            return
        question.selected = shown[(shown.index(question.selected) + step) % len(shown)]

    def jump_choice(self, first: bool) -> None:
        question = self.question
        shown = question.shown() if question is not None else []
        if shown:
            question.selected = shown[0] if first else shown[-1]

    def erase_filter(self) -> None:
        question = self.question
        if question is not None and question.searchable:
            question.refilter(question.typed_filter[:-1])

    def search_choice(self, question: Question, typed: str) -> None:
        if typed.isprintable():
            question.refilter(question.typed_filter + typed)

    def paste_into_filter(self, text: str) -> None:
        question = self.question
        if question is not None and question.searchable:
            flat = "".join(character for character in text if character.isprintable())
            question.refilter(question.typed_filter + flat)

    def clear_filter(self) -> None:
        question = self.question
        if question is not None and question.searchable:
            question.refilter("")

    def erase_filter_word(self) -> None:
        question = self.question
        if question is not None and question.searchable:
            question.refilter(question.typed_filter.rstrip().rpartition(" ")[0])

    def pick_choice(self, typed: str) -> None:
        question = self.question
        if question is None:
            return
        if question.searchable:
            self.search_choice(question, typed)
            return
        if typed.lower() in question.keys():
            question.selected = question.keys().index(typed.lower())
            return
        question.selected, question.heeding = None, False

    def confirm_choice(self) -> None:
        question = self.question
        if question is not None and question.choices and question.selected in question.shown():
            question.settle(question.keys()[question.selected])

    def answer_line(self, text: str) -> None:
        question, self.wants_line = self.question, False
        self.buffer.reset()
        self.buffer.insert_text(self.draft)
        self.draft = ""
        if question is not None:
            question.settle(text)

    def drop_completions_under_question(self) -> None:
        if self.question is not None:
            self.buffer.complete_state = None

    def begin_pause(self) -> None:
        if self.pause_began is None:
            self.pause_began = self.clock()

    def end_pause(self) -> None:
        if self.pause_began is not None:
            self.pauses = [*self.pauses, (self.pause_began, self.clock())]
            self.pause_began = None
            self.forget_old_pauses()

    def forget_old_pauses(self) -> None:
        if not self.status_starts:
            self.pauses = []
            return
        oldest = min(self.status_starts)
        self.pauses = [(began, ended) for began, ended in self.pauses if ended > oldest]

    def paused_since(self, started_at: float) -> float:
        now = self.clock()
        spans = [*self.pauses, *([(self.pause_began, now)] if self.pause_began is not None else [])]
        return sum(max(end - max(begin, started_at), 0) for begin, end in spans)

    def open_question(self, text: str, choices, searchable: bool = False, start: str | None = None) -> None:
        self.begin_pause()
        self.question = Question(text, list(choices), opened_at=self.clock(), searchable=searchable)
        self.browser = None
        self.drop_completions_under_question()
        if start is not None and start in self.question.keys():
            self.question.selected = self.question.keys().index(start)
        self.in_loop(self.drop_typed_ahead)
        self.transcript.follow()
        self.redraw()

    def drop_typed_ahead(self) -> None:
        self.app.input.flush_keys()
        self.app.key_processor.reset()

    def wait_answer(self, seconds: float | None = None) -> str | None:
        question = self.question
        if question is None:
            return None
        deadline = None if seconds is None else time.monotonic() + seconds
        while not question.answered.is_set():
            if self.leaving:
                return REFUSAL_KEY if REFUSAL_KEY in question.keys() else ""
            left = POLL_SECONDS if deadline is None else min(POLL_SECONDS, deadline - time.monotonic())
            if left <= 0:
                return None
            question.answered.wait(left)
        return question.answer

    def close_question(self) -> None:
        self.question = None
        self.end_pause()
        self.redraw()

    def choose(self, text: str, choices, searchable: bool = False, start: str | None = None) -> str | None:
        self.open_question(text, choices, searchable, start)
        try:
            return self.wait_answer() or None
        finally:
            self.close_question()

    def line(self, text: str) -> str:
        self.begin_pause()
        self.question = Question(text, [])
        self.browser = None
        self.in_loop(self.take_the_box)
        try:
            return self.wait_answer() or ""
        finally:
            self.close_question()

    def take_the_box(self) -> None:
        self.draft = self.buffer.text
        self.buffer.reset()
        self.wants_line = True

    def answer_lines(self) -> Answers:
        return Answers(self)

    @contextlib.contextmanager
    def showing(self, label: str, started_at: float, tokens):
        before, self.status = self.status, Status(label, started_at, tokens)
        self.status_starts = [*self.status_starts, started_at]
        self.redraw()
        try:
            yield self
        finally:
            self.status = before
            self.status_starts = self.status_starts[:-1]
            self.forget_old_pauses()
            self.redraw()

    @contextlib.contextmanager
    def working(self):
        with self.lock:
            self.busy = True
        try:
            yield
        finally:
            self.finish_work()

    def finish_work(self) -> None:
        while True:
            try:
                with self.lock:
                    self.busy = self.sending = self.can_cut = self.cut_sent = False
                    self.writes = {}
                    self.messages.end_turn()
                self.redraw()
                return
            except KeyboardInterrupt:
                continue

    def restore_queued(self, texts: list[str]) -> None:
        self.messages.restore(texts)
        self.redraw()

    def take_queued(self, wanted) -> list[str]:
        taken = self.messages.take_steers(wanted)
        for text in taken:
            self.show_request(text)
        return taken

    def next_message(self, ready=None):
        while not self.leaving:
            try:
                return self.messages.get(timeout=POLL_SECONDS)
            except queue.Empty:
                if ready is not None and ready():
                    return wake.WOKEN
        return None

    def show_request(self, text: str) -> None:
        theme = getattr(self.host, "theme", look.Theme(colour=False))
        shown = look.user_block(text, self.room(), theme)
        gap = [""] if self.scroll.last_line else []
        self.scroll.write("\n".join(gap + shown) + "\n")

    def room(self) -> int:
        if self.app is not None and self.app.is_running:
            return max(self.app.output.get_size().columns - 1, 1)
        return wrap.room()

    def choice_rows(self, limit: int = CHOICE_ROWS) -> int:
        if self.app is not None and self.app.is_running:
            return min(limit, max(self.app.output.get_size().rows - CHOICE_FRAME_ROWS, LEAST_CHOICE_ROWS))
        return limit

    def browser_text(self):
        browser = self.browser
        if browser is None:
            return []
        inner = max(self.room() - 2 - 2 * PANEL_PADDING, 1)
        body = []
        for text, _number in browser.window(self.choice_rows(BROWSER_ROWS)):
            body.append([("class:selected" if text.startswith(POINTER) else "", clipped_cells(text, inner))])
        return lines_to_fragments(panel_lines(browser.title, body, self.room()))

    def slider_text(self):
        state = self.sliding
        if state is None:
            return []
        inner = max(self.room() - 2 - 2 * PANEL_PADDING, 1)
        shown = state.slider.lines(max(min(inner - 16, 60), 10))
        body = [[("", row)] for line in shown for row in wrap.wrapped_line(line, inner)]
        return lines_to_fragments(panel_lines(CONTEXT_TITLE, body, self.room()))

    def prompt_text(self):
        return [("", " "), ("class:prompt", prompt_line.PROMPT_MARK)]

    def placeholder(self) -> str:
        if self.wants_line:
            return ""
        return BUSY_PLACEHOLDER if self.busy else PLACEHOLDER

    def live_lines(self) -> list[str]:
        live = self.scroll.pending or self.partial
        return [live] if live else []

    def scrolled_text(self):
        return [("class:dim", SCROLLED_HINT.format(self.transcript.rows_below())[:self.room()])]

    def queued_text(self):
        room = self.room()
        texts = self.queued
        rows = [queued_row(text, self.queued_hints(text, number == len(texts)), room, self.sending)
                for number, text in enumerate(texts, 1)]
        if self.messages.held:
            rows.append(HELD_HINT[:room])
        return [("class:dim", "\n".join(rows))]

    def queued_hints(self, text: str, is_last: bool) -> list[str]:
        waits = self.busy and not self.sending and not conversation.is_plain_text(text)
        hints = [WAITS_HINT] if waits else []
        return hints + [hint for hint in [self.send_hint()] if is_last and hint]

    def send_hint(self) -> str:
        if not self.takes_sends():
            return ""
        if not self.sending:
            return SEND_HINT
        if self.cut_sent:
            return SENDING_NOW
        return SENDING_AFTER.format(WRITES_JOIN.join(dict.fromkeys(list(self.writes.values()))) or agent.STEP)

    def status_text(self):
        status = self.status
        if status is None:
            return []
        frame = int(self.clock() * FRAMES_PER_SECOND)
        seconds = self.clock() - status.started_at - self.paused_since(status.started_at)
        spinner, label, details = status_parts(frame, seconds, status.label, status.tokens(), self.room())
        return [("class:spinner", spinner), ("", " "), ("class:status-label", label), ("class:dim", details)]

    def question_text(self):
        question = self.question
        if question is None:
            return []
        if not question.choices:
            return [("class:accent", question.text)]
        width = self.room()
        inner = max(width - 2 - 2 * PANEL_PADDING, 1)
        body = [[("class:question", line)] for line in wrap.wrapped_line(question.text, inner)]
        body.append([])
        if question.searchable:
            body.append([("class:dim", f"{FILTER_LABEL}{question.typed_filter}")])
        shown = question.shown()
        if question.searchable and not shown:
            body.append([("class:dim", NOTHING_MATCHES)])
        position = shown.index(question.selected) if question.selected in shown else 0
        for index in (shown[place] for place in window_around(position, len(shown), self.choice_rows())):
            key, meaning = question.choices[index]
            chosen = index == question.selected
            choice = f"{POINTER if chosen else ' '} {key}  {meaning}"
            hang = " " * (len(key) + CHOICE_HANG)
            body.extend([("class:selected" if chosen else "", line)] for line in wrap.wrapped_line(choice, inner, hang))
        return lines_to_fragments(panel_lines(QUESTION_TITLE, body, width))

    def menu_text(self):
        state = self.buffer.complete_state
        if state is None or not state.completions:
            return []
        selected = state.complete_index or 0
        shown = window_around(selected, len(state.completions), MENU_ROWS)
        width = max(len(state.completions[index].display_text) for index in shown) + suggest.NAME_GAP
        rows = []
        for index in shown:
            completion = state.completions[index]
            name = f"{suggest.MENU_INDENT}{completion.display_text:{width}}"
            rows.append(("class:selected" if index == selected else "", name))
            rows.append(("class:meaning", f"{completion.display_meta_text}"[:max(self.room() - len(name), 0)]))
            rows.append(("", "\n"))
        return rows[:-1]

    def bar_text(self):
        room = self.room()
        if self.quit_is_armed():
            return [("class:dim", QUIT_HINT)]
        if self.wants_line:
            return [("class:dim", LINE_HINT)]
        browser = self.browser
        if browser is not None:
            return [("class:dim", fitted_hint(*browser.hints, room))]
        if self.question is not None and self.question.searchable:
            return [("class:dim", fitted_hint(SEARCH_HINT, SHORT_SEARCH_HINT, room))]
        if self.question is not None:
            return [("class:dim", fitted_hint(CHOICE_HINT, SHORT_CHOICE_HINT, room))]
        if self.shortcuts_open:
            return [("class:dim", fitted_hint(SHORTCUTS_HINT, SHORT_SHORTCUTS_HINT, room))]
        details = getattr(self.host, "footer_details", lambda: ("", "", None))
        model, branch, context_room = details()
        width = self.room()
        slow = getattr(self.host, "slow_note", lambda: "")()
        left, right = footer_pieces(self.host.mode(), self.host.shared(), model, branch, context_room, width, slow)
        filler = " " * max(width - fragment_width(left) - fragment_width(right), 0)
        return left + [("", filler)] + right

    def shortcuts_text(self):
        columns = look.shortcut_columns(self.room())
        key_width = max(len(key) for key, _meaning in look.SHORTCUTS) + 1
        meaning_width = max(len(meaning) for _key, meaning in look.SHORTCUTS) + look.SHORTCUT_GAP
        rows = []
        for row in range(len(columns[0])):
            line = [("", prompt_line.BAR_INDENT)]
            for column in columns:
                if row < len(column):
                    key, meaning = column[row]
                    line += [("class:key", key.ljust(key_width)), ("class:dim", meaning.ljust(meaning_width))]
            rows.append(line)
        return lines_to_fragments(rows)

