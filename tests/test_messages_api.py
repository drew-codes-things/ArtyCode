import json

import pytest

from arty_cli import brain, cli, context, login_flow, messages_api, remote_model, retry, settings
from tests.fake_messages import (GOOD_KEY, MODEL, SMALL_MODEL, error_body, message_stream, messages_server,
                                 model_info, sent_key)
from tests.fake_openai import GOOD_KEY as OPENAI_KEY
from tests.fake_openai import outside_server
from tests.fake_servers import serving

READ_FILE = {"type": "function", "function": {
    "name": "read_file", "description": "Read a file",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}
CONNECTION_VARIABLES = ("ARTY_API_KEY", "ARTY_URL", "ARTY_REMOTE_URL", "ARTY_ACCESS_CLIENT_ID",
                        "ARTY_ACCESS_CLIENT_SECRET", "ARTY_OUTSIDE_URL", "ARTY_OUTSIDE_KEY", "ARTY_OUTSIDE_PROTOCOL",
                        "ARTY_CLI_MODEL")
SDK_ENV = "".join(("ANTHRO", "PIC_"))
USER_TURN = {"role": "user", "content": "fix it"}


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    for name in CONNECTION_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return tmp_path


@pytest.fixture
def no_waiting(monkeypatch):
    monkeypatch.setattr(retry, "PATIENCE_SECONDS", 0)
    monkeypatch.setattr(retry, "sleep", lambda seconds: None)


def speaking(url, model=f"outside/{MODEL}", key=GOOD_KEY, **more) -> brain.Brain:
    return brain.Brain(settings.Settings(outside_url=url, outside_key=key, outside_protocol="messages",
                                         model=model, **more))


def talk(client, messages=None, tools=(), on_text=None):
    return client.reply(messages or [dict(USER_TURN)], list(tools), on_text or (lambda text: None))


def text_stream(text="ok"):
    return (200, message_stream([{"type": "text", "text": text}]))


def logged_in(monkeypatch, name, url, key):
    answers = [name, url]
    monkeypatch.setattr("builtins.input", lambda prompt="": answers.pop(0))
    monkeypatch.setattr(login_flow.getpass, "getpass", lambda prompt="": key)
    assert cli.main(["login", "outside"]) == 0


def test_the_protocol_setting_is_empty_unless_saved(home):
    assert settings.Settings().outside_protocol == ""
    assert settings.load().outside_protocol == ""
    settings.remember(outside_url="https://x.example", outside_key="k", outside_protocol="messages")
    assert settings.load().outside_protocol == "messages"
    settings.remember(outside_protocol="")
    assert "outside_protocol" not in json.loads(settings.config_path().read_text())


def test_a_server_that_lists_models_the_messages_way_is_detected_with_the_root_and_the_key_it_was_given(monkeypatch):
    monkeypatch.setenv(f"{SDK_ENV}API_KEY", "key-from-the-environment")
    monkeypatch.setenv(f"{SDK_ENV}AUTH_TOKEN", "token-from-the-environment")
    monkeypatch.setenv(f"{SDK_ENV}BASE_URL", "http://127.0.0.1:9")
    with messages_server() as (url, server):
        found = [brain.detected_outside(address, GOOD_KEY) for address in (url, f"{url}/v1", f"{url}/v1/")]
    assert found == [("messages", [MODEL])] * 3
    for sent in server.requests:
        assert sent["path"].startswith("/v1/models") and sent_key(sent) == GOOD_KEY


def test_a_server_that_does_not_speak_it_keeps_the_openai_compatible_check():
    with outside_server() as (url, _):
        assert brain.detected_outside(url, OPENAI_KEY) == ("openai", ["Qwen3-14B-Q4_K_M", "remote/model"])


def test_an_openai_style_list_answered_to_any_key_is_not_taken_for_messages():
    listing = json.dumps({"object": "list", "data": [{"id": "gpt-ish", "object": "model"}]})
    with serving([(200, listing)] * 2, "application/json") as (url, _):
        assert brain.detected_outside(url, "any-key") == ("openai", ["gpt-ish"])


def test_a_refused_key_is_still_reported_by_the_openai_compatible_check():
    with messages_server() as (url, _):
        with pytest.raises(brain.SetupProblem, match="Messages API server at"):
            brain.detected_outside(url, "wrong-key")


def test_login_outside_saves_the_protocol_it_found(home, monkeypatch):
    with messages_server() as (url, _):
        logged_in(monkeypatch, "work", url, GOOD_KEY)
    saved = settings.load()
    assert saved.remote_servers == (settings.RemoteServer("work", url, GOOD_KEY, "messages"),)
    assert (saved.outside_url, saved.model) == ("", f"outside/work/{MODEL}")


def test_login_to_an_openai_compatible_server_clears_an_earlier_protocol(home, monkeypatch):
    settings.remember(remote_servers=(settings.RemoteServer("work", "https://old.example", "old", "messages"),))
    with outside_server() as (url, _):
        logged_in(monkeypatch, "work", url, OPENAI_KEY)
    assert settings.load().remote_servers == (settings.RemoteServer("work", url, OPENAI_KEY, "openai"),)


def test_the_models_of_the_server_are_listed_with_the_outside_prefix():
    models = {MODEL: model_info(MODEL), SMALL_MODEL: model_info(SMALL_MODEL)}
    with messages_server(models=models) as (url, _):
        listed = speaking(url).available_models()
    assert [name for name, _ in listed] == [f"outside/{MODEL}", f"outside/{SMALL_MODEL}"]


def test_history_is_converted_with_system_apart_and_tool_results_grouped():
    history = [{"role": "system", "content": "Be brief."}, USER_TURN,
               {"role": "assistant", "content": "Looking.", "tool_calls": [
                   {"id": "call:1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a"}'}},
                   {"id": "call_2", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
               {"role": "tool", "tool_call_id": "call:1", "content": "text of a"},
               {"role": "tool", "tool_call_id": "call_2", "content": "Error: no such file"}]
    converted = messages_api.converted_messages(history, MODEL)
    safe = converted[1]["content"][1]["id"]
    assert messages_api.system_text(history) == "Be brief."
    assert converted[0] == {"role": "user", "content": [{"type": "text", "text": "fix it"}]}
    assert converted[1]["content"][0] == {"type": "text", "text": "Looking."}
    assert messages_api.SAFE_ID.match(safe) and converted[1]["content"][2]["id"] == "call_2"
    assert converted[2] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": safe, "content": "text of a"},
        {"type": "tool_result", "tool_use_id": "call_2", "content": "Error: no such file", "is_error": True}]}


def test_text_tools_and_usage_come_back_in_the_openai_reply_shape_and_the_request_is_well_formed():
    stream = message_stream([{"type": "text", "text": "Looking."},
                             {"type": "tool_use", "id": "toolu_1", "name": "read_file",
                              "partial_json": '{"path": "stats.py"}'}], "tool_use")
    shown = []
    with messages_server(posts=[(200, stream)]) as (url, server):
        client = speaking(url)
        reply = talk(client, [{"role": "system", "content": "Be brief."}, dict(USER_TURN)], [READ_FILE], shown.append)
    sent = [entry for entry in server.requests if entry["method"] == "POST"][0]
    body = sent["body"]
    assert "".join(shown) == "Looking." and reply["content"] == "Looking."
    assert reply["tool_calls"] == [{"id": "toolu_1", "type": "function",
                                    "function": {"name": "read_file", "arguments": json.dumps({"path": "stats.py"})}}]
    assert reply["usage"] == {"prompt_tokens": 14, "completion_tokens": 20,
                              "prompt_tokens_details": {"cached_tokens": 4}}
    assert sent["path"] == "/v1/messages" and sent_key(sent) == GOOD_KEY
    assert body["model"] == MODEL and body["system"] == "Be brief." and body["stream"] is True
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["tools"] == [{"name": "read_file", "description": "Read a file", "eager_input_streaming": True,
                              "input_schema": READ_FILE["function"]["parameters"]}]
    assert not {"temperature", "top_p", "top_k"} & set(body)
    assert len(client.requests) == 1 and client.requests[0].first_token_seconds is not None


def test_thinking_summaries_reach_the_thinking_callback():
    stream = message_stream([{"type": "thinking", "thinking": "weighing it"}, {"type": "text", "text": "Done."}])
    thoughts = []
    with messages_server(posts=[(200, stream)]) as (url, _):
        client = speaking(url)
        client.on_thinking = thoughts.append
        reply = talk(client)
    assert thoughts == ["weighing it"] and reply["content"] == "Done."


def posted(server):
    return [entry["body"] for entry in server.requests if entry["method"] == "POST"]


def test_adaptive_thinking_and_effort_are_sent_only_when_the_server_says_the_model_has_them():
    models = {MODEL: model_info(MODEL), SMALL_MODEL: model_info(SMALL_MODEL, adaptive=False, effort=False)}
    with messages_server(models=models, posts=[text_stream()]) as (url, server):
        capable = speaking(url)
        capable.effort = "high"
        talk(capable)
        plain = speaking(url, model=f"outside/{SMALL_MODEL}")
        plain.effort = "high"
        talk(plain)
    first, second = posted(server)
    assert first["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert first["output_config"] == {"effort": "high"}
    assert "thinking" not in second and "output_config" not in second


def test_an_effort_the_model_does_not_list_is_left_out():
    with messages_server(posts=[text_stream()]) as (url, server):
        client = speaking(url)
        client.effort = "turbo"
        talk(client)
    assert "output_config" not in posted(server)[0]


def test_the_reply_limit_is_the_servers_output_cap_but_never_above_sixty_four_thousand():
    models = {MODEL: model_info(MODEL, output=128_000), SMALL_MODEL: model_info(SMALL_MODEL, output=8_192)}
    with messages_server(models=models, posts=[text_stream()]) as (url, server):
        big, small = speaking(url), speaking(url, model=f"outside/{SMALL_MODEL}")
        talk(big)
        talk(small)
        assert (big.reply_tokens(), small.reply_tokens()) == (64_000, 8_192)
    assert [body["max_tokens"] for body in posted(server)] == [64_000, 8_192]


def test_thinking_blocks_are_replayed_unchanged_in_later_requests():
    first = message_stream([{"type": "thinking", "thinking": "plan", "signature": "sig-1"},
                            {"type": "tool_use", "id": "toolu_1", "name": "read_file",
                             "partial_json": '{"path": "a.py"}'}], "tool_use")
    with messages_server(posts=[(200, first), text_stream("Done.")]) as (url, server):
        client = speaking(url)
        history = [dict(USER_TURN)]
        reply = talk(client, history, [READ_FILE])
        history.append({"role": "assistant", "content": reply["content"] or None, "tool_calls": reply["tool_calls"]})
        history.append({"role": "tool", "tool_call_id": "toolu_1", "content": "contents"})
        talk(client, history, [READ_FILE])
    replayed = posted(server)[1]["messages"][1]
    assert replayed == {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "plan", "signature": "sig-1"},
        {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "a.py"}}]}
    assert brain.shared_messages(history)[1].keys() == {"role", "content", "tool_calls"}


