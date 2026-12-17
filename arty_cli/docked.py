import codecs
import contextlib
import copy
import os
import re
import select
import shlex
import struct
import subprocess
import sys
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from typing import NamedTuple

SUPPORTED = os.name == "posix"
TOOL_NAMES = ("terminal_start", "terminal_send", "terminal_read", "terminal_handover", "terminal_stop")
START_TOOL, SEND_TOOL, READ_TOOL, HANDOVER_TOOL, STOP_TOOL = TOOL_NAMES
FREE_TOOLS = (READ_TOOL, HANDOVER_TOOL, STOP_TOOL)
MAX_TERMINALS = 3
MAX_KEPT_LINES = 5000
MAX_LINE_CHARS = 2000
MAX_SEND_CHARS = 4000
MAX_PENDING_ESCAPE = 4096
MAX_HELD_BYTES = 1_000_000
READ_BYTES = 4096
ROWS, COLUMNS = 24, 100
TAB_STOP = 8
DEFAULT_WAIT_SECONDS = 2
QUIET_SECONDS = 0.5
POLL_SECONDS = 0.03
SETTLE_SECONDS = 0.3
MOST_SETTLE_SECONDS = 2.0
STOP_WAIT_SECONDS = 5.0
EXIT_WAIT_SECONDS = 1.0
WRITE_WAIT_SECONDS = 5.0
JOIN_SECONDS = 2.0
SHOWN_ROWS = 20
MIN_MASKED_CHARS = 4
MASK = "[hidden]"
MODEL, USER = "model", "user"
HANDED_BACK, PROGRAM_ENDED = "handed back", "program ended"
ESCAPE_KEY = b"\x1b"
NAMED_KEYS = {"enter": "\r", "tab": "\t", "escape": "\x1b", "backspace": "\x7f", "space": " ",
              "up": "\x1b[A", "down": "\x1b[B", "right": "\x1b[C", "left": "\x1b[D",
              "home": "\x1b[H", "end": "\x1b[F", "pageup": "\x1b[5~", "pagedown": "\x1b[6~",
              "ctrl-c": "\x03", "ctrl-d": "\x04", "ctrl-z": "\x1a", "ctrl-l": "\x0c", "ctrl-u": "\x15"}
LINE_CLEARING_KEYS = ("ctrl-c", "ctrl-u", "enter")
TRACKED_KEYS = ("enter", "space", "ctrl-u", "ctrl-c")
SHELL_LINE_CLEAR = "\x05\x15"
SHELL_SETUP = "export HISTFILE=/dev/null INPUTRC=/dev/null; "
BASH_AT_START = re.compile(r"^((?:\w+=\S*\s+)*(?:\S*/)?bash)(?=\s|$)")
NO_LINE_EDITING = " --noediting"
INTERRUPT_KEY, END_OF_INPUT_KEY = "ctrl-c", "ctrl-d"
LINE_ENDING_INPUT = ("\r", "\n")
PLAIN_SPACE = " "
UNSEEN_CATEGORIES = frozenset({"Zs", "Zl", "Zp", "Cf", "Co", "Cn", "Cs"})
BLANK_LOOKING = frozenset(map(chr, (0x034F, 0x2800, 0x3164, 0x115F, 0x1160, 0xFFA0, 0x17B4, 0x17B5)))
DEFAULT_IGNORABLE_RANGES = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160),
                            (0x17B4, 0x17B5), (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E),
                            (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
                            (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A),
                            (0xE0000, 0xE0FFF))
CANONICAL_LINE_BYTES_BY_PLATFORM = {"linux": 4095, "darwin": 1024}
OTHER_CANONICAL_LINE_BYTES = 255
LINE_BYTES_MARGIN = 16
LINE_SETTING_SLOTS = ("VERASE", "VKILL", "VWERASE", "VEOF", "VEOL", "VEOL2", "VLNEXT", "VINTR", "VREPRINT",
                      "VDISCARD")
WATCHED_INPUT_MODES = ("IUCLC", "ISTRIP", "ICRNL", "INLCR", "IGNCR")
WATCHED_LOCAL_MODES = ("ISIG", "IEXTEN")
DISABLED_SLOT = b"\x00"
QUOTE_NEXT_KEY = "\x16"
CONTINUATION_PROMPT = "> "
SHELL_PROGRAMS = frozenset({"sh", "bash", "zsh", "fish", "dash", "ksh", "mksh", "tcsh", "csh", "ash", "busybox",
                            "pwsh", "powershell", "nu", "xonsh", "elvish", "rbash", "yash"})
SHELL_OPENERS = frozenset({"ssh", "mosh", "telnet", "su", "sudo", "doas", "pkexec", "run0", "machinectl", "nsenter",
                           "chroot", "script", "tmux", "screen", "byobu", "toolbox", "distrobox", "lxc", "lxc-attach",
                           "incus", "docker", "podman", "kubectl", "nerdctl", "flatpak-spawn", "systemd-run",
                           "expect", "unshare", "bwrap", "firejail"})
SHELL_WORD = re.compile(r"(?<![\w.-])(?:" + "|".join(sorted(map(re.escape, SHELL_PROGRAMS | SHELL_OPENERS))) +
                        r")(?:\.exe)?(?![\w.-])", re.IGNORECASE)
