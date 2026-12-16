import json

import pytest

from arty_cli import cli, context, doctor, remote_model, settings
from tests.fake_messages import MODEL, message_stream, messages_server, model_info
from tests.fake_openai import GOOD_KEY, outside_server
from tests.test_remote_models import OPENAI_MODEL, chat_client, messages_client, ok, posted, talk

OUTSIDE = f"outside/{OPENAI_MODEL}"
LONG_THOUGHT = "thinking about it " * 40
ANSWER = [{"choices": [{"delta": {"content": "answered"}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]}]
OVERRUN = [{"choices": [{"delta": {"reasoning_content": LONG_THOUGHT}}]},
           {"choices": [{"delta": {"reasoning_content": LONG_THOUGHT}}]},
           {"choices": [{"delta": {"content": "never wanted"}}]},
           {"choices": [{"delta": {}, "finish_reason": "stop"}]}]
CUT_IN_THOUGHT = [{"choices": [{"delta": {"reasoning_content": "short"}}]},
                  {"choices": [{"delta": {}, "finish_reason": "length"}]}]


def profile(model=OUTSIDE, **fields) -> remote_model.ModelOverride:
    return remote_model.ModelOverride(model, **fields)


def posts_of(server):
    return [entry["body"] for entry in server.requests if entry["body"] is not None]


def test_a_glob_in_a_profile_matches_model_names_and_an_exact_name_beats_it():
    broad, exact = profile("outside/*/qwen*", context_tokens=8000), profile("outside/home/qwen3", context_tokens=9000)
    config = settings.Settings(model_overrides=(broad, exact))
    assert config.override_for("outside/home/qwen3") == exact
    assert config.override_for("outside/home/qwen3-14b") == broad
    assert config.override_for("outside/home/llama") is None


def test_a_project_profile_beats_a_personal_one_for_the_same_model():
    personal, project = profile("outside/*", context_tokens=8000), profile("outside/home/m", context_tokens=9000)
    config = settings.Settings(model_overrides=(personal,), project_model_overrides=(project,))
    assert config.override_for("outside/home/m").context_tokens == 9000
    assert config.override_for("outside/home/other").context_tokens == 8000


def test_project_profiles_are_read_only_from_a_trusted_project(tmp_path):
    folder = tmp_path / ".arty"
    folder.mkdir()
    (folder / "settings.json").write_text(json.dumps({"model_overrides": [
        {"model": "outside/*", "context_tokens": 7000, "temperature": 0.2, "thinking_tokens": 500}]}))
    base = settings.Settings()
    trusted = settings.with_project_profiles(base, tmp_path, True)
    assert trusted.override_for("outside/x") == remote_model.ModelOverride("outside/*", 7000, None, "", "", 0.2, 500)
    assert settings.with_project_profiles(base, tmp_path, False) == base
    assert settings.with_project_profiles(base, tmp_path / "none", True) == base


def test_project_profiles_are_never_written_into_the_personal_settings(tmp_path):
    config = settings.Settings(project_model_overrides=(profile("outside/*", context_tokens=7000),))
    path = settings.save(config, tmp_path / "config.json")
    assert "project_model_overrides" not in json.loads(path.read_text())
    assert settings.load(path, {}).project_model_overrides == ()


def test_a_bad_temperature_or_thinking_cap_is_refused(tmp_path):
    path = tmp_path / "config.json"
    for entry, words in (({"temperature": 3}, "temperature"), ({"temperature": "hot"}, "temperature"),
                         ({"thinking_tokens": 0}, "above 0")):
        path.write_text(json.dumps({"model_overrides": [{"model": "x", **entry}]}))
        with pytest.raises(settings.SettingsError, match=words):
            settings.load(path, {})


@pytest.mark.parametrize("shape", [{"max_model_len": 40_000}, {"context_length": 40_000}, {"context_window": 40_000},
                                   {"n_ctx": 40_000}, {"meta": {"n_ctx_train": 40_000}},
                                   {"meta": {"n_ctx": 40_000, "n_ctx_train": 131_072}}])
def test_the_context_size_is_read_from_each_shape_a_server_reports(shape):
    with outside_server(windows={OPENAI_MODEL: shape}) as (url, _):
        client = chat_client(url)
        assert client.context_tokens() == 40_000
        assert client.context_origin() == "server"
        assert context.window_origin(client) == "reported by the model's server"


def test_a_profile_beats_the_server_and_the_server_beats_the_default():
    stated = {OPENAI_MODEL: {"max_model_len": 40_000}}
    with outside_server(windows=stated) as (url, _):
        plain = chat_client(url)
        profiled = chat_client(url, model_overrides=(profile("outside/*", context_tokens=16_000),))
        assert (plain.context_tokens(), plain.context_origin()) == (40_000, "server")
        assert (profiled.context_tokens(), profiled.context_origin()) == (16_000, "model-settings")
    with outside_server() as (url, _):
        assert chat_client(url).context_tokens() is None
        assert context.window_origin(chat_client(url)) == context.GUESSED_ORIGIN
        assert context.window_tokens(chat_client(url)) == context.DEFAULT_WINDOW_TOKENS


def test_the_server_size_is_asked_for_once_per_session_not_every_turn():
    def listings(server) -> int:
        return len([entry for entry in server.requests if entry["body"] is None])

    with outside_server(windows={OPENAI_MODEL: {"max_model_len": 40_000}}) as (url, server):
        client = chat_client(url)
        client.context_tokens()
        asked = listings(server)
        for _ in range(3):
            client.context_tokens()
        talk(client)
        talk(client)
        assert listings(server) == asked


def test_the_doctor_says_where_the_context_window_came_from():
    with outside_server(windows={OPENAI_MODEL: {"max_model_len": 40_000}}) as (url, _):
        check = doctor.context_check(chat_client(url))
    assert "40000" in check.line and "reported by the model's server" in check.line


def test_a_profile_temperature_is_sent_to_a_chat_server():
    with outside_server() as (url, server):
        talk(chat_client(url, model_overrides=(profile("outside/*", temperature=0.3),)))
        talk(chat_client(url))
    first, second = posts_of(server)
    assert first["temperature"] == 0.3 and "temperature" not in second


def test_a_messages_server_gets_no_temperature_because_its_sdk_takes_none():
    with messages_server(posts=[ok()]) as (url, server):
        talk(messages_client(url, model_overrides=(profile(f"outside/{MODEL}", temperature=0.4),)))
    assert "temperature" not in posted(server)[0]


def test_a_thinking_cap_leaves_a_turn_that_stays_under_it_alone():
    with outside_server(replies=[ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=500),))
        reply = talk(client)
    assert reply["content"] == "answered" and len(posts_of(server)) == 1 and client.notices == []


