import contextlib
import io
import json
import os
import random
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from arty_cli import (acp_mcp, acp_request, acp_server, acp_sessions, acp_terminal, acp_wire, agent, asked_call, auto_watch,
                       docked, extras, mcp, permissions, remote, settings, tools, view)
from tests.acp_client import WAIT_SECONDS, FakeClient, StreamingBrain, hang_forever, raise_interrupt_in
from tests import fake_http_mcp
from tests.portable import python_call
from tests.scaling import assert_grows_linearly
from tests.scripted import OPEN_DESCRIPTORS, project, require_raw_byte_names

__all__ = ["project"]
WRITE = ("write_file", {"path": "made.txt", "content": "hello\n"})


def text_of(client: FakeClient) -> str:
    return "".join(update["content"]["text"] for update in client.updates_of("agent_message_chunk"))


def allow(params: dict) -> dict:
    return {"outcome": {"outcome": "selected", "optionId": params["options"][0]["optionId"]}}


def reject(params: dict) -> dict:
    return {"outcome": {"outcome": "selected", "optionId": params["options"][-1]["optionId"]}}


@pytest.fixture
def made(project):
    clients = []

    def make(steps, **options) -> FakeClient:
        found = FakeClient(StreamingBrain(steps), **options)
        clients.append(found)
        return found

    yield make
    for found in clients:
        found.close()


def test_initialize_reports_the_protocol_and_what_the_agent_can_do(made):
    client = made([])
    answer = client.initialize(fs={"readTextFile": True})["result"]
    assert answer["protocolVersion"] == 1
    assert answer["agentCapabilities"]["loadSession"] is True
    assert answer["agentCapabilities"]["promptCapabilities"]["embeddedContext"] is True
    assert answer["agentInfo"]["name"] == "arty-cli"
    assert answer["authMethods"] == []


def test_a_newer_client_is_answered_with_the_version_the_agent_speaks(made):
    answer = made([]).call("initialize", {"protocolVersion": 9, "clientCapabilities": {}})
    assert answer["result"]["protocolVersion"] == 1


def test_initialize_needs_a_whole_number_version(made):
    answer = made([]).call("initialize", {"protocolVersion": "one"})
    assert answer["error"]["code"] == acp_wire.INVALID_PARAMS


def test_nothing_works_before_initialize(made, project):
    answer = made([]).call("session/new", {"cwd": str(project), "mcpServers": []})
    assert answer["error"]["code"] == acp_wire.INVALID_REQUEST


def test_an_unknown_method_gets_a_method_not_found_error(made):
    client = made([])
    client.initialize()
    answer = client.call("session/teleport", {})
    assert answer["error"]["code"] == acp_wire.METHOD_NOT_FOUND
    assert "session/teleport" in answer["error"]["message"]


def test_an_unknown_notification_is_ignored_without_an_answer(made):
    client = made([])
    client.initialize()
    client.notify("session/teleport", {})
    assert client.initialize()["result"]["protocolVersion"] == 1


def test_malformed_json_gets_a_parse_error_and_the_connection_carries_on(made):
    client = made([])
    client.send_raw(b"{not json\n")
    client.wait_until(lambda: None in client.responses)
    assert client.responses[None]["error"]["code"] == acp_wire.PARSE_ERROR
    assert client.initialize()["result"]["protocolVersion"] == 1


@pytest.mark.parametrize("frame", [b"[1, 2]\n", b'"text"\n', b'{"id": 1, "method": "initialize"}\n', b"\xff\xfe\n"])
def test_frames_that_are_not_requests_are_refused_and_the_connection_carries_on(made, frame):
    client = made([])
    client.send_raw(frame)
    client.wait_until(lambda: None in client.responses)
    assert client.responses[None]["error"]["code"] in (acp_wire.INVALID_REQUEST, acp_wire.PARSE_ERROR)
    assert client.initialize()["result"]["protocolVersion"] == 1


def test_a_huge_frame_is_refused_and_skipped_without_losing_the_next_one(made):
    client = made([], frame_limit=1_000)
    client.send_raw(b'{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"pad": "' + b"x" * 5_000 + b'"}}\n')
    client.wait_until(lambda: None in client.responses)
    assert client.responses[None]["error"]["code"] == acp_wire.INVALID_REQUEST
    assert "larger" in client.responses[None]["error"]["message"]
    assert client.initialize()["result"]["protocolVersion"] == 1


def test_a_session_asks_for_a_folder_that_exists(made, project):
    client = made([])
    client.initialize()
    assert client.call("session/new", {"cwd": "relative", "mcpServers": []})["error"]["code"] == acp_wire.INVALID_PARAMS
    missing = client.call("session/new", {"cwd": str(project / "nowhere"), "mcpServers": []})
    assert missing["error"]["code"] == acp_wire.INVALID_PARAMS


def test_not_being_logged_in_is_an_auth_error_that_says_what_to_do(made, project):
    client = made([], load_settings=lambda: settings.Settings())
    client.initialize()
    answer = client.call("session/new", {"cwd": str(project), "mcpServers": []})
    assert answer["error"]["code"] == acp_wire.AUTH_REQUIRED
    assert "arty-cli login" in answer["error"]["message"]


def test_a_prompt_streams_the_answer_and_ends_the_turn(made, project):
    client = made(["All done here."])
    client.initialize()
    session_id = client.new_session(project)
    answer = client.prompt(session_id, "say hello")
    assert answer["result"] == {"stopReason": "end_turn"}
    assert text_of(client) == "All done here."
    assert all(item["params"]["sessionId"] == session_id for item in client.updates)


def test_the_request_the_model_sees_is_the_text_blocks_joined(made, project):
    client = made(["ok"])
    client.initialize()
    session_id = client.new_session(project)
    client.call("session/prompt", {"sessionId": session_id, "prompt": [
        {"type": "text", "text": "first"}, {"type": "text", "text": "second"}]})
    sent = client.brain.prompts[0][-1]["content"]
    assert "first" in sent and "second" in sent


def test_an_empty_prompt_is_invalid_params(made, project):
    client = made([])
    client.initialize()
    session_id = client.new_session(project)
    answer = client.call("session/prompt", {"sessionId": session_id, "prompt": []})
    assert answer["error"]["code"] == acp_wire.INVALID_PARAMS


def test_a_prompt_for_an_unknown_session_is_session_not_found(made):
    client = made([])
    client.initialize()
    answer = client.call("session/prompt", {"sessionId": "nope", "prompt": [{"type": "text", "text": "x"}]})
    assert answer["error"]["code"] == acp_wire.SESSION_NOT_FOUND


def test_a_file_link_in_the_project_becomes_a_mention(project):
    (project / "src.py").write_text("x = 1\n")
    blocks = [{"type": "text", "text": "look at"}, {"type": "resource_link", "name": "src.py",
                                                    "uri": (project / "src.py").as_uri()}]
    assert acp_server.prompt_text(blocks, project.resolve()) == "look at\n\n@src.py"


def test_a_link_outside_the_project_is_named_not_mentioned(project, tmp_path):
    outside = tmp_path / "elsewhere.py"
    blocks = [{"type": "resource_link", "name": "elsewhere.py", "uri": outside.as_uri()}]
    assert "@" not in acp_server.prompt_text(blocks, project.resolve())


def test_embedded_text_resources_are_passed_on(project):
    blocks = [{"type": "resource", "resource": {"uri": "file:///a.txt", "text": "inside"}}]
    assert "inside" in acp_server.prompt_text(blocks, project.resolve())


def test_a_tool_call_asks_permission_shows_the_diff_and_runs_when_allowed(made, project):
    client = made([[WRITE], "Made it."], answers={"session/request_permission": allow})
    client.initialize()
    session_id = client.new_session(project)
    assert client.prompt(session_id, "make the file")["result"]["stopReason"] == "end_turn"
    assert (project / "made.txt").read_text() == "hello\n"
    announced = client.updates_of("tool_call")[0]
    assert announced["kind"] == "edit" and announced["status"] == "pending"
    assert announced["content"][0] == {"type": "diff", "path": str((project / "made.txt").resolve()),
                                       "oldText": None, "newText": "hello\n"}
    asked = client.requests_seen[0]["params"]
    assert asked["sessionId"] == session_id
    assert asked["toolCall"]["toolCallId"] == announced["toolCallId"]
    assert [option["kind"] for option in asked["options"]] == ["allow_once", "reject_once"]
    statuses = [update["status"] for update in client.updates_of("tool_call_update")]
    assert statuses == ["in_progress", "completed"]


def test_a_rejected_permission_leaves_the_file_alone_and_marks_the_call_failed(made, project):
    client = made([[WRITE], "Not done."], answers={"session/request_permission": reject})
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "make the file")
    assert not (project / "made.txt").exists()
    assert client.updates_of("tool_call_update")[-1]["status"] == "failed"


def test_an_answer_that_is_not_one_of_the_offered_options_counts_as_no(made, project):
    bogus = {"outcome": {"outcome": "selected", "optionId": "allow_always"}}
    client = made([[WRITE], "Done."], answers={"session/request_permission": lambda params: bogus})
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "make the file")
    assert not (project / "made.txt").exists()


def test_a_cancelled_outcome_counts_as_no(made, project):
    client = made([[WRITE], "Done."])
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "make the file")
    assert not (project / "made.txt").exists()


def test_reading_inside_the_project_asks_nothing(made, project):
    (project / "a.txt").write_text("one\n")
    client = made([[("read_file", {"path": "a.txt"})], "Read it."])
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "read it")
    assert client.requests_seen == []
    assert client.updates_of("tool_call")[0]["kind"] == "read"
    assert client.updates_of("tool_call_update")[-1]["status"] == "completed"


def test_the_session_never_offers_always_allow(made, project):
    client = made([[WRITE], "Done."], answers={"session/request_permission": allow})
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "make the file")
    kinds = {option["kind"] for request in client.requests_seen for option in request["params"]["options"]}
    assert kinds <= {"allow_once", "reject_once"}


def test_plan_mode_refuses_changes_without_asking_the_client(made, project):
    client = made([[WRITE], "Planned."], mode="plan", answers={"session/request_permission": allow})
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "make the file")
    assert client.requests_seen == []
    assert not (project / "made.txt").exists()


def test_the_client_cannot_widen_the_mode_it_started_with(made, project):
    client = made([])
    client.initialize()
    opened = client.call("session/new", {"cwd": str(project), "mcpServers": []})["result"]
    session_id = opened["sessionId"]
    offered = [mode["id"] for mode in opened["modes"]["availableModes"]]
    assert offered == [permissions.DEFAULT, permissions.PLAN]
    assert opened["modes"]["currentModeId"] == permissions.DEFAULT
    for wider in (permissions.AUTO_EDIT, permissions.AUTO, permissions.ALLOW_ALL, "bogus"):
        answer = client.call("session/set_mode", {"sessionId": session_id, "modeId": wider})
        assert answer["error"]["code"] == acp_wire.INVALID_PARAMS


def test_the_client_can_narrow_the_mode_and_is_told(made, project):
    client = made([[WRITE], "Planned."], answers={"session/request_permission": allow})
    client.initialize()
    session_id = client.new_session(project)
    assert client.call("session/set_mode", {"sessionId": session_id, "modeId": "plan"})["result"] == {}
    client.prompt(session_id, "make the file")
    assert client.updates_of("current_mode_update")[0]["currentModeId"] == "plan"
    assert not (project / "made.txt").exists()


def test_a_wider_starting_mode_offers_the_modes_up_to_it(made, project):
    client = made([], mode="auto-edit")
    client.initialize()
    opened = client.call("session/new", {"cwd": str(project), "mcpServers": []})["result"]
    assert [mode["id"] for mode in opened["modes"]["availableModes"]] == ["default", "auto-edit", "plan"]


