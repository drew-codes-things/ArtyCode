import json
import threading

import pytest

from arty_cli import brain, messages_api, remote_model, retry, settings
from tests.fake_messages import (GOOD_KEY, MODEL, error_body, message_stream, messages_server, model_info,
                                 sent_key, sse)
from tests.fake_openai import outside_server

WRITE_FILE = {"type": "function", "function": {
    "name": "write_file", "description": "Write",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                   "required": ["path", "content"]}}}
LIST_EDITS = {"type": "function", "function": {
    "name": "multi_edit", "description": "Edit",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "edits": {"type": "array"}},
                   "required": ["path", "edits"]}}}
USER = {"role": "user", "content": "go"}


@pytest.fixture
def no_waiting(monkeypatch):
    monkeypatch.setattr(retry, "PATIENCE_SECONDS", 0)
    monkeypatch.setattr(retry, "sleep", lambda seconds: None)


def speaking(url, model=f"outside/{MODEL}", **more) -> brain.Brain:
    return brain.Brain(settings.Settings(outside_url=url, outside_key=GOOD_KEY, outside_protocol="messages",
                                         model=model, **more))


def talk(client, history=None, tools=()):
    return client.reply(history or [dict(USER)], list(tools), lambda text: None)


def posted(server):
    return [entry["body"] for entry in server.requests if entry["method"] == "POST"]


def ok():
    return (200, message_stream([{"type": "text", "text": "ok"}]))


def tool_stream(block_id, name, partial_json, thinking=None):
    blocks = ([{"type": "thinking", "thinking": thinking, "signature": "sig-1"}] if thinking else []) + [
        {"type": "tool_use", "id": block_id, "name": name, "partial_json": partial_json}]
    return (200, message_stream(blocks, "tool_use"))