def test_a_rewritten_history_stops_sending_old_thinking():
    first = message_stream([{"type": "thinking", "thinking": "plan", "signature": "sig-1"},
                            {"type": "tool_use", "id": "toolu_1", "name": "read_file",
                             "partial_json": '{"path": "a.py"}'}], "tool_use")
    with messages_server(posts=[(200, first), text_stream("Done.")]) as (url, server):
        client = speaking(url)
        history = [dict(USER_TURN)]
        reply = talk(client, history, [READ_FILE])
        history.append({"role": "assistant", "content": None, "tool_calls": reply["tool_calls"]})
        history.append({"role": "tool", "tool_call_id": "toolu_1", "content": "contents"})
        history[0] = {"role": "user", "content": "fix it, but compacted"}
        talk(client, history, [READ_FILE])
    sent = json.dumps(posted(server)[1])
    assert "sig-1" not in sent and "thinking" not in posted(server)[1]["messages"][1]["content"][0]["type"]


def test_a_changed_system_prompt_also_stops_the_old_thinking():
    first = message_stream([{"type": "thinking", "thinking": "plan", "signature": "sig-1"},
                            {"type": "text", "text": "Done."}])
    with messages_server(posts=[(200, first), text_stream("Again.")]) as (url, server):
        client = speaking(url)
        history = [{"role": "system", "content": "one"}, dict(USER_TURN)]
        reply = talk(client, history)
        history += [{"role": "assistant", "content": reply["content"]}, {"role": "user", "content": "more"}]
        history[0] = {"role": "system", "content": "two"}
        talk(client, history)
    assert "sig-1" not in json.dumps(posted(server)[1])


