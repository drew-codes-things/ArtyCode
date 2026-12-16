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
    assert agent.run_turn(messages, scripted, workspace, gate, Screen()) == "Done."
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