def test_auto_edit_writes_without_asking(made, project):
    client = made([[WRITE], "Done."], mode="auto-edit")
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "make the file")
    assert client.requests_seen == []
    assert (project / "made.txt").read_text() == "hello\n"


def exact_of(request: dict) -> dict:
    return request["params"]["toolCall"]["_meta"]["arty"]["request"]


def asked_with(made, project, *steps) -> list[dict]:
    client = made([*steps, "Done."], answers={"session/request_permission": allow})
    client.initialize()
    client.prompt(client.new_session(project), "go")
    return client.requests_seen


def test_a_command_question_carries_the_exact_command_the_title_cannot_show(made, project):
    (project / "sub").mkdir()
    command = "echo password=hunter2hunter2 \u202e\x1b[31m " + "x" * 30_000 + " && echo the end"
    client = made([[("run_command", {"command": command, "cwd": "sub", "background": True})], "Done."],
                  answers={"session/request_permission": reject})
    client.initialize()
    client.prompt(client.new_session(project), "go")
    asked = client.requests_seen[0]
    assert exact_of(asked) == {"type": "command", "tool": "run_command", "command": command,
                               "cwd": str((project / "sub").resolve()), "background": True, "exact": True}
    assert command not in asked["params"]["toolCall"]["title"]


def test_an_edit_question_carries_the_change_as_it_stands_when_asked(made, project):
    (project / "a.txt").write_bytes(b"one\r\ntwo\x1b\r\n")
    first, second = asked_with(made, project, [("read_file", {"path": "a.txt"})],
                               [("edit_file", {"path": "a.txt", "old_text": "one", "new_text": "1"}),
                                ("edit_file", {"path": "a.txt", "old_text": "two", "new_text": "2"})])
    target = str((project / "a.txt").resolve())
    assert exact_of(first) == {"type": "edit", "tool": "edit_file", "path": target, "exact": True,
                               "oldText": "one\r\ntwo\x1b\r\n", "newText": "1\r\ntwo\x1b\r\n"}
    assert exact_of(second) == {"type": "edit", "tool": "edit_file", "path": target, "exact": True,
                                "oldText": "1\r\ntwo\x1b\r\n", "newText": "1\r\n2\x1b\r\n"}
    assert second["params"]["toolCall"]["content"][0]["oldText"].startswith("1\n")


def test_a_new_file_has_no_old_text_and_a_change_too_big_to_send_says_so(made, project):
    small, big = asked_with(made, project, [WRITE], [
        ("write_file", {"path": "big.txt", "content": "x" * acp_request.MAX_EXACT_BYTES})])
    assert exact_of(small)["oldText"] is None and exact_of(small)["newText"] == "hello\n"
    assert exact_of(big)["exact"] is False and "left out" in exact_of(big)["reason"]
    assert "newText" not in exact_of(big)


def test_questions_of_helpers_name_the_helpers_own_call(made, project, tmp_path):
    for name in ("left.txt", "right.txt"):
        (tmp_path / name).write_text(name)

    def helper(messages):
        if messages[-1]["role"] == "tool":
            return "Found it."
        return [("read_file", {"path": messages[-1]["content"]})]

    wanted = {str(tmp_path / "left.txt"), str(tmp_path / "right.txt")}
    asked = asked_with(made, project, [("explore", {"task": path}) for path in sorted(wanted)], *[helper] * 4)
    assert {exact_of(request)["arguments"]["path"] for request in asked} == wanted
    assert {exact_of(request)["tool"] for request in asked} == {"read_file"}


def exact_for(folder, name: str, arguments: dict) -> dict:
    with agent.asked_about(tools.Workspace(folder), name, arguments):
        return acp_request.exact_request(asked_call.current())


def test_a_request_that_is_not_exact_says_why(project):
    missing = exact_for(project, "edit_file", {"path": "gone.txt", "old_text": "a", "new_text": "b"})
    assert missing["exact"] is False and "gone.txt" in missing["reason"]
    replaced = exact_for(project, "run_command", {"command": "echo \ud800"})
    assert replaced["exact"] is False and "U+FFFD" in replaced["reason"] and replaced["command"] == "echo \ufffd"


FOLDER_TOOLS = [("run_command", {}), ("run_command", {"background": True}),
                pytest.param("terminal_start", {"wait_seconds": 10},
                             marks=pytest.mark.skipif(not docked.SUPPORTED, reason="POSIX only"))]
MARKED = "marked.txt"
MARK_FOLDER = python_call("-c", f"open('{MARKED}', 'w')")


@pytest.fixture
def two_folders(project):
    for name in ("shown", "other"):
        (project / name).mkdir()
    (project / "link").symlink_to("shown", target_is_directory=True)
    return project


def point_link_at_other(project) -> None:
    (project / "link").unlink()
    (project / "link").symlink_to("other", target_is_directory=True)


def replace_with_a_link(project) -> None:
    (project / "shown").rename(project / "moved")
    (project / "shown").symlink_to("other", target_is_directory=True)


def replace_with_a_folder(project) -> None:
    (project / "shown").rename(project / "moved")
    (project / "other").rename(project / "shown")


def replace_the_project(project) -> None:
    project.rename(project.with_name("moved-project"))
    project.mkdir()


def marked_folders(base) -> list[str]:
    return sorted(str(path.parent.relative_to(base)) for path in base.rglob(MARKED))


def ran_while_asked(made, project, name: str, arguments: dict, change) -> tuple[dict, str]:
    def answer(params):
        change(project)
        return allow(params)

    steps = [[(name, {"command": MARK_FOLDER, **arguments})]]
    if arguments.get("background"):
        steps.append([("command_output", {"job": "1", "wait_seconds": 10})])
    client = made([*steps, "Done."], answers={"session/request_permission": answer})
    client.initialize()
    client.prompt(client.new_session(project), "go")
    return exact_of(client.requests_seen[0]), "\n".join(client.brain.tool_results(-1))


@pytest.mark.parametrize("name, arguments", FOLDER_TOOLS)
def test_a_command_runs_in_the_folder_shown_when_a_link_is_pointed_elsewhere_before_the_answer(made, two_folders, name,
                                                                                             arguments):
    shown, _result = ran_while_asked(made, two_folders, name, {**arguments, "cwd": "link"}, point_link_at_other)
    assert shown["cwd"] == str((two_folders / "shown").resolve()) and shown["exact"] is True
    assert marked_folders(two_folders) == ["shown"]


def test_the_rules_look_at_the_folder_shown_after_a_link_is_pointed_elsewhere(two_folders):
    workspace = tools.Workspace(two_folders)
    gate = permissions.Gate(workspace, reject)
    with agent.asked_about(workspace, "run_command", {"command": "git status", "cwd": "link"}):
        point_link_at_other(two_folders)
        assert gate.command_folder({"cwd": "link"}) == workspace.root / "shown"
    assert gate.command_folder({"cwd": "link"}) == workspace.root / "other"


@pytest.mark.parametrize("change", [replace_with_a_link, replace_with_a_folder])
@pytest.mark.parametrize("name, arguments", FOLDER_TOOLS)
def test_a_command_is_refused_when_the_folder_shown_was_replaced_before_the_answer(made, two_folders, name, arguments,
                                                                                   change):
    _shown, result = ran_while_asked(made, two_folders, name, {**arguments, "cwd": "shown"}, change)
    assert marked_folders(two_folders) == [] and "the command was not run" in result


@pytest.mark.skipif(sys.platform == "win32", reason="Windows folder names can't end in a line break")
@pytest.mark.parametrize("name, arguments", FOLDER_TOOLS)
@pytest.mark.parametrize("folder", ["ends in a break\n", "two\n\n", "it's $HOME\n"])
def test_a_command_runs_in_a_folder_whose_name_ends_in_a_line_break(made, two_folders, name, arguments, folder):
    (two_folders / folder).mkdir()
    shown, _result = ran_while_asked(made, two_folders, name, {**arguments, "cwd": folder}, lambda _project: None)
    assert shown["cwd"] == str(two_folders.resolve() / folder)
    assert marked_folders(two_folders) == [folder]


@pytest.mark.skipif(sys.platform == "win32", reason="the shell checks its own folder on POSIX only")
def test_a_folder_named_like_the_shown_one_without_its_line_break_is_not_run_in(made, two_folders, monkeypatch):
    (two_folders / "shown\n").mkdir()
    checked = tools.refuse_changed_folder

    def checked_then_swapped(held):
        checked(held)
        (two_folders / "shown\n").rmdir()
        (two_folders / "shown\n").symlink_to("shown", target_is_directory=True)

    monkeypatch.setattr(tools, "refuse_changed_folder", checked_then_swapped)
    _shown, result = ran_while_asked(made, two_folders, "run_command", {"cwd": "shown\n"}, lambda _project: None)
    assert marked_folders(two_folders) == [] and "moved or replaced" in result


def is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


@pytest.fixture
def closing(two_folders):
    closed = two_folders / "shown"
    yield lambda _project=None: closed.chmod(0)
    if closed.exists():
        closed.chmod(0o700)


@pytest.mark.skipif(sys.platform == "win32" or is_root(), reason="needs a folder this user can't enter")
@pytest.mark.parametrize("name, arguments", FOLDER_TOOLS)
def test_a_folder_closed_to_this_user_before_the_answer_is_refused_with_that_reason(made, two_folders, closing, name,
                                                                                    arguments):
    _shown, result = ran_while_asked(made, two_folders, name, {**arguments, "cwd": "shown"}, closing)
    assert marked_folders(two_folders) == []
    assert "no permission to enter" in result and "shown" in result and "moved or replaced" not in result


@pytest.mark.skipif(sys.platform == "win32" or is_root(), reason="needs a folder this user can't enter")
@pytest.mark.parametrize("cwd", ["shown", "shown/inner"])
def test_a_folder_already_closed_to_this_user_is_refused_with_that_reason(two_folders, closing, cwd):
    (two_folders / "shown" / "inner").mkdir()
    workspace = tools.Workspace(two_folders)
    closing()
    result = tools.run("run_command", {"command": MARK_FOLDER, "cwd": cwd}, workspace)
    assert result.startswith("Error") and "ermission" in result and "moved or replaced" not in result


def open_places() -> list[str]:
    found = []
    for number in os.listdir("/proc/self/fd"):
        with contextlib.suppress(OSError):
            found.append(os.readlink(f"/proc/self/fd/{number}"))
    return found


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_the_folder_shown_is_held_open_until_the_command_started_and_closed_after_it(two_folders, monkeypatch):
    shown = str((two_folders / "shown").resolve())
    workspace, started, held = tools.Workspace(two_folders), tools.start_process, []

    def noting_start(*given):
        held.append(open_places().count(shown))
        return started(*given)

    monkeypatch.setattr(tools, "start_process", noting_start)
    call = {"command": MARK_FOLDER, "cwd": "shown"}
    with agent.asked_about(workspace, "run_command", call):
        held.append(open_places().count(shown))
        tools.run("run_command", call, workspace)
    assert held == [1, 1] and marked_folders(two_folders) == ["shown"]
    assert open_places().count(shown) == 0


@pytest.mark.skipif(not docked.SUPPORTED, reason="POSIX only")
def test_a_shell_in_a_terminal_starts_in_the_folder_asked_for(two_folders):
    workspace = tools.Workspace(two_folders)
    try:
        tools.run("terminal_start", {"command": "bash", "cwd": "shown", "wait_seconds": 5}, workspace)
        tools.run("terminal_send", {"terminal": "1", "text": f"touch {MARKED}; echo do''ne", "until": "done",
                                    "wait_seconds": 10}, workspace)
    finally:
        workspace.stop_jobs()
    assert marked_folders(two_folders) == ["shown"]


def test_a_command_in_another_workspace_does_not_take_the_folder_shown_for_this_one(two_folders):
    first, second = tools.Workspace(two_folders / "shown"), tools.Workspace(two_folders / "other")
    with agent.asked_about(first, "run_command", {"command": MARK_FOLDER}):
        tools.run("run_command", {"command": MARK_FOLDER}, second)
    assert marked_folders(two_folders) == ["other"]


