import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from arty_cli import acp_server, acp_wire, permissions, remote
from tests.acp_client import FakeClient, StreamingBrain, hang_forever
from tests.scripted import project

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
    from arty_cli import settings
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
    client.wait_until(lambda: client.server.flags_for(session_id).running)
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
    client.wait_until(lambda: client.server.flags_for(session_id).running)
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
        client.wait_until(lambda: client.server.flags_for(session_id).running)
        client.notify("session/cancel", {"sessionId": session_id})
        outcomes["cancelled"] = client.wait_for(pending)["result"]
        outcomes["next"] = client.prompt(session_id, "again")["result"]
        client.stdin_of_server.close()

    driver = threading.Thread(target=drive, daemon=True)
    driver.start()
    assert client.server.run() == 0
    driver.join(20)
    assert outcomes == {"cancelled": {"stopReason": "cancelled"}, "next": {"stopReason": "end_turn"}}