def test_thinking_past_the_cap_retries_the_turn_once_with_thinking_off_and_says_so():
    with outside_server(replies=[OVERRUN, ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=100),))
        client.effort = "high"
        heard = []
        reply = client.reply([{"role": "user", "content": "hi"}], [], heard.append)
    first, second = posts_of(server)
    assert reply["content"] == "answered" and heard == ["answered"]
    assert first["reasoning_effort"] == "high" and "chat_template_kwargs" not in first
    assert second["chat_template_kwargs"] == {"enable_thinking": False} and "reasoning_effort" not in second
    assert len(client.notices) == 1 and "thinking" in client.notices[0] and "100" in client.notices[0]


def test_a_length_stop_inside_thinking_also_retries_once_with_thinking_off():
    with outside_server(replies=[CUT_IN_THOUGHT, ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=5000),))
        reply = talk(client)
    assert reply["content"] == "answered" and len(posts_of(server)) == 2
    assert posts_of(server)[1]["chat_template_kwargs"] == {"enable_thinking": False}


def test_the_retry_never_loops_when_the_second_answer_is_cut_off_too():
    with outside_server(replies=[OVERRUN, CUT_IN_THOUGHT, ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=100),))
        reply = talk(client)
    assert len(posts_of(server)) == 2 and reply.get("finish_reason") == "length" and len(client.notices) == 1


def test_thinking_comes_back_on_for_the_next_turn_after_a_retry():
    with outside_server(replies=[OVERRUN, ANSWER, ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=100),))
        client.effort = "high"
        talk(client)
        talk(client)
    assert posts_of(server)[2]["reasoning_effort"] == "high" and "chat_template_kwargs" not in posts_of(server)[2]


def test_a_messages_turn_thinking_past_the_cap_retries_once_without_thinking():
    thought = {"type": "thinking", "thinking": LONG_THOUGHT * 2}
    overrun = (200, message_stream([thought, {"type": "text", "text": "never wanted"}]))
    answer = (200, message_stream([{"type": "text", "text": "answered"}]))
    with messages_server(posts=[overrun, answer]) as (url, server):
        client = messages_client(url, model_overrides=(profile(f"outside/{MODEL}", thinking_tokens=100),))
        reply = talk(client)
    first, second = posted(server)
    assert reply["content"] == "answered" and first["thinking"]["type"] == "adaptive" and "thinking" not in second
    assert len(client.notices) == 1


def test_no_cap_means_no_metering_and_no_retry():
    with outside_server(replies=[OVERRUN]) as (url, server):
        reply = talk(chat_client(url))
    assert reply["content"] == "never wanted" and len(posts_of(server)) == 1


def test_equipping_a_session_adopts_the_trusted_projects_profiles_and_reports_a_broken_file(tmp_path):
    folder = tmp_path / ".arty"
    folder.mkdir()
    (folder / "settings.json").write_text(json.dumps({"model_overrides": [{"model": "outside/*", "temperature": 0.1}]}))
    notes = []
    terminal = type("Terminal", (), {"note": lambda self, text, kind="": notes.append(text)})()
    client = chat_client("http://127.0.0.1:9")
    workspace = type("Workspace", (), {"root": tmp_path})()
    cli.adopt_project_profiles(client, workspace, False, terminal)
    assert client.settings.override_for(OUTSIDE) is None
    cli.adopt_project_profiles(client, workspace, True, terminal)
    assert client.settings.override_for(OUTSIDE).temperature == 0.1 and notes == []
    (folder / "settings.json").write_text(json.dumps({"model_overrides": [{"model": "x", "temperature": 9}]}))
    cli.adopt_project_profiles(client, workspace, True, terminal)
    assert len(notes) == 1 and "temperature" in notes[0]
