import pytest

from arty_cli import brain, remote_model, settings
from tests.fake_messages import GOOD_KEY, MODEL, error_body, message_stream, messages_server
from tests.test_remote_fixes import USER, WRITE_FILE, no_waiting, posted, speaking, talk  # noqa: F401

EMPTY = remote_model.Lessons()


def learned(detail):
    return remote_model.learned_from(detail, EMPTY)


@pytest.mark.parametrize("detail,field", [
    ("tools.0.eager_input_streaming: Extra inputs are not permitted", "eager_input_streaming"),
    ("tools.3.cache_control: Extra inputs are not permitted", "cache_control"),
    ("body.thinking: Extra inputs are not permitted", "thinking"),
    ("output_config.effort: Extra inputs are not permitted", "effort"),
    ("tools.0.custom.eager_input_streaming: Extra inputs are not permitted", "eager_input_streaming"),
    ("thinking: Extra inputs are not permitted", "thinking"),
    ("Unknown parameter: 'reasoning_effort'.", "effort"),
])
def test_dotted_field_wordings_learn_the_last_segment(detail, field):
    assert learned(detail).rejected == {field}


@pytest.mark.parametrize("detail", [
    "Invalid 'messages[2].tool_calls[0].function.arguments': not valid JSON",
    "Invalid base64 image data",
    "max_tokens: Input should be > 1",
])
def test_unrelated_wordings_still_learn_nothing(detail):
    assert learned(detail) == EMPTY


def test_the_exceed_context_wording_learns_the_window_and_not_an_output_cap():
    detail = ("input length and `max_tokens` exceed context limit: 190000 + 64000 > 200000, "
              "decrease input length or `max_tokens` and try again")
    assert learned(detail).context_tokens == 200_000 and learned(detail).output_tokens is None


def test_the_vllm_wording_learns_the_window():
    detail = ("'max_tokens' or 'max_completion_tokens' is too large: 10000. This model's maximum context length is "
              "8192 tokens and your request has 100 input tokens (10000 > 8192 - 100).")
    assert learned(detail).context_tokens == 8192 and learned(detail).output_tokens is None


def test_a_real_output_cap_is_still_learned_and_a_tiny_number_is_not():
    assert learned("max_tokens: 16000 > 8192, which is the maximum allowed number of output tokens").output_tokens == 8192
    assert learned("max_tokens must be at most 3").output_tokens is None


def test_a_learned_cap_above_what_is_sent_needs_no_new_request():
    asked = remote_model.Lessons(output_tokens=1_000_000)
    assert not asked.needs_a_new_request(remote_model.Lessons(output_tokens=remote_model.MAX_OUTPUT_TOKENS))


def test_a_messages_overflow_in_the_exceed_context_wording_runs_compaction_without_an_identical_retry():
    detail = ("input length and `max_tokens` exceed context limit: 190000 + 64000 > 200000, "
              "decrease input length or `max_tokens` and try again")
    with messages_server(posts=[(400, error_body("invalid_request_error", detail))]) as (url, server):
        client = speaking(url)
        with pytest.raises(brain.WindowOverflow):
            talk(client)
    assert len(posted(server)) == 1
    assert client.context_tokens() == 200_000


def test_a_slow_first_listing_is_still_a_messages_server(monkeypatch):
    monkeypatch.setattr(brain, "QUICK_LIST_SECONDS", 0.2)
    with messages_server(listing_delay=0.7) as (url, _):
        assert brain.detected_outside(url, GOOD_KEY)[0] == "messages"


def test_a_messages_listing_that_times_out_is_reported_as_a_timeout_not_openai():
    with messages_server(listing_delay=1.0) as (url, _):
        with pytest.raises(brain.SetupProblem, match="did not list its models within 0.3 s"):
            brain.detected_outside(url, GOOD_KEY, 0.3)


def test_a_typo_in_the_server_part_of_a_missing_model_names_the_servers():
    with messages_server(posts=[(404, error_body("not_found_error", "model: wrok/m"))]) as (url, _):
        servers = (settings.RemoteServer("outside", url, GOOD_KEY, "messages"),
                   settings.RemoteServer("east", "http://e.invalid", "k", ""))
        client = brain.Brain(settings.Settings(remote_servers=servers, model="outside/wrok/m"))
        with pytest.raises(brain.SetupProblem, match=r"wrok is not one of your servers \(yours: outside, east\)"):
            talk(client)


def test_a_missing_model_on_a_real_server_name_does_not_blame_the_server_part():
    with messages_server(posts=[(404, error_body("not_found_error", "model: nope"))]) as (url, _):
        servers = (settings.RemoteServer("west", url, GOOD_KEY, "messages"),
                   settings.RemoteServer("east", "http://e.invalid", "k", ""))
        client = brain.Brain(settings.Settings(remote_servers=servers, model="outside/west/nope"))
        with pytest.raises(brain.SetupProblem) as raised:
            talk(client)
    assert "not one of your servers" not in str(raised.value)