def test_a_stream_that_ends_without_its_stop_reason_runs_no_tool(no_waiting):
    events = [{"type": "message_start", "message": {
        "id": "m", "type": "message", "role": "assistant", "model": MODEL, "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "toolu_1", "name": "multi_edit", "input": {}}},
        {"type": "content_block_delta", "index": 0, "delta": {
            "type": "input_json_delta", "partial_json": '{"path": "a.py", "edits": [{"old": "x"}, {"old": "cut'}}]
    with messages_server(posts=[(200, sse(events))]) as (url, _):
        with pytest.raises(brain.Dropped, match="stopped before its end"):
            talk(speaking(url), tools=[LIST_EDITS])


def test_a_tool_call_with_an_end_of_turn_stop_is_not_run(no_waiting):
    stream = message_stream([{"type": "tool_use", "id": "toolu_1", "name": "write_file",
                              "partial_json": '{"path": "a", "content": "b"}'}], "end_turn")
    with messages_server(posts=[(200, stream)]) as (url, _):
        with pytest.raises(brain.BrainError, match="did not finish properly, so it was not run"):
            talk(speaking(url), tools=[WRITE_FILE])


def conversation_with_thinking(url, content="x" * 5000):
    client = speaking(url)
    history = [dict(USER)]
    reply = talk(client, history, [WRITE_FILE])
    history.append({"role": "assistant", "content": None, "tool_calls": reply["tool_calls"]})
    history.append({"role": "tool", "tool_call_id": reply["tool_calls"][0]["id"], "content": "written"})
    return client, history


def test_saved_history_carries_no_private_keys_thinking_or_signatures():
    first = tool_stream("toolu_1", "write_file", json.dumps({"path": "a", "content": "b"}), "private plan")
    with messages_server(posts=[first, ok()]) as (url, server):
        client, history = conversation_with_thinking(url)
        talk(client, history, [WRITE_FILE])
    assert "sig-1" in json.dumps(posted(server)[1])
    assert all(set(message) <= set(brain.SHARED_TURN_KEYS) for message in history)
    assert "sig-1" not in json.dumps(history) and "private plan" not in json.dumps(history)


def test_pruned_tool_input_is_what_is_sent_not_the_stored_original():
    long = "x" * 5000
    first = tool_stream("toolu_1", "write_file", json.dumps({"path": "a", "content": long}))
    with messages_server(posts=[first, ok()]) as (url, server):
        client, history = conversation_with_thinking(url)
        history[1]["tool_calls"][0]["function"]["arguments"] = json.dumps({"path": "a", "content": "x" * 273})
        talk(client, history, [WRITE_FILE])
    assert long not in json.dumps(posted(server)[1])


def test_tool_use_ids_outside_the_safe_pattern_match_in_use_and_result():
    first = tool_stream("call:1/x", "write_file", json.dumps({"path": "a", "content": "b"}))
    with messages_server(posts=[first, ok()]) as (url, server):
        client, history = conversation_with_thinking(url)
        talk(client, history, [WRITE_FILE])
    sent = posted(server)[1]["messages"]
    used = sent[1]["content"][0]["id"]
    assert messages_api.SAFE_ID.match(used) and sent[2]["content"][0]["tool_use_id"] == used


def test_an_output_cap_answer_teaches_the_output_cap_not_a_window_and_retries_once():
    message = "max_tokens: 16000 > 8192, which is the maximum allowed number of output tokens for this model"
    models = {MODEL: {key: value for key, value in model_info(MODEL).items() if key != "max_tokens"}}
    with messages_server(models=models, posts=[(400, error_body("invalid_request_error", message)), ok()]) as (url, server):
        client = speaking(url)
        assert talk(client)["content"] == "ok"
        assert client.reply_tokens() == 8192
        assert client.context_tokens() == 200_000 and client.context_origin() == "server"
    assert [body["max_tokens"] for body in posted(server)] == [16_000, 8192]


@pytest.mark.parametrize("text,field", [
    ("Invalid 'messages[2].tool_calls[0].function.arguments': not valid JSON", ""),
    ("Invalid base64 image data", ""),
    ("Invalid value for 'messages[0].content[1].image_url'", ""),
    ("Unrecognized request argument supplied: reasoning_effort", "effort"),
    ("Unknown parameter: 'reasoning_effort'.", "effort"),
    ("tools: Extra inputs are not permitted", "tools"),
    ("thinking: Extra inputs are not permitted", "thinking"),
])
def test_a_field_is_refused_only_when_the_message_names_it_as_a_request_parameter(text, field):
    assert remote_model.refused_field(text) == field


def test_a_window_is_learned_only_from_context_wording():
    assert remote_model.window_in_error("max_tokens: 16000 > 8192 maximum output tokens") is None
    assert remote_model.window_in_error("This model's maximum context length is 4096 tokens. However") == 4096


def migrated(*others):
    return (settings.RemoteServer("outside", "http://old.invalid", GOOD_KEY, "messages"),) + others


def test_the_old_model_id_still_reaches_the_server_named_outside_beside_other_servers():
    servers = migrated(settings.RemoteServer("west", "http://w.invalid", "k", ""))
    config = settings.Settings(remote_servers=servers)
    target = brain.outside_target(config, "outside/some-model")
    assert (target.server.name, target.model) == ("outside", "some-model")
    assert brain.outside_target(config, "outside/outside/some-model").model == "some-model"
    assert brain.outside_target(config, "outside/west/other").server.name == "west"


def test_overrides_keyed_either_way_apply_to_the_migrated_server():
    servers = migrated(settings.RemoteServer("west", "http://w.invalid", "k", ""))
    old_form = remote_model.ModelOverride("outside/m", context_tokens=1234)
    new_form = remote_model.ModelOverride("outside/outside/n", context_tokens=5678)
    config = settings.Settings(remote_servers=servers, model_overrides=(old_form, new_form))
    assert brain.override_of(config, "outside/outside/m") == old_form
    assert brain.override_of(config, "outside/n") == new_form
    assert brain.override_of(config, "outside/west/m") is None


def test_a_migrated_servers_old_model_works_in_a_request_and_a_listing():
    with messages_server(posts=[ok()]) as (url, server), outside_server() as (east, _):
        servers = (settings.RemoteServer("outside", url, GOOD_KEY, "messages"), settings.RemoteServer("east", east, "x", ""))
        client = brain.Brain(settings.Settings(remote_servers=servers, model=f"outside/{MODEL}"))
        assert talk(client)["content"] == "ok"
    assert posted(server)[0]["model"] == MODEL


def test_a_server_that_checks_only_the_x_api_key_header_works_and_both_headers_are_sent():
    with messages_server(x_key_only=True, posts=[ok()]) as (url, server):
        assert brain.detected_outside(url, GOOD_KEY)[0] == "messages"
        assert talk(speaking(url))["content"] == "ok"
    for entry in server.requests:
        assert entry["headers"]["x-api-key"] == GOOD_KEY and entry["headers"]["Authorization"] == f"Bearer {GOOD_KEY}"
    assert sent_key(server.requests[0]) == GOOD_KEY


def test_the_empty_id_of_a_server_is_refused_with_an_explanation():
    servers = (settings.RemoteServer("west", "http://w.invalid", "k", ""),
               settings.RemoteServer("east", "http://e.invalid", "k", ""))
    client = brain.Brain(settings.Settings(remote_servers=servers, model="outside/west/"))
    with pytest.raises(brain.SetupProblem, match="names a server, not a model"):
        client.reply([dict(USER)], [], lambda text: None)


def test_replay_bookkeeping_survives_many_threads_and_is_locked():
    replays = messages_api.Replays()
    failures = []

    def hammer():
        try:
            for _ in range(300):
                replays.of([])
        except Exception as error:
            failures.append(error)

    threads = [threading.Thread(target=hammer) for _ in range(8)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    assert not failures and len(replays.tracked) <= messages_api.TRACKED_HISTORIES
    assert isinstance(replays.lock, type(threading.Lock()))


def test_detection_waits_the_long_time_and_only_lookups_use_the_quick_timeout(monkeypatch):
    seconds_used = []
    real = messages_api.make_client
    monkeypatch.setattr(messages_api, "make_client", lambda url, key, seconds: (seconds_used.append(seconds),
                                                                                  real(url, key, seconds))[1])
    with messages_server() as (url, _):
        brain.detected_outside(url, GOOD_KEY)
        assert seconds_used == [brain.LIST_SECONDS]
        client = speaking(url)
        seconds_used.clear()
        client.context_tokens()
    assert seconds_used == [brain.QUICK_LIST_SECONDS]


def test_a_server_key_is_not_in_any_repr():
    server = settings.RemoteServer("west", "https://w.example", "secret-key-value", "messages")
    assert "secret-key-value" not in repr(server)
    assert "secret-key-value" not in repr(settings.Settings(remote_servers=(server,)))