CONTROL_IN_TEXT = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")
HISTORY_COMMAND = re.compile(r"(?:^|[;&|(`\n]|\$\()\s*(?:\w+=\S*\s+)*(?:builtin\s+|command\s+)?(?:fc|r)(?=\s|$|[;&|)])")
QUICK_SUBSTITUTION = re.compile(r"(?:^|\n)\s*\^")
STATE_COMMAND = re.compile(r"(?:^|[;&|(`{\n]|\$\(|\bthen|\bdo|\belse)\s*(?:\w+=\S*\s+)*(?:builtin\s+|command\s+)?"
                           r"(?:alias|unalias|bind|bindkey|zle|trap|shopt|enable|source|\.|eval|setopt|unsetopt|"
                           r"stty|set\s+[-+]\w*o|hash\s+-\w*p|complete\s.*-[CF]|function\s+(?:precmd|preexec)|"
                           r"precmd|preexec)(?=\s|$|[;&|()])")
STATE_VARIABLE = re.compile(r"\b(?:PROMPT_COMMAND|PS0|PS1|PS2|PS4|BASH_ENV|ENV|INPUTRC|precmd_functions|"
                            r"preexec_functions)\b")
QUOTING = re.compile(r"[\\'\"]")
NOT_EXPANDED_AFTER_BANG = " \t\n=("
NOT_EXPANDED_BEFORE_BANG = "${["
HIDDEN_TYPING_BREAK = "\r"
NOT_HERE = ("the docked terminal needs a POSIX pseudo-terminal (Linux or macOS), which this system doesn't have; use "
            "run_command, or ask the user to run an interactive program themselves")
NO_KEYBOARD = ("there is no keyboard for the user in this run (a one-shot run, an editor connection or a helper), "
               "so the keyboard can't be handed over. Tell the user what to type and where, or carry on without it")
TOO_MANY = ("{count} docked terminals are already running, the most at once; end one with terminal_stop first "
            "(running: {running})")
NO_TERMINAL = "there is no docked terminal {number}"
NOT_RUNNING = "docked terminal {number} is not running any more ({state}); start it again with terminal_start"
HELD_BY_USER = ("the user holds the keyboard of docked terminal {number} now; wait for them to hand it back, then "
                "read it with terminal_read")
ALREADY_HELD = "the user already holds the keyboard of docked terminal {number}"
HIDDEN_INPUT_REFUSAL = ("docked terminal {number} is reading hidden input (echo is off, as at a password prompt), so "
                        "text isn't typed into it. Hand the keyboard to the user with terminal_handover; never type a "
                        "password, token or code yourself")
NOT_READING = ("docked terminal {number} isn't taking its input (the program has stopped reading what is typed); "
               "read its output or stop it")
CONTROL_REFUSAL = ("text for a docked terminal can't hold control characters or escape sequences (only \\n, which "
                   "presses Enter); press keys with key instead, one at a time")
SHELL_EDITING_WARNING = "Line editing in this shell can change what runs; this program runs what you type."
STATE_WARNING = ("Warning: this line changes how the shell reads or runs later lines (an alias, key binding, trap, "
                 "option, prompt hook or sourced file).")
CONTINUATION_WARNING = "Warning: the line ends in a backslash, so the next line joins it."
HISTORY_WARNING = "Warning: this reruns earlier shell history, so the text shown isn't what runs."
ELEVATION_WARNING = "Warning: you typed a password in this terminal; this line may run as root."
LINE_TOO_LONG_REFUSAL = ("a shell line can't reach {most} bytes: the terminal keeps at most {kept}, so a longer "
                         "line would run cut short; write long commands to a file instead")
SETTINGS_CHANGED_REFUSAL = ("this shell's line settings changed (stty, or a program that reads keys one at a time), so "
                            "typed text may not mean what it shows and ctrl-u may not clear the line; nothing but "
                            "ctrl-c is typed into it. Ask the user to reset them by typing `stty sane -istrip` "
                            "themselves (terminal_handover), or stop the terminal")
SPECIAL_CHARACTER_REFUSAL = ("the text holds a character this shell's terminal treats as a control key (set with "
                             "stty), so it is refused")
EOF_REFUSAL = ("ctrl-d in a shell hands the unfinished line to the shell without Enter, so it is sent only on an "
               "empty line ArtyCode knows: send key ctrl-u first, and not while text the user left is pending")
UNSEEN_REFUSAL = ("text for a shell can't hold characters that don't show (zero-width, direction or format "
                  "characters, or spaces other than a plain space), since the question must show what runs")
LEFT_WARNING = ("Warning: you left unfinished text in this shell during the handover; the shell may still hold it "
                "in front of this line.")
LINE_UNKNOWN_REFUSAL = ("the line in docked terminal {number} may hold text ArtyCode can't check (after a key that "
                        "edits it out of sight, such as an arrow, tab, backspace, ctrl-z or ctrl-l, or after the "
                        "user typed in it), so Enter is refused until it is cleared: send key ctrl-u, then type the "
                        "whole line")
