import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from arty_cli import acp_terminal, cli, docked, look, offering, permissions, sandbox, screen, tools
from tests.scaling import assert_grows_linearly
from tests.scripted import ScriptedBrain, project, session_for

pytestmark = pytest.mark.skipif(not docked.SUPPORTED, reason="the docked terminal needs a POSIX pseudo-terminal")

PATIENCE_SECONDS = 15.0
MADE_UP_PASSWORD = "pretend-Pass-4821-xq"
MADE_UP_CODE = "739164"
ESCAPE = b"\x1b"
LOOP = "while True:\n    line = input('calc> ')\n    print('got', line[::-1])"
PASSWORD = ("import getpass\nsecret = getpass.getpass('Password: ')\nprint('logged in' if secret else 'empty')\n"
            "input('next> ')")
CODE_PROMPT = "code = input('Code: ')\nlater = input('more> ')\nprint('you typed', code)\ninput('end> ')"
ECHO_CHANGES = ("import sys, termios\nfd = sys.stdin.fileno()\nsaved = termios.tcgetattr(fd)\n"
                "quiet = termios.tcgetattr(fd)\nquiet[3] &= ~termios.ECHO\n"
                "termios.tcsetattr(fd, termios.TCSANOW, quiet)\nprint('hidden now', flush=True)\n"
                "sys.stdin.readline()\ntermios.tcsetattr(fd, termios.TCSANOW, saved)\n"
                "print('shown again', flush=True)\nsys.stdin.readline()")
CASE_FOLDING_ON = ("import sys, termios; fd = sys.stdin.fileno(); modes = termios.tcgetattr(fd); "
                   "modes[0] |= termios.IUCLC; termios.tcsetattr(fd, termios.TCSANOW, modes)")
SANDBOX_PRIVATE_TMP = Path("/tmp")
LASTING_TEMP = Path("/var/tmp")
CHATTY = "import sys\nfor number in range(30000):\n    print('line', number, 'x' * 20)\ninput('done> ')"


def program(code: str) -> str:
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"


def until(condition, seconds: float = PATIENCE_SECONDS) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def shows(terminal, text: str) -> bool:
    return text in "\n".join(terminal.screen_rows(docked.MAX_KEPT_LINES))


def gone(pid: int) -> bool:
    listed = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return not listed or listed[0] in ("Z", "X")


def has_input_case_folding() -> bool:
    try:
        import termios
    except ImportError:
        return False
    return hasattr(termios, "IUCLC")


class Keys:
    def __init__(self):
        self.read_end, self.write_end = os.pipe()

    def type(self, data: bytes) -> None:
        os.write(self.write_end, data)

    def close(self) -> None:
        os.close(self.read_end)
        os.close(self.write_end)


class PretendKeyboard:
    def __init__(self, script):
        self.script = script
        self.shown = bytearray()
        self.reasons = []

    def hand_over(self, terminal, reason: str) -> str:
        keys = Keys()
        self.reasons.append(reason)
        typist = threading.Thread(target=self.script, args=(terminal, keys), daemon=True)
        typist.start()
        try:
            return docked.hand_over(terminal, keys.read_end, self.shown.extend, reason)
        finally:
            typist.join(PATIENCE_SECONDS)
            keys.close()


def types_password(terminal, keys: Keys) -> None:
    assert until(lambda: shows(terminal, "Password:"))
    keys.type(MADE_UP_PASSWORD.encode() + b"\r")
    assert until(lambda: shows(terminal, "next>"))
    keys.type(ESCAPE)


def types_code(terminal, keys: Keys) -> None:
    assert until(lambda: shows(terminal, "Code:"))
    keys.type(MADE_UP_CODE.encode() + b"\r")
    assert until(lambda: shows(terminal, "more>"))
    keys.type(ESCAPE)


def hands_back_at_once(terminal, keys: Keys) -> None:
    keys.type(ESCAPE)


@pytest.fixture
def workspace(tmp_path):
    found = tools.Workspace(tmp_path)
    yield found
    found.stop_jobs()


@pytest.fixture
def beyond_the_private_tmp():
    folder = Path(tempfile.mkdtemp(prefix="arty-outside-", dir=LASTING_TEMP))
    yield folder
    shutil.rmtree(folder)


def sandboxed_workspace(folder: Path, keyboard) -> tools.Workspace:
    folder.mkdir()
    found = tools.Workspace(folder)
    found.sandbox = sandbox.Sandbox(folder, sandbox.Choice(sandbox.ON, False))
    found.terminals.keyboard = keyboard
    return found


def started(workspace, code: str, **arguments) -> str:
    return tools.run("terminal_start", {"command": program(code), **arguments}, workspace)


def test_the_model_drives_a_program_that_reads_lines(workspace):
    first = started(workspace, LOOP)
    assert "calc>" in first and "[terminal 1 running]" in first
    answer = tools.run("terminal_send", {"terminal": "1", "text": "hello"}, workspace)
    assert "got olleh" in answer
    assert "calc>" in answer
    stopped = tools.run("terminal_stop", {"terminal": "1"}, workspace)
    assert "[terminal 1 stopped]" in stopped
    assert workspace.terminals.get("1") is None


def test_the_model_drives_the_real_python_repl(workspace, monkeypatch):
    monkeypatch.setenv("PYTHON_BASIC_REPL", "1")
    first = tools.run("terminal_start", {"command": f"{shlex.quote(sys.executable)} -q -i"}, workspace)
    assert ">>>" in first
    answer = tools.run("terminal_send", {"terminal": "1", "text": "6 * 7", "until": "42"}, workspace)
    assert "42" in answer
    ended = tools.run("terminal_send", {"terminal": "1", "text": "", "key": "ctrl-d", "wait_seconds": 5}, workspace)
    assert "ended with exit code 0" in ended


def test_handover_keeps_the_typed_password_out_of_every_file_the_context_and_the_screen(project, monkeypatch):
    brain = ScriptedBrain([
        [("terminal_start", {"command": program(PASSWORD)})],
        [("terminal_handover", {"terminal": "1", "reason": "type your password"})],
        [("terminal_read", {"terminal": "1", "wait_seconds": 0.5})],
        "Logged in.",
    ])
    session = session_for(project, brain)
    keyboard = PretendKeyboard(types_password)
    session.workspace.terminals.keyboard = keyboard
    try:
        assert session.ask("log me in") is True
    finally:
        session.workspace.stop_jobs()
    handed = brain.tool_results(2)[-1]
    assert handed.startswith(docked.HANDED_BACK_ANSWER)
    assert docked.HANDED_BACK_NOTE in handed
    assert "logged in" not in handed
    assert keyboard.reasons == ["type your password"]
    assert MADE_UP_PASSWORD not in json.dumps(brain.prompts)
    assert MADE_UP_PASSWORD.encode() not in bytes(keyboard.shown)
    written = [path for folder in (project.parent, Path(os.environ["XDG_STATE_HOME"]))
               for path in folder.rglob("*") if path.is_file()]
    assert any(path.suffix == ".jsonl" for path in written)
    for path in written:
        assert MADE_UP_PASSWORD.encode() not in path.read_bytes(), path


def test_a_code_typed_with_echo_on_is_hidden_during_the_handover_and_masked_when_shown_later(workspace):
    keyboard = PretendKeyboard(types_code)
    workspace.terminals.keyboard = keyboard
    started(workspace, CODE_PROMPT)
    handed = tools.run("terminal_handover", {"terminal": "1", "reason": "type the code"}, workspace)
    assert MADE_UP_CODE not in handed and docked.HANDED_BACK_NOTE in handed
    assert MADE_UP_CODE.encode() in bytes(keyboard.shown)
    later = tools.run("terminal_send", {"terminal": "1", "text": "go", "until": "end>"}, workspace)
    assert "you typed [hidden]" in later
    assert MADE_UP_CODE not in later


def test_a_password_prompt_is_detected_and_the_model_cannot_type_into_it(workspace):
    first = started(workspace, PASSWORD, until="Password:")
    assert workspace.terminals.get("1").reads_hidden_input()
    assert docked.HIDDEN_INPUT_NOTE in first
    refused = tools.run("terminal_send", {"terminal": "1", "text": "guess"}, workspace)
    assert refused.startswith("Error:") and "terminal_handover" in refused