def test_a_tool_call_with_end_turn_says_it_ended_without_finishing_and_is_not_run():
    stream = message_stream([{"type": "tool_use", "id": "toolu_1", "name": "write_file",
                             "partial_json": '{"path": "a", "content": "b"}'}], stop_reason="end_turn")
    with messages_server(posts=[(200, stream)]) as (url, _):
        with pytest.raises(brain.BrainError) as raised:
            talk(speaking(url), tools=[WRITE_FILE])
    assert "did not finish properly, so it was not run" in str(raised.value)
    assert "middle of" not in str(raised.value)


@pytest.mark.parametrize("detail", [
    "messages.1.content.0.thinking.signature: Invalid `signature` in `thinking` block",
    "messages.3.content.2.thinking: Extra inputs are not permitted",
    "tools.3.input_schema: Extra inputs are not permitted",
    "tools.0.custom.input_schema.properties: Input should be a valid dictionary",
    "tools.2.function.parameters: Extra inputs are not permitted",
])
def test_errors_about_one_message_or_one_tool_disable_nothing(detail):
    assert learned(detail) == EMPTY


def test_a_request_level_tools_refusal_still_disables_tools():
    assert learned("tools: Extra inputs are not permitted").rejected == {"tools"}


@pytest.mark.parametrize("detail", [
    "tools.0: Extra inputs are not permitted",
    "body.tools.3.input_schema: Extra inputs are not permitted",
    "TOOLS.3.INPUT_SCHEMA: Extra inputs are not permitted",
    "  tools.3.input_schema: Extra inputs are not permitted",
    "tools.3.input_schema.properties.image: Extra inputs are not permitted",
    "tools.3.input_schema.properties.thinking: Extra inputs are not permitted",
    "[{'loc': ('body', 'tools', 0, 'function', 'strict'), 'msg': 'Extra inputs are not permitted'}]",
    "[{'loc': ('tools', 2, 'name'), 'msg': 'Extra inputs are not permitted'}]",
])
def test_any_per_tool_complaint_other_than_the_two_tool_fields_learns_nothing(detail):
    assert learned(detail) == EMPTY


@pytest.mark.parametrize("detail,field", [
    ("tools.0.cache_control: Extra inputs are not permitted", "cache_control"),
    ("body.tools.1.eager_input_streaming: Extra inputs are not permitted", "eager_input_streaming"),
    ("[{'loc': ('body', 'tools', 0, 'eager_input_streaming'), 'msg': 'Extra inputs are not permitted'}]",
     "eager_input_streaming"),
    ("[{'loc': ('tools', 0, 'cache_control'), 'msg': 'Extra inputs are not permitted'}]", "cache_control"),
    ("tools: Extra inputs are not permitted", "tools"),
])
def test_the_two_tool_fields_and_a_bare_tools_refusal_are_still_learned(detail, field):
    assert learned(detail).rejected == {field}


@pytest.mark.parametrize("detail,fields", [
    ("[{'loc': ('body', 'tools', 0, 'function', 'strict'), 'msg': 'Extra inputs are not permitted'}, "
     "{'loc': ('body', 'reasoning_effort'), 'msg': 'Extra inputs are not permitted'}]", {"effort"}),
    ("[{'loc': ('body', 'tools', 0, 'eager_input_streaming'), 'msg': 'Extra inputs are not permitted'}, "
     "{'loc': ('body', 'thinking'), 'msg': 'Extra inputs are not permitted'}]", {"eager_input_streaming", "thinking"}),
    ("[{'loc': ('tools', 1, 'name'), 'msg': 'Extra inputs are not permitted'}, "
     "{'loc': ('output_config', 'effort'), 'msg': 'Extra inputs are not permitted'}]", {"effort"}),
    ("[{'loc': ('body', 'tools', 0, 'strict'), 'msg': 'Extra inputs are not permitted'}, "
     "{'loc': ('body', 'tools', 1, 'cache_control'), 'msg': 'Extra inputs are not permitted'}]", {"cache_control"}),
    ("[{'loc': ('body', 'tools', 0, 'strict'), 'msg': 'Extra inputs are not permitted', "
     "'input': {'type': 'function', 'thinking': 'x'}}, "
     "{'loc': ('body', 'messages', 2, 'content'), 'msg': 'Extra inputs are not permitted'}]", set()),
])
def test_a_request_level_field_beside_per_tool_entries_is_learned(detail, fields):
    assert learned(detail).rejected == fields


@pytest.mark.parametrize("detail,fields", [
    ("[{'loc': ('body', 'tools', 0, 'strict'), 'msg': 'Extra inputs are not permitted'}, "
     "{'loc': ('body', 'thinking'), 'msg': 'Field required'}]", set()),
    ("[{'loc': ('body', 'tools', 0, 'strict'), 'msg': 'Extra inputs are not permitted'}, "
     "{'loc': ('body', 'output_config', 'effort'), 'msg': 'Input should be a valid dictionary'}, "
     "{'loc': ('body', 'thinking'), 'msg': 'Extra inputs are not permitted'}]", {"thinking"}),
])
def test_only_request_entries_whose_own_message_refuses_the_field_are_learned(detail, fields):
    assert learned(detail).rejected == fields
