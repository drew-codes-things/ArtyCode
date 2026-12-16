import json
import threading
import time

import pytest

from arty_cli import brain, cli, context, doctor, remote_model, settings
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
    assert config.override_for("outside/home/qwen3").context_tokens == 9000
    assert config.override_for("outside/home/qwen3-14b").context_tokens == 8000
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
    assert trusted.override_for("outside/x") == remote_model.ModelOverride("outside/x", 7000, None, "", "", 0.2, 500)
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
                                   {"n_ctx": 40_000}, {"meta": {"n_ctx": 40_000}},
                                   {"meta": {"n_ctx": 40_000, "n_ctx_train": 131_072}},
                                   {"context_length": 100_000, "meta": {"n_ctx": 40_000, "n_ctx_train": 131_072}},
                                   {"context_length": 200_000, "meta": {"n_ctx_train": 40_000}}])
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


def chunks(text: str, count: int) -> list[dict]:
    return [{"choices": [{"delta": {"reasoning_content": text}}]} for _ in range(count)]


def slow_thought(deltas=10, size=20) -> list[dict]:
    return [*chunks("x" * size, deltas), *ANSWER]


def test_two_turns_at_once_do_not_share_a_meter_or_the_suppression():
    seen, failures = [], []
    with outside_server(replies=[slow_thought(), slow_thought()], event_delay=0.03) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=80),))
        client.on_thinking = seen.append
        replies = {}

        def run(name):
            try:
                replies[name] = talk(client)
            except BaseException as error:
                failures.append(error)

        first = threading.Thread(target=run, args=("first",))
        second = threading.Thread(target=run, args=("second",))
        first.start()
        time.sleep(0.12)
        second.start()
        first.join()
        second.join()
        assert failures == [] and client.notices == [] and len(posts_of(server)) == 2
        assert all("chat_template_kwargs" not in body for body in posts_of(server))
    assert {name: reply["content"] for name, reply in replies.items()} == {"first": "answered", "second": "answered"}
    assert client.on_thinking == seen.append and len(seen) == 20


def test_an_overrun_in_one_turn_leaves_a_turn_running_beside_it_thinking():
    with outside_server(replies=[slow_thought(30), slow_thought(2), ANSWER], event_delay=0.03) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=80),))
        replies = {}
        runs = [threading.Thread(target=lambda name=name: replies.update({name: talk(client)})) for name in "ab"]
        runs[0].start()
        time.sleep(0.05)
        runs[1].start()
        for each in runs:
            each.join()
        sent = [body for body in posts_of(server) if "chat_template_kwargs" in body]
    assert len(sent) == 1 and len(client.notices) == 1
    assert all(reply["content"] == "answered" for reply in replies.values())


def test_thinking_streamed_in_tiny_pieces_is_still_counted():
    tiny = [*chunks(" ab", 2000), *ANSWER]
    with outside_server(replies=[tiny, ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=100),))
        talk(client)
    assert len(posts_of(server)) == 2 and len(client.notices) == 1


def test_pieces_of_different_sizes_add_up_the_way_the_whole_text_would():
    mixed = [piece for _ in range(500) for piece in chunks(" the", 1) + chunks(" a", 1) + chunks("ing", 1) + chunks(",", 1)]
    with outside_server(replies=[[*mixed, *ANSWER], ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=1000),))
        talk(client)
    assert len(posts_of(server)) == 2


def test_a_length_stop_after_a_sliver_of_thinking_is_still_a_cut_in_thinking():
    cut = [*chunks("Hm", 1), {"choices": [{"delta": {}, "finish_reason": "length"}]}]
    with outside_server(replies=[cut, ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=5000),))
        reply = talk(client)
    assert reply["content"] == "answered" and len(posts_of(server)) == 2


LLAMA_STYLE = {"owned_by": "llamacpp", "meta": {"n_ctx_train": 131_072}}
EXCEEDED = (400, {"error": {"code": 400, "message": "the request exceeds the available context size, try increasing it",
                            "type": "exceed_context_size_error", "n_prompt_tokens": 9000, "n_ctx": 8192}})


def test_the_training_length_alone_is_never_taken_for_the_window():
    with outside_server(windows={OPENAI_MODEL: LLAMA_STYLE}) as (url, _):
        client = chat_client(url)
        assert client.context_tokens() is None
        assert context.window_tokens(client) == context.DEFAULT_WINDOW_TOKENS