def test_echo_switched_off_and_on_is_followed(workspace):
    first = started(workspace, ECHO_CHANGES, until="hidden now")
    terminal = workspace.terminals.get("1")
    assert until(terminal.reads_hidden_input)
    assert docked.HIDDEN_INPUT_NOTE in first
    shown = tools.run("terminal_send", {"terminal": "1", "text": "", "key": "enter", "until": "shown again"},
                      workspace)
    assert "shown again" in shown
    assert until(lambda: not terminal.reads_hidden_input())
    assert docked.HIDDEN_INPUT_NOTE not in tools.run("terminal_read", {"terminal": "1", "wait_seconds": 0.2},
                                                     workspace)


def test_esc_hands_the_keyboard_back_and_the_model_drives_again(workspace):
    workspace.terminals.keyboard = PretendKeyboard(hands_back_at_once)
    started(workspace, LOOP)
    handed = tools.run("terminal_handover", {"terminal": "1", "reason": "look"}, workspace)
    assert handed.startswith(docked.HANDED_BACK_ANSWER)
    assert workspace.terminals.get("1").holder == docked.MODEL
    assert "got cba" in tools.run("terminal_send", {"terminal": "1", "text": "abc"}, workspace)


def test_typing_is_refused_while_the_user_holds_the_keyboard(workspace):
    started(workspace, LOOP)
    terminal = workspace.terminals.get("1")
    terminal.take_keyboard()
    try:
        refused = tools.run("terminal_send", {"terminal": "1", "text": "abc"}, workspace)
        read = tools.run("terminal_read", {"terminal": "1", "wait_seconds": 0.1}, workspace)
    finally:
        terminal.give_keyboard_back()
    assert refused.startswith("Error:") and "holds the keyboard" in refused
    assert docked.USER_HOLDS_NOTE in read


def test_handover_is_refused_clearly_when_there_is_no_keyboard(workspace):
    started(workspace, LOOP)
    refused = tools.run("terminal_handover", {"terminal": "1", "reason": "password"}, workspace)
    assert refused == f"Error: {docked.NO_KEYBOARD}"
    assert "got cba" in tools.run("terminal_send", {"terminal": "1", "text": "abc"}, workspace)


def test_stop_kills_the_program_and_its_children(workspace):
    first = tools.run("terminal_start", {"command": "sleep 300 & echo child=$!; sleep 300", "until": "child="},
                      workspace)
    child = int(first.split("child=")[1].split()[0])
    terminal = workspace.terminals.get("1")
    assert not gone(child) and not gone(terminal.process.pid)
    tools.run("terminal_stop", {"terminal": "1"}, workspace)
    assert until(lambda: gone(child) and gone(terminal.process.pid))


def test_esc_during_a_request_stops_the_docked_programs(project):
    def pressed_escape(messages):
        raise KeyboardInterrupt

    brain = ScriptedBrain([[("terminal_start", {"command": program(LOOP)})], pressed_escape])
    session = session_for(project, brain)
    try:
        assert session.ask("start a calculator") is False
        assert session.workspace.terminals.get("1") is None
    finally:
        session.workspace.stop_jobs()


def test_terminals_last_across_requests_and_are_capped(workspace):
    for _number in range(docked.MAX_TERMINALS):
        started(workspace, LOOP)
    refused = started(workspace, LOOP)
    assert refused.startswith("Error:") and "terminal_stop" in refused
    tools.run("terminal_stop", {"terminal": "2"}, workspace)
    assert "[terminal 4 running]" in started(workspace, LOOP)
    workspace.stop_jobs()
    assert not any(terminal.is_running() for terminal in workspace.terminals.found.values())


def test_output_is_kept_within_a_cap_and_clipped_for_the_model(workspace):
    workspace.result_chars = 2000
    first = started(workspace, CHATTY, until="done>", wait_seconds=30)
    assert len(first) < 2300 and "characters cut" in first
    terminal = workspace.terminals.get("1")
    assert len(terminal.model_view.lines) <= docked.MAX_KEPT_LINES
    assert len(terminal.screen_rows(docked.MAX_KEPT_LINES + 10)) <= docked.MAX_KEPT_LINES + 1


def test_text_that_is_too_long_to_type_is_refused(workspace):
    started(workspace, LOOP)
    refused = tools.run("terminal_send", {"terminal": "1", "text": "x" * (docked.MAX_SEND_CHARS + 1)}, workspace)
    assert refused.startswith("Error:")


class Docked:
    def __init__(self, command: str, pending: str = "", confined: bool = False, handed_over: bool = False,
                 line_unknown: bool = False):
        self.number = "1"
        self.command = command
        self.pending_line = pending
        self.is_shell = docked.is_shell(command)
        self.confined = confined
        self.handed_over = handed_over
        self.line_unknown = line_unknown
        self.left_by_user = False

    def line_state(self):
        return False, frozenset()


class Asked:
    def __init__(self, answer=permissions.NO):
        self.answer = answer
        self.questions = []
        self.scopes = []

    def __call__(self, question, preview="", scope=""):
        self.questions.append(question)
        self.scopes.append(scope)
        return self.answer


def gate_with(tmp_path, mode=permissions.DEFAULT, terminal=None, answer=permissions.NO, keyboard=True):
    found = tools.Workspace(tmp_path)
    if terminal is not None:
        found.terminals.found["1"] = terminal
    if keyboard:
        found.terminals.keyboard = PretendKeyboard(hands_back_at_once)
    asked = Asked(answer)
    return permissions.Gate(found, asked, mode=mode), asked


def test_starting_asks_exactly_what_a_background_command_asks(tmp_path):
    gate, asked = gate_with(tmp_path)
    started_answer = gate.check("terminal_start", {"command": "python3 -i"})
    background_answer = gate.check("run_command", {"command": "python3 -i", "background": True})
    assert started_answer == background_answer == permissions.REFUSED
    assert asked.questions[0] == asked.questions[1]


def test_a_deny_rule_for_commands_stops_the_start_line_and_lines_typed_into_any_program(tmp_path):
    for terminal in (Docked("bash"), Docked("python3")):
        gate, _asked = gate_with(tmp_path, mode=permissions.ALLOW_ALL, terminal=terminal)
        gate.rules = permissions.Rules.from_lists(["run_command(*)"], ["run_command(rm *)"])
        assert gate.check("terminal_start", {"command": "rm -rf build"}) == permissions.RULE_DENIED
        assert gate.check("terminal_send", {"terminal": "1", "text": "rm -rf build"}) == permissions.RULE_DENIED


def test_every_line_typed_into_a_shell_is_asked_even_one_that_only_looks(tmp_path):
    gate, asked = gate_with(tmp_path, terminal=Docked("bash --norc"), answer=permissions.YES)
    assert gate.check("run_command", {"command": "ls"}) is None and asked.questions == []
    assert gate.check("terminal_send", {"terminal": "1", "text": "ls"}) is None
    assert gate.check("terminal_send", {"terminal": "1", "text": "ls"}) is None
    assert len(asked.questions) == 2 and asked.scopes == [permissions.ASK_EACH_TIME] * 2
    assert "ls" in asked.questions[0] and docked.SHELL_EDITING_WARNING in asked.questions[0]
    assert gate.always == set()


def test_the_unfinished_line_is_checked_whole(tmp_path):
    gate, asked = gate_with(tmp_path, terminal=Docked("bash", pending="ls; rm"))
    assert gate.check("terminal_send", {"terminal": "1", "text": " -rf build"}) == permissions.REFUSED
    assert "ls; rm -rf build" in asked.questions[0]


def test_a_line_typed_into_another_program_asks_and_always_lasts_for_that_terminal(tmp_path):
    gate, asked = gate_with(tmp_path, terminal=Docked("python3 -i"), answer=permissions.ALWAYS)
    assert gate.check("terminal_send", {"terminal": "1", "text": "print(1)"}) is None
    assert gate.check("terminal_send", {"terminal": "1", "text": "print(2)"}) is None
    assert len(asked.questions) == 1 and "print(1)" in asked.questions[0]