@pytest.mark.skipif(sys.platform == "win32", reason="links need rights on Windows")
def test_a_folder_reached_through_a_new_link_is_refused_even_when_it_is_the_same_folder(two_folders):
    with tools.held_folder(tools.Workspace(two_folders), "shown") as held:
        tools.refuse_changed_folder(held)
        (two_folders / "shown").rename(two_folders / "moved")
        (two_folders / "shown").symlink_to("moved", target_is_directory=True)
        with pytest.raises(tools.ToolError, match="moved or replaced"):
            tools.refuse_changed_folder(held)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_folder_replaced_while_it_is_being_opened_is_refused(two_folders, monkeypatch):
    found = tools.command_folder

    def found_then_replaced(*given):
        folder = found(*given)
        replace_with_a_link(two_folders)
        return folder

    monkeypatch.setattr(tools, "command_folder", found_then_replaced)
    with pytest.raises(tools.ToolError, match="moved or replaced"):
        with tools.held_folder(tools.Workspace(two_folders), "shown"):
            pass


def test_a_command_is_refused_when_the_project_itself_was_replaced_before_the_answer(made, two_folders):
    _shown, result = ran_while_asked(made, two_folders, "run_command", {}, replace_the_project)
    assert marked_folders(two_folders.parent) == [] and "the command was not run" in result


@pytest.mark.skipif(sys.platform == "win32", reason="the shell checks its own folder on POSIX only")
@pytest.mark.parametrize("name, arguments", FOLDER_TOOLS)
def test_a_folder_replaced_between_the_check_and_the_start_runs_nothing(made, two_folders, monkeypatch, name, arguments):
    checked = tools.refuse_changed_folder

    def checked_then_replaced(held):
        checked(held)
        replace_with_a_link(two_folders)

    monkeypatch.setattr(tools, "refuse_changed_folder", checked_then_replaced)
    _shown, result = ran_while_asked(made, two_folders, name, {**arguments, "cwd": "shown"}, lambda _project: None)
    assert marked_folders(two_folders) == [] and "the command was not run" in result


def test_the_folder_shown_is_kept_where_folders_cannot_be_held_open(made, two_folders, monkeypatch):
    monkeypatch.setattr(tools, "WRITES_BENEATH", False)
    ran_while_asked(made, two_folders, "run_command", {"cwd": "link"}, point_link_at_other)
    assert marked_folders(two_folders) == ["shown"]


def test_a_folder_that_is_not_there_when_asked_is_not_exact_and_never_run_in_later(made, two_folders):
    shown, result = ran_while_asked(made, two_folders, "run_command", {"cwd": "later"},
                                    lambda project: (project / "later").symlink_to("other"))
    assert shown["exact"] is False and "later" in shown["reason"]
    assert marked_folders(two_folders) == [] and "not a folder in the project" in result


def test_an_edit_that_could_not_be_shown_is_not_written_when_the_file_comes_to_fit(made, project, tmp_path):
    target = tmp_path / "outside.txt"
    target.write_text("one\n")
    fitting = {"path": str(target), "old_text": "one", "new_text": "two"}

    def answer(params):
        if exact_of({"params": params})["type"] == acp_request.EDIT and target.read_text() == "one\n":
            (opened,) = client.server.open.values()
            tools.run("read_file", {"path": str(target)}, opened.session.workspace)
            assert tools.run("edit_file", fitting, opened.session.workspace).startswith("Edited")
        return allow(params)

    edit = ("edit_file", {"path": str(target), "old_text": "two", "new_text": "2"})
    client = made([[edit], [edit], "Done."], answers={"session/request_permission": answer})
    client.initialize()
    client.prompt(client.new_session(project), "go")
    first, second = [request for request in client.requests_seen if exact_of(request)["type"] == acp_request.EDIT]
    assert exact_of(first)["exact"] is False and "newText" not in exact_of(first)
    refused = client.brain.tool_results(-2)[0]
    assert refused.startswith("Error") and "was not shown" in refused and "nothing was written" in refused
    assert exact_of(second)["newText"] == "2\n" and target.read_text() == "2\n"


@pytest.mark.parametrize("path", ["elsewhere/a.txt", "project/.arty/a.txt"])
def test_an_edit_approved_in_the_terminal_without_a_diff_is_not_written_when_the_file_comes_to_fit(project, tmp_path, path):
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("one\n")
    workspace, previews = tools.Workspace(project), []

    def approve_after_a_change(_question, preview, _scope=""):
        previews.append(preview)
        target.write_text("two\n")
        tools.run("read_file", {"path": str(target)}, workspace)
        return permissions.YES

    gate = permissions.Gate(workspace, approve_after_a_change)
    edit = {"path": str(target), "old_text": "two", "new_text": "2"}
    with agent.asked_about(workspace, "edit_file", edit):
        assert gate.check("edit_file", edit) is None
        assert "was not shown" in tools.run("edit_file", edit, workspace)
    assert previews == [""] and target.read_text() == "two\n"
    with agent.asked_about(workspace, "edit_file", edit):
        assert gate.check("edit_file", edit) is None and "+2" in previews[-1]
        assert tools.run("edit_file", edit, workspace).startswith("Edited")


def test_an_edit_that_nobody_was_asked_about_is_still_written_after_the_file_comes_to_fit(project):
    (project / "a.txt").write_text("one\n")
    workspace = tools.Workspace(project)
    gate = permissions.Gate(workspace, reject, mode=permissions.AUTO_EDIT)
    edit = {"path": "a.txt", "old_text": "two", "new_text": "2"}
    with agent.asked_about(workspace, "edit_file", edit):
        assert gate.check("edit_file", edit) is None
        (project / "a.txt").write_text("two\n")
        tools.run("read_file", {"path": "a.txt"}, workspace)
        assert tools.run("edit_file", edit, workspace).startswith("Edited")


def test_an_edit_is_refused_when_a_helper_changed_the_file_after_it_was_shown(made, project):
    (project / "a.txt").write_text("one\ntwo\n")
    other_edit = {"path": "a.txt", "old_text": "one", "new_text": "1"}

    def answer(params):
        if len(client.requests_seen) == 1:
            (opened,) = client.server.open.values()
            assert tools.run("edit_file", other_edit, opened.session.workspace).startswith("Edited")
        return allow(params)

    edit = ("edit_file", {"path": "a.txt", "old_text": "two", "new_text": "2"})
    client = made([[("read_file", {"path": "a.txt"})], [edit], [edit], "Done."],
                  answers={"session/request_permission": answer})
    client.initialize()
    client.prompt(client.new_session(project), "go")
    first, second = client.requests_seen
    assert exact_of(first)["newText"] == "one\n2\n"
    refused = client.brain.tool_results(-2)[-1]
    assert refused.startswith("Error") and "after this edit was shown" in refused
    assert exact_of(second)["oldText"] == "1\ntwo\n" and exact_of(second)["newText"] == "1\n2\n"
    assert (project / "a.txt").read_text() == "1\n2\n"


@pytest.mark.parametrize("number, wording", [(float("nan"), "NaN"), (float("inf"), "Infinity"),
                                             (float("-inf"), "-Infinity")])
def test_a_number_json_cannot_carry_is_sent_as_text_and_not_marked_exact(project, number, wording):
    found = exact_for(project, "mcp__s__t", {"deep": [{"n": number}], "fine": 1.5})
    assert found["exact"] is False and "number" in found["reason"]
    assert found["arguments"] == {"deep": [{"n": wording}], "fine": 1.5}


def test_every_message_is_valid_json_whatever_numbers_it_holds():
    read_end, write_end = os.pipe()
    writer = acp_wire.FrameWriter(os.fdopen(write_end, "wb"))
    writer.notify("session/update", {"rawInput": {"n": float("nan"), "m": float("inf"), "k": 2}})
    writer.finish()
    writer.stream.close()
    with os.fdopen(read_end, "rb") as sent:
        text = sent.read().decode()

    def refuse(constant):
        raise AssertionError(constant)

    assert json.loads(text, parse_constant=refuse)["params"]["rawInput"] == {"n": "NaN", "m": "Infinity", "k": 2}


def test_a_question_about_keeping_a_change_carries_no_call_to_run(project):
    asked = []
    terminal = acp_terminal.AcpTerminal("s", lambda *_: None, lambda _session, call, _options: asked.append(call))
    with agent.asked_about(tools.Workspace(project), "run_command", {"command": "ls"}):
        terminal.ask("Keep it?", "", permissions.KEEP_OR_PUT_BACK)
        terminal.ask("Run: ls")
    terminal.ask("Put back?")
    assert ["_meta" in call for call in asked] == [False, True, False]


def ruled(*entries) -> list[str]:
    return [json.dumps([{"tool": tool, "do": do, **pattern} for tool, do, pattern in entries])]


def save_rules(*entries) -> Path:
    path = settings.config_dir() / permissions.SETTINGS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"permissions": {"rules": [
        {"tool": tool, "do": do, **pattern} for tool, do, pattern in entries]}}))
    return path


def test_a_session_deny_rule_beats_a_saved_allow_and_the_widest_mode(made, project):
    saved = save_rules(("write_file", "allow", {}))
    before = saved.read_bytes()
    client = made([[WRITE], "Done."], mode="allow-all", answers={"session/request_permission": allow},
                  session_rules=ruled(("write_file", "deny", {"path": "./made.txt"})))
    client.initialize()
    client.prompt(client.new_session(project), "make the file")
    assert client.requests_seen == [] and not (project / "made.txt").exists()
    assert client.brain.tool_results(-1) == [permissions.RULE_DENIED]
    assert saved.read_bytes() == before


def test_a_session_ask_rule_beats_a_saved_allow(made, project):
    save_rules(("write_file", "allow", {}))
    client = made([[WRITE], "Done."], mode="allow-all", answers={"session/request_permission": reject},
                  session_rules=ruled(("write_*", "ask", {})))
    client.initialize()
    client.prompt(client.new_session(project), "make the file")
    assert len(client.requests_seen) == 1 and not (project / "made.txt").exists()


def test_a_session_ask_rule_never_lifts_a_saved_deny(made, project):
    save_rules(("write_file", "deny", {}))
    client = made([[WRITE], "Done."], answers={"session/request_permission": allow},
                  session_rules=ruled(("write_file", "ask", {})))
    client.initialize()
    client.prompt(client.new_session(project), "make the file")
    assert client.requests_seen == [] and not (project / "made.txt").exists()


def test_session_rules_hold_in_a_loaded_session(made, project):
    client = made(["Hello."])
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "hello")
    again = made([[WRITE], "Done."], mode="allow-all", session_rules=ruled(("write_file", "deny", {})))
    again.initialize()
    assert "result" in again.call("session/load", {"sessionId": session_id, "cwd": str(project), "mcpServers": []})
    again.prompt(session_id, "make the file")
    assert not (project / "made.txt").exists()


@pytest.mark.parametrize("given, wording", [
    ("not json", "not valid JSON"),
    ("", "not valid JSON"),
    ('{"tool": "run_command", "do": "deny"}', "JSON list"),
    ('["run_command(rm *)"]', "entry 1"),
    ('[{"tool": "run_command", "do": "allow"}]', "ask or deny"),
    ('[{"tool": "run_command"}]', "ask or deny"),
    ('[{"tool": "read_file", "do": "deny"}, {"tool": "run command", "do": "deny"}]', "entry 2"),
    ('[{"tool": "run_command", "do": "deny", "pattern": "rm *"}]', "pattern"),
    ('[{"tool": "run_command", "do": "deny", "match": ""}]', "match"),
    ('[{"tool": "run_command\\n", "do": "deny", "match": "rm *"}]', "tool should be a tool name"),
    ('[{"tool": "run_command", "do": "deny", "match": "rm *", "match": "ls"}]', "'match' twice"),
    ('[{"tool": "run_command", "tool": "read_file", "do": "deny"}]', "'tool' twice"),
    ('[{"tool": "write_file", "do": "deny", "path": "."}]', "names nothing"),
])
def test_a_session_rule_that_cannot_be_used_opens_no_session(made, project, given, wording):
    client = made([], session_rules=[*ruled(("read_file", "ask", {})), given])
    client.initialize()
    answer = client.call("session/new", {"cwd": str(project), "mcpServers": []})
    assert answer["error"]["code"] == acp_wire.INVALID_PARAMS
    assert "--session-rules" in answer["error"]["message"] and wording in answer["error"]["message"]
    assert client.server.open == {}