TOO_LONG = f"text is longer than {MAX_SEND_CHARS} characters; type it in parts or write it to a file"
UNKNOWN_KEY = "key must be one of {keys}"
HANDED_BACK_NOTE = ("[the user typed in the terminal here and handed it back; what was shown while they held the "
                    "keyboard is hidden]")
HIDDEN_INPUT_NOTE = ("[the program is waiting for hidden input (echo is off, as at a password prompt): hand the "
                     "keyboard to the user with terminal_handover; never type a password, token or code yourself]")
USER_HOLDS_NOTE = "[the user holds the keyboard now; what they type and what is shown meanwhile stays hidden]"
HANDED_BACK_ANSWER = "The user typed in the terminal and handed it back."
PROGRAM_ENDED_ANSWER = "The program ended while the user held the keyboard."
NO_NEW_OUTPUT = "(no new output)"
MISSED_LINES = "... {count} earlier lines dropped ..."
HEADING = "── Terminal {number}: {command} · you have the keyboard · Esc gives it back to Arty ──"
REASON_LINE = "Arty: {reason}"
BACK_LINE = "── the keyboard is back with Arty ──"
RESET_MODES = (b"\x1b[0m\x1b[?1l\x1b>\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1005l\x1b[?1006l\x1b[?1015l"
               b"\x1b[?2004l\x1b[<u\x1b[?1049l\x1b[?25h")
CSI = re.compile(r"\x1b\[([0-?]*)[ -/]*([@-~])")
STRING_ESCAPE = re.compile(r"\x1b[\]P_^X][^\x07\x1b]*(?:\x07|\x1b\\)")
OTHER_ESCAPE = re.compile(r"\x1b[ -/]*[0-~]")
UNFINISHED_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*|[\]P_^X][^\x07]*\x1b?|[ -/]*)?\Z")
TYPED_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|O.|.)?")
SHOWN_STRING = re.compile(rb"\x1b[\]P_^X][^\x07\x1b]*(?:\x07|\x1b\\)?")
SHOWN_EIGHT_BIT = re.compile(rb"\xc2[\x80-\x9f]")
LEAD_RUN = re.compile(rb"[\x1b\xc2]{2,}")
EIGHT_BIT_LEAD = b"\xc2"
SHOWN_UNFINISHED = re.compile(rb"\x1b(?:[\]P_^X][^\x07]*\x1b?)?\Z")
ERASE_KEYS = ("\x7f", "\b")
CLEAR_LINE_KEY = "\x15"
LINE_ENDS = ("\r", "\n")


class DockedError(ValueError):
    pass


def definitions_for(platform: str) -> list[dict]:
    return [] if platform == "win32" else list(DEFINITIONS)


def program_name(command: str) -> str:
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    first = next((word for word in words if "=" not in word), "")
    return os.path.basename(first).lower().removesuffix(".exe")


def is_shell(command: str) -> bool:
    return program_name(command) in SHELL_PROGRAMS or bool(SHELL_WORD.search(command))


def reruns_history(line: str) -> bool:
    return bool(HISTORY_COMMAND.search(line) or QUICK_SUBSTITUTION.search(line)) or expands_history(line)


def expands_history(line: str) -> bool:
    quote, escaped = "", False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
        elif quote == "'":
            quote = "" if char == "'" else quote
        elif char == "\\":
            escaped = True
        elif char == "'" and not quote:
            quote = "'"
        elif char == '"':
            quote = "" if quote == '"' else '"'
        elif char == "!" and bang_expands(line, index, quote):
            return True
    return False


def bang_expands(line: str, index: int, quote: str) -> bool:
    following = line[index + 1:index + 2]
    if not following or following in NOT_EXPANDED_AFTER_BANG or (quote == '"' and following == '"'):
        return False
    return index == 0 or line[index - 1] not in NOT_EXPANDED_BEFORE_BANG


def unquoted(line: str) -> str:
    return QUOTING.sub("", line)


def changes_shell_state(line: str) -> bool:
    return any(STATE_COMMAND.search(seen) or STATE_VARIABLE.search(seen) for seen in (line, unquoted(line)))


def continues_line(line: str) -> bool:
    last = line.rstrip("\n").rsplit("\n", 1)[-1]
    return (len(last) - len(last.rstrip("\\"))) % 2 == 1


def submits(text: str, key: str, enter: bool) -> bool:
    return key == "enter" or "\n" in text or (enter and not key)


def line_known_empty(terminal) -> bool:
    return terminal.pending_line == "" and not terminal.line_unknown and not terminal.left_by_user


def only_reads_or_interrupts(terminal, text: str, key: str) -> bool:
    if text:
        return False
    return key == INTERRUPT_KEY or (key == END_OF_INPUT_KEY and line_known_empty(terminal))


def is_default_ignorable(char: str) -> bool:
    code = ord(char)
    return any(first <= code <= last for first, last in DEFAULT_IGNORABLE_RANGES)


def is_unseen(char: str) -> bool:
    if char == PLAIN_SPACE:
        return False
    return (unicodedata.category(char) in UNSEEN_CATEGORIES or char in BLANK_LOOKING
            or is_default_ignorable(char))


def has_unseen_characters(text: str) -> bool:
    return any(is_unseen(char) for char in text)