def test_a_refusal_is_an_error_and_runs_no_tools():
    stream = message_stream([{"type": "text", "text": "No."}], "refusal")
    with messages_server(posts=[(200, stream)]) as (url, _):
        with pytest.raises(brain.BrainError, match="declined this request"):
            talk(speaking(url), tools=[READ_FILE])


def test_a_tool_call_cut_off_by_the_token_limit_is_not_run():
    stream = message_stream([{"type": "tool_use", "id": "toolu_1", "name": "read_file",
                              "partial_json": '{"path": "a.py"'}], "max_tokens")
    with messages_server(posts=[(200, stream)]) as (url, _):
        with pytest.raises(brain.BrainError, match="did not finish properly, so it was not run"):
            talk(speaking(url), tools=[READ_FILE])


def test_tool_input_that_does_not_fit_its_schema_is_asked_again_then_refused(no_waiting):
    stream = message_stream([{"type": "tool_use", "id": "toolu_1", "name": "read_file",
                              "partial_json": '{"path": 5}'}], "tool_use")
    with messages_server(posts=[(200, stream)]) as (url, server):
        with pytest.raises(brain.BrainError, match="could not be read"):
            talk(speaking(url), tools=[READ_FILE])
    assert len(posted(server)) == 1


def test_invalid_tool_input_is_retried_and_a_good_answer_after_it_is_used(monkeypatch):
    monkeypatch.setattr(retry, "sleep", lambda seconds: None)
    bad = message_stream([{"type": "tool_use", "id": "toolu_1", "name": "read_file", "partial_json": "{}"}], "tool_use")
    good = message_stream([{"type": "tool_use", "id": "toolu_2", "name": "read_file",
                            "partial_json": '{"path": "a"}'}], "tool_use")
    with messages_server(posts=[(200, bad), (200, good)]) as (url, server):
        reply = talk(speaking(url), tools=[READ_FILE])
    assert reply["tool_calls"][0]["id"] == "toolu_2" and len(posted(server)) == 2