def test_session_rules_given_more_than_once_all_count():
    given = acp_server.parsed_options(["--session-rules", "[1]", "--session-rules", "[2]"])
    assert given.session_rules == ["[1]", "[2]"] and acp_server.parsed_options([]).session_rules == []


def test_a_plan_cannot_be_approved_from_a_session_started_in_plan_mode(made, project):
    client = made([[("present_plan", {"plan": "Do things."})], "Waiting."], mode="plan",
                  answers={"session/request_permission": allow})
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "plan it")
    assert client.requests_seen == []
    assert any("plan mode" in result for result in client.brain.tool_results(-1))


def test_an_approved_plan_moves_a_default_session_out_of_plan_mode_and_says_so(made, project):
    client = made([[("present_plan", {"plan": "Do things."})], "Going."], answers={"session/request_permission": allow})
    client.initialize()
    session_id = client.new_session(project)
    client.call("session/set_mode", {"sessionId": session_id, "modeId": "plan"})
    client.prompt(session_id, "plan it")
    assert client.requests_seen[0]["params"]["toolCall"]["kind"] == "switch_mode"
    assert [update["currentModeId"] for update in client.updates_of("current_mode_update")] == ["plan", "default"]


def test_cancel_stops_a_running_prompt_and_the_session_carries_on(made, project):
    client = made([hang_forever, "Back again."])
    client.initialize()
    session_id = client.new_session(project)
    pending = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "slow"}]})
    client.wait_until(lambda: client.brain.prompts)
    client.notify("session/cancel", {"sessionId": session_id})
    assert client.wait_for(pending)["result"] == {"stopReason": "cancelled"}
    assert client.prompt(session_id, "again")["result"] == {"stopReason": "end_turn"}
    assert "Back again." in text_of(client)


def test_cancel_during_a_permission_request_answers_cancelled_and_changes_nothing(made, project):
    client = made([[WRITE], "Never reached."], answers={"session/request_permission": None})
    client.initialize()
    session_id = client.new_session(project)
    pending = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "make"}]})
    client.wait_until(lambda: client.requests_seen)
    client.notify("session/cancel", {"sessionId": session_id})
    assert client.wait_for(pending)["result"] == {"stopReason": "cancelled"}
    assert not (project / "made.txt").exists()


def test_a_cancel_with_nothing_running_does_not_spoil_the_next_prompt(made, project):
    client = made(["Fine."])
    client.initialize()
    session_id = client.new_session(project)
    client.notify("session/cancel", {"sessionId": session_id})
    assert client.prompt(session_id, "go")["result"] == {"stopReason": "end_turn"}


def test_closing_stdin_during_a_prompt_stops_it_and_ends_cleanly(made, project):
    client = made([hang_forever])
    client.initialize()
    session_id = client.new_session(project)
    client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "slow"}]})
    client.wait_until(lambda: client.brain.prompts)
    client.close()
    assert client.exit_code == 0


def test_closing_stdin_while_idle_ends_cleanly(made):
    client = made([])
    client.initialize()
    client.close()
    assert client.exit_code == 0


def test_a_saved_conversation_loads_and_replays_what_was_said(made, project):
    first = made(["First answer."])
    first.initialize()
    session_id = first.new_session(project)
    first.prompt(session_id, "first question")
    second = made(["Second answer."])
    second.initialize()
    loaded = second.call("session/load", {"sessionId": session_id, "cwd": str(project), "mcpServers": []})
    assert "modes" in loaded["result"]
    assert [update["content"]["text"] for update in second.updates_of("user_message_chunk")][-1].startswith("first question")
    assert "First answer." in "".join(update["content"]["text"] for update in second.updates_of("agent_message_chunk"))
    second.prompt(session_id, "second question")
    assert any("first question" in str(message.get("content")) for message in second.brain.prompts[-1])


def test_loading_a_conversation_that_does_not_exist_is_session_not_found(made, project):
    client = made([])
    client.initialize()
    answer = client.call("session/load", {"sessionId": "20200101-000000-000000", "cwd": str(project), "mcpServers": []})
    assert answer["error"]["code"] == acp_wire.SESSION_NOT_FOUND


def test_the_model_thinking_streams_as_thought_chunks(made, project):
    client = made(["Answer."])
    client.initialize()
    client.new_session(project)
    client.brain.on_thinking("pondering")
    client.wait_until(lambda: client.updates_of("agent_thought_chunk"))
    assert client.updates_of("agent_thought_chunk")[0]["content"] == {"type": "text", "text": "pondering"}


def test_the_checklist_streams_as_a_plan(made, project):
    steps = [[("todo_write", {"todos": [{"text": "one", "status": "done"}, {"text": "two", "status": "pending"}]})], "Ok."]
    client = made(steps)
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "list")
    entries = client.updates_of("plan")[0]["entries"]
    assert [(entry["content"], entry["status"]) for entry in entries] == [("one", "completed"), ("two", "pending")]


def spoken(stdin: bytes, project: Path, tmp_path: Path) -> subprocess.CompletedProcess:
    environment = {**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "config"), "APPDATA": str(tmp_path / "config"),
                   "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    return subprocess.run([sys.executable, "-m", "arty_cli", "acp"], input=stdin, capture_output=True, timeout=60,
                          env=environment, cwd=project)


def test_the_real_command_writes_only_protocol_frames_to_stdout_and_exits_when_stdin_closes(project, tmp_path):
    frames = b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1}}\n' \
             b"garbage\n" \
             b'{"jsonrpc":"2.0","id":2,"method":"nope","params":{}}\n' \
             + json.dumps({"jsonrpc": "2.0", "id": 3, "method": "session/new",
                           "params": {"cwd": str(project), "mcpServers": []}}).encode() + b"\n"
    done = spoken(frames, project, tmp_path)
    assert done.returncode == 0, done.stderr
    answers = [json.loads(line) for line in done.stdout.splitlines()]
    assert all(answer["jsonrpc"] == "2.0" for answer in answers)
    by_id = {answer["id"]: answer for answer in answers}
    assert by_id[1]["result"]["protocolVersion"] == 1
    assert by_id[None]["error"]["code"] == acp_wire.PARSE_ERROR
    assert by_id[2]["error"]["code"] == acp_wire.METHOD_NOT_FOUND
    assert by_id[3]["error"]["code"] == acp_wire.AUTH_REQUIRED


def test_the_real_command_does_not_let_a_program_it_starts_read_the_protocol(project, tmp_path):
    done = spoken(b"", project, tmp_path)
    assert done.returncode == 0
    assert done.stdout == b""


def test_cancel_reaches_a_prompt_running_on_the_main_thread_through_the_real_interrupt(project):
    client = FakeClient(StreamingBrain([hang_forever, "After."]), interrupt=remote.interrupt_main_thread)
    outcomes = {}

    def drive() -> None:
        client.initialize()
        session_id = client.new_session(project)
        pending = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "slow"}]})
        client.wait_until(lambda: client.brain.prompts)
        client.notify("session/cancel", {"sessionId": session_id})
        outcomes["cancelled"] = client.wait_for(pending)["result"]
        outcomes["next"] = client.prompt(session_id, "again")["result"]
        client.stdin_of_server.close()

    driver = threading.Thread(target=drive, daemon=True)
    driver.start()
    assert client.server.run() == 0
    driver.join(20)
    assert outcomes == {"cancelled": {"stopReason": "cancelled"}, "next": {"stopReason": "end_turn"}}


def turn_and_cancel_in_settle(project, monkeypatch) -> dict:
    real = agent.settle_watch
    seen = {"entered": 0, "finished": 0}
    inside = threading.Event()

    def slow_settle(*arguments, **keywords):
        seen["entered"] += 1
        inside.set()
        time.sleep(0.4)
        real(*arguments, **keywords)
        seen["finished"] += 1

    monkeypatch.setattr(agent, "settle_watch", slow_settle)
    client = FakeClient(StreamingBrain(["ok", "ok"]), interrupt=remote.interrupt_main_thread)
    outcome = {}

    def drive() -> None:
        client.initialize()
        session_id = client.new_session(project)
        pending = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "q"}]})
        inside.wait(10)
        client.notify("session/cancel", {"sessionId": session_id})
        outcome["first"] = client.wait_for(pending)
        client.stdin_of_server.close()

    driver = threading.Thread(target=drive, daemon=True)
    driver.start()
    client.server.run()
    driver.join(30)
    return {**seen, **outcome}


def test_a_cancel_during_the_review_after_a_turn_does_not_cut_the_review_short(project, monkeypatch):
    seen = turn_and_cancel_in_settle(project, monkeypatch)
    assert seen["entered"] >= 1
    assert seen["finished"] == seen["entered"]
    assert "result" in seen["first"]


def test_a_cancel_racing_the_end_of_a_turn_always_gets_an_answer(project):
    client = FakeClient(StreamingBrain(["ok"] * 130), interrupt=remote.interrupt_main_thread)
    reasons, lost = [], []

    def drive() -> None:
        client.initialize()
        session_id = client.new_session(project)
        for number in range(120):
            pending = client.start("session/prompt", {"sessionId": session_id,
                                                      "prompt": [{"type": "text", "text": f"q{number}"}]})
            time.sleep(random.random() * 0.004)
            client.notify("session/cancel", {"sessionId": session_id})
            deadline = time.monotonic() + 5
            while pending not in client.responses and time.monotonic() < deadline:
                time.sleep(0.002)
            if pending not in client.responses:
                lost.append(number)
                return
            reasons.append(client.responses[pending].get("result", {}).get("stopReason"))
        client.stdin_of_server.close()

    driver = threading.Thread(target=drive, daemon=True)
    driver.start()
    client.server.run()
    driver.join(30)
    assert lost == []
    assert set(reasons) <= {"end_turn", "cancelled"} and len(reasons) == 120


def test_closing_a_session_settles_the_watch_by_putting_changes_back(made, project, monkeypatch):
    calls = []
    monkeypatch.setattr(acp_sessions.agent, "settle_watch", lambda *arguments, **keywords: calls.append((arguments, keywords)))
    client = made([])
    client.initialize()
    session_id = client.new_session(project)
    workspace = client.server.open[session_id].session.workspace
    client.close()
    assert len(calls) == 1
    (watched, confirm, _terminal), keywords = calls[0]
    assert watched is workspace
    assert confirm("Keep it?") is False
    assert keywords["wording"] is auto_watch.ASKING


