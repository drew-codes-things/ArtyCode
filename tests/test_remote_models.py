import json

import pytest

from arty_cli import brain, context, remote_model, settings
from tests.fake_messages import MODEL, SMALL_MODEL, error_body, message_stream, messages_server, model_info
from tests.fake_openai import GOOD_KEY as OPENAI_KEY
from tests.fake_openai import outside_server
from tests.fake_servers import serving

OPENAI_MODEL = "Qwen3-14B-Q4_K_M"
PICTURE = {"role": "user", "content": [{"type": "text", "text": "what is this"},
                                       {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]}
READ_FILE = {"type": "function", "function": {"name": "read_file", "description": "Read",
                                              "parameters": {"type": "object", "properties": {}}}}


def messages_client(url, model=MODEL, **more) -> brain.Brain:
    return brain.Brain(settings.Settings(outside_url=url, outside_key="mk_messages_0123456789",
                                         outside_protocol="messages", model=f"outside/{model}", **more))


def chat_client(url, model=OPENAI_MODEL, **more) -> brain.Brain:
    return brain.Brain(settings.Settings(outside_url=url, outside_key=OPENAI_KEY, model=f"outside/{model}", **more))


def posted(server):
    return [entry["body"] for entry in server.requests if entry["method"] == "POST"]


def talk(client, messages=None, tools=()):
    return client.reply(messages or [{"role": "user", "content": "hi"}], list(tools), lambda text: None)


def ok():
    return (200, message_stream([{"type": "text", "text": "ok"}]))


def test_the_model_list_shows_a_short_line_of_features_for_each_model():
    models = {MODEL: model_info(MODEL), SMALL_MODEL: model_info(SMALL_MODEL, adaptive=False, effort=False)}
    with messages_server(models=models) as (url, _):
        listed = dict(messages_client(url).available_models())
    assert listed[f"outside/{MODEL}"].endswith("thinking · 200K") and "vision" not in listed[f"outside/{MODEL}"]
    assert "thinking" not in listed[f"outside/{SMALL_MODEL}"]


def test_the_openai_compatible_model_list_shows_features_the_server_states():
    stated = {OPENAI_MODEL: {"capabilities": ["completion", "vision", "tools", "thinking"], "context_length": 32_768}}
    with outside_server(windows=stated) as (url, _):
        listed = dict(chat_client(url).available_models())
    assert listed[f"outside/{OPENAI_MODEL}"] == "on 127.0.0.1 · vision · tools · thinking · 32K"
    assert listed["outside/remote/model"] == "on 127.0.0.1"


def test_a_model_override_in_settings_beats_what_the_server_reports():
    override = remote_model.ModelOverride(f"outside/{MODEL}", context_tokens=50_000, output_tokens=4_000,
                                          thinking="medium")
    with messages_server(posts=[ok()]) as (url, server):
        client = messages_client(url, model_overrides=(override,))
        talk(client)
        assert (client.context_tokens(), client.reply_tokens(), client.context_origin()) == (50_000, 4_000,
                                                                                            "model-settings")
        assert context.window_origin(client) == "set for this model in your settings"
    body = posted(server)[0]
    assert body["max_tokens"] == 4_000 and body["output_config"] == {"effort": "medium"}
    assert body["thinking"]["type"] == "adaptive"


def test_thinking_off_in_settings_sends_no_thinking_or_effort():
    override = remote_model.ModelOverride(f"outside/{MODEL}", thinking="off")
    with messages_server(posts=[ok()]) as (url, server):
        client = messages_client(url, model_overrides=(override,))
        client.effort = "high"
        talk(client)
    assert "thinking" not in posted(server)[0] and "output_config" not in posted(server)[0]


def test_the_effort_setting_applies_per_model_where_the_model_has_it():
    models = {MODEL: model_info(MODEL), SMALL_MODEL: model_info(SMALL_MODEL, adaptive=False, effort=False)}
    with messages_server(models=models, posts=[ok()]) as (url, server):
        for model in (MODEL, SMALL_MODEL):
            client = messages_client(url, model)
            client.effort = "low"
            talk(client)
    first, second = posted(server)
    assert first["output_config"] == {"effort": "low"} and "output_config" not in second


def test_overrides_are_read_from_the_settings_file_and_a_bad_one_is_refused(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"model_overrides": [{"model": "outside/a/b", "context_tokens": 9000,
                                                      "thinking": "high"}]}))
    assert settings.load(path, {}).override_for("outside/a/b") == remote_model.ModelOverride(
        "outside/a/b", 9000, None, "high")
    path.write_text(json.dumps({"model_overrides": [{"model": "x", "thinking": "sideways"}]}))
    with pytest.raises(settings.SettingsError, match="sideways"):
        settings.load(path, {})
    path.write_text(json.dumps({"model_overrides": [{"model": "x", "context_tokens": -5}]}))
    with pytest.raises(settings.SettingsError, match="above 0"):
        settings.load(path, {})