def canonical_line_bytes(platform: str) -> int:
    return CANONICAL_LINE_BYTES_BY_PLATFORM.get(platform, OTHER_CANONICAL_LINE_BYTES)


def most_shell_line_bytes(platform: str) -> int:
    return canonical_line_bytes(platform) - LINE_BYTES_MARGIN


def line_too_long_refusal(platform: str) -> str:
    return LINE_TOO_LONG_REFUSAL.format(most=most_shell_line_bytes(platform), kept=canonical_line_bytes(platform))


def too_long_for_the_terminal(line: str, platform: str) -> bool:
    most = most_shell_line_bytes(platform)
    return any(len(piece.encode("utf-8")) >= most for piece in line.split("\n"))


class LineSettings(NamedTuple):
    canonical: bool
    slots: tuple
    modes: tuple[int, int]


def mode_mask(termios_module, names: tuple[str, ...]) -> int:
    mask = 0
    for name in names:
        mask |= getattr(termios_module, name, 0)
    return mask


def line_settings_of(descriptor: int) -> LineSettings | None:
    import termios
    try:
        attributes = termios.tcgetattr(descriptor)
    except (termios.error, OSError):
        return None
    slots = [getattr(termios, name) for name in LINE_SETTING_SLOTS if hasattr(termios, name)]
    modes = (attributes[0] & mode_mask(termios, WATCHED_INPUT_MODES),
             attributes[3] & mode_mask(termios, WATCHED_LOCAL_MODES))
    return LineSettings(bool(attributes[3] & termios.ICANON), tuple(attributes[6][slot] for slot in slots), modes)


def without_line_editing(command: str) -> str:
    return BASH_AT_START.sub(lambda found: found.group(1) + NO_LINE_EDITING, command, count=1)


def typing_refusal(terminal, text: str, key: str, enter: bool) -> str:
    if CONTROL_IN_TEXT.search(text):
        return CONTROL_REFUSAL
    if not terminal.is_shell:
        return ""
    if has_unseen_characters(text):
        return UNSEEN_REFUSAL
    changed, specials = terminal.line_state()
    if changed:
        terminal.line_unknown = True
        if text or key != INTERRUPT_KEY:
            return SETTINGS_CHANGED_REFUSAL
    if any(char in specials for char in text):
        return SPECIAL_CHARACTER_REFUSAL
    if too_long_for_the_terminal(terminal.pending_line + text, sys.platform):
        return line_too_long_refusal(sys.platform)
    if key == END_OF_INPUT_KEY and not line_known_empty(terminal):
        return EOF_REFUSAL
    if terminal.line_unknown and submits(text, key, enter):
        return LINE_UNKNOWN_REFUSAL.format(number=terminal.number)
    return ""


def printable(text: str) -> str:
    return "".join(char for char in text if char >= " " and char != "\x7f" and not "\x80" <= char <= "\x9f")


class PlainScreen:
    def __init__(self, max_lines: int):
        self.max_lines = max_lines
        self.lines = deque()
        self.current = []
        self.column = 0
        self.pending = ""
        self.dropped = 0

    def finished(self) -> int:
        return self.dropped + len(self.lines)

    def feed(self, text: str) -> None:
        text, self.pending = self.pending + text, ""
        index = 0
        while index < len(text):
            char = text[index]
            if char == "\x1b":
                index = self.escape_at(text, index)
                if index < 0:
                    return
                continue
            self.put(char)
            index += 1

    def escape_at(self, text: str, index: int) -> int:
        found = CSI.match(text, index)
        if found:
            self.apply_csi(found.group(1), found.group(2))
            return found.end()
        found = STRING_ESCAPE.match(text, index)
        if found:
            return found.end()
        last = text.find("\x1b", index + 1) < 0
        if last and len(text) - index <= MAX_PENDING_ESCAPE and UNFINISHED_ESCAPE.match(text, index):
            self.pending = text[index:]
            return -1
        found = OTHER_ESCAPE.match(text, index)
        return found.end() if found else index + 1

    def put(self, char: str) -> None:
        if char == "\n":
            self.finish_line()
        elif char == "\r":
            self.column = 0
        elif char == "\b":
            self.column = max(self.column - 1, 0)
        elif char == "\t":
            self.write(" " * (TAB_STOP - self.column % TAB_STOP))
        elif char >= " " and char != "\x7f" and not "\x80" <= char <= "\x9f":
            self.write(char)

    def write(self, text: str) -> None:
        for char in text:
            if self.column >= MAX_LINE_CHARS:
                return
            if self.column < len(self.current):
                self.current[self.column] = char
            else:
                self.current.extend(" " * (self.column - len(self.current)))
                self.current.append(char)
            self.column += 1

    def apply_csi(self, parameters: str, final: str) -> None:
        count = int(parameters) if parameters.isdigit() else 0
        if final == "K":
            self.erase_in_line(count)
        elif final == "C":
            self.column = min(self.column + max(count, 1), MAX_LINE_CHARS)
        elif final == "D":
            self.column = max(self.column - max(count, 1), 0)
        elif final == "G":
            self.column = min(max(count, 1) - 1, MAX_LINE_CHARS)
        elif final == "P":
            del self.current[self.column:self.column + max(count, 1)]
        elif final == "@":
            self.current[self.column:self.column] = [" "] * min(max(count, 1), MAX_LINE_CHARS)
            del self.current[MAX_LINE_CHARS:]
        elif final == "X":
            width = min(max(count, 1), max(len(self.current) - self.column, 0))
            self.current[self.column:self.column + width] = [" "] * width

    def erase_in_line(self, how: int) -> None:
        if how == 0:
            del self.current[self.column:]
        elif how == 1:
            self.current[:self.column] = [" "] * min(self.column, len(self.current))
        elif how == 2:
            self.current = []

    def finish_line(self) -> None:
        self.lines.append("".join(self.current).rstrip())
        self.current, self.column = [], 0
        while len(self.lines) > self.max_lines:
            self.lines.popleft()
            self.dropped += 1

    def partial(self) -> str:
        return "".join(self.current)

    def since(self, line_number: int) -> tuple[str, int]:
        missed = max(self.dropped - line_number, 0)
        start = max(line_number - self.dropped, 0)
        kept = list(self.lines)[start:]
        partial = self.partial()
        return "\n".join(kept + ([partial] if partial.strip() else [])), missed

    def last_rows(self, count: int) -> list[str]:
        partial = self.partial()
        rows = list(self.lines)[-count:] + ([partial] if partial else [])
        return rows[-count:] if count > 0 else []