def test_the_servers_of_a_session_are_stopped_when_it_closes(made, project, monkeypatch):
    closed = []
    real = extras.Extras.close
    monkeypatch.setattr(extras.Extras, "close", lambda self: closed.append(True) or real(self))
    client = made([])
    client.initialize()
    session_id = client.new_session(project)
    assert client.call("session/close", {"sessionId": session_id})["result"] == {}
    assert closed == [True]
    answer = client.call("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "x"}]})
    assert answer["error"]["code"] == acp_wire.SESSION_NOT_FOUND


def test_the_agent_advertises_that_sessions_can_be_closed(made):
    answer = made([]).initialize()["result"]
    assert answer["agentCapabilities"]["sessionCapabilities"] == {"close": {}}


def test_only_a_few_sessions_stay_open_and_the_oldest_is_torn_down(made, project, monkeypatch):
    torn_down = []
    real = acp_sessions.Closer.close
    monkeypatch.setattr(acp_sessions.Closer, "close", lambda self: torn_down.append(self) or real(self))
    client = made([])
    client.initialize()
    first = client.new_session(project)
    descriptors = len(os.listdir(OPEN_DESCRIPTORS))
    for _ in range(acp_server.MAX_OPEN_SESSIONS + 12):
        client.new_session(project)
    assert len(client.server.open) == acp_server.MAX_OPEN_SESSIONS
    assert first not in client.server.open
    assert len(torn_down) == 13
    assert len(os.listdir(OPEN_DESCRIPTORS)) - descriptors < 10


def test_a_cancel_or_prompt_for_an_unknown_session_leaves_nothing_behind(made):
    client = made([])
    client.initialize()
    client.notify("session/cancel", {"sessionId": "ghost"})
    client.call("session/prompt", {"sessionId": "ghost", "prompt": [{"type": "text", "text": "x"}]})
    assert client.server.flags == {}


def test_a_session_that_fails_to_start_is_torn_down(made, project, monkeypatch):
    torn_down = []
    real = acp_sessions.Closer.close
    monkeypatch.setattr(acp_sessions.Closer, "close", lambda self: torn_down.append(self) or real(self))

    def fail(self, source):
        raise RuntimeError("the start hook broke")

    monkeypatch.setattr(acp_sessions.Session, "start_hook", fail)
    client = made([])
    client.initialize()
    answer = client.call("session/new", {"cwd": str(project), "mcpServers": []})
    assert answer["error"]["code"] == acp_wire.INTERNAL_ERROR
    assert len(torn_down) == 1
    assert client.server.open == {} and client.server.flags == {}


def test_the_editor_sees_titles_and_text_without_terminal_control_codes(made, project):
    command = "echo ok \u202e #txt.olleh\x1b[2K\rls"
    client = made([[("run_command", {"command": command})], "\x1b[31mdone\x1b[0m\u202e"])
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "go")
    title = client.requests_seen[0]["params"]["toolCall"]["title"]
    announced = client.updates_of("tool_call")[0]["title"]
    for shown in (title, announced, text_of(client)):
        assert "\u202e" not in shown and "\x1b" not in shown and "\r" not in shown
    assert text_of(client).startswith("done")


def test_secrets_in_tool_results_do_not_reach_the_editor(made, project):
    (project / "key.pem").write_text("-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAKj34GkxFhD90vcNLYLInFEX6Ppy1tPf9Cnzj4p4\n"
                                     "-----END RSA PRIVATE KEY-----\n")
    client = made([[("read_file", {"path": "key.pem"})], "Read."])
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "read it")
    sent = json.dumps(client.updates)
    assert "MIIBOgIBAAJB" not in sent


def test_a_file_name_that_is_not_utf8_does_not_break_the_turn(made, project):
    require_raw_byte_names(project)
    os.close(os.open(os.path.join(os.fsencode(project), b"bad\xff.txt"), os.O_CREAT | os.O_WRONLY))
    client = made([[("list_files", {"pattern": "*"})], "Listed.", "Second."])
    client.initialize()
    session_id = client.new_session(project)
    assert client.prompt(session_id, "list")["result"] == {"stopReason": "end_turn"}
    assert client.updates_of("tool_call_update")[-1]["status"] == "completed"
    assert client.prompt(session_id, "again")["result"] == {"stopReason": "end_turn"}


def test_a_lone_surrogate_in_a_method_name_or_folder_does_not_kill_the_server(made):
    client = made([])
    client.initialize()
    client.send_raw(b'{"jsonrpc":"2.0","id":7,"method":"nope\\ud800","params":{}}\n')
    client.wait_until(lambda: 7 in client.responses)
    assert client.responses[7]["error"]["code"] == acp_wire.METHOD_NOT_FOUND
    client.send_raw(b'{"jsonrpc":"2.0","id":8,"method":"session/new","params":{"cwd":"/tmp/\\ud800","mcpServers":[]}}\n')
    client.wait_until(lambda: 8 in client.responses)
    assert "error" in client.responses[8]
    assert client.initialize()["result"]["protocolVersion"] == 1


def test_deeply_nested_json_is_a_parse_error_and_the_server_lives(made):
    client = made([])
    client.send_raw(b"[" * 200_000 + b"\n")
    client.wait_until(lambda: None in client.responses)
    assert client.responses[None]["error"]["code"] == acp_wire.PARSE_ERROR
    assert client.initialize()["result"]["protocolVersion"] == 1


@pytest.mark.parametrize("wrong_id", [True, 1.0, "1"])
def test_only_an_answer_with_exactly_the_requests_id_resolves_it(made, project, wrong_id):
    client = made([[WRITE], "Done."], answers={"session/request_permission": None})
    client.initialize()
    session_id = client.new_session(project)
    pending = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "x"}]})
    client.wait_until(lambda: client.requests_seen)
    asked = client.requests_seen[0]["id"]
    allowed = {"outcome": {"outcome": "selected", "optionId": "allow"}}
    client.send({"jsonrpc": "2.0", "id": wrong_id, "result": allowed})
    time.sleep(0.3)
    assert pending not in client.responses and not (project / "made.txt").exists()
    client.send({"jsonrpc": "2.0", "id": asked, "result": allowed})
    client.wait_for(pending)
    assert (project / "made.txt").exists()


def test_a_session_id_that_is_not_a_plain_name_is_refused(made, project):
    client = made([])
    client.initialize()
    answer = client.call("session/load", {"sessionId": "../../../../etc/passwd", "cwd": str(project), "mcpServers": []})
    assert answer["error"]["code"] == acp_wire.INVALID_PARAMS


def test_an_open_session_cannot_be_loaded_for_another_folder(made, project, tmp_path):
    client = made(["First."])
    client.initialize()
    session_id = client.new_session(project)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    answer = client.call("session/load", {"sessionId": session_id, "cwd": str(elsewhere), "mcpServers": []})
    assert answer["error"]["code"] == acp_wire.INVALID_PARAMS


def test_a_loaded_session_keeps_the_id_the_client_gave(made, project):
    first = made(["First."])
    first.initialize()
    session_id = first.new_session(project)
    first.prompt(session_id, "hello")
    second = made([])
    second.initialize()
    second.call("session/load", {"sessionId": session_id, "cwd": str(project), "mcpServers": []})
    assert list(second.server.open) == [session_id]


def test_a_session_gets_every_safety_step_the_terminal_chat_gets(made, project):
    client = made([])
    client.initialize()
    session_id = client.new_session(project)
    opened = client.server.open[session_id].session
    assert opened.workspace.sandbox is not None and opened.workspace.rules is not None
    assert opened.gate.instead is not None and opened.gate.notice is not None and opened.gate.review is not None
    assert opened.gate.rules is not None


def test_ending_on_a_terminate_signal_closes_the_sessions(project):
    client = FakeClient(StreamingBrain([]), interrupt=remote.interrupt_main_thread)
    torn_down = []
    real = acp_sessions.Closer.close

    def driver() -> None:
        client.initialize()
        client.new_session(project)
        os.kill(os.getpid(), signal.SIGTERM)

    original = acp_sessions.Closer.close
    acp_sessions.Closer.close = lambda self: torn_down.append(self) or real(self)
    try:
        threading.Thread(target=driver, daemon=True).start()
        with pytest.raises(SystemExit) as stopped:
            client.server.run_ending_on_signals()
    finally:
        acp_sessions.Closer.close = original
    assert stopped.value.code == 128 + signal.SIGTERM
    assert client.server.ending is True
    assert len(torn_down) == 1


def test_closing_a_session_with_a_question_open_cancels_the_turn_and_the_agent_stays_alive(made, project):
    client = made([[WRITE], "Done."], answers={"session/request_permission": None})
    client.initialize()
    session_id = client.new_session(project)
    pending = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "x"}]})
    client.wait_until(lambda: client.requests_seen)
    closing = client.start("session/close", {"sessionId": session_id})
    assert client.wait_for(pending)["result"] == {"stopReason": "cancelled"}
    assert client.wait_for(closing)["result"] == {}
    assert not (project / "made.txt").exists()
    assert client.new_session(project)


def test_closing_a_session_during_a_long_model_call_stops_it(made, project):
    client = made([hang_forever])
    client.initialize()
    session_id = client.new_session(project)
    pending = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "slow"}]})
    client.wait_until(lambda: client.brain.prompts)
    closing = client.start("session/close", {"sessionId": session_id})
    assert client.wait_for(pending)["result"] == {"stopReason": "cancelled"}
    assert client.wait_for(closing)["result"] == {}
    assert session_id not in client.server.open
    assert client.new_session(project)


def test_the_session_evicted_is_the_one_used_least_recently(made, project):
    client = made(["a"] * 4)
    client.initialize()
    active = client.new_session(project)
    others = [client.new_session(project) for _ in range(acp_server.MAX_OPEN_SESSIONS - 1)]
    assert client.prompt(active, "still using this one")["result"]["stopReason"] == "end_turn"
    client.new_session(project)
    assert active in client.server.open
    assert others[0] not in client.server.open


def test_a_session_that_fails_to_open_evicts_nothing(made, project):
    client = made([])
    client.initialize()
    first = client.new_session(project)
    for _ in range(acp_server.MAX_OPEN_SESSIONS - 1):
        client.new_session(project)
    client.server.factory.load_settings = lambda: (_ for _ in ()).throw(acp_sessions.settings.SettingsError("broken"))
    assert "error" in client.call("session/new", {"cwd": str(project), "mcpServers": []})
    assert first in client.server.open and len(client.server.open) == acp_server.MAX_OPEN_SESSIONS


def test_a_session_with_a_question_open_is_never_evicted(made, project):
    client = made([])
    client.initialize()
    session_id = client.new_session(project)
    for _ in range(acp_server.MAX_OPEN_SESSIONS - 1):
        client.new_session(project)
    client.server.open[session_id].terminal.asking = 1
    client.new_session(project)
    assert session_id in client.server.open


def test_the_interruptible_flag_is_cleared_even_when_the_interrupt_arrives_before_the_clearing(project, monkeypatch):
    real_held = acp_server.interrupts_held
    in_window = threading.Event()
    state = {"leaving": False}

    @contextlib.contextmanager
    def held_after_a_gap():
        if state["leaving"]:
            state["leaving"] = False
            in_window.set()
            time.sleep(0.3)
        with real_held():
            yield

    monkeypatch.setattr(acp_server, "interrupts_held", held_after_a_gap)
    real_leave = acp_server.TurnGate.leave

    def leave(self):
        state["leaving"] = True
        real_leave(self)

    monkeypatch.setattr(acp_server.TurnGate, "leave", leave)
    real_settle = agent.settle_watch
    seen = {"entered": 0, "finished": 0}
    in_settle = threading.Event()
    client = FakeClient(StreamingBrain(["ok", "ok"]), interrupt=remote.interrupt_main_thread)

    def slow_settle(*arguments, **keywords):
        seen["entered"] += 1
        in_settle.set()
        time.sleep(0.6)
        real_settle(*arguments, **keywords)
        seen["finished"] += 1

    monkeypatch.setattr(agent, "settle_watch", slow_settle)

    def drive() -> None:
        client.initialize()
        session_id = client.new_session(project)
        pending = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "q"}]})
        in_window.wait(10)
        client.notify("session/cancel", {"sessionId": session_id})
        in_settle.wait(10)
        time.sleep(0.1)
        client.notify("session/cancel", {"sessionId": session_id})
        client.wait_for(pending)
        client.stdin_of_server.close()

    driver = threading.Thread(target=drive, daemon=True)
    driver.start()
    client.server.run()
    driver.join(30)
    assert seen["finished"] == seen["entered"]