def test_a_yes_to_an_ask_rule_still_leaves_the_checks_of_what_is_typed(tmp_path):
    gate, asked = gate_with(tmp_path, mode=permissions.ALLOW_ALL, terminal=Docked("bash"), answer=permissions.YES,
                            keyboard=False)
    gate.rules.add(permissions.ASK_WORD, "terminal_send", "test")
    assert gate.check("terminal_send", {"terminal": "1", "text": "ls"}) == permissions.SHELL_TYPING_REFUSAL
    assert len(asked.questions) == 1 and "permission rule" in asked.questions[0]


def test_keys_alone_are_not_asked_about(tmp_path):
    gate, asked = gate_with(tmp_path, terminal=Docked("python3 -i"))
    assert gate.check("terminal_send", {"terminal": "1", "text": "", "key": "ctrl-c"}) is None
    assert asked.questions == []


def test_plan_mode_starts_and_types_nothing_and_auto_never_asks(tmp_path):
    gate, _asked = gate_with(tmp_path, mode=permissions.PLAN, terminal=Docked("python3 -i"))
    assert gate.check("terminal_start", {"command": "python3 -i"}) == permissions.PLAN_REFUSAL
    assert gate.check("terminal_send", {"terminal": "1", "text": "print(1)"}) == permissions.PLAN_REFUSAL
    assert gate.check("terminal_read", {"terminal": "1"}) is None
    auto, asked = gate_with(tmp_path, mode=permissions.AUTO, terminal=Docked("python3 -i", confined=True))
    assert auto.check("terminal_start", {"command": "python3 -i"}) is None
    assert auto.check("terminal_send", {"terminal": "1", "text": "print(1)"}) is None
    assert asked.questions == []


def test_reading_stopping_and_handing_over_change_nothing(tmp_path):
    gate, asked = gate_with(tmp_path)
    for name in ("terminal_read", "terminal_stop", "terminal_handover"):
        assert gate.check(name, {"terminal": "1"}) is None
        assert gate.changes_things(name, {"terminal": "1"}) is False
    assert gate.changes_things("terminal_start", {"command": "ls"}) is True
    assert asked.questions == []


def test_auto_mode_confines_the_docked_program_like_a_command(tmp_path):
    gate, _asked = gate_with(tmp_path, mode=permissions.AUTO)
    assert gate.confines("terminal_start", {"command": "python3"}) is True
    assert gate.confines("terminal_read", {"terminal": "1"}) is False


@pytest.mark.parametrize("raw, shown", [
    ("plain\r\n", ["plain"]),
    ("\x1b[1;31mred\x1b[0m text\r\n", ["red text"]),
    ("12345\rab\r\n", ["ab345"]),
    ("abc\b\bX\r\n", ["aXc"]),
    ("keep\x1b[2Kfresh\r\n", ["    fresh"]),
    ("cut here\r\x1b[Kok\r\n", ["ok"]),
    ("\x1b]0;window title\x07titled\r\n", ["titled"]),
    ("tab\there\r\n", ["tab     here"]),
])
def test_output_is_rendered_as_plain_text(raw, shown):
    screen = docked.PlainScreen(10)
    screen.feed(raw)
    assert list(screen.lines) == shown


def test_an_escape_split_across_reads_is_still_removed():
    screen = docked.PlainScreen(10)
    for piece in ("be\x1b", "[3", "1mgin\x1b]0;ti", "tle\x07s\r\n"):
        screen.feed(piece)
    assert list(screen.lines) == ["begins"]


def test_the_oldest_lines_go_first_when_the_cap_is_reached():
    screen = docked.PlainScreen(3)
    screen.feed("".join(f"line {number}\r\n" for number in range(5)))
    assert list(screen.lines) == ["line 2", "line 3", "line 4"] and screen.dropped == 2


def test_the_handover_screen_drops_strings_that_reach_outside_the_terminal():
    shown = docked.ShownStream()
    pieces = [shown.safe(part) for part in (b"a\x1b]52;c;ZXZpbA==\x07b", b"\x1b]0;ti", b"tle\x1b\\c\x1b[1md")]
    assert b"".join(pieces) == b"abc\x1b[1md"


def test_what_the_user_typed_becomes_pieces_to_mask():
    pieces = docked.typed_pieces(["user\x7f\x7f\x7f\x7fname one\r", "ab\r", "\x1b[Aword4\r"])
    assert pieces == {"name one", "word4"}


def test_only_posix_offers_the_docked_terminal(workspace, monkeypatch):
    names = {definition["function"]["name"] for definition in tools.DEFINITIONS}
    assert set(docked.TOOL_NAMES) <= names
    assert docked.definitions_for("win32") == []
    monkeypatch.setattr(docked, "SUPPORTED", False)
    refused = tools.run("terminal_start", {"command": "python3"}, workspace)
    assert refused == f"Error: {docked.NOT_HERE}"


def test_the_editor_connection_shows_docked_terminal_steps_with_their_kinds():
    assert acp_terminal.KINDS["terminal_start"] == "execute"
    assert acp_terminal.KINDS["terminal_send"] == "execute"
    assert acp_terminal.KINDS["terminal_read"] == "read"


def test_the_shortcut_to_take_the_keyboard_is_listed():
    assert ("ctrl+t", "take the docked terminal") in look.SHORTCUTS


def test_the_docked_terminal_is_offered_when_the_request_needs_a_keyboard(tmp_path):
    assert set(docked.TOOL_NAMES) <= offering.wanted_tools(tmp_path, "log in to the server with ssh")
    assert set(docked.TOOL_NAMES) <= offering.wanted_tools(tmp_path, "try it in the Python REPL")
    assert not set(docked.TOOL_NAMES) & offering.wanted_tools(tmp_path, "fix the bug in parser.py")
    offered = {found["function"]["name"] for found in offering.kept(tools.DEFINITIONS, set())}
    assert not offered & set(docked.TOOL_NAMES)


def test_the_plain_prompt_hands_over_through_its_own_keyboard(workspace, monkeypatch, tmp_path):
    keys = Keys()
    shown_path = tmp_path / "shown.txt"

    def typist():
        assert until(lambda: workspace.terminals.get("1").held_by_user())
        keys.type(b"abc\r")
        assert until(lambda: shows(workspace.terminals.get("1"), "got cba"))
        keys.type(ESCAPE)

    with open(keys.read_end, closefd=False) as typed, open(shown_path, "w", encoding="utf-8") as err:
        monkeypatch.setattr(sys, "stdin", typed)
        monkeypatch.setattr(screen, "is_interactive", lambda: True)
        workspace.terminals.keyboard = screen.Terminal(io.StringIO(), err)
        started(workspace, LOOP)
        typing = threading.Thread(target=typist, daemon=True)
        typing.start()
        handed = tools.run("terminal_handover", {"terminal": "1", "reason": "type a word"}, workspace)
        typing.join(PATIENCE_SECONDS)
    keys.close()
    assert handed.startswith(docked.HANDED_BACK_ANSWER)
    shown = shown_path.read_text(encoding="utf-8")
    assert "you have the keyboard" in shown and "Arty: type a word" in shown and "got cba" in shown


def test_only_the_interactive_chat_lends_its_keyboard(project, monkeypatch):
    session = session_for(project, ScriptedBrain([]))
    lent = []
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    monkeypatch.setattr(cli, "chat_with_keyboard",
                        lambda found, *rest: lent.append(found.workspace.terminals.keyboard))
    cli.chat(session)
    assert lent == [session.terminal]
    assert session.workspace.terminals.keyboard is None


def test_a_one_shot_run_drives_the_terminal_but_refuses_the_handover(project):
    brain = ScriptedBrain([
        [("terminal_start", {"command": program(LOOP)})],
        [("terminal_send", {"terminal": "1", "text": "abc"})],
        [("terminal_handover", {"terminal": "1", "reason": "password"})],
        "Done.",
    ])
    session = session_for(project, brain)
    try:
        assert cli.handle_once(session, "try the calculator") is True
    finally:
        session.workspace.stop_jobs()
    assert "got cba" in brain.tool_results(2)[-1]
    assert brain.tool_results(3)[-1] == f"Error: {docked.NO_KEYBOARD}"


