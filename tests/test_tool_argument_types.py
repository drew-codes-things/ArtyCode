import pytest

from arty_cli import agent, permissions, tools
from tests.test_agent import ScriptedBrain, Screen, call

WRONG_TYPES = [
    ("search", {"pattern": "x", "glob": ["*.py"]}, "glob"),
    ("search", {"pattern": "x", "glob": {"a": 1}}, "glob"),
    ("list_files", {"pattern": ["*"]}, "pattern"),
    ("read_file", {"path": "a.txt", "limit": [1]}, "limit"),
    ("read_file", {"path": "a.txt", "limit": "many"}, "limit"),
    ("run_command", {"command": "ls", "cwd": ["x"]}, "cwd"),
    ("run_command", {"command": "ls", "timeout_seconds": [1]}, "timeout_seconds"),
    ("web_fetch", {"url": ["http://example.com"]}, "url"),
    ("command_output", {"job": {"a": 1}}, "job"),
    ("todo_write", {"items": [{"text": ["x"], "status": "done"}]}, "text"),
    ("todo_write", {"items": "nope"}, "items"),
]


@pytest.mark.parametrize("name,arguments,field", WRONG_TYPES, ids=[f"{n}-{i}" for i, (n, _a, _f) in enumerate(WRONG_TYPES)])
def test_wrong_argument_types_are_told_back_by_field(tmp_path, name, arguments, field):
    (tmp_path / "a.txt").write_text("x\n")
    workspace = tools.Workspace(tmp_path)
    tools.read_file(workspace, "a.txt")
    scripted = ScriptedBrain(("", [call(name, **arguments)]), ("Done.", []))
    messages = [{"role": "user", "content": "go"}]
    gate = permissions.Gate(workspace, lambda q, p="", s="": "y")
    assert agent.run_turn(messages, scripted, workspace, gate, Screen()).startswith("Done.")
    told = [m["content"] for m in messages if m["role"] == "tool"][0]
    assert told.startswith("Error")
    assert field in told


def test_numbers_are_accepted_as_text_and_digits_as_numbers(tmp_path):
    (tmp_path / "a.txt").write_text("one\ntwo\n")
    assert tools.typed_arguments("search", {"pattern": "x", "glob": 5})["glob"] == "5"
    assert tools.typed_arguments("read_file", {"path": "a.txt", "limit": "2"})["limit"] == 2


def test_unexpected_exception_inside_a_tool_becomes_an_error_result(tmp_path, monkeypatch):
    def explode(workspace, **arguments):
        raise AttributeError("boom")

    monkeypatch.setitem(tools.HANDLERS, "list_files", explode)
    result = tools.run("list_files", {}, tools.Workspace(tmp_path))
    assert result.startswith("Error") and "boom" in result


def test_interrupts_still_propagate(tmp_path, monkeypatch):
    def interrupt(workspace, **arguments):
        raise KeyboardInterrupt

    monkeypatch.setitem(tools.HANDLERS, "list_files", interrupt)
    with pytest.raises(KeyboardInterrupt):
        tools.run("list_files", {}, tools.Workspace(tmp_path))


ACCEPTED_NUMBERS = [
    ("run_command", "timeout_seconds", 10.5, 10),
    ("run_command", "timeout_seconds", "10.0", 10),
    ("command_output", "wait_seconds", 0.5, 0.5),
    ("command_output", "wait_seconds", "2.5", 2.5),
    ("command_output", "wait_seconds", "1e3", 1000.0),
    ("read_file", "offset", "+2", 2),
    ("read_file", "offset", " 3 ", 3),
    ("read_file", "offset", 1.0, 1),
    ("read_file", "limit", 2.9, 2),
]


@pytest.mark.parametrize("name,field,given,wanted", ACCEPTED_NUMBERS,
                         ids=[f"{n}-{f}-{g!r}" for n, f, g, _w in ACCEPTED_NUMBERS])
def test_numbers_the_tools_always_took_are_still_taken(name, field, given, wanted):
    arguments = {"command": "true"} if name == "run_command" else {"job": "1"} if name == "command_output" else {}
    typed = tools.typed_arguments(name, {**arguments, field: given})
    assert typed[field] == wanted and type(typed[field]) is type(wanted)


REFUSED_NUMBERS = ["many", float("nan"), float("inf"), "nan", "inf", "Infinity", "1e400", "0x10", True, [1], {"a": 1}]


@pytest.mark.parametrize("given", REFUSED_NUMBERS, ids=[repr(given) for given in REFUSED_NUMBERS])
def test_numbers_that_are_not_finite_or_not_numbers_are_refused(given):
    for name, field in (("read_file", "offset"), ("command_output", "wait_seconds"), ("run_command", "timeout_seconds")):
        with pytest.raises(tools.ToolError, match=field):
            tools.typed_arguments(name, {field: given})
