import bisect
import re
import threading
from dataclasses import dataclass

from arty_cli import agent, look, notify, permissions, receipts, tools, wrap

OUTPUT_TOOLS = ("run_command", "command_output", "search", "list_files", "terminal_start", "terminal_send",
                "terminal_read", "terminal_handover")
SHOWN_OUTPUT_ROWS = 3
SHOWN_DIFF_ROWS = 12
EXPAND_HINT = "ctrl+o or /last to see all"
EXIT_LINE = re.compile(r"^\[exit code (-?\d+)\]$")
CONTROL_SEQUENCE = re.compile(r"(?:\033[P\]X^_]|[\x90\x98\x9d\x9e\x9f])[^\x07\x1b\x9c]*(?:\x07|\033\\|\x9c)?"
                              r"|(?:\033\[|\x9b)[0-?]*[ -/]*[@-~]|\033[@-_]|[\x00-\x08\x0b-\x1f\x7f-\x9f]"
                              r"|[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
ESCAPE_MARK = "\u241b"
HIDDEN_MARK = "\ufffd"
ESCAPE_STARTS = ("\033", "\x90", "\x98", "\x9b", "\x9d", "\x9e", "\x9f")
WINDOWS_LINE_END = "\r"
TEXT_MARK = "● "
NO_STEP_YET = "No step has run yet, so there's nothing to show."
LONG_TURN_SECONDS = 30
FINISHED_TITLE = "ArtyCode finished"


MASK = "•••"
MASK_SENTINEL, STASH_OPEN, STASH_CLOSE = "\ue000", "\ue002", "\ue003"
SENTINEL_STRIPPER = {ord(mark): None for mark in (MASK_SENTINEL, STASH_OPEN, STASH_CLOSE)}
STASH_REFERENCE = re.compile(f"{STASH_OPEN}(\\d+){STASH_CLOSE}")
STASHED_SHAPES = re.compile(r"\[hidden\]|\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b"
                            r"|\"tokenizer[\w.-]{0,40}\"[ \t]{0,20}:[ \t]{0,20}\"[^\"\n]{0,200}\""
                            r"|\"[\w.-]{0,80}\"[ \t]{0,20}:[ \t]{0,20}(?:-?\d+(?:\.\d+)?|true|false|null)(?![\w.])")
PRIVATE_KEY_LABEL = r"[A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?"
PRIVATE_KEY_HEADER = re.compile(rf"-----BEGIN {PRIVATE_KEY_LABEL}-----")
PRIVATE_KEY_FOOTER = re.compile(rf"-----END {PRIVATE_KEY_LABEL}-----")
ESCAPED_NEWLINE_START = re.compile(r"\\r?\\n")
NUMBERED_LINES = re.compile(r"(?:\r?\n[ \t]{0,12}\d{1,9}\t[^\n]*)+")
QUOTED_KEY_LINES = re.compile(r"(?:\r?\n[^\n\"'`]*[\"'`][A-Za-z0-9+/]{16,}[^\n]*)+")
QUOTED_HEADER_NEIGHBOURS = frozenset("\"'`)]}>,;")
JSON_WEB_TOKEN = re.compile(r"eyJ[\w-]+\.eyJ[\w-]+\.[\w-]+")
JSON_SECRET_VALUE = re.compile(r"(\"[\w.-]{0,40}(?:password|passwd|secret|token(?!s\b|ize)|api[_-]?key|private[_-]?key)"
                               r"[\w.-]{0,40}\"[ \t\r\n]{0,200}:[ \t\r\n]{0,200})\"(?:[^\"\\]|\\.)*\"", re.I)
JSON_SECRET_NUMBER = re.compile(r"(\"[\w.-]{0,40}"
                                r"(?P<secret>password|passwd|secret|token(?!(?-i:s(?![a-z])|S(?![A-Za-z]))|ize)"
                                r"|api[_-]?key|private[_-]?key)"
                                r"(?P<after_secret>[\w.-]{0,40})\"[ \t\r\n]{0,200}:[ \t\r\n]{0,200})"
                                r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?![\w.])", re.I)
PASSWORD_FILE_HASH = re.compile(r"(?m)^([ \t]*[^\s:]+:)(?:\$(?:apr1|1|5|6|y|2[abxy])\$\S+|\{SHA\}\S+)")
WIFI_PRE_SHARED_KEY = re.compile(r"(?mi)^([ \t]*(?:wpa_)?psk[ \t]*=[ \t]*)(?:\"[^\"\n]*\"|[^\s()\"]+)[ \t]*$")
KEY_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
READABLE_NUMBER_WORDS = frozenset({"length", "lengths", "len", "count", "counts", "limit", "limits", "size", "sizes",
                                   "age", "ttl", "usage"})
EXPIRY_WORD_START = "expir"
SECRET_SOUNDING_WORDS = frozenset({"salt", "seed", "pin", "hash", "code", "otp", "nonce", "key", "secret", "serial"})
NETRC_PASSWORDS = (
    re.compile(r"(\bmachine[ \t]+[^\s.]*\.\S*[ \t]+(?:login[ \t]+\S+[ \t]+)?password[ \t]+)\S+"),
    re.compile(r"(\bmachine[ \t]+\S+[ \t]+password[ \t]+)(?=\S*[^a-z\s]|\S{8})\S+"),
    re.compile(r"(\b(?:machine[ \t]+\S+|default)[ \t]+login[ \t]+\S+[ \t]+password[ \t]+)\S+"),
    re.compile(r"(\blogin[ \t]+\S+[ \t]*\r?\n[ \t]*password[ \t]+)\S+"),
    re.compile(r"(\bmachine[ \t]+\S+[ \t]*\r?\n[ \t]*password[ \t]+)\S+"),
)
PGPASS_FIELD = r"(?:[^\s:\\]|\\\S)+"
PGPASS_PORT = r"(?:[1-9]\d{0,3}|[1-5]\d{4}|6[0-4]\d{3}|65[0-4]\d{2}|655[0-2]\d|6553[0-5]|\*)"
PGPASS_PASSWORD = re.compile(rf"(?m)^([ \t]*(?!\d+:)(?:[^\s:#\\]|\\\S)(?:[^\s:\\]|\\\S)*:{PGPASS_PORT}:"
                             rf"{PGPASS_FIELD}:{PGPASS_FIELD}:)(?:[^\s:\\]|\\\S){{6,}}[ \t]*$")
BARE_AWS_SECRET = re.compile(r"(?m)^([ \t]*(?:[\w ]{0,30}[:=][ \t]*)?)(?=[A-Za-z0-9/+]*\d)(?=[A-Za-z0-9/+]*[a-z])"
                             r"(?=[A-Za-z0-9/+]*[A-Z])[A-Za-z0-9/+]{40}[ \t]*$")


@dataclass(frozen=True)
class Step:
    label: str
    name: str
    arguments: dict
    result: str


def readable(text: str) -> str:
    return CONTROL_SEQUENCE.sub("", text)


def control_mark(found) -> str:
    return ESCAPE_MARK if found.group(0).startswith(ESCAPE_STARTS) else HIDDEN_MARK


def marked(text: str) -> str:
    lines = text.split("\n")
    return "\n".join(CONTROL_SEQUENCE.sub(control_mark, line.removesuffix(WINDOWS_LINE_END)) for line in lines)


HIDDEN_CHARACTERS = ("\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufe00-\ufe0f\ufeff"
                     "\U000e0000-\U000e007f")
ESCAPED_START = f"[\\x00-\\x08\\x0b-\\x1f\\x7f-\\x9f{HIDDEN_CHARACTERS}]"
ESCAPED_TEXT = re.compile(f"{CONTROL_SEQUENCE.pattern}|[{HIDDEN_CHARACTERS}]")
LOOKS_LIKE_AN_ESCAPE = re.compile(r"\\(?=\\|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|" + ESCAPED_START + ")")


def escaped_char(char: str) -> str:
    if ord(char) < 0x20 or 0x7f <= ord(char) <= 0x9f:
        return f"\\x{ord(char):02x}"
    return f"\\U{ord(char):08x}" if ord(char) > 0xffff else f"\\u{ord(char):04x}"


def escaped_match(found) -> str:
    return "".join(escaped_char(char) if ESCAPED_TEXT.fullmatch(char) else char for char in found.group(0))


def marked_exactly(text: str) -> str:
    lines = text.split("\n")
    return "\n".join(ESCAPED_TEXT.sub(escaped_match, LOOKS_LIKE_AN_ESCAPE.sub(r"\\\\", line.removesuffix(WINDOWS_LINE_END)))
                     for line in lines)


def concealed(text: str) -> str:
    text = readable(text).translate(SENTINEL_STRIPPER)
    stashed: list[str] = []
    text = hidden_private_keys(text, stashed)
    for pattern in (JSON_WEB_TOKEN, JSON_SECRET_VALUE):
        text = pattern.sub(masked_value, text)
    text = JSON_SECRET_NUMBER.sub(masked_unless_a_readable_number, text)
    for pattern in (*NETRC_PASSWORDS, PGPASS_PASSWORD, BARE_AWS_SECRET, PASSWORD_FILE_HASH, WIFI_PRE_SHARED_KEY):
        text = pattern.sub(masked_value, text)
    text = STASHED_SHAPES.sub(lambda found: stash(stashed, found.group(0)), text)
    text = receipts.scrubbed(text, keep_git_hashes=True, limit=max(len(text), 1))
    text = text.replace(receipts.HIDDEN, MASK).replace(MASK_SENTINEL, MASK)
    return STASH_REFERENCE.sub(lambda found: stashed[int(found.group(1))], text)


def stash(stashed: list[str], shape: str) -> str:
    stashed.append(shape)
    return f"{STASH_OPEN}{len(stashed) - 1}{STASH_CLOSE}"


def masked_value(found) -> str:
    kept = found.group(1) if found.re.groups else ""
    return kept + MASK_SENTINEL


def masked_unless_a_readable_number(found) -> str:
    return found.group(0) if names_a_readable_number(found) else masked_value(found)


def names_a_readable_number(found) -> bool:
    words = words_after_the_secret(found)
    if SECRET_SOUNDING_WORDS.intersection(words):
        return False
    return any(word in READABLE_NUMBER_WORDS or word.startswith(EXPIRY_WORD_START) for word in words)


def words_after_the_secret(found) -> list[str]:
    glued_to_the_secret = found.group("secret")[-1] + found.group("after_secret")
    return [word.lower() for word in KEY_WORD.findall(glued_to_the_secret)[1:]]


def hidden_private_keys(text: str, stashed: list[str]) -> str:
    footers = list(PRIVATE_KEY_FOOTER.finditer(text))
    starts = [footer.start() for footer in footers]
    kept, cursor = [], 0
    for header in PRIVATE_KEY_HEADER.finditer(text):
        if header.start() < cursor:
            continue
        position = bisect.bisect_left(starts, header.end())
        if position < len(footers):
            kept += [text[cursor:header.start()], stash(stashed, header.group(0)), f"\n{MASK_SENTINEL}\n",
                     stash(stashed, footers[position].group(0))]
            cursor = footers[position].end()
            continue
        kept += [text[cursor:header.start()], stash(stashed, header.group(0))]
        hidden_until = unterminated_key_end(text, header.end())
        kept.append(f"\n{MASK_SENTINEL}" if hidden_until > header.end() else "")
        cursor = max(hidden_until, header.end())
    return "".join(kept) + text[cursor:]


def unterminated_key_end(text: str, start: int) -> int:
    if start >= len(text):
        return start
    is_quoted = text[start] in QUOTED_HEADER_NEIGHBOURS
    if is_quoted or ESCAPED_NEWLINE_START.match(text, start):
        line_end = text.find("\n", start)
        line_end = len(text) if line_end < 0 else line_end
        quoted_body = QUOTED_KEY_LINES.match(text, line_end)
        return quoted_body.end() if quoted_body else (start if is_quoted else line_end)
    numbered = NUMBERED_LINES.match(text, start)
    return numbered.end() if numbered else len(text)


def output_of(name: str, result: str) -> tuple[str, bool]:
    lines = result.rstrip("\n").splitlines()
    ending = EXIT_LINE.match(lines[-1].strip()) if lines else None
    if name == "run_command" and ending:
        return "\n".join(lines[:-1]).rstrip("\n"), ending.group(1) != "0"
    return result, result.startswith("Error")


def call_details(call: dict) -> tuple[str, dict]:
    name, arguments, _problem = agent.call_parts(call)
    return name, arguments or {}


class View:
    def __init__(self, out, theme: look.Theme, workspace=None, notifier: notify.Notifier | None = None,
                 room=wrap.room):
        self.out = out
        self.theme = theme
        self.workspace = workspace
        self.notifier = notifier
        self.room = room
        self.lock = threading.RLock()
        self.markdown = look.Markdown(theme)
        self.typed = ""
        self.in_text = False
        self.last_line = None
        self.joined = False
        self.pending_step = None
        self.latest_label = ""
        self.previews = {}
        self.asked_previews = set()
        self.partial = None

    def write(self, lines: list[str]) -> None:
        if not lines:
            return
        self.out.write("\n".join(lines) + "\n")
        self.out.flush()
        self.last_line = lines[-1]
        self.joined = False

    def gap(self) -> None:
        if self.joined:
            self.joined = False
            return
        committed = getattr(self.out, "last_line", self.last_line)
        if committed is not None and committed.strip():
            self.write([""])

    def thought(self, text: str) -> None:
        with self.lock:
            self.settle()
            self.gap()
            self.write([self.theme.paint(readable(text), "dim")])
            self.joined = True

    def text(self, chunk: str) -> None:
        with self.lock:
            self.flush_step()
            self.typed += readable(chunk)
            while "\n" in self.typed:
                line, self.typed = self.typed.split("\n", 1)
                self.text_line(line)
            self.show_partial()

    def show_partial(self) -> None:
        if self.partial is None:
            return
        lead = (look.HANG if self.in_text else TEXT_MARK) if self.typed else ""
        self.partial(lead + self.typed)

    def text_line(self, line: str) -> None:
        rendered = self.markdown.line(line)
        if rendered is None:
            return
        if not rendered.text.strip() and not self.markdown.in_code():
            if self.in_text and getattr(self.out, "last_line", self.last_line):
                self.write([""])
            return
        width = max(self.room() - len(look.HANG), 1)
        rows = wrap.wrapped_line(rendered.text, width, rendered.hang) if rendered.wraps else [rendered.text]
        if not self.in_text:
            self.gap()
            self.in_text = True
            first, *rest = rows
            self.write([TEXT_MARK + first, *(look.HANG + row for row in rest)])
            return
        self.write([look.HANG + row for row in rows])

    def settle(self) -> None:
        with self.lock:
            if self.typed:
                self.text_line(self.typed)
                self.typed = ""
                self.show_partial()
            self.in_text = False
            self.flush_step()

    def flush_step(self) -> None:
        if self.pending_step is None:
            return
        label, self.pending_step = self.pending_step, None
        self.gap()
        self.write(look.step_line(label, look.WAITING, self.room(), self.theme))

    def step(self, label: str) -> None:
        with self.lock:
            self.settle()
            self.pending_step = concealed(label)
            self.latest_label = label

    def outcome(self, line: str, is_problem: bool) -> None:
        line = concealed(line)
        with self.lock:
            label, self.pending_step = self.pending_step, None
            self.settle()
            preview = self.previews.pop(self.latest_label, "")
            changed = bool(preview) and not is_problem and line != agent.SAID_NO
            if label is not None:
                self.gap()
                state = look.FAILED if is_problem else look.DONE
                self.write(look.step_line(label, state, self.room(), self.theme))
            result = look.result_lines(line, self.room(), self.theme, is_problem)
            if changed:
                result[-1] += " " + look.counts_text(*look.diff_counts(preview), self.theme)
            self.write(result)
            if changed and preview not in self.asked_previews:
                self.write(look.numbered_diff(preview, self.theme, SHOWN_DIFF_ROWS))
            self.asked_previews.discard(preview)

    def tool_call(self, call: dict) -> None:
        name, arguments = call_details(call)
        if name not in tools.CHANGING_TOOLS or self.workspace is None:
            return
        preview = permissions.diff_preview(self.workspace, name, arguments)
        if preview:
            self.previews[agent.step_line(name, arguments)] = preview

    def tool_result(self, call: dict, result: str) -> None:
        name, arguments = call_details(call)
        if name not in OUTPUT_TOOLS or agent.step_line(name, arguments) != self.latest_label:
            return
        output, failed = output_of(name, result)
        lines = look.output_lines(concealed(output), self.room())
        if not lines or result.startswith(permissions.REFUSED_LEAD):
            return
        with self.lock:
            self.settle()
            if failed and len(lines) > SHOWN_OUTPUT_ROWS + 1:
                hidden = len(lines) - SHOWN_OUTPUT_ROWS
                more = self.theme.paint(f"{look.RESULT_HANG}{look.ELLIPSIS} {hidden} lines above ({EXPAND_HINT})", "dim")
                self.write([more, *(self.theme.paint(row, "dim") for row in lines[-SHOWN_OUTPUT_ROWS:])])
                return
            shown, hidden = look.collapsed([self.theme.paint(row, "dim") for row in lines], SHOWN_OUTPUT_ROWS,
                                           self.theme, EXPAND_HINT)
            self.write(shown)

    def question_diff(self, preview: str) -> None:
        with self.lock:
            self.settle()
            self.asked_previews.add(preview)
            self.write(look.numbered_diff(marked(preview), self.theme))

    def full_step(self, step: Step) -> None:
        with self.lock:
            self.settle()
            self.gap()
            self.write(look.step_line(concealed(step.label), look.WAITING, self.room(), self.theme))
            output, _failed = output_of(step.name, step.result)
            body = look.output_lines(concealed(output), self.room()) or [f"{look.RESULT_HANG}(no output)"]
            self.write(body)

    def user_request(self, text: str) -> list[str]:
        return look.user_block(text, self.room(), self.theme)

    def alert(self, title: str, text: str) -> None:
        if self.notifier is not None:
            self.notifier.notice(title, text)

    def turn_finished(self, seconds: float, summary: str) -> None:
        if seconds >= LONG_TURN_SECONDS:
            self.alert(FINISHED_TITLE, summary)