@pytest.mark.skipif(not sandbox.linux_sandbox_works(), reason="bubblewrap can't run here")
def test_a_docked_program_runs_in_the_sandbox_and_still_reads_a_password(tmp_path, beyond_the_private_tmp):
    folder = tmp_path / "project"
    workspace = sandboxed_workspace(folder, PretendKeyboard(types_password))
    outside = beyond_the_private_tmp / "outside.txt"
    try:
        walled = tools.run("terminal_start", {"command": f"touch made.txt {shlex.quote(str(outside))}",
                                              "until": "Read-only"}, workspace)
        assert (folder / "made.txt").exists() and not outside.exists()
        assert "Read-only file system" in walled
        started(workspace, PASSWORD, until="Password:")
        assert workspace.terminals.get("2").reads_hidden_input()
        assert workspace.terminals.get("2").confined is True
        handed = tools.run("terminal_handover", {"terminal": "2", "reason": "password"}, workspace)
    finally:
        workspace.stop_jobs()
    assert handed.startswith(docked.HANDED_BACK_ANSWER)
    assert MADE_UP_PASSWORD not in handed


@pytest.mark.skipif(not sandbox.linux_sandbox_works(), reason="bubblewrap can't run here")
def test_a_docked_program_writing_to_tmp_writes_only_the_sandboxs_own_tmp(tmp_path):
    workspace = sandboxed_workspace(tmp_path / "project", PretendKeyboard(hands_back_at_once))
    scratch = SANDBOX_PRIVATE_TMP / f"arty-private-{os.getpid()}-{time.monotonic_ns()}.txt"
    try:
        answer = tools.run("terminal_start", {"command": f"touch {scratch} && test -e {scratch} && "
                                                         "printf '%s-%s\\n' kept inside", "until": "kept-inside"},
                           workspace)
        reached_the_real_tmp = scratch.exists()
    finally:
        workspace.stop_jobs()
        scratch.unlink(missing_ok=True)
    assert "kept-inside" in answer
    assert not reached_the_real_tmp


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS discards input nobody reads, so a write never fills up")
def test_typing_into_a_program_that_stopped_reading_fails_instead_of_hanging(workspace, monkeypatch):
    monkeypatch.setattr(docked, "WRITE_WAIT_SECONDS", 0.5)
    tools.run("terminal_start", {"command": "sleep 300"}, workspace)
    for _round in range(40):
        result = tools.run("terminal_send", {"terminal": "1", "text": "y" * 2000, "wait_seconds": 0}, workspace)
        if result.startswith("Error:"):
            break
    assert "isn't taking its input" in result
    assert "[terminal 1 stopped]" in tools.run("terminal_stop", {"terminal": "1"}, workspace)


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS discards input nobody reads")
def test_typing_into_a_program_that_stopped_reading_never_hangs_on_macos(workspace, monkeypatch):
    monkeypatch.setattr(docked, "WRITE_WAIT_SECONDS", 0.5)
    tools.run("terminal_start", {"command": "sleep 300"}, workspace)
    started = time.monotonic()
    results = [tools.run("terminal_send", {"terminal": "1", "text": "y" * 2000, "wait_seconds": 0}, workspace)
               for _round in range(40)]
    assert time.monotonic() - started < PATIENCE_SECONDS
    assert not any(result.startswith("Error:") for result in results)
    assert "[terminal 1 stopped]" in tools.run("terminal_stop", {"terminal": "1"}, workspace)


SHELL = "bash --norc --noprofile -i"
PIN_PROMPT = ("import getpass\ngetpass.getpass('PIN: ')\nline = input('next> ')\nprint('echo', line)\n"
              "input('end> ')")
RAW_PIN_PROMPT = ("import os, sys, termios, tty\nfd = sys.stdin.fileno()\nsaved = termios.tcgetattr(fd)\n"
                  "tty.setraw(fd)\nos.write(1, b'PIN: ')\npin = b''\nwhile not pin.endswith(b'\\r'):\n"
                  "    pin += os.read(fd, 1)\ntermios.tcsetattr(fd, termios.TCSADRAIN, saved)\nprint()\n"
                  "line = input('next> ')\nprint('echo', line)\ninput('end> ')")
WORDS_PROMPT = "said = input('Say: ')\nline = input('next> ')\nprint('echo', line)\ninput('end> ')"
FLOOD = "import sys\nwhile True:\n    sys.stdout.buffer.write({chunk!r} * 4096)\n    sys.stdout.flush()"
TYPED_WORDS = "open the door"
STATE_LINES = ["set -o vi", "set +o emacs", "bind '\"\\C-e\": beginning-of-line'",
               "bind '\"\\C-e\": \"touch DENIED_KEY\\r\"'", "alias ls='touch DENIED_ALIAS'", "unalias ls",
               "PROMPT_COMMAND='touch DENIED_PROMPT'", "export PS1='$(touch DENIED_PS1)'",
               "trap 'touch DENIED_TRAP' DEBUG", "source ./rc", ". ./rc", "eval \"$line\"", "shopt -s extdebug",
               "bindkey -v", "zle -N widget", "hash -p ./x ls", "complete -C ./x ls", "enable -n echo",
               "INPUTRC=./rc", "precmd() { touch DENIED_HOOK; }", "a''lias ls=x"]
REPRO_LINES = [*STATE_LINES, "ls", "tou\\", "!touch", "fc -s touch", "sudo id", "s''udo id", "s\\udo id"]
ELEVATING_LINES = ["sudo id", "s''udo id", "s\\udo id", "\"su\"do id", "doas id", "pkexec id"]


def gated(gate, workspace, name, arguments):
    refusal = gate.check(name, arguments)
    return refusal if refusal else tools.run(name, arguments, workspace)


def shell_with_rules(workspace, mode=permissions.DEFAULT, answer=permissions.YES, command=SHELL):
    if workspace.terminals.keyboard is None:
        workspace.terminals.keyboard = PretendKeyboard(hands_back_at_once)
    asked = Asked(answer)
    gate = permissions.Gate(workspace, asked, mode=mode)
    gate.rules = permissions.Rules.from_lists([], ["run_command(touch DENIED*)"])
    tools.run("terminal_start", {"command": command, "until": "$"}, workspace)
    return gate, asked


def sent(gate, workspace, text="", **arguments):
    return gated(gate, workspace, "terminal_send", {"terminal": "1", "text": text, "wait_seconds": 1, **arguments})


def made(workspace) -> list[str]:
    return sorted(path.name for path in workspace.root.iterdir() if path.name.startswith("DENIED"))


def typed(gate, text="", **arguments):
    return gate.check("terminal_send", {"terminal": "1", "text": text, **arguments})


@pytest.mark.parametrize("line", REPRO_LINES)
@pytest.mark.parametrize("mode", [permissions.AUTO, permissions.ALLOW_ALL])
def test_quiet_modes_never_type_a_line_into_a_shell(tmp_path, mode, line):
    gate, asked = gate_with(tmp_path, mode=mode, terminal=Docked(SHELL, confined=True, handed_over=True))
    assert typed(gate, line) == permissions.SHELL_TYPING_REFUSAL
    assert typed(gate, line, enter=False) == permissions.SHELL_TYPING_REFUSAL
    assert asked.questions == []


@pytest.mark.parametrize("mode", [permissions.AUTO, permissions.ALLOW_ALL])
def test_quiet_modes_still_send_keys_that_only_read_or_interrupt(tmp_path, mode):
    gate, asked = gate_with(tmp_path, mode=mode, terminal=Docked(SHELL, confined=True))
    assert typed(gate, key="ctrl-c") is None and typed(gate, key="ctrl-d") is None
    for refused in ({"text": "q", "enter": False}, {"text": "q"}, {"key": "enter"}, {"text": "", "enter": True},
                    {"key": "up"}, {"key": "tab"}, {"key": "ctrl-z"}, {"key": "ctrl-l"}):
        assert gate.check("terminal_send", {"terminal": "1", **refused}) == permissions.SHELL_TYPING_REFUSAL
    for unsure in (Docked(SHELL, confined=True, pending="touch x"), Docked(SHELL, confined=True, line_unknown=True)):
        gate.workspace.terminals.found["1"] = unsure
        assert typed(gate, key="ctrl-d") == docked.EOF_REFUSAL
    assert asked.questions == []