class ShownStream:
    def __init__(self):
        self.pending = b""

    def safe(self, data: bytes) -> bytes:
        data, self.pending = self.pending + data, b""
        data = LEAD_RUN.sub(lambda found: found.group()[-1:], data)
        start = data.rfind(ESCAPE_KEY)
        if start >= 0 and SHOWN_UNFINISHED.match(data, start):
            data, tail = data[:start], data[start:]
            self.pending = tail if len(tail) <= MAX_PENDING_ESCAPE else b""
            return SHOWN_EIGHT_BIT.sub(b"", SHOWN_STRING.sub(b"", data))
        kept = SHOWN_EIGHT_BIT.sub(b"", SHOWN_STRING.sub(b"", data))
        if kept.endswith(EIGHT_BIT_LEAD):
            self.pending = EIGHT_BIT_LEAD
            return kept[:-1]
        return kept


def typed_lines(chunks: list[str]) -> list[str]:
    lines, current = [], []
    for char in TYPED_ESCAPE.sub("", "".join(chunks)):
        if char in LINE_ENDS:
            lines.append("".join(current))
            current = []
        elif char in ERASE_KEYS:
            current = current[:-1]
        elif char == CLEAR_LINE_KEY:
            current = []
        elif char >= " ":
            current.append(char)
    return lines + ["".join(current)]


def typed_pieces(chunks: list[str]) -> set[str]:
    return {line.strip() for line in typed_lines(chunks) if len(line.strip()) >= MIN_MASKED_CHARS}


def masked(text: str, pieces: set[str]) -> str:
    for piece in sorted(pieces, key=len, reverse=True):
        text = text.replace(piece, MASK)
    return text


def set_size(descriptor: int, rows: int, columns: int) -> None:
    import fcntl
    import termios
    fcntl.ioctl(descriptor, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))


def take_controlling_terminal() -> None:
    import fcntl
    import termios
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def size_of(descriptor: int) -> tuple[int, int] | None:
    try:
        found = os.get_terminal_size(descriptor)
    except OSError:
        return None
    return found.lines, found.columns