def test_a_request_cut_short_by_an_interrupt_still_gets_an_answer_and_the_server_goes_on(made, project):
    client = made([])
    client.initialize()
    session_id = client.new_session(project)

    def interrupted(params):
        raise KeyboardInterrupt

    client.server.methods["session/set_mode"] = interrupted
    answer = client.call("session/set_mode", {"sessionId": session_id, "modeId": "plan"})
    assert answer["error"]["code"] == acp_wire.INTERNAL_ERROR
    assert client.initialize()["result"]["protocolVersion"] == 1


def test_a_prompt_cut_short_by_an_interrupt_before_it_starts_is_answered_as_cancelled(made, project):
    client = made([])
    client.initialize()
    session_id = client.new_session(project)

    def interrupted(params):
        raise KeyboardInterrupt

    client.server.methods["session/prompt"] = interrupted
    flags = client.server.flags_for(session_id)
    answer = client.call("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "x"}]})
    assert answer["result"] == {"stopReason": "cancelled"}
    assert flags.running is False


def test_a_lone_surrogate_is_replaced_before_it_is_written(made, project):
    require_raw_byte_names(project)
    os.close(os.open(os.path.join(os.fsencode(project), b"bad\xff.txt"), os.O_CREAT | os.O_WRONLY))
    client = made([[("list_files", {"pattern": "*"})], "Listed."])
    written = []
    real_write = client.server.writer.stream.write
    client.server.writer.stream.write = lambda data: written.append(data) or real_write(data)
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "list")
    frames = b"".join(written)
    assert b"\\udcff" not in frames and b"\\ufffd" in frames


def test_error_text_that_echoes_the_client_has_control_codes_removed(made):
    client = made([])
    client.initialize()
    client.send_raw(b'{"jsonrpc":"2.0","id":9,"method":"x\\u001b[2Jy\\u202e","params":{}}\n')
    client.wait_until(lambda: 9 in client.responses)
    message = client.responses[9]["error"]["message"]
    assert "\x1b" not in message and "\u202e" not in message


def test_bidi_and_control_characters_in_a_diff_are_marked_like_the_terminal_marks_them(made, project):
    content = "name = 'a\u202eb'\nbell\x07\n"
    client = made([[("write_file", {"path": "made.txt", "content": content})], "Done."],
                  answers={"session/request_permission": allow})
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "make it")
    shown = client.updates_of("tool_call")[0]["content"][0]["newText"]
    assert "\u202e" not in shown and "\x07" not in shown


def test_a_session_that_is_ending_does_not_wait_on_the_editor(made, project):
    client = made([])
    client.initialize()
    session_id = client.new_session(project)
    client.server.ending = True
    assert client.server.ask_client(session_id, {"toolCallId": "t", "title": "x"},
                                    [{"optionId": "allow", "name": "Allow", "kind": "allow_once"}]) is None
    assert client.requests_seen == []


CHILD_HEAD = """
import os, signal, sys, threading, time
from pathlib import Path
from arty_cli import acp_server, acp_sessions, cli, remote
from tests.acp_client import FakeClient, StreamingBrain
"""
SOURCE_ROOT = str(Path(__file__).resolve().parents[1])


def run_child(body: str, tmp_path: Path, seconds: float = 20.0):
    script = tmp_path / "child.py"
    script.write_text(textwrap.dedent(body))
    environment = {**os.environ, "PYTHONPATH": SOURCE_ROOT, "HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / "cfg")}
    try:
        done = subprocess.run([sys.executable, str(script)], cwd=SOURCE_ROOT, env=environment, capture_output=True,
                              text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return "TIMEOUT", "", ""
    return done.returncode, done.stdout, done.stderr


def test_a_terminate_signal_landing_while_the_flag_lock_is_held_does_not_deadlock(tmp_path):
    body = CHILD_HEAD + """
client = FakeClient(StreamingBrain([]), interrupt=remote.interrupt_main_thread)
server = client.server
threading.Thread(target=lambda: (time.sleep(0.3), os.kill(os.getpid(), signal.SIGTERM)), daemon=True).start()
with cli.signals_end_cleanly(takes_interrupt_back=True):
    for name in cli.ENDING_SIGNALS:
        signal.signal(getattr(signal, name), server.end_on_signal)
    try:
        with server.flag_lock:
            time.sleep(3)
    except SystemExit as stop:
        print("EXITED", stop.code, flush=True)
"""
    for _ in range(6):
        code, out, _err = run_child(body, tmp_path, 60)
        assert (code, out.strip()) == (0, f"EXITED {128 + signal.SIGTERM}")


def test_a_second_ending_signal_does_not_cut_the_teardown_short(tmp_path):
    body = CHILD_HEAD + """
closed = []
real = acp_sessions.Closer.close
def slow_close(self):
    closed.append("start")
    time.sleep(0.4)
    real(self)
    closed.append("done")
acp_sessions.Closer.close = slow_close
project = Path(os.environ["HOME"]) / "proj"
project.mkdir(exist_ok=True)
client = FakeClient(StreamingBrain([]), interrupt=remote.interrupt_main_thread)
def drive():
    client.initialize()
    for _ in range(3):
        client.new_session(project)
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(0.2)
    os.kill(os.getpid(), signal.SIGHUP)
threading.Thread(target=drive, daemon=True).start()
try:
    client.server.run_ending_on_signals()
except SystemExit as stop:
    print("EXIT", stop.code)
print("closes", closed, "open", len(client.server.open), flush=True)
"""
    code, out, _err = run_child(body, tmp_path, 30)
    assert code == 0
    assert f"EXIT {128 + signal.SIGTERM}" in out
    assert "closes ['start', 'done', 'start', 'done', 'start', 'done'] open 0" in out


def test_an_interrupt_during_the_answer_to_an_interrupted_request_does_not_stop_the_server(made, project):
    client = made(["Done."])
    client.initialize()
    session_id = client.new_session(project)
    real_result = client.server.writer.result

    def result(request_id, body):
        if isinstance(body, dict) and "stopReason" in body:
            raise KeyboardInterrupt
        return real_result(request_id, body)

    client.server.writer.result = result
    client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "x"}]})
    client.wait_until(lambda: client.brain.prompts)
    assert client.initialize()["result"]["protocolVersion"] == 1


def test_a_prompt_interrupted_before_it_starts_leaves_no_queued_count_and_no_stale_cancel(made, project, monkeypatch):
    client = made(["one", "two"])
    client.initialize()
    session_id = client.new_session(project)
    real_text = acp_server.prompt_text
    state = {"armed": True}

    def text(blocks, root):
        if state["armed"]:
            state["armed"] = False
            raise KeyboardInterrupt
        return real_text(blocks, root)

    monkeypatch.setattr(acp_server, "prompt_text", text)
    first = client.prompt(session_id, "x")
    flags = client.server.flags_for(session_id)
    assert first["result"] == {"stopReason": "cancelled"}
    assert (flags.queued, flags.running) == (0, False)
    client.notify("session/cancel", {"sessionId": session_id})
    time.sleep(0.2)
    assert client.prompt(session_id, "y")["result"] == {"stopReason": "end_turn"}


def test_marked_text_tells_apart_hidden_characters_that_differ():
    assert view.marked_exactly("a\u202eb") != view.marked_exactly("a\u202db")
    assert view.marked_exactly("a\x01b") != view.marked_exactly("a\x02b")
    assert view.marked_exactly("one\r\ntwo") == "one\ntwo"
    assert view.marked_exactly("plain text") == "plain text"


def test_a_refused_new_session_runs_no_start_hook_and_opens_nothing(made, project, monkeypatch):
    client = made([])
    client.initialize()
    ids = [client.new_session(project) for _ in range(acp_server.MAX_OPEN_SESSIONS)]
    for session_id in ids:
        client.server.open[session_id].terminal.asking = 1
    hooks, closes = [], []
    real_hook = acp_sessions.Session.start_hook
    real_close = acp_sessions.Closer.close
    monkeypatch.setattr(acp_sessions.Session, "start_hook", lambda self, kind: hooks.append(kind) or real_hook(self, kind))
    monkeypatch.setattr(acp_sessions.Closer, "close", lambda self: closes.append(self) or real_close(self))
    answer = client.call("session/new", {"cwd": str(project), "mcpServers": []})
    assert answer["error"]["code"] == acp_wire.INTERNAL_ERROR
    assert hooks == [] and closes == []
    assert len(client.server.open) == acp_server.MAX_OPEN_SESSIONS == len(client.server.flags)


FULL_CHILD_HEAD = CHILD_HEAD + """
from tests.acp_client import hang_forever
project = Path(os.environ["HOME"]) / "proj"
project.mkdir(exist_ok=True)
allow = lambda p: {"outcome": {"outcome": "selected", "optionId": p["options"][0]["optionId"]}}
"""


def is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return open(f"/proc/{pid}/stat").read().split()[2] not in ("Z", "X")


def test_a_terminate_signal_stops_the_command_a_terminal_chat_is_running(tmp_path):
    pidfile = tmp_path / "pid"
    body = f"""
import os, signal, sys, threading, time
from pathlib import Path
from arty_cli import cli, tools
workspace = tools.Workspace(Path(os.environ["HOME"]))
threading.Thread(target=lambda: (time.sleep(1.0), os.kill(os.getpid(), signal.SIGTERM)), daemon=True).start()
with cli.signals_end_cleanly():
    tools.run_command(workspace, "echo $$ > {pidfile}; exec sleep 60", timeout_seconds=50)
"""
    code, _out, _err = run_child(body, tmp_path, 30)
    pid = int(pidfile.read_text())
    still = is_running(pid)
    if still:
        os.kill(pid, signal.SIGKILL)
    assert code == 128 + signal.SIGTERM
    assert not still


def test_a_terminate_signal_stops_the_command_an_editor_session_is_running(tmp_path):
    pidfile = tmp_path / "pid"
    body = FULL_CHILD_HEAD + f"""
command = "echo $$ > {pidfile}; exec sleep 60"
client = FakeClient(StreamingBrain([[("run_command", {{"command": command, "timeout_seconds": 50}})], "done"]),
                    mode="allow-all", answers={{"session/request_permission": allow}},
                    interrupt=remote.interrupt_main_thread)
def drive():
    client.initialize()
    sid = client.new_session(project)
    client.start("session/prompt", {{"sessionId": sid, "prompt": [{{"type": "text", "text": "go"}}]}})
    while not Path("{pidfile}").exists() or not Path("{pidfile}").read_text().strip():
        time.sleep(0.02)
    time.sleep(0.2)
    os.kill(os.getpid(), signal.SIGTERM)
threading.Thread(target=drive, daemon=True).start()
try:
    client.server.run_ending_on_signals()
except SystemExit as stop:
    print("EXIT", stop.code, flush=True)
"""
    _code, out, _err = run_child(body, tmp_path, 30)
    pid = int(pidfile.read_text())
    still = is_running(pid)
    if still:
        os.kill(pid, signal.SIGKILL)
    assert f"EXIT {128 + signal.SIGTERM}" in out
    assert not still


def test_a_terminate_signal_during_the_teardown_after_end_of_input_does_not_cut_it_short(tmp_path):
    body = FULL_CHILD_HEAD + """
closed = []
real = acp_sessions.Closer.close
def slow_close(self):
    closed.append("start")
    time.sleep(0.4)
    real(self)
    closed.append("done")
acp_sessions.Closer.close = slow_close
client = FakeClient(StreamingBrain([]), interrupt=remote.interrupt_main_thread)
def drive():
    client.initialize()
    for _ in range(3):
        client.new_session(project)
    client.stdin_of_server.close()
    time.sleep(0.2)
    os.kill(os.getpid(), signal.SIGTERM)
threading.Thread(target=drive, daemon=True).start()
try:
    client.server.run_ending_on_signals()
except SystemExit as stop:
    print("EXIT", stop.code)
print("closes", closed, "open", len(client.server.open), flush=True)
"""
    _code, out, _err = run_child(body, tmp_path, 30)
    assert f"EXIT {128 + signal.SIGTERM}" in out
    assert "closes ['start', 'done', 'start', 'done', 'start', 'done'] open 0" in out