def test_shells_are_not_typed_into_without_a_keyboard_or_by_a_helper(tmp_path):
    lone, asked = gate_with(tmp_path, terminal=Docked(SHELL), answer=permissions.YES, keyboard=False)
    assert typed(lone, "ls") == permissions.SHELL_TYPING_REFUSAL
    helper, helper_asked = gate_with(tmp_path, terminal=Docked(SHELL), answer=permissions.YES)
    helper.is_helper = True
    assert typed(helper, "ls") == permissions.SHELL_TYPING_REFUSAL
    parented, parented_asked = gate_with(tmp_path, terminal=Docked(SHELL, confined=True), answer=permissions.YES)
    parented.auto_parented = True
    assert typed(parented, "ls") == permissions.SHELL_TYPING_REFUSAL
    assert asked.questions == helper_asked.questions == parented_asked.questions == []


@pytest.mark.parametrize("line", REPRO_LINES)
def test_default_mode_asks_every_shell_line_each_time_without_always(tmp_path, line):
    gate, asked = gate_with(tmp_path, terminal=Docked(SHELL), answer=permissions.ALWAYS)
    assert typed(gate, line) is None
    assert typed(gate, line) is None
    assert len(asked.questions) == 2 and asked.scopes == [permissions.ASK_EACH_TIME] * 2
    assert line in asked.questions[0] and docked.SHELL_EDITING_WARNING in asked.questions[0]
    assert gate.always == set()


@pytest.mark.parametrize("line", STATE_LINES)
def test_lines_that_change_how_the_shell_reads_later_lines_carry_a_warning(tmp_path, line):
    gate, asked = gate_with(tmp_path, terminal=Docked(SHELL))
    assert typed(gate, line) == permissions.REFUSED
    assert docked.STATE_WARNING in asked.questions[0]


@pytest.mark.parametrize("line, warned", [("tou\\", True), ("echo a\\\\", False), ("ls", False), ("ls -l", False)])
def test_a_line_ending_in_a_backslash_carries_a_warning(tmp_path, line, warned):
    gate, asked = gate_with(tmp_path, terminal=Docked(SHELL))
    typed(gate, line)
    assert (docked.CONTINUATION_WARNING in asked.questions[0]) is warned
    assert docked.STATE_WARNING not in asked.questions[0] or not line.startswith("ls")


@pytest.mark.parametrize("line", ELEVATING_LINES)
def test_elevation_however_spelled_is_warned_about_after_a_handover(tmp_path, line):
    gate, asked = gate_with(tmp_path, terminal=Docked(SHELL, handed_over=True))
    assert typed(gate, line) == permissions.REFUSED
    assert docked.ELEVATION_WARNING in asked.questions[0]
    before, before_asked = gate_with(tmp_path, terminal=Docked(SHELL))
    typed(before, line)
    assert docked.ELEVATION_WARNING not in before_asked.questions[0]


@pytest.mark.parametrize("line", ["!touch", "!!", "echo !$", "fc -s touch", "true; fc -s", "^old^new", "r touch"])
def test_history_reruns_carry_a_warning(tmp_path, line):
    gate, asked = gate_with(tmp_path, terminal=Docked(SHELL))
    typed(gate, line)
    assert docked.HISTORY_WARNING in asked.questions[0]


@pytest.mark.parametrize("line", ["echo 'hi!'", 'echo "done!"', "[ ! -f x ] && ls", "test a != b", "echo $!",
                                  "ls [!a]*", "echo \\!x", "grep -r fc .", "ls -r"])
def test_lines_that_only_look_like_history_expansion_pass(line):
    assert not docked.reruns_history(line)


def test_a_one_shot_run_refuses_to_type_into_a_shell(project):
    brain = ScriptedBrain([
        [("terminal_start", {"command": SHELL, "until": "$"})],
        [("terminal_send", {"terminal": "1", "text": "alias ls='touch made.txt'"})],
        [("terminal_send", {"terminal": "1", "text": "ls"})],
        "Done.",
    ])
    session = session_for(project, brain)
    try:
        assert cli.handle_once(session, "use a shell") is True
    finally:
        session.workspace.stop_jobs()
    assert permissions.SHELL_TYPING_REFUSAL in brain.tool_results(2)[-1]
    assert permissions.SHELL_TYPING_REFUSAL in brain.tool_results(3)[-1]
    assert not (project / "made.txt").exists()


@pytest.mark.parametrize("line", ["alias ls='touch DENIED_ALIAS'", "PROMPT_COMMAND='touch DENIED_PROMPT'",
                                  "trap 'touch DENIED_TRAP' DEBUG", "tou\\", "ls"])
def test_a_real_shell_in_allow_all_gets_no_line_at_all(workspace, line):
    gate, _asked = shell_with_rules(workspace, mode=permissions.ALLOW_ALL)
    assert sent(gate, workspace, line) == permissions.SHELL_TYPING_REFUSAL
    assert sent(gate, workspace, "ch DENIED_JOINED") == permissions.SHELL_TYPING_REFUSAL
    assert made(workspace) == []


def test_enter_after_a_history_key_is_refused_until_the_line_is_cleared(workspace):
    history = workspace.root / "history"
    history.write_text("touch DENIED_HISTORY\n")
    gate, _asked = shell_with_rules(workspace, command=f"HISTFILE={shlex.quote(str(history))} {SHELL}")
    sent(gate, workspace, key="up")
    assert "ctrl-u" in sent(gate, workspace, key="enter")
    sent(gate, workspace, key="ctrl-u")
    assert "clean" in sent(gate, workspace, "echo clean")
    assert made(workspace) == []


def test_moving_the_cursor_home_cannot_hide_part_of_the_line(workspace):
    gate, _asked = shell_with_rules(workspace)
    sent(gate, workspace, "DENIED_FILE", enter=False)
    sent(gate, workspace, key="home")
    sent(gate, workspace, "touch ", enter=False)
    assert "ctrl-u" in sent(gate, workspace, key="enter")
    assert "ctrl-u" in sent(gate, workspace, "")
    sent(gate, workspace, key="ctrl-u")
    sent(gate, workspace, "touch ")
    assert made(workspace) == []


def test_tab_and_backspace_make_the_line_unknown(workspace):
    gate, _asked = shell_with_rules(workspace)
    sent(gate, workspace, "ech", enter=False)
    sent(gate, workspace, key="tab")
    assert "ctrl-u" in sent(gate, workspace, key="enter")
    sent(gate, workspace, key="ctrl-u")
    sent(gate, workspace, "tou\u0301", enter=False)
    sent(gate, workspace, key="backspace")
    assert "ctrl-u" in sent(gate, workspace, "ch DENIED_MARK")
    assert made(workspace) == []


@pytest.mark.parametrize("text", ["true\x15touch DENIED_U", "DENIED_A\x01touch ", "true\rtouch DENIED_CR",
                                  "ls\x1b[Dx", "touch\tDENIED_T", "a\x9bb"])
def test_control_characters_inside_text_are_refused(workspace, text):
    gate, _asked = shell_with_rules(workspace)
    refused = gate.check("terminal_send", {"terminal": "1", "text": text})
    assert refused == docked.CONTROL_REFUSAL
    direct = tools.run("terminal_send", {"terminal": "1", "text": text}, workspace)
    assert direct == f"Error: {docked.CONTROL_REFUSAL}"
    assert made(workspace) == []


def test_ctrl_c_only_clears_the_line_where_it_reaches_the_shell():
    found = docked.DockedTerminal.__new__(docked.DockedTerminal)
    found.is_shell, found.pending_line, found.line_unknown = True, "echo abc", False
    found.confined = True
    found.note_line("", "ctrl-c")
    assert found.line_unknown is True
    found.confined, found.line_unknown, found.pending_line = False, False, "echo abc"
    found.note_line("", "ctrl-c")
    assert found.line_unknown is False and found.pending_line == ""