class DockedTerminal:
    def __init__(self, number: str, command: str, process, master: int, end_process: Callable, clock=time.monotonic,
                 confined: bool = False, start_settings: LineSettings | None = None):
        self.number = number
        self.command = command
        self.is_shell = is_shell(command)
        self.confined = confined
        self.line_unknown = False
        self.handed_over = False
        self.user_left_text = False
        self.user_quoted_input = False
        self.left_by_user = False
        self.start_settings = start_settings
        self.process = process
        self.master = master
        self.end_process = end_process
        self.clock = clock
        self.lock = threading.Lock()
        self.user_view = PlainScreen(MAX_KEPT_LINES)
        self.model_view = PlainScreen(MAX_KEPT_LINES)
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.read_upto = 0
        self.holder = MODEL
        self.typed = []
        self.secret_pieces = set()
        self.held_output = bytearray()
        self.pending_line = ""
        self.last_output_at = clock()
        self.stopped = False
        self.closing = threading.Event()
        self.output_ended = threading.Event()
        self.give_back = threading.Event()
        self.reader = threading.Thread(target=self.collect, daemon=True)
        self.reader.start()

    def collect(self) -> None:
        try:
            while not self.closing.is_set():
                ready, _writable, _failed = select.select([self.master], [], [], POLL_SECONDS)
                if not ready:
                    continue
                try:
                    data = os.read(self.master, READ_BYTES)
                except BlockingIOError:
                    continue
                except OSError:
                    return
                if not data:
                    return
                self.take(data)
        finally:
            self.output_ended.set()
            with self.lock:
                self.closing.set()
                os.close(self.master)

    def take(self, data: bytes) -> None:
        text = self.decoder.decode(data)
        with self.lock:
            self.user_view.feed(text)
            if self.holder == MODEL:
                self.model_view.feed(text)
            elif len(self.held_output) < MAX_HELD_BYTES:
                self.held_output += data
            self.last_output_at = self.clock()

    def is_running(self) -> bool:
        return not self.stopped and self.process.poll() is None

    def state(self) -> str:
        if self.stopped:
            return "stopped"
        code = self.process.poll()
        return "running" if code is None else f"ended with exit code {code}"

    def screen_rows(self, count: int) -> list[str]:
        with self.lock:
            return self.user_view.last_rows(count)

    def local_modes(self) -> int | None:
        import termios
        with self.lock:
            if self.closing.is_set():
                return None
            try:
                return termios.tcgetattr(self.master)[3]
            except (termios.error, OSError):
                return None

    def line_settings(self) -> LineSettings | None:
        with self.lock:
            if self.closing.is_set():
                return None
            return line_settings_of(self.master)

    def line_state(self) -> tuple[bool, frozenset]:
        current = self.line_settings()
        if current is None or self.start_settings is None:
            return True, frozenset()
        specials = frozenset(slot.decode("latin-1") for slot in current.slots
                             if isinstance(slot, bytes) and slot != DISABLED_SLOT)
        drifted = (current.slots, current.modes) != (self.start_settings.slots, self.start_settings.modes)
        return not current.canonical or drifted, specials

    def reads_hidden_input(self) -> bool:
        import termios
        local = self.local_modes()
        return local is not None and not local & termios.ECHO and bool(local & termios.ICANON)

    def echo_is_off(self) -> bool:
        import termios
        local = self.local_modes()
        return local is not None and not local & termios.ECHO

    def held_by_user(self) -> bool:
        with self.lock:
            return self.holder == USER

    def write(self, data: bytes, by: str) -> None:
        deadline = self.clock() + WRITE_WAIT_SECONDS
        while data:
            data = data[self.written_now(data, by):]
            if not data:
                return
            if self.clock() > deadline:
                raise DockedError(NOT_READING.format(number=self.number))
            time.sleep(POLL_SECONDS)

    def written_now(self, data: bytes, by: str) -> int:
        with self.lock:
            if self.closing.is_set():
                raise DockedError(NOT_RUNNING.format(number=self.number, state=self.state()))
            if by == MODEL and self.holder == USER:
                raise DockedError(HELD_BY_USER.format(number=self.number))
            try:
                return os.write(self.master, data)
            except BlockingIOError:
                return 0

    def type_for_model(self, text: str, key: str = "", enter: bool = True) -> None:
        if not self.is_running():
            raise DockedError(NOT_RUNNING.format(number=self.number, state=self.state()))
        if self.held_by_user():
            raise DockedError(HELD_BY_USER.format(number=self.number))
        if len(text) > MAX_SEND_CHARS:
            raise DockedError(TOO_LONG)
        if key and key not in NAMED_KEYS:
            raise DockedError(UNKNOWN_KEY.format(keys=", ".join(NAMED_KEYS)))
        refusal = typing_refusal(self, text, key, enter)
        if refusal:
            raise DockedError(refusal)
        if text and self.reads_hidden_input():
            raise DockedError(HIDDEN_INPUT_REFUSAL.format(number=self.number))
        self.write((text.replace("\n", "\r") + self.key_sent(key, enter)).encode("utf-8"), MODEL)
        self.note_line(text, key or ("enter" if enter else ""))

    def key_sent(self, key: str, enter: bool) -> str:
        if key == "ctrl-u" and self.is_shell:
            return SHELL_LINE_CLEAR
        if key:
            return NAMED_KEYS[key]
        return "\r" if enter else ""

    def note_line(self, text: str, key: str) -> None:
        typed = (self.pending_line + text).rsplit("\n", 1)[-1]
        if key == "enter" or "\n" in text:
            self.left_by_user = False
        if key and (key not in TRACKED_KEYS or (key == INTERRUPT_KEY and self.confined)):
            self.line_unknown = True
        elif key in LINE_CLEARING_KEYS:
            typed, self.line_unknown = "", False
        elif key == "space":
            typed += " "
        self.pending_line = typed

    def type_for_user(self, data: bytes) -> None:
        hidden = self.echo_is_off()
        text = data.decode("utf-8", errors="replace")
        self.typed.append(HIDDEN_TYPING_BREAK if hidden else text)
        self.note_user_line(text)
        self.write(data, USER)

    def note_user_line(self, text: str) -> None:
        if QUOTE_NEXT_KEY in text:
            self.user_quoted_input = True
        last_end = max(text.rfind(ending) for ending in LINE_ENDING_INPUT)
        rest = text[last_end + 1:]
        self.user_left_text = bool(rest) if last_end >= 0 else self.user_left_text or bool(text)

    def take_keyboard(self, size: tuple[int, int] | None = None) -> None:
        with self.lock:
            if self.holder == USER:
                raise DockedError(ALREADY_HELD.format(number=self.number))
            if self.closing.is_set():
                raise DockedError(NOT_RUNNING.format(number=self.number, state=self.state()))
            self.holder = USER
            self.give_back.clear()
            self.held_output.clear()
            if size is not None:
                set_size(self.master, *size)

    def held_output_taken(self) -> bytes:
        with self.lock:
            data = bytes(self.held_output)
            self.held_output.clear()
        return data

    def settle(self) -> None:
        started = self.clock()
        while self.clock() - started < MOST_SETTLE_SECONDS and not self.output_ended.is_set():
            if self.clock() - max(self.last_output_at, started) >= SETTLE_SECONDS:
                return
            time.sleep(POLL_SECONDS)

    def give_keyboard_back(self, settled: bool = False) -> None:
        if not settled:
            self.settle()
        with self.lock:
            self.secret_pieces |= typed_pieces(self.typed)
            self.typed = []
            self.held_output.clear()
            self.pending_line = ""
            self.line_unknown = True
            self.handed_over = True
            unfinished = self.user_view.last_rows(1)[-1:] or [""]
            self.left_by_user = (self.user_left_text or self.user_quoted_input
                                 or unfinished[0].startswith(CONTINUATION_PROMPT))
            self.user_left_text = self.user_quoted_input = False
            self.model_view.feed(f"\r\n{HANDED_BACK_NOTE}\r\n")
            self.user_view = copy.deepcopy(self.model_view)
            self.holder = MODEL

    def peek(self) -> str:
        with self.lock:
            text, _missed = self.model_view.since(self.read_upto)
        return masked(text, self.secret_pieces)

    def unread(self) -> str:
        with self.lock:
            text, missed = self.model_view.since(self.read_upto)
            self.read_upto = self.model_view.finished()
        shown = masked(text, self.secret_pieces)
        return f"{MISSED_LINES.format(count=missed)}\n{shown}" if missed else shown

    def wait_for_output(self, seconds: float, until: str = "") -> None:
        started = self.clock()
        while self.clock() - started < seconds and not self.output_ended.is_set():
            if until and until in self.peek():
                return
            fresh = self.last_output_at > started
            if not until and fresh and self.clock() - self.last_output_at >= QUIET_SECONDS:
                return
            time.sleep(POLL_SECONDS)

    def settle_exit(self) -> None:
        if self.output_ended.is_set() and not self.stopped:
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.process.wait(timeout=EXIT_WAIT_SECONDS)

    def stop(self) -> None:
        self.stopped = True
        self.give_back.set()
        self.end_process(self.process)
        self.closing.set()
        self.reader.join(JOIN_SECONDS)