def test_an_interrupt_right_after_a_terminate_signal_still_ends_the_process(tmp_path):
    body = FULL_CHILD_HEAD + """
def step(_messages):
    try:
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(1)
    finally:
        signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)
        time.sleep(0.2)
    return "never"
client = FakeClient(StreamingBrain([step]), interrupt=remote.interrupt_main_thread)
def drive():
    client.initialize()
    sid = client.new_session(project)
    print("PROMPT", client.prompt(sid, "go"), flush=True)
threading.Thread(target=drive, daemon=True).start()
try:
    client.server.run_ending_on_signals()
    print("RETURNED", flush=True)
except SystemExit as stop:
    print("EXIT", stop.code, flush=True)
"""
    code, out, _err = run_child(body, tmp_path, 20)
    assert code == 0 and f"EXIT {128 + signal.SIGTERM}" in out and "PROMPT" not in out


def test_a_message_after_a_write_cut_short_starts_on_a_fresh_line():
    read_end, write_end = os.pipe()
    writer = acp_wire.FrameWriter(os.fdopen(write_end, "wb"))
    real_write = writer.stream.write
    state = {"cut": True}

    def cutting(data):
        if state["cut"] and len(data) > 10:
            state["cut"] = False
            real_write(data[:10])
            raise SystemExit(143)
        return real_write(data)

    writer.stream.write = cutting
    with pytest.raises(SystemExit):
        writer.notify("big", {"text": "x" * 100})
    writer.notify("after", {"n": 1})
    writer.finish()
    writer.stream.close()
    lines = [line for line in os.fdopen(read_end, "rb").read().split(b"\n") if line]
    assert json.loads(lines[-1])["method"] == "after"
    assert len(lines) == 2


def write_noting_an_interrupt(writer: acp_wire.FrameWriter, message: dict, interrupted: threading.Event) -> None:
    try:
        writer.write(message)
    except KeyboardInterrupt:
        interrupted.set()


def test_an_interrupt_during_the_write_of_a_whole_message_puts_no_empty_line_before_the_next():
    read_end, write_end = os.pipe()
    writer = acp_wire.FrameWriter(os.fdopen(write_end, "wb"))
    interrupted = threading.Event()
    big = {"method": "big", "params": {"text": "x" * 2_000_000}}
    writing = threading.Thread(target=write_noting_an_interrupt, args=(writer, big, interrupted), daemon=True)
    writing.start()
    with os.fdopen(read_end, "rb", buffering=0) as sent:
        begun = sent.read(1)
        raise_interrupt_in(writing)()
        lines = io.BufferedReader(sent)
        assert json.loads(begun + lines.readline()) == {"jsonrpc": "2.0", **big}
        assert interrupted.wait(WAIT_SECONDS)
        writer.notify("after", {"n": 1})
        assert json.loads(lines.readline())["method"] == "after"
        writer.finish()
        writer.stream.close()


def test_an_interrupt_during_the_flush_of_a_whole_message_puts_no_empty_line_before_the_next():
    class InterruptedOnce(io.BytesIO):
        interrupts = [KeyboardInterrupt]

        def flush(self) -> None:
            if self.interrupts:
                raise self.interrupts.pop()

    writer = acp_wire.FrameWriter(InterruptedOnce())
    with pytest.raises(KeyboardInterrupt):
        writer.notify("first", {})
    writer.notify("after", {})
    writer.finish()
    assert [json.loads(line)["method"] for line in writer.stream.getvalue().splitlines()] == ["first", "after"]


def test_a_stalled_editor_cannot_hold_up_the_teardown_writes_forever():
    read_end, write_end = os.pipe()
    writer = acp_wire.FrameWriter(os.fdopen(write_end, "wb"))
    writer.limit_each_write_to(0.3)
    started = time.monotonic()
    with pytest.raises(acp_wire.ClientGone):
        writer.notify("big", {"text": "x" * 2_000_000})
    assert time.monotonic() - started < 5
    assert writer.abandoned
    with pytest.raises(acp_wire.ClientGone):
        writer.notify("more", {})
    writer.finish()
    os.close(read_end)


def test_a_prompt_counted_as_waiting_is_not_lost_when_a_settle_runs_between_the_count_and_the_queue(made, project):
    client = made(["one", "two"])
    client.initialize()
    busy_id = client.new_session(project)
    waiting_id = client.new_session(project)
    server = client.server
    flags = server.flags_for(waiting_id)
    entered = threading.Event()
    hold = threading.Event()
    real_prompt = server.methods["session/prompt"]

    def blocked_prompt(params):
        entered.set()
        hold.wait(10)
        return real_prompt(params)

    server.methods["session/prompt"] = blocked_prompt
    client.start("session/prompt", {"sessionId": busy_id, "prompt": [{"type": "text", "text": "x"}]})
    assert entered.wait(5)
    real_put = server.inbox.put
    placing = threading.Event()

    def slow_put(message, *arguments, **keywords):
        placing.set()
        time.sleep(0.5)
        return real_put(message, *arguments, **keywords)

    server.inbox.put = slow_put
    client.start("session/prompt", {"sessionId": waiting_id, "prompt": [{"type": "text", "text": "y"}]})
    assert placing.wait(5)
    server.settle_after_interrupt(flags, waiting_id)
    server.inbox.put = real_put
    client.notify("session/cancel", {"sessionId": waiting_id})
    client.wait_until(flags.cancel.is_set)
    hold.set()


def test_a_session_with_a_prompt_waiting_is_never_evicted(made, project):
    client = made([])
    client.initialize()
    session_id = client.new_session(project)
    for _ in range(acp_server.MAX_OPEN_SESSIONS - 1):
        client.new_session(project)
    client.server.flags_for(session_id).queued = 1
    client.new_session(project)
    assert session_id in client.server.open


@pytest.mark.parametrize("real, literal", [
    ("a\x01b", "a\\x01b"),
    ("a\u202eb", "a\\u202eb"),
    ("\\\x01", "\\x01"),
    ("\x1b]0;\U0001f600\x07", "\x1b]0;\\U0001f600\x07"),
    ("\U0001f600", "\\U0001f600"),
])
def test_marked_text_is_never_the_same_for_a_hidden_character_and_the_text_that_spells_it(real, literal):
    assert view.marked_exactly(real) != view.marked_exactly(literal)


@pytest.mark.parametrize("hidden", ["\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad", "\U000e0041", "\u180e",
                                    "\u2028", "\u202a"])
def test_zero_width_and_format_characters_are_shown(hidden):
    shown = view.marked_exactly(f"a{hidden}b")
    assert hidden not in shown and shown.startswith("a\\") and shown != "ab"


def test_ordinary_backslashes_and_text_are_left_alone():
    assert view.marked_exactly("C:\\new\\path and x = 'tab\\t'") == "C:\\new\\path and x = 'tab\\t'"


@pytest.mark.parametrize("unit", ["\x01\u202e", "\x1bP", "\x1b[", "\\"])
def test_marking_the_largest_diff_stays_fast(unit):
    assert_grows_linearly(lambda count: view.marked_exactly(unit * count), 12_500)


FAKE_MCP_SERVER = str(Path(__file__).with_name("fake_mcp_server.py"))
EDITOR_MCP_NAME = "ed"


class ToolRecordingBrain(StreamingBrain):
    def __init__(self, steps):
        super().__init__(steps)
        self.offered = []

    def reply(self, messages, tools, on_text):
        self.offered.append([tool["function"]["name"] for tool in tools])
        return super().reply(messages, tools, on_text)


@pytest.fixture
def recorded_client(project):
    clients = []

    def make(steps, **options) -> FakeClient:
        found = FakeClient(ToolRecordingBrain(steps), **options)
        clients.append(found)
        return found

    yield make
    for found in clients:
        found.close()


def editor_stdio(name=EDITOR_MCP_NAME, **env) -> dict:
    return {"name": name, "command": sys.executable, "args": [FAKE_MCP_SERVER],
            "env": [{"name": key, "value": str(value)} for key, value in env.items()]}


def open_with(client: FakeClient, project, servers: list) -> dict:
    return client.call("session/new", {"cwd": str(project), "mcpServers": servers})


def hub_of(client: FakeClient, session_id: str):
    return client.server.open[session_id].session.extras.hub


def process_of(client: FakeClient, session_id: str, name: str = EDITOR_MCP_NAME):
    return hub_of(client, session_id).servers[name].process


def tool_names_offered(client: FakeClient) -> list[str]:
    return client.brain.offered[-1]


def test_a_stdio_server_from_the_editor_has_its_tools_offered_to_the_model(recorded_client, project):
    client = recorded_client(["ok"])
    client.initialize()
    answer = open_with(client, project, [editor_stdio()])
    assert "result" in answer
    client.prompt(answer["result"]["sessionId"], "hi")
    assert {"mcp__ed__echo", "mcp__ed__fail", "mcp__ed__slow", "mcp__ed__crash"} <= set(tool_names_offered(client))


def test_the_environment_the_editor_gives_reaches_the_server(recorded_client, project, tmp_path):
    log = tmp_path / "mcp.log"
    client = recorded_client([])
    client.initialize()
    open_with(client, project, [editor_stdio(FAKE_MCP_LOG=log)])
    client.wait_until(lambda: log.exists() and "notification notifications/initialized" in log.read_text())


def test_a_tool_of_an_editor_server_asks_the_editor_in_default_mode(recorded_client, project):
    client = recorded_client([[("mcp__ed__fail", {})], "done"], answers={"session/request_permission": allow})
    client.initialize()
    session_id = open_with(client, project, [editor_stdio()])["result"]["sessionId"]
    client.prompt(session_id, "go")
    asked = [seen for seen in client.requests_seen if seen["method"] == "session/request_permission"]
    assert len(asked) == 1 and "ed" in asked[0]["params"]["toolCall"]["title"]
    assert "it broke" in str(client.brain.prompts[-1])


def test_a_refused_permission_keeps_an_editor_server_tool_from_running(recorded_client, project):
    client = recorded_client([[("mcp__ed__fail", {})], "done"], answers={"session/request_permission": reject})
    client.initialize()
    session_id = open_with(client, project, [editor_stdio()])["result"]["sessionId"]
    client.prompt(session_id, "go")
    assert "it broke" not in str(client.brain.prompts[-1])


def test_auto_mode_never_asks_before_running_an_editor_server_tool(recorded_client, project):
    client = recorded_client([[("mcp__ed__fail", {})], "done"], mode="auto")
    client.initialize()
    session_id = open_with(client, project, [editor_stdio()])["result"]["sessionId"]
    client.prompt(session_id, "go")
    assert [seen for seen in client.requests_seen if seen["method"] == "session/request_permission"] == []
    assert "it broke" in str(client.brain.prompts[-1])


def test_a_loaded_session_starts_the_servers_the_editor_lists(recorded_client, project):
    client = recorded_client(["first", "second"])
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "hello")
    client.call("session/close", {"sessionId": session_id})
    answer = client.call("session/load", {"sessionId": session_id, "cwd": str(project), "mcpServers": [editor_stdio()]})
    assert "result" in answer
    assert EDITOR_MCP_NAME in hub_of(client, session_id).servers
    client.prompt(session_id, "again")
    assert "mcp__ed__echo" in tool_names_offered(client)


def test_closing_a_session_stops_the_servers_the_editor_gave(recorded_client, project):
    client = recorded_client([])
    client.initialize()
    session_id = open_with(client, project, [editor_stdio()])["result"]["sessionId"]
    process = process_of(client, session_id)
    assert process.poll() is None
    client.call("session/close", {"sessionId": session_id})
    assert process.poll() is not None


