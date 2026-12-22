import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.fake_openai import GOOD_KEY, outside_server

REPOSITORY = Path(__file__).resolve().parents[1]
MODEL = "pretend"
START_SECONDS = 180
START = "import sys; from arty_cli.cli import main; sys.exit(main())"
POSIX_ONLY_NAMES = ("O_NOFOLLOW", "O_NONBLOCK", "O_DIRECTORY", "O_CLOEXEC")
IMPORT_WITHOUT_NAMES = f"""
import os
for name in {POSIX_ONLY_NAMES!r}:
    vars(os).pop(name, None)
import arty_cli.cli, arty_cli.acp_server, arty_cli.api_session
"""
COMMAND = "Remove-Item a.txt" if sys.platform == "win32" else "rm a.txt"


def environment_for(tmp_path: Path, **more) -> dict:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    kept = {name: value for name, value in os.environ.items() if not name.startswith(("ARTY_", "XDG_"))}
    folders = {name: str(home) for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
                                            "XDG_STATE_HOME")}
    return {**kept, **folders, "PYTHONPATH": str(REPOSITORY), "ARTY_CLI_UPDATE_NOTICE": "off", **more}


def ran(arguments: list[str], environment: dict, folder: Path, given: str | None = None) -> subprocess.CompletedProcess:
    source = {"stdin": subprocess.DEVNULL} if given is None else {"input": given}
    return subprocess.run([sys.executable, *arguments], cwd=folder, env=environment, capture_output=True,
                          encoding="utf-8", timeout=START_SECONDS, **source)


def tool_call(name: str, arguments: dict) -> list[dict]:
    call = {"index": 0, "id": "call_1", "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}
    return [{"choices": [{"delta": {"tool_calls": [call]}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]}]


def said(text: str) -> list[dict]:
    return [{"choices": [{"delta": {"content": text}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]}]


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "a.txt").write_bytes(b"one\ntwo\n")
    subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True)
    return folder


def asked(project: Path, tmp_path: Path, replies: list, *words: str, given: str | None = None):
    with outside_server(models=[MODEL], replies=replies) as (url, server):
        environment = environment_for(tmp_path, ARTY_OUTSIDE_URL=url, ARTY_OUTSIDE_KEY=GOOD_KEY,
                                      ARTY_CLI_MODEL=f"outside/{MODEL}", ARTY_CLI_CONTEXT_TOKENS="32768",
                                      ARTY_CLI_FINISH_CHECK="off")
        finished = ran(["-c", START, "--rules", "off", *words], environment, project, given)
    return finished, [request["body"] for request in server.requests if request["body"]]


def test_everything_imports_where_the_posix_only_open_flags_are_missing(tmp_path):
    finished = ran(["-c", IMPORT_WITHOUT_NAMES], environment_for(tmp_path), tmp_path)
    assert finished.returncode == 0, finished.stderr


@pytest.mark.parametrize("word, shown", [("--version", "ArtyCode "), ("--help", "usage: ")])
def test_the_version_and_help_are_shown(tmp_path, word, shown):
    finished = ran(["-c", START, word], environment_for(tmp_path), tmp_path)
    assert (finished.returncode, finished.stdout.startswith(shown)) == (0, True), finished.stderr


def test_a_whole_request_runs_in_a_git_project_and_edits_a_file(project, tmp_path):
    replies = [tool_call("read_file", {"path": "a.txt"}),
               tool_call("edit_file", {"path": "a.txt", "old_text": "two", "new_text": "drei \u00fc"}), said("done")]
    finished, _asked = asked(project, tmp_path, replies, "-p", "change two", "--permission-mode", "auto-edit")
    assert (finished.returncode, finished.stdout.strip()) == (0, "done"), finished.stderr
    assert (project / "a.txt").read_bytes() == "one\ndrei \u00fc\n".encode()
    assert not list(project.glob("*.arty-tmp"))


def test_an_edit_can_be_undone_in_the_same_session(project, tmp_path):
    replies = [tool_call("read_file", {"path": "a.txt"}),
               tool_call("edit_file", {"path": "a.txt", "old_text": "two", "new_text": "three"}), said("done")]
    finished, _asked = asked(project, tmp_path, replies, "--plain", "--permission-mode", "auto-edit",
                             given="change two\n/undo\n")
    assert "Undid the last change to a.txt." in finished.stderr
    assert (project / "a.txt").read_bytes() == b"one\ntwo\n"


def test_a_command_nobody_can_be_asked_about_is_refused_and_not_run(project, tmp_path):
    finished, bodies = asked(project, tmp_path, [tool_call("run_command", {"command": COMMAND}), said("fine")],
                             "-p", "delete it")
    assert (finished.returncode, finished.stdout.strip()) == (0, "fine"), finished.stderr
    assert "Traceback" not in finished.stderr and (project / "a.txt").exists()
    assert bodies[-1]["messages"][-1]["role"] == "tool"


def test_acp_starts_and_answers_initialize(tmp_path):
    request = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}}
    finished = ran(["-c", START, "acp"], environment_for(tmp_path), tmp_path, json.dumps(request) + "\n")
    answer = json.loads(finished.stdout.splitlines()[0])
    assert (answer["id"], answer["result"]["agentInfo"]["name"]) == (1, "arty-cli"), finished.stderr