class Terminals:
    def __init__(self, end_process: Callable):
        self.end_process = end_process
        self.found = {}
        self.lock = threading.Lock()
        self.keyboard = None
        self.last_used = None
        self.count = 0

    def start(self, command: str, spawn: Callable[[int], object]) -> DockedTerminal:
        if not SUPPORTED:
            raise DockedError(NOT_HERE)
        for ended in [terminal for terminal in self.listed() if not terminal.is_running()]:
            self.forget(ended)
        with self.lock:
            running = [terminal for terminal in self.found.values() if terminal.is_running()]
            if len(running) >= MAX_TERMINALS:
                listed = ", ".join(f"{terminal.number} ({terminal.command})" for terminal in running)
                raise DockedError(TOO_MANY.format(count=len(running), running=listed))
            number = str(self.count + 1)
            terminal = started_terminal(number, command, spawn, self.end_process)
            self.count += 1
            self.found[number] = terminal
            self.last_used = number
        return terminal

    def get(self, number) -> DockedTerminal | None:
        return self.found.get(str(number).strip())

    def named(self, number) -> DockedTerminal:
        found = self.get(number)
        if found is None:
            raise DockedError(NO_TERMINAL.format(number=number))
        self.last_used = found.number
        return found

    def running(self, number) -> DockedTerminal:
        found = self.named(number)
        if not found.is_running():
            raise DockedError(NOT_RUNNING.format(number=found.number, state=found.state()))
        return found

    def listed(self) -> list[DockedTerminal]:
        with self.lock:
            return list(self.found.values())

    def shown(self) -> DockedTerminal | None:
        last = self.found.get(self.last_used or "")
        if last is not None and last.is_running():
            return last
        return next((terminal for terminal in reversed(self.listed()) if terminal.is_running()), None)

    def running_pids(self) -> list[int]:
        return [terminal.process.pid for terminal in self.listed() if terminal.is_running()]

    def stop(self, number) -> DockedTerminal:
        found = self.named(number)
        self.forget(found)
        return found

    def forget(self, terminal: DockedTerminal) -> None:
        if not terminal.stopped:
            terminal.stop()
        with self.lock:
            if self.found.get(terminal.number) is terminal:
                del self.found[terminal.number]

    def stop_all(self) -> None:
        for terminal in self.listed():
            if not terminal.stopped:
                terminal.stop()
        with self.lock:
            self.found.clear()


def started_terminal(number: str, command: str, spawn: Callable[[int], object], end_process: Callable):
    import pty
    master, follower = pty.openpty()
    try:
        set_size(master, ROWS, COLUMNS)
        os.set_blocking(master, False)
        start_settings = line_settings_of(master)
        process, confined = spawn(follower)
    except BaseException:
        os.close(master)
        raise
    finally:
        os.close(follower)
    return DockedTerminal(number, command, process, master, end_process, confined=confined,
                          start_settings=start_settings)