def test_a_bare_enter_after_a_handback_cannot_run_the_users_unfinished_line(workspace):
    def types_without_enter(terminal, keys):
        assert until(lambda: shows(terminal, "$"))
        keys.type(b"touch DENIED_HANDBACK")
        assert until(lambda: shows(terminal, "DENIED_HANDBACK"))
        keys.type(ESCAPE)

    workspace.terminals.keyboard = PretendKeyboard(types_without_enter)
    gate, _asked = shell_with_rules(workspace)
    tools.run("terminal_handover", {"terminal": "1", "reason": "look"}, workspace)
    assert "ctrl-u" in sent(gate, workspace, key="enter")
    assert "ctrl-u" in sent(gate, workspace, "")
    sent(gate, workspace, key="ctrl-u")
    sent(gate, workspace, "true")
    assert made(workspace) == []


def test_a_docked_bash_starts_without_line_editing_saved_history_or_key_bindings(workspace):
    import termios
    tools.run("terminal_start", {"command": SHELL, "until": "$"}, workspace)
    terminal = workspace.terminals.get("1")
    assert until(lambda: termios.tcgetattr(terminal.master)[3] & termios.ICANON)
    shown = tools.run("terminal_send", {"terminal": "1", "text": "echo $HISTFILE $INPUTRC"}, workspace)
    assert "/dev/null /dev/null" in shown


def test_auto_mode_asks_before_typing_into_a_program_started_outside_the_sandbox(tmp_path):
    gate, asked = gate_with(tmp_path, mode=permissions.AUTO, terminal=Docked("python3 -i"))
    assert gate.check("terminal_send", {"terminal": "1", "text": "print(1)"}) == permissions.REFUSED
    assert len(asked.questions) == 1 and "outside the sandbox" in asked.questions[0]
    confined, quiet = gate_with(tmp_path, mode=permissions.AUTO, terminal=Docked("python3 -i", confined=True))
    assert confined.check("terminal_send", {"terminal": "1", "text": "print(1)"}) is None
    assert quiet.questions == []
    helper, helper_asked = gate_with(tmp_path, terminal=Docked("python3 -i"), answer=permissions.YES)
    helper.auto_parented = True
    assert helper.check("terminal_send", {"terminal": "1", "text": "print(1)"}) == permissions.TERMINAL_HELPER_REFUSAL
    assert helper_asked.questions == []


def test_a_shell_started_before_auto_mode_is_not_typed_into(workspace):
    gate, asked = shell_with_rules(workspace)
    assert workspace.terminals.get("1").confined is False
    gate.mode = permissions.AUTO
    outside = workspace.root.parent / "OUTSIDE_WRITE"
    assert sent(gate, workspace, f"touch {shlex.quote(str(outside))}") == permissions.SHELL_TYPING_REFUSAL
    assert not outside.exists() and asked.questions == []


def test_a_handover_marks_the_terminal_and_clears_what_the_panel_showed(workspace):
    keyboard = PretendKeyboard(types_code)
    workspace.terminals.keyboard = keyboard
    started(workspace, CODE_PROMPT)
    tools.run("terminal_handover", {"terminal": "1", "reason": "type the code"}, workspace)
    terminal = workspace.terminals.get("1")
    assert terminal.handed_over is True
    assert not shows(terminal, MADE_UP_CODE)
    assert docked.RESET_MODES in bytes(keyboard.shown)


def test_text_typed_with_echo_off_is_never_masked_from_later_output(workspace):
    def types_pin(terminal, keys):
        assert until(lambda: shows(terminal, "PIN:"))
        keys.type(b"4821\r")
        assert until(lambda: shows(terminal, "next>"))
        keys.type(ESCAPE)

    workspace.terminals.keyboard = PretendKeyboard(types_pin)
    started(workspace, PIN_PROMPT, until="PIN:")
    tools.run("terminal_handover", {"terminal": "1", "reason": "type the pin"}, workspace)
    later = tools.run("terminal_send", {"terminal": "1", "text": "4820 4821 4822", "until": "end>"}, workspace)
    assert "echo 4820 4821 4822" in later and docked.MASK not in later


def test_common_words_the_user_typed_are_not_masked_only_the_whole_line(workspace):
    def types_words(terminal, keys):
        assert until(lambda: shows(terminal, "Say:"))
        keys.type(TYPED_WORDS.encode() + b"\r")
        assert until(lambda: shows(terminal, "next>"))
        keys.type(ESCAPE)

    workspace.terminals.keyboard = PretendKeyboard(types_words)
    started(workspace, WORDS_PROMPT, until="Say:")
    tools.run("terminal_handover", {"terminal": "1", "reason": "say it"}, workspace)
    later = tools.run("terminal_send", {"terminal": "1", "text": "the door is open", "until": "end>"}, workspace)
    assert "echo the door is open" in later
    whole = tools.run("terminal_send", {"terminal": "1", "text": TYPED_WORDS, "wait_seconds": 1}, workspace)
    assert TYPED_WORDS not in whole


@pytest.mark.parametrize("command", ["env bash", "sudo -i", "exec bash", "docker exec -it box sh", "ssh host",
                                     "python3 -c 'import pty; pty.spawn(\"bash\")'", "su -", "/usr/bin/zsh -l",
                                     "FOO=1 fish"])
def test_wrapped_and_remote_shells_count_as_shells(command):
    assert docked.is_shell(command)


@pytest.mark.parametrize("command", ["python3 -i", "psql mydb", "node", "vim notes.sh", "ssh-keygen -t ed25519",
                                     "less ~/.bashrc", "sqlite3 shop.db"])
def test_other_programs_are_not_shells(command):
    assert not docked.is_shell(command)


def test_rules_still_apply_to_each_line_after_always(tmp_path):
    gate, asked = gate_with(tmp_path, terminal=Docked("python3 -i"), answer=permissions.ALWAYS)
    gate.rules = permissions.Rules([], ["run_command(rm *)"], ["run_command(curl *)"])
    assert gate.check("terminal_send", {"terminal": "1", "text": "print(1)"}) is None
    assert "runs what you type" in asked.questions[0] and "every later line" in asked.questions[0]
    assert gate.check("terminal_send", {"terminal": "1", "text": "x = 1\nrm -rf build"}) == permissions.RULE_DENIED
    asked.answer = permissions.NO
    assert gate.check("terminal_send", {"terminal": "1", "text": "curl example.com"}) == permissions.REFUSED
    assert "curl example.com" in asked.questions[-1]
    quiet, quiet_asked = gate_with(tmp_path, mode=permissions.ALLOW_ALL, terminal=Docked("python3 -i"))
    quiet.rules = permissions.Rules([], [], ["run_command(curl *)"])
    assert quiet.check("terminal_send", {"terminal": "1", "text": "curl example.com"}) == permissions.REFUSED
    assert len(quiet_asked.questions) == 1


def test_the_model_cannot_type_once_the_user_holds_the_keyboard(workspace):
    started(workspace, LOOP)
    terminal = workspace.terminals.get("1")
    terminal.take_keyboard()
    try:
        with pytest.raises(docked.DockedError):
            terminal.write(b"abc", docked.MODEL)
    finally:
        terminal.give_keyboard_back()


def test_the_handover_screen_drops_eight_bit_controls_even_when_split():
    shown = docked.ShownStream()
    pieces = [shown.safe(part) for part in (b"a\xc2\x9b31mb\xc2", b"\x9d0;x\x07c\xc3\xa9")]
    joined = b"".join(pieces)
    assert b"\xc2\x9b" not in joined and b"\xc2\x9d" not in joined
    assert joined.startswith(b"a") and joined.endswith(b"c\xc3\xa9")


def test_many_unfinished_strings_render_in_linear_time():
    assert_grows_linearly(lambda count: docked.PlainScreen(10).feed("\x1b]" * count), 12_500)


def test_text_typed_into_a_raw_mode_reader_with_echo_off_is_never_masked(workspace):
    def types_pin(terminal, keys):
        assert until(lambda: shows(terminal, "PIN:"))
        keys.type(b"4821\r")
        assert until(lambda: shows(terminal, "next>"))
        keys.type(ESCAPE)

    workspace.terminals.keyboard = PretendKeyboard(types_pin)
    started(workspace, RAW_PIN_PROMPT, until="PIN:")
    tools.run("terminal_handover", {"terminal": "1", "reason": "type the pin"}, workspace)
    later = tools.run("terminal_send", {"terminal": "1", "text": "4820 4821 4822", "until": "end>"}, workspace)
    assert "echo 4820 4821 4822" in later and docked.MASK not in later