def test_no_tools_are_sent_to_a_model_that_cannot_take_them():
    stated = {OPENAI_MODEL: {"tools": False}}
    with outside_server(windows=stated) as (url, server):
        client = chat_client(url)
        talk(client, tools=[READ_FILE])
    assert "tools" not in [entry["body"] for entry in server.requests if entry["body"]][0]


def test_no_images_are_sent_to_a_model_without_vision_and_they_are_sent_to_one_with_it():
    stated = {OPENAI_MODEL: {"vision": False}}
    with outside_server(windows=stated) as (url, server):
        talk(chat_client(url), [dict(PICTURE)])
    sent = [entry["body"] for entry in server.requests if entry["body"]][0]
    assert "base64" not in json.dumps(sent) and remote_model.NO_IMAGE_NOTE in json.dumps(sent)
    with messages_server(posts=[ok(), ok()]) as (url, server):
        talk(messages_client(url), [dict(PICTURE)])
    assert posted(server)[0]["messages"][0]["content"][1] == {
        "type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}
    blind = model_info(MODEL)
    blind["capabilities"]["image_input"] = {"supported": False}
    with messages_server(models={MODEL: blind}, posts=[ok()]) as (url, server):
        talk(messages_client(url), [dict(PICTURE)])
    assert "base64" not in json.dumps(posted(server)[0])


def lines_of(text):
    return "\n".join(["data: " + json.dumps({"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}),
                      "data: [DONE]", ""])


def test_a_reasoning_effort_field_is_sent_when_asked_and_dropped_for_good_when_the_server_rejects_it():
    refusal = json.dumps({"error": {"message": "Unrecognized request argument: reasoning_effort"}})
    listing = json.dumps({"data": [{"id": "m"}]})
    with serving([(200, listing), (400, refusal), (200, lines_of("fine")), (200, lines_of("again"))],
                 "text/event-stream") as (url, server):
        client = brain.Brain(settings.Settings(outside_url=f"{url}/v1", outside_key="k", outside_protocol="openai",
                                                model="outside/m"))
        client.effort = "high"
        first = talk(client)
        talk(client)
    posts = [entry["body"] for entry in server.requests if entry["body"]]
    assert first["content"] == "fine"
    assert posts[0]["reasoning_effort"] == "high"
    assert "reasoning_effort" not in posts[1] and "reasoning_effort" not in posts[2]


def test_an_unknown_field_answer_from_a_messages_server_is_learned_and_the_request_retried_once():
    refusal = (400, error_body("invalid_request_error", "thinking: Extra inputs are not permitted"))
    with messages_server(posts=[refusal, ok()]) as (url, server):
        client = messages_client(url)
        reply = talk(client)
        talk(client)
    first, second, third = posted(server)
    assert reply["content"] == "ok" and "thinking" in first and "thinking" not in second and "thinking" not in third


def test_a_field_refused_again_after_the_retry_is_reported_not_looped():
    refusal = (400, error_body("invalid_request_error", "cache_control: Extra inputs are not permitted"))
    with messages_server(posts=[refusal]) as (url, server):
        with pytest.raises(brain.BrainError):
            talk(messages_client(url))
    assert len(posted(server)) == 2


def test_a_context_too_long_answer_teaches_the_window_of_that_model():
    refusal = (400, error_body("invalid_request_error", "prompt is too long: 9001 tokens > 8000 maximum"))
    with messages_server(models={}, posts=[refusal]) as (url, _):
        client = messages_client(url)
        assert client.context_tokens() is None
        with pytest.raises(brain.WindowOverflow):
            talk(client)
        assert client.context_tokens() == 8000
        assert client.context_origin() == "learned"


def test_what_was_learned_is_kept_per_model_and_not_shared_with_others():
    with messages_server(posts=[(400, error_body("invalid_request_error", "tools: Extra inputs are not permitted")),
                                ok(), ok()]) as (url, server):
        first, other = messages_client(url), messages_client(url, SMALL_MODEL)
        talk(first, tools=[READ_FILE])
        talk(other, tools=[READ_FILE])
    sent = posted(server)
    assert "tools" in sent[0] and "tools" not in sent[1] and "tools" in sent[2]


def test_a_server_that_reports_nothing_gets_defaults_and_still_answers():
    with messages_server(models={}, posts=[ok()]) as (url, server):
        client = messages_client(url)
        assert talk(client)["content"] == "ok"
    body = posted(server)[0]
    assert body["max_tokens"] == 16_000 and "thinking" not in body