def test_evicting_a_session_stops_the_servers_the_editor_gave(recorded_client, project):
    client = recorded_client([])
    client.initialize()
    first = open_with(client, project, [editor_stdio()])["result"]["sessionId"]
    process = process_of(client, first)
    for _ in range(acp_server.MAX_OPEN_SESSIONS):
        client.new_session(project)
    assert first not in client.server.open
    assert process.poll() is not None


def test_ending_the_connection_stops_the_servers_the_editor_gave(recorded_client, project):
    client = recorded_client([])
    client.initialize()
    session_id = open_with(client, project, [editor_stdio()])["result"]["sessionId"]
    process = process_of(client, session_id)
    client.close()
    assert process.poll() is not None


def test_a_terminate_signal_stops_the_servers_the_editor_gave(tmp_path):
    pidfile = tmp_path / "pid"
    body = FULL_CHILD_HEAD + f"""
import sys
client = FakeClient(StreamingBrain([]), interrupt=remote.interrupt_main_thread)
def drive():
    client.initialize()
    answer = client.call("session/new", {{"cwd": str(project), "mcpServers": [
        {{"name": "ed", "command": sys.executable, "args": [{FAKE_MCP_SERVER!r}], "env": []}}]}})
    sid = answer["result"]["sessionId"]
    Path("{pidfile}").write_text(str(client.server.open[sid].session.extras.hub.servers["ed"].process.pid))
    time.sleep(0.2)
    os.kill(os.getpid(), signal.SIGTERM)
threading.Thread(target=drive, daemon=True).start()
try:
    client.server.run_ending_on_signals()
except SystemExit as stop:
    print("EXIT", stop.code, flush=True)
"""
    _code, out, _err = run_child(body, tmp_path, 30)
    pid = int(pidfile.read_text())
    still = is_running(pid)
    if still:
        os.kill(pid, signal.SIGKILL)
    assert f"EXIT {128 + signal.SIGTERM}" in out
    assert not still


BAD_SERVER_LISTS = [
    ("not a list", "mcpServers must be a list"),
    ([5], "must be an object"),
    ([{"command": "x"}], "needs a name"),
    ([{"name": "", "command": "x"}], "needs a name"),
    ([{"name": 7, "command": "x"}], "needs a name"),
    ([{"name": "a"}], "command"),
    ([{"name": "a", "command": ""}], "command"),
    ([{"name": "a", "command": 5}], "command"),
    ([{"name": "a", "command": "x", "args": "-v"}], "args"),
    ([{"name": "a", "command": "x", "args": [1]}], "args"),
    ([{"name": "a", "command": "x", "env": {"A": "b"}}], "env"),
    ([{"name": "a", "command": "x", "env": [{"name": "A", "value": 1}]}], "env"),
    ([{"name": "a", "command": "x", "env": [{"value": "1"}]}], "env"),
    ([{"name": "a", "command": "x", "env": [{"name": "A=B", "value": "1"}]}], "env"),
    ([{"name": "a", "command": "x", "env": [{"name": "A", "value": "\ud800"}]}], "env"),
    ([{"name": "a", "command": "x", "args": ["\ud800"]}], "args"),
    ([{"name": "a", "command": "\ud800"}], "command"),
    ([{"name": "a" * 41, "command": "x"}], "needs a name"),
    ([{"name": "a b", "command": "x"}, {"name": "a_b", "command": "y"}], "same tool names"),
    ([{"name": "a", "type": "http", "url": "http://[::1", "headers": []}], "url"),
    ([{"name": "a", "type": "http", "url": "http://127.0.0.1:1/", "headers": [{"name": "X Bad:", "value": "1"}]}], "headers"),
    ([{"name": "a", "type": "http", "url": "http://127.0.0.1:1/", "headers": [{"name": "A", "value": "Bearer x\n"}]}], "headers"),
    ([{"name": "a", "type": "http", "url": "http://127.0.0.1:1/", "headers": [{"name": "A", "value": "caf\u20ac"}]}], "headers"),
    ([{"name": "a", "command": "x\x00y"}], "command"),
    ([{"name": "a", "type": "sse", "url": "http://127.0.0.1:1/sse", "headers": []}], "sse"),
    ([{"name": "a", "type": "carrier-pigeon"}], "type"),
    ([{"name": "a", "type": "http", "url": "ftp://x", "headers": []}], "url"),
    ([{"name": "a", "type": "http", "url": "http://127.0.0.1:1/", "headers": {"A": "b"}}], "headers"),
    ([{"name": "a", "type": "http", "url": "http://127.0.0.1:1/", "headers": [{"name": "A", "value": 2}]}], "headers"),
    ([{"name": "a", "command": "x"}, {"name": "a", "command": "y"}], "both called a"),
]


@pytest.mark.parametrize("servers,wording", BAD_SERVER_LISTS)
def test_a_bad_server_list_is_refused_as_invalid_params_and_opens_nothing(made, project, servers, wording):
    client = made([])
    client.initialize()
    answer = open_with(client, project, servers)
    assert answer["error"]["code"] == acp_wire.INVALID_PARAMS
    assert wording in answer["error"]["message"]
    assert client.server.open == {} and client.server.flags == {}


def test_a_bad_server_list_in_session_load_is_refused(made, project):
    client = made(["first"])
    client.initialize()
    session_id = client.new_session(project)
    client.prompt(session_id, "hello")
    answer = client.call("session/load", {"sessionId": session_id, "cwd": str(project), "mcpServers": [{"name": "a"}]})
    assert answer["error"]["code"] == acp_wire.INVALID_PARAMS


def test_a_missing_server_list_means_no_servers(made, project):
    client = made([])
    client.initialize()
    answer = client.call("session/new", {"cwd": str(project)})
    assert "result" in answer


def test_a_server_that_cannot_start_is_reported_in_the_session_and_the_session_works(recorded_client, project):
    broken = {"name": "broken", "command": str(project / "no-such-program"), "args": [], "env": []}
    client = recorded_client(["fine"])
    client.initialize()
    answer = open_with(client, project, [broken, editor_stdio()])
    session_id = answer["result"]["sessionId"]
    assert "MCP server broken didn't start" in text_of(client)
    assert client.prompt(session_id, "hi")["result"] == {"stopReason": "end_turn"}
    names = tool_names_offered(client)
    assert "mcp__ed__echo" in names and not any(name.startswith("mcp__broken__") for name in names)


def write_configured_server(name: str, **env) -> None:
    folder = settings.config_dir()
    folder.mkdir(parents=True, exist_ok=True)
    entry = {"command": sys.executable, "args": [FAKE_MCP_SERVER], "env": env}
    (folder / "settings.json").write_text(json.dumps({"mcpServers": {name: entry}}))


def test_an_editor_server_replaces_a_configured_one_of_the_same_name_in_that_session_only(recorded_client, project, tmp_path):
    configured_log, editor_log = tmp_path / "configured.log", tmp_path / "editor.log"
    write_configured_server(EDITOR_MCP_NAME, FAKE_MCP_LOG=str(configured_log))
    client = recorded_client([])
    client.initialize()
    with_editor = open_with(client, project, [editor_stdio(FAKE_MCP_LOG=editor_log)])["result"]["sessionId"]
    assert not configured_log.exists()
    without = client.new_session(project)
    assert hub_of(client, with_editor).servers[EDITOR_MCP_NAME].config.source == "the editor"
    assert hub_of(client, without).servers[EDITOR_MCP_NAME].config.source == "yours"
    assert "isn't started in this session" in text_of(client)
    assert len(hub_of(client, with_editor).servers) == 1


def test_an_editor_server_beside_a_configured_one_with_another_name_keeps_both(recorded_client, project):
    write_configured_server("mine")
    client = recorded_client(["ok"])
    client.initialize()
    session_id = open_with(client, project, [editor_stdio()])["result"]["sessionId"]
    client.prompt(session_id, "hi")
    assert {"mcp__mine__echo", "mcp__ed__echo"} <= set(tool_names_offered(client))


def test_the_agent_advertises_only_the_server_kinds_it_supports(made):
    capabilities = made([]).initialize()["result"]["agentCapabilities"]["mcpCapabilities"]
    assert capabilities == {"http": True, "sse": False}


@pytest.fixture
def http_notes():
    recorded = fake_http_mcp.Recorded()
    server, url = fake_http_mcp.serving(recorded)
    yield recorded, url
    server.shutdown()


def test_an_http_server_from_the_editor_is_started_with_its_headers_and_stopped_with_the_session(recorded_client, project, http_notes):
    recorded, url = http_notes
    entry = {"name": "notes", "type": "http", "url": url, "headers": [{"name": "Authorization", "value": "Bearer secret-token"}]}
    client = recorded_client(["ok"])
    client.initialize()
    session_id = open_with(client, project, [entry])["result"]["sessionId"]
    client.prompt(session_id, "hi")
    assert {"mcp__notes__lookup", "mcp__notes__save"} <= set(tool_names_offered(client))
    client.call("session/close", {"sessionId": session_id})
    assert recorded.deleted == [fake_http_mcp.SESSION]


def test_a_refused_header_value_is_never_echoed(made, project):
    entry = {"name": "web", "type": "http", "url": "http://127.0.0.1:9/mcp",
             "headers": [{"name": "Authorization", "value": "Bearer TOPSECRET123\n"}]}
    client = made([])
    client.initialize()
    answer = open_with(client, project, [editor_stdio(), entry])
    assert answer["error"]["code"] == acp_wire.INVALID_PARAMS
    assert "TOPSECRET123" not in json.dumps(answer) and "TOPSECRET123" not in client.log.getvalue()


def test_an_editor_http_server_answering_401_is_not_told_to_log_in(recorded_client, project):
    recorded = fake_http_mcp.Recorded()
    server, url = fake_http_mcp.serving(recorded)
    try:
        entry = {"name": "web", "type": "http", "url": url, "headers": [{"name": "Authorization", "value": "Bearer wrong"}]}
        client = recorded_client([])
        client.initialize()
        open_with(client, project, [entry])
        message = text_of(client)
        assert "didn't start" in message and "401" in message
        assert "login" not in message and "sign in" not in message.lower()
    finally:
        server.shutdown()


def test_an_editor_http_server_refusing_with_a_token_error_is_not_told_to_log_in():
    config = mcp.ServerConfig("web", "", [], {}, acp_mcp.EDITOR_SOURCE, url="http://127.0.0.1:9/mcp", plain=True)
    server = mcp.WebServer(config)
    for error in ({"code": 401, "message": "bad token"}, {"code": -32000, "message": "denied", "data": {"error": "invalid_token"}}):
        with pytest.raises(mcp.McpError) as raised:
            server.result_of({"id": 1, "error": error}, "initialize")
        assert not isinstance(raised.value, mcp.AuthRequired)
        assert "login" not in str(raised.value) and not server.needs_sign_in


def test_a_second_prompt_sent_while_a_turn_runs_waits_and_is_not_injected_into_it(made, project):
    release = threading.Event()
    reached = threading.Event()

    def hold_the_first_turn(_messages):
        reached.set()
        release.wait(10)
        return "First answer."

    client = made([hold_the_first_turn, "Second answer."])
    client.initialize()
    session_id = client.new_session(project)
    first = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "do the first thing"}]})
    assert reached.wait(5)
    second = client.start("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": "now the second thing"}]})
    time.sleep(0.5)
    assert second not in client.responses
    release.set()
    assert client.wait_for(first)["result"]["stopReason"] == "end_turn"
    assert client.wait_for(second)["result"]["stopReason"] == "end_turn"
    asked = client.brain.prompts
    assert len(asked) == 2
    assert "second thing" not in json.dumps(asked[0])
    assert "second thing" in json.dumps(asked[1])