@pytest.mark.parametrize("status,kind,message,error,wording", [
    (401, "authentication_error", "bad key", brain.SetupProblem, "refused the key. Run `arty-cli login outside`"),
    (404, "not_found_error", "model: x", brain.SetupProblem, f"doesn't have the model outside/{MODEL}"),
    (403, "permission_error", "no", brain.BrainError, "won't let this key use"),
    (429, "rate_limit_error", "slow down", brain.BrainError, "busy or limiting requests"),
    (529, "overloaded_error", "overloaded", brain.BrainError, "busy or limiting requests"),
    (400, "invalid_request_error", "prompt is too long: 9 > 8", brain.WindowOverflow, "prompt is too long"),
    (400, "invalid_request_error", "bad field", brain.BrainError, "hit an error: bad field"),
])
def test_errors_of_the_server_become_the_usual_messages(no_waiting, status, kind, message, error, wording):
    with messages_server(posts=[(status, error_body(kind, message))]) as (url, _):
        with pytest.raises(error) as caught:
            talk(speaking(url))
    assert wording in str(caught.value)
    assert error is brain.WindowOverflow or f"the Messages API server at {url} (outside)" in str(caught.value)


def test_a_busy_answer_is_retried_once_by_the_app_and_not_by_the_sdk(monkeypatch):
    waits = []
    monkeypatch.setattr(retry, "sleep", waits.append)
    monkeypatch.setattr(retry, "show_wait", lambda seconds, reason="": None)
    busy = (429, error_body("rate_limit_error", "slow"))
    with messages_server(posts=[busy, text_stream("fine")]) as (url, server):
        assert talk(speaking(url))["content"] == "fine"
    assert len(posted(server)) == 2 and len(waits) == 1