def test_a_context_exceeded_answer_teaches_the_window_and_raises_the_overflow():
    with outside_server(windows={OPENAI_MODEL: LLAMA_STYLE}, replies=[EXCEEDED]) as (url, _):
        client = chat_client(url)
        with pytest.raises(brain.WindowOverflow):
            talk(client)
        assert (client.context_tokens(), client.context_origin()) == (8192, "learned")


def test_a_context_exceeded_answer_without_a_size_is_still_an_overflow():
    bare = (400, {"error": {"message": "the request exceeds the available context size", "type": "exceed_context_size_error"}})
    with outside_server(replies=[bare]) as (url, _):
        with pytest.raises(brain.WindowOverflow):
            talk(chat_client(url))


STRICT = (400, {"error": {"message": "Unrecognized request argument supplied: chat_template_kwargs"}})
NO_TEMPERATURE = (400, {"error": {"message": "Unrecognized request argument supplied: temperature"}})


def test_a_server_that_refuses_the_thinking_switch_is_asked_again_without_it_and_remembered():
    with outside_server(replies=[OVERRUN, STRICT, ANSWER, OVERRUN, ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", thinking_tokens=100),))
        client.effort = "high"
        assert talk(client)["content"] == "answered"
        assert talk(client)["content"] == "answered"
    bodies = posts_of(server)
    assert [("chat_template_kwargs" in body) for body in bodies] == [False, True, False, False, False]
    assert "reasoning_effort" not in bodies[2] and "reasoning_effort" not in bodies[4]


def test_a_server_that_refuses_a_temperature_is_asked_again_without_it():
    with outside_server(replies=[NO_TEMPERATURE, ANSWER]) as (url, server):
        client = chat_client(url, model_overrides=(profile("outside/*", temperature=0.3),))
        assert talk(client)["content"] == "answered"
    assert ["temperature" in body for body in posts_of(server)] == [True, False]


def test_fields_from_a_broad_profile_survive_a_narrower_entry_that_sets_other_fields(tmp_path):
    path = tmp_path / "config.json"
    settings.save(settings.Settings(model_overrides=(profile("outside/*", temperature=0.2, thinking_tokens=100),)), path)
    settings.remember_text_tool_format(OUTSIDE, path)
    merged = settings.load(path, {}).override_for(OUTSIDE)
    assert (merged.temperature, merged.thinking_tokens, merged.tool_format) == (0.2, 100, "text")


def test_a_project_glob_does_not_hide_the_personal_exact_entry():
    personal = profile(OUTSIDE, tool_format="text", context_tokens=30_000)
    project = profile("outside/*", temperature=0.5)
    config = settings.Settings(model_overrides=(personal,), project_model_overrides=(project,))
    merged = config.override_for(OUTSIDE)
    assert (merged.temperature, merged.tool_format, merged.context_tokens) == (0.5, "text", 30_000)
    assert chat_client("http://127.0.0.1:9", model_overrides=(personal,),
                       project_model_overrides=(project,)).uses_text_tool_format()


def test_each_field_comes_from_the_first_entry_that_sets_it_in_the_stated_order():
    entries = dict(project_model_overrides=(profile("outside/*", context_tokens=1, temperature=0.1, thinking="low"),
                                            profile(OUTSIDE, context_tokens=2, output_tokens=20)),
                   model_overrides=(profile("outside/*", context_tokens=3, output_tokens=30, temperature=0.3,
                                            thinking_tokens=300, thinking="high"),
                                    profile(OUTSIDE, context_tokens=4, thinking_tokens=400)))
    merged = settings.Settings(**entries).override_for(OUTSIDE)
    assert (merged.context_tokens, merged.output_tokens, merged.temperature, merged.thinking_tokens,
            merged.thinking) == (2, 20, 0.1, 400, "low")


def test_the_window_says_when_it_came_from_this_projects_settings():
    stated = {OPENAI_MODEL: {"max_model_len": 40_000}}
    with outside_server(windows=stated) as (url, _):
        mine = chat_client(url, project_model_overrides=(profile("outside/*", context_tokens=16_000),))
        yours = chat_client(url, model_overrides=(profile("outside/*", context_tokens=16_000),))
        assert context.window_origin(mine) == "set for this model in this project's settings"
        assert context.window_origin(yours) == "set for this model in your settings"
