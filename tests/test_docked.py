import io
import json
import os
import shlex
import sys
import threading
import time
from pathlib import Path

import pytest

from arty_cli import acp_terminal, cli, docked, look, offering, permissions, sandbox, screen, tools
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
    try:
        state = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return True
    return state[state.rindex(")") + 2] in ("Z", "X")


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
    assert workspace.terminals.get("1").is_running() is False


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
        assert session.workspace.terminals.get("1").is_running() is False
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
    def __init__(self, command: str, pending: str = ""):
        self.number = "1"
        self.command = command
        self.pending_line = pending
        self.is_shell = docked.is_shell(command)


class Asked:
    def __init__(self, answer=permissions.NO):
        self.answer = answer
        self.questions = []

    def __call__(self, question, preview="", scope=""):
        self.questions.append(question)
        return self.answer


def gate_with(tmp_path, mode=permissions.DEFAULT, terminal=None, answer=permissions.NO):
    found = tools.Workspace(tmp_path)
    if terminal is not None:
        found.terminals.found["1"] = terminal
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


def test_a_line_typed_into_a_shell_is_checked_like_run_command(tmp_path):
    gate, asked = gate_with(tmp_path, terminal=Docked("bash --norc"))
    assert gate.check("terminal_send", {"terminal": "1", "text": "ls"}) is None
    assert gate.check("run_command", {"command": "ls"}) is None
    assert gate.check("terminal_send", {"terminal": "1", "text": "rm -rf build"}) == permissions.REFUSED
    assert gate.check("run_command", {"command": "rm -rf build"}) == permissions.REFUSED
    assert asked.questions[0] == asked.questions[1]


def test_the_unfinished_line_is_checked_whole(tmp_path):
    gate, asked = gate_with(tmp_path, terminal=Docked("bash", pending="ls; rm"))
    assert gate.check("terminal_send", {"terminal": "1", "text": " -rf build"}) == permissions.REFUSED
    assert "ls; rm -rf build" in asked.questions[0]


def test_a_line_typed_into_another_program_asks_and_always_lasts_for_that_terminal(tmp_path):
    gate, asked = gate_with(tmp_path, terminal=Docked("python3 -i"), answer=permissions.ALWAYS)
    assert gate.check("terminal_send", {"terminal": "1", "text": "print(1)"}) is None
    assert gate.check("terminal_send", {"terminal": "1", "text": "print(2)"}) is None
    assert len(asked.questions) == 1 and "print(1)" in asked.questions[0]


def test_keys_alone_are_not_asked_about(tmp_path):
    gate, asked = gate_with(tmp_path, terminal=Docked("python3 -i"))
    assert gate.check("terminal_send", {"terminal": "1", "text": "", "key": "ctrl-c"}) is None
    assert asked.questions == []


def test_plan_mode_starts_and_types_nothing_and_auto_never_asks(tmp_path):
    gate, _asked = gate_with(tmp_path, mode=permissions.PLAN, terminal=Docked("python3 -i"))
    assert gate.check("terminal_start", {"command": "python3 -i"}) == permissions.PLAN_REFUSAL
    assert gate.check("terminal_send", {"terminal": "1", "text": "print(1)"}) == permissions.PLAN_REFUSAL
    assert gate.check("terminal_read", {"terminal": "1"}) is None
    auto, asked = gate_with(tmp_path, mode=permissions.AUTO, terminal=Docked("python3 -i"))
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
    assert "name one" in pieces and "word4" in pieces and "name" in pieces
    assert "ab" not in pieces and "user" not in pieces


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
def test_a_docked_program_runs_in_the_sandbox_and_still_reads_a_password(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    workspace = tools.Workspace(folder)
    workspace.sandbox = sandbox.Sandbox(folder, sandbox.Choice(sandbox.ON, False))
    keyboard = PretendKeyboard(types_password)
    workspace.terminals.keyboard = keyboard
    outside = tmp_path / "outside.txt"
    try:
        walled = tools.run("terminal_start", {"command": f"touch made.txt {shlex.quote(str(outside))}",
                                              "until": "Read-only"}, workspace)
        assert (folder / "made.txt").exists() and not outside.exists()
        assert "Read-only file system" in walled
        started(workspace, PASSWORD, until="Password:")
        assert workspace.terminals.get("2").reads_hidden_input()
        handed = tools.run("terminal_handover", {"terminal": "2", "reason": "password"}, workspace)
    finally:
        workspace.stop_jobs()
    assert handed.startswith(docked.HANDED_BACK_ANSWER)
    assert MADE_UP_PASSWORD not in handed


def test_typing_into_a_program_that_stopped_reading_fails_instead_of_hanging(workspace, monkeypatch):
    monkeypatch.setattr(docked, "WRITE_WAIT_SECONDS", 0.5)
    tools.run("terminal_start", {"command": "sleep 300"}, workspace)
    for _round in range(40):
        result = tools.run("terminal_send", {"terminal": "1", "text": "y" * 2000, "wait_seconds": 0}, workspace)
        if result.startswith("Error:"):
            break
    assert "isn't taking its input" in result
    assert "[terminal 1 stopped]" in tools.run("terminal_stop", {"terminal": "1"}, workspace)