@contextlib.contextmanager
def raw_keys(descriptor: int):
    if not os.isatty(descriptor):
        yield
        return
    import termios
    import tty
    saved = termios.tcgetattr(descriptor)
    tty.setraw(descriptor)
    try:
        yield
    finally:
        termios.tcsetattr(descriptor, termios.TCSADRAIN, saved)


def heading(terminal: DockedTerminal, reason: str) -> bytes:
    lines = [HEADING.format(number=terminal.number, command=printable(terminal.command))]
    if reason.strip():
        lines.append(REASON_LINE.format(reason=printable(reason.strip())))
    rows = terminal.screen_rows(SHOWN_ROWS)
    return ("\r\n" + "\r\n".join(lines + rows)).encode("utf-8")


def show_held(terminal: DockedTerminal, stream: ShownStream, show: Callable[[bytes], None]) -> None:
    data = terminal.held_output_taken()
    if data:
        show(stream.safe(data))


def typed_until_handed_back(terminal: DockedTerminal, keys: int, show: Callable[[bytes], None],
                            stream: ShownStream) -> str:
    while True:
        show_held(terminal, stream, show)
        if terminal.give_back.is_set():
            return HANDED_BACK
        if terminal.process.poll() is not None or terminal.output_ended.is_set():
            return PROGRAM_ENDED
        ready, _writable, _failed = select.select([keys], [], [], POLL_SECONDS)
        if not ready:
            continue
        typed = os.read(keys, READ_BYTES)
        if not typed or typed == ESCAPE_KEY:
            return HANDED_BACK
        terminal.type_for_user(typed)


def hand_over(terminal: DockedTerminal, keys: int, show: Callable[[bytes], None], reason: str = "") -> str:
    terminal.take_keyboard(size_of(keys))
    stream = ShownStream()
    try:
        show(heading(terminal, reason))
        with raw_keys(keys):
            outcome = typed_until_handed_back(terminal, keys, show, stream)
    finally:
        terminal.settle()
        show_held(terminal, stream, show)
        terminal.give_keyboard_back(settled=True)
    show(RESET_MODES + f"\r\n{BACK_LINE}\r\n".encode("utf-8"))
    return outcome


def writer_to(descriptor: int) -> Callable[[bytes], None]:
    def write(data: bytes) -> None:
        while data:
            written = os.write(descriptor, data)
            data = data[written:]

    return write


def state_line(terminal: DockedTerminal) -> str:
    return f"[terminal {terminal.number} {terminal.state()}]"


def function(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": {"type": "object", "properties": properties,
                                                            "required": required}}}


TEXT = {"type": "string"}
NUMBER = {"type": "integer"}
WAITING = {"wait_seconds": {**NUMBER, "description": f"most seconds to wait for output (default "
                                                     f"{DEFAULT_WAIT_SECONDS})"},
           "until": {**TEXT, "description": "wait until this text shows (a prompt, say)"}}
TERMINAL = {"terminal": {**TEXT, "description": "the docked terminal's number"}}
DEFINITIONS = [
    function("terminal_start", "Start a program that needs a keyboard (a REPL, a login, an interactive installer or "
                               "prompt) in a docked terminal the user watches. It asks first like run_command and "
                               "runs where run_command would. Returns its first output; drive it with terminal_send "
                               "and terminal_read, end it with terminal_stop. Use run_command for anything that runs "
                               f"to the end by itself. At most {MAX_TERMINALS} run at once; they keep running between "
                               "requests until stopped, until the user presses Esc or until ArtyCode ends.",
             {"command": TEXT, "cwd": {**TEXT, "description": "folder in the project"}, **WAITING}, ["command"]),
    function("terminal_send", "Type into a docked terminal: text, then Enter (enter: false leaves the line "
                              "unfinished), or one named key instead of Enter. Lines typed into a shell are asked "
                              "about every time, and refused in auto mode and allow-all (use run_command there); "
                              "lines for other programs are asked about. Text holds no control characters; in a "
                              "shell, after any key but enter, space, ctrl-u or ctrl-c, or a handover, send key "
                              "ctrl-u and type the whole line before Enter, and ctrl-d only goes on an empty line. "
                              "Never type a password, token or code: when the program asks for one, use "
                              "terminal_handover. Returns the new output once the program goes quiet.",
             {**TERMINAL, "text": TEXT, "enter": {"type": "boolean", "description": "press Enter after (default true)"},
              "key": {"type": "string", "enum": list(NAMED_KEYS), "description": "a key to press after the text"},
              **WAITING}, ["terminal"]),
    function("terminal_read", "Read new output from a docked terminal, as plain text. Waits until the program goes "
                              "quiet, the until text shows, or wait_seconds pass.",
             {**TERMINAL, **WAITING}, ["terminal"]),
    function("terminal_handover", "Hand the keyboard to the user so they type into a docked terminal themselves: a "
                                  "password, a 2FA code, a login, or anything only they should type. Waits until "
                                  "they hand it back with Esc. You never see what they type or what was shown "
                                  "meanwhile, only what comes after. Say in reason what they need to do.",
             {**TERMINAL, "reason": TEXT}, ["terminal", "reason"]),
    function("terminal_stop", "Stop a docked terminal's program and everything it started.", TERMINAL, ["terminal"]),
]
OFFERED = definitions_for(sys.platform)