def test_a_dropped_connection_becomes_a_dropped_error(no_waiting):
    with messages_server() as (url, _):
        client = speaking(url)
    with pytest.raises(brain.Dropped, match="Lost the connection to the Messages API server"):
        talk(client)


def test_the_stream_is_closed_when_the_stop_key_interrupts_it(monkeypatch):
    stream = message_stream([{"type": "text", "text": "partial"}, {"type": "text", "text": "more"}])

    def interrupting(text):
        raise KeyboardInterrupt

    with messages_server(posts=[(200, stream)]) as (url, _):
        client = speaking(url)
        with pytest.raises(KeyboardInterrupt):
            talk(client, on_text=interrupting)
        assert talk(client)["content"] == "partialmore"


def test_the_context_window_is_what_the_server_reports_unless_the_user_set_one():
    models = {MODEL: model_info(MODEL, window=300_000)}
    with messages_server(models=models) as (url, server):
        client = speaking(url)
        assert client.context_tokens() == 300_000 and client.context_origin() == "server"
        assert context.window_origin(client) == "reported by the model's server"
        assert client.context_tokens() == 300_000
        assert len([entry for entry in server.requests if entry["path"] == f"/v1/models/{MODEL}"]) == 1
        chosen = speaking(url, context_tokens="50000")
        assert chosen.context_tokens() == 50_000 and chosen.context_origin() == "settings"


def test_the_window_is_refreshed_after_a_minute():
    with messages_server() as (url, server):
        client = speaking(url)
        now = [0.0]
        client.clock = lambda: now[0]
        client.context_tokens()
        server.models[MODEL] = model_info(MODEL, window=999_000)
        now[0] = brain.SIZE_REFRESH_SECONDS + 1
        assert client.context_tokens() == 999_000


def test_a_server_that_does_not_report_a_window_leaves_the_guess():
    with messages_server(models={}) as (url, _):
        client = speaking(url)
        assert client.context_tokens() is None and client.context_origin() == ""
        assert context.window_tokens(client) == context.DEFAULT_WINDOW_TOKENS


def test_an_openai_compatible_server_that_lists_a_window_gives_it_and_one_that_does_not_keeps_the_default():
    windows = {"Qwen3-14B-Q4_K_M": {"max_model_len": 40_960}}
    with outside_server(windows=windows) as (url, _):
        reporting = brain.Brain(settings.Settings(outside_url=url, outside_key=OPENAI_KEY,
                                                  model="outside/Qwen3-14B-Q4_K_M"))
        silent = brain.Brain(settings.Settings(outside_url=url, outside_key=OPENAI_KEY, model="outside/remote/model"))
        assert reporting.context_tokens() == 40_960 and reporting.context_origin() == "server"
        assert silent.context_tokens() is None and context.window_tokens(silent) == context.DEFAULT_WINDOW_TOKENS


@pytest.mark.parametrize("field", ["context_length", "context_window", "max_context_length", "max_model_len",
                                   "max_context_tokens", "context_size", "n_ctx"])
def test_the_common_window_field_names_are_read(field):
    assert remote_model.from_openai_entry({"id": "m", field: 32_768}).max_input_tokens == 32_768
    assert remote_model.from_openai_entry({"id": "m", field: "big"}).max_input_tokens is None