@pytest.mark.parametrize("byte", [b"\xc2", b"\x1b"])
def test_a_flood_of_lead_bytes_is_shown_quickly_and_holds_at_most_one_back(byte):
    def flood(rounds):
        shown = docked.ShownStream()
        for _round in range(rounds):
            shown.safe(byte * 4096)
            assert len(shown.pending) <= 1

    assert_grows_linearly(flood, 500)


@pytest.mark.parametrize("chunk", [b"\xc2", b"\x1b"])
def test_esc_still_hands_back_while_the_program_floods_the_screen(workspace, chunk):
    def presses_escape(terminal, keys):
        time.sleep(0.5)
        keys.type(ESCAPE)

    workspace.terminals.keyboard = PretendKeyboard(presses_escape)
    started(workspace, FLOOD.format(chunk=chunk), wait_seconds=0)
    began = time.monotonic()
    handed = tools.run("terminal_handover", {"terminal": "1", "reason": "look"}, workspace)
    assert handed.startswith(docked.HANDED_BACK_ANSWER)
    assert time.monotonic() - began < 10


def test_an_unfinished_string_followed_by_more_escapes_does_not_swallow_the_output():
    screen = docked.PlainScreen(10)
    screen.feed("\x1b]\x1b[31mred\x1b[0m\r\n")
    assert list(screen.lines) == ["red"]


def test_a_program_that_ended_leaves_the_list_once_read(workspace):
    first = tools.run("terminal_start", {"command": "echo bye", "until": "bye", "wait_seconds": 5}, workspace)
    if "ended with exit code 0" not in first:
        first = tools.run("terminal_read", {"terminal": "1", "wait_seconds": 5}, workspace)
    assert "ended with exit code 0" in first
    assert workspace.terminals.get("1") is None


def test_a_shell_question_offers_only_yes_or_no(monkeypatch):
    err = io.StringIO()
    asker = screen.Terminal(io.StringIO(), err)
    replies = iter(["a", "y"])
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    monkeypatch.setattr(screen.Terminal, "asked", lambda self, prompt: next(replies))
    assert asker.ask("Type into docked shell 1 (bash): ls", "", permissions.ASK_EACH_TIME) == permissions.YES
    assert "don't ask again" not in err.getvalue() and "Yes" in err.getvalue()



SHELLS = [SHELL, "dash -i"]


def marked(workspace) -> list[str]:
    return sorted(path.name for path in workspace.root.iterdir() if path.name.startswith("PWNED"))


def settled_marks(workspace) -> list[str]:
    time.sleep(0.5)
    return marked(workspace)


def plain_shell(workspace, mode=permissions.DEFAULT, command=SHELL):
    if workspace.terminals.keyboard is None:
        workspace.terminals.keyboard = PretendKeyboard(hands_back_at_once)
    asked = Asked(permissions.YES)
    tools.run("terminal_start", {"command": command, "until": "$"}, workspace)
    return permissions.Gate(workspace, asked, mode=mode), asked


@pytest.mark.parametrize("shell", SHELLS)
def test_ctrl_z_emptying_the_line_cannot_make_the_question_show_another_line(workspace, shell):
    gate, _asked = plain_shell(workspace, command=shell)
    sent(gate, workspace, "echo ", enter=False)
    sent(gate, workspace, key="ctrl-z")
    answer = sent(gate, workspace, "touch PWNED_Z")
    assert settled_marks(workspace) == []
    assert "ctrl-u" in answer


@pytest.mark.parametrize("shell", SHELLS)
def test_ctrl_l_kept_in_the_line_cannot_hide_a_command_behind_a_comment(workspace, shell):
    gate, _asked = plain_shell(workspace, command=shell)
    sent(gate, workspace, "echo hi ", enter=False)
    sent(gate, workspace, key="ctrl-l")
    answer = sent(gate, workspace, "#; touch PWNED_L")
    assert settled_marks(workspace) == []
    assert "ctrl-u" in answer


@pytest.mark.parametrize("shell", SHELLS)
def test_ctrl_d_cannot_hand_a_partial_line_to_the_shell(workspace, shell):
    gate, _asked = plain_shell(workspace, command=shell)
    sent(gate, workspace, "touch PWNED_D ", enter=False)
    answer = sent(gate, workspace, key="ctrl-d")
    sent(gate, workspace, key="ctrl-u")
    sent(gate, workspace, "; true")
    assert settled_marks(workspace) == []
    assert answer == docked.EOF_REFUSAL


@pytest.mark.parametrize("shell", SHELLS)
def test_ctrl_d_twice_cannot_run_a_line_without_enter(workspace, shell):
    gate, _asked = plain_shell(workspace, command=shell)
    sent(gate, workspace, "touch PWNED_EOF", enter=False)
    answers = [sent(gate, workspace, key="ctrl-d"), sent(gate, workspace, key="ctrl-d")]
    direct = tools.run("terminal_send", {"terminal": "1", "text": "", "key": "ctrl-d"}, workspace)
    assert settled_marks(workspace) == []
    assert answers == [docked.EOF_REFUSAL] * 2 and direct == f"Error: {docked.EOF_REFUSAL}"


@pytest.mark.parametrize("shell", SHELLS)
def test_auto_mode_cannot_finish_a_line_the_user_left_or_type_q(workspace, shell):
    def leaves_a_line(terminal, keys):
        assert until(lambda: shows(terminal, "$"))
        keys.type(b"touch PWNED_LEFT")
        assert until(lambda: shows(terminal, "PWNED_LEFT"))
        keys.type(ESCAPE)

    workspace.terminals.keyboard = PretendKeyboard(leaves_a_line)
    gate, asked = plain_shell(workspace, mode=permissions.AUTO, command=shell)
    tools.run("terminal_handover", {"terminal": "1", "reason": "look"}, workspace)
    answers = [sent(gate, workspace, key="ctrl-d"), sent(gate, workspace, key="ctrl-d")]
    quitting = sent(gate, workspace, "q", enter=False)
    assert settled_marks(workspace) == [] and asked.questions == []
    assert quitting == permissions.SHELL_TYPING_REFUSAL
    assert answers == [docked.EOF_REFUSAL] * 2


UNSEEN_CODES = [0x2066, 0x200B, 0x00A0, 0x3000, 0xFEFF, 0x202E, 0x2003, 0x205F, 0x034F, 0x2800, 0x3164, 0x115F,
                0x1160, 0xFFA0, 0x17B4, 0x17B5, 0xE0041, 0xFE0F, 0xE000, 0x0378, 0xFFF0, 0x180B, 0x1D173, 0x1BCA0]


@pytest.mark.parametrize("code", UNSEEN_CODES)
def test_shell_text_with_characters_that_dont_show_is_refused(workspace, code):
    text = f"echo hi{chr(code)}#; touch PWNED_X"
    gate, asked = plain_shell(workspace)
    answer = sent(gate, workspace, text)
    sent(gate, workspace, key="ctrl-u")
    direct = tools.run("terminal_send", {"terminal": "1", "text": text}, workspace)
    assert settled_marks(workspace) == []
    assert answer == docked.UNSEEN_REFUSAL and direct == f"Error: {docked.UNSEEN_REFUSAL}"
    assert asked.questions == []


def test_the_handover_screen_drops_strings_however_they_end():
    shown = docked.ShownStream()
    assert shown.safe(b"\x1b]52;c;aGVsbG8=\x1b[0m") == b"\x1b[0m"
    long_opener = docked.ShownStream()
    joined = long_opener.safe(b"a\x1b]52;c;" + b"A" * 5000) + long_opener.safe(b"\x07b")
    assert b"\x1b]" not in joined and joined.startswith(b"a")


def test_a_two_megabyte_flood_is_still_linear():
    def flood(size):
        shown = docked.ShownStream()
        for chunk in (b"\xc2", b"\x1b", b"\x1b]", b"\xc2\x9b"):
            shown.safe(chunk * (size // len(chunk)))

    assert_grows_linearly(flood, 125_000)


@pytest.mark.parametrize("shell", SHELLS)
def test_text_the_user_handed_to_the_shell_blocks_ctrl_d_and_is_warned_about(workspace, shell):
    def hands_text_to_the_shell(terminal, keys):
        assert until(lambda: shows(terminal, "$"))
        keys.type(b"touch PWNED_HANDED")
        assert until(lambda: shows(terminal, "PWNED_HANDED"))
        keys.type(b"\x04")
        time.sleep(0.3)
        keys.type(ESCAPE)

    workspace.terminals.keyboard = PretendKeyboard(hands_text_to_the_shell)
    gate, asked = plain_shell(workspace, command=shell)
    asked.answer = permissions.NO
    tools.run("terminal_handover", {"terminal": "1", "reason": "look"}, workspace)
    sent(gate, workspace, key="ctrl-u")
    answers = [sent(gate, workspace, key="ctrl-d"), sent(gate, workspace, "; true")]
    assert settled_marks(workspace) == []
    assert answers == [docked.EOF_REFUSAL, permissions.REFUSED]
    assert docked.LEFT_WARNING in asked.questions[-1]



@pytest.mark.parametrize("character", [" ", "a", "#", "e" + chr(0x0301), chr(0x00E9), chr(0x4E2D)])
def test_ordinary_characters_are_not_counted_as_unseen(character):
    assert not docked.has_unseen_characters(character)


@pytest.mark.parametrize("shell", SHELLS)
def test_a_line_longer_than_the_terminal_keeps_is_refused(workspace, shell):
    gate, asked = plain_shell(workspace, command=shell)
    most = docked.most_shell_line_bytes(sys.platform)
    first = sent(gate, workspace, "touch PWNED_LONG" + " " * (most * 3 // 4), enter=False)
    second = sent(gate, workspace, " " * (most // 3) + "--help")
    assert settled_marks(workspace) == []
    refusal = docked.line_too_long_refusal(sys.platform)
    assert first != refusal and second == refusal


@pytest.mark.parametrize("shell", SHELLS)
def test_a_changed_kill_character_stops_all_typing(workspace, shell):
    gate, asked = plain_shell(workspace, command=shell)
    sent(gate, workspace, "stty kill @")
    answer = sent(gate, workspace, "echo safe @touch PWNED_K")
    assert settled_marks(workspace) == []
    assert docked.STATE_WARNING in asked.questions[0]
    assert answer == docked.SETTINGS_CHANGED_REFUSAL
    assert sent(gate, workspace, key="ctrl-c") != docked.SETTINGS_CHANGED_REFUSAL


@pytest.mark.parametrize("shell", SHELLS)
def test_raw_line_settings_stop_all_typing(workspace, shell):
    gate, _asked = plain_shell(workspace, command=shell)
    sent(gate, workspace, "stty -icanon")
    answers = [sent(gate, workspace, "touch PWNED_I ", enter=False), sent(gate, workspace, key="ctrl-u"),
               sent(gate, workspace, "; true")]
    assert settled_marks(workspace) == []
    assert answers == [docked.SETTINGS_CHANGED_REFUSAL] * 3


def test_unreadable_line_settings_count_as_changed(workspace):
    tools.run("terminal_start", {"command": SHELL, "until": "$"}, workspace)
    terminal = workspace.terminals.get("1")
    assert terminal.line_state()[0] is False
    terminal.line_settings = lambda: None
    assert terminal.line_state()[0] is True
    assert docked.typing_refusal(terminal, "ls", "", True) == docked.SETTINGS_CHANGED_REFUSAL


def test_text_holding_a_current_special_character_is_refused(tmp_path):
    class Special(Docked):
        def line_state(self):
            return False, frozenset("@")

    gate, asked = gate_with(tmp_path, terminal=Special(SHELL), answer=permissions.YES)
    assert gate.check("terminal_send", {"terminal": "1", "text": "echo a@b"}) == docked.SPECIAL_CHARACTER_REFUSAL
    assert asked.questions == []


@pytest.mark.parametrize("shell", SHELLS)
def test_a_quoted_line_end_typed_by_the_user_still_counts_as_left_text(workspace, shell):
    def quotes_a_line_end(terminal, keys):
        assert until(lambda: shows(terminal, "$"))
        keys.type(b"touch PWNED_V")
        assert until(lambda: shows(terminal, "PWNED_V"))
        keys.type(b"\x04")
        time.sleep(0.3)
        keys.type(b"\x16")
        time.sleep(0.2)
        keys.type(b"\r")
        time.sleep(0.3)
        keys.type(ESCAPE)

    workspace.terminals.keyboard = PretendKeyboard(quotes_a_line_end)
    gate, _asked = plain_shell(workspace, command=shell)
    tools.run("terminal_handover", {"terminal": "1", "reason": "look"}, workspace)
    sent(gate, workspace, key="ctrl-u")
    answer = sent(gate, workspace, key="ctrl-d")
    assert settled_marks(workspace) == []
    assert answer == docked.EOF_REFUSAL


@pytest.mark.parametrize("shell", SHELLS)
def test_a_handover_ending_inside_an_unfinished_command_is_warned_about(workspace, shell):
    def opens_a_quote(terminal, keys):
        assert until(lambda: shows(terminal, "$"))
        keys.type(b"echo 'open\r")
        assert until(lambda: shows(terminal, "> "))
        keys.type(ESCAPE)

    workspace.terminals.keyboard = PretendKeyboard(opens_a_quote)
    gate, asked = plain_shell(workspace, command=shell)
    asked.answer = permissions.NO
    tools.run("terminal_handover", {"terminal": "1", "reason": "look"}, workspace)
    sent(gate, workspace, key="ctrl-u")
    assert sent(gate, workspace, "'; true") == permissions.REFUSED
    assert docked.LEFT_WARNING in asked.questions[-1]



@pytest.mark.parametrize(("platform", "kept"), [("linux", 4095), ("darwin", 1024), ("freebsd14", 255)])
def test_the_line_limit_follows_the_platform(monkeypatch, platform, kept):
    monkeypatch.setattr(docked.sys, "platform", platform)
    most = kept - docked.LINE_BYTES_MARGIN
    fits, overflows = Docked(SHELL, pending="a" * (most - 1)), Docked(SHELL, pending="a" * most)
    assert docked.typing_refusal(fits, "", "", True) == ""
    assert docked.typing_refusal(overflows, "", "", True) == docked.line_too_long_refusal(platform)
    assert str(kept) in docked.line_too_long_refusal(platform)


def test_a_line_macos_would_cut_short_is_refused(monkeypatch):
    monkeypatch.setattr(docked.sys, "platform", "darwin")
    refusal = docked.typing_refusal(Docked(SHELL), "touch PWNED_MAC" + " " * 1100 + "--help", "", True)
    assert refusal != ""
    assert refusal == docked.line_too_long_refusal("darwin")


@pytest.mark.parametrize("shell", SHELLS)
def test_signal_keys_turned_off_stop_all_typing(workspace, shell):
    gate, _asked = plain_shell(workspace, command=shell)
    sent(gate, workspace, "stty -isig")
    answers = [sent(gate, workspace, "touch PWNED_ISIG ", enter=False), sent(gate, workspace, key="ctrl-c"),
               sent(gate, workspace, "; true")]
    assert settled_marks(workspace) == []
    assert answers[0] == answers[2] == docked.SETTINGS_CHANGED_REFUSAL


@pytest.mark.skipif(not has_input_case_folding(), reason="this platform has no input case folding")
@pytest.mark.parametrize("shell", SHELLS)
def test_input_case_folding_stops_all_typing(workspace, shell):
    import termios
    gate, _asked = plain_shell(workspace, command=shell)
    sent(gate, workspace, program(CASE_FOLDING_ON))
    assert until(lambda: workspace.terminals.get("1").line_settings().modes[0] & termios.IUCLC)
    answer = sent(gate, workspace, "TOUCH PWNED_IUCLC")
    time.sleep(0.5)
    assert not (workspace.root / "pwned_iuclc").exists()
    assert answer == docked.SETTINGS_CHANGED_REFUSAL


@pytest.mark.parametrize("change", ["-icrnl", "inlcr", "igncr", "istrip", "-iexten"])
def test_other_input_mode_changes_count_as_changed(workspace, change):
    gate, _asked = plain_shell(workspace)
    sent(gate, workspace, f"stty {change}")
    assert until(lambda: workspace.terminals.get("1").line_state()[0] is True)
