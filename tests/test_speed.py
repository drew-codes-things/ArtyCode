import json

import pytest

from arty_cli import brain, context, context_view, settings, speed, tui
from arty_cli.speed import NANOSECONDS
from tests.fake_servers import serving
from tests.scripted import ScriptedBrain, project, session_for

ROUND = {"load_duration": 0, "prompt_eval_count": 9_000, "prompt_eval_duration": 12 * NANOSECONDS,
         "eval_count": 100, "eval_duration": 4 * NANOSECONDS}
USAGE = {"prompt_tokens": 10_000, "completion_tokens": 100, "prompt_tokens_details": {"cached_tokens": 1_000},
         "rounds": [ROUND]}


def request_with(usage, first=1.5, total=20.0):
    return speed.Request(started_at=0.0, first_token_seconds=first, total_seconds=total, usage=usage)


def test_a_turn_report_splits_cached_from_new_tokens_and_adds_the_round_times():
    report = speed.summarised([request_with(USAGE)])
    assert (report.prompt_tokens, report.cached_tokens, report.new_tokens) == (10_000, 1_000, 9_000)
    assert (report.prompt_seconds, report.generation_seconds, report.load_seconds) == (12.0, 4.0, 0.0)
    assert (report.first_token_seconds, report.total_seconds, report.completion_tokens) == (1.5, 20.0, 100)


def test_a_report_adds_up_the_requests_of_a_turn_and_keeps_the_first_wait():
    report = speed.summarised([request_with(USAGE, first=2.0, total=20.0), request_with(USAGE, first=0.5, total=5.0)])
    assert report.requests == 2 and report.new_tokens == 18_000 and report.prompt_seconds == 24.0
    assert report.first_token_seconds == 2.0 and report.total_seconds == 25.0


def test_a_backend_that_reports_nothing_gives_no_numbers_not_made_up_ones():
    report = speed.summarised([request_with(None, first=None, total=3.0)])
    assert report.prompt_tokens is None and report.cached_tokens is None and report.new_tokens is None
    assert report.prompt_seconds is None and report.first_token_seconds is None
    assert report.total_seconds == 3.0


def test_one_request_without_a_number_makes_the_turn_total_not_reported():
    report = speed.summarised([request_with(USAGE), request_with({"prompt_tokens": 500})])
    assert report.prompt_tokens == 10_500 and report.cached_tokens is None and report.new_tokens is None


def test_no_requests_means_no_report():
    assert speed.summarised([]) is None


def usage_of(new, prompt_seconds, generation_seconds, cached=1_000):
    round_ = {"load_duration": 0, "prompt_eval_duration": int(prompt_seconds * NANOSECONDS),
              "eval_duration": int(generation_seconds * NANOSECONDS)}
    return {"prompt_tokens": new + cached, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": cached},
            "rounds": [round_]}


@pytest.mark.parametrize("new, prompt_seconds, generation_seconds, slow", [
    (9_000, 12.0, 4.0, True), (500, 12.0, 4.0, False), (9_000, 1.0, 0.5, False), (9_000, 12.0, 30.0, False)])
def test_only_a_turn_that_was_slow_reading_its_prompt_is_called_slow(new, prompt_seconds, generation_seconds, slow):
    report = speed.summarised([request_with(usage_of(new, prompt_seconds, generation_seconds))])
    assert speed.is_slow_from_prefill(report) is slow
    assert bool(speed.slow_note(report)) is slow


def test_many_small_healthy_requests_are_not_called_slow_because_their_sums_are_large():
    healthy = [request_with(usage_of(150, 0.3, 0.25, cached=9_000)) for _ in range(20)]
    assert speed.slow_note(speed.summarised(healthy[:1])) == ""
    report = speed.summarised(healthy)
    assert report.new_tokens == 3_000 and speed.slow_note(report) == ""


def test_the_slow_note_names_the_slow_request_not_the_turn_total():
    requests = [request_with(usage_of(150, 0.3, 0.25, cached=9_000)) for _ in range(5)]
    requests.append(request_with(usage_of(9_000, 12.0, 4.0)))
    assert speed.slow_note(speed.summarised(requests)) == "slow: 9.0k new tokens read"


def test_the_slow_note_names_how_many_new_tokens_were_read():
    report = speed.summarised([request_with(USAGE)])
    assert speed.slow_note(report) == "slow: 9.0k new tokens read"


def stream_lines(*chunks):
    lines = []
    for chunk in chunks:
        lines += [f"data: {json.dumps(chunk)}", ""]
    return lines + ["data: [DONE]", ""]


def test_reading_a_reply_says_when_the_first_token_arrives():
    arrivals = []
    lines = stream_lines({"choices": [{"delta": {"role": "assistant"}}]}, {"choices": [{"delta": {"content": "Hi"}}]},
                         {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": USAGE})
    brain.read_reply(lines, lambda text: arrivals.append(("text", text)), on_token=lambda: arrivals.append(("token", 0)))
    assert arrivals == [("token", 0), ("text", "Hi")]


def test_a_streamed_request_is_timed_on_the_client_and_keeps_the_brain_s_numbers():
    body = "\n".join(stream_lines({"choices": [{"delta": {"content": "Hi"}}]},
                                  {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": USAGE}))
    ticks = iter([10.0, 12.5, 40.0])
    with serving([(200, body)], "text/event-stream") as (url, _recorder):
        client = brain.Brain(settings.Settings(remote_url=url, api_key="k"))
        client.clock = lambda: next(ticks)
        client.reply([{"role": "user", "content": "hi"}], [], lambda text: None)
    [timed] = client.requests
    assert timed.first_token_seconds == 2.5 and timed.total_seconds == 30.0 and timed.usage == USAGE
    client.start_turn()
    assert client.requests == []


def asked(session, text="what is here?"):
    session.ask(text)
    return session


def lines_after_a_turn(project, usage=None):
    client = ScriptedBrain(["It is a project."])
    client.requests = [request_with(usage)] if usage is not None else []
    client.context_tokens = lambda: 32_768
    session = session_for(project, client)
    return client, session


def test_the_context_command_shows_what_the_last_turn_cost(project):
    _client, session = lines_after_a_turn(project, USAGE)
    shown = "\n".join(context_view.lines(session))
    assert "Prompt: 10,000 tokens, 1,000 cached, 9,000 newly processed" in shown
    assert "Prompt time: 12.0 s" in shown and "Generation time: 4.0 s" in shown
    assert "Time to first token: 1.5 s" in shown and "Total: 20.0 s" in shown


def test_the_context_command_says_not_reported_instead_of_inventing_numbers(project):
    _client, session = lines_after_a_turn(project, {"prompt_tokens": 800})
    shown = "\n".join(context_view.lines(session))
    assert "Prompt: 800 tokens, not reported cached, not reported newly processed" in shown
    assert "Prompt time: not reported" in shown and "Generation time: not reported" in shown
    assert "Reply reserve: not reported" in shown


def test_the_context_command_before_any_turn_says_so(project):
    _client, session = lines_after_a_turn(project)
    assert context_view.NOTHING_ASKED in context_view.lines(session)


def test_the_context_command_splits_instructions_tool_schemas_and_conversation(project):
    client, session = lines_after_a_turn(project, USAGE)
    session.messages.append({"role": "user", "content": "x" * 3_500})
    shown = "\n".join(context_view.lines(session))
    assert "Context limit: 32,768 tokens" in shown
    assert "Instructions: about" in shown and "Tool schemas: about" in shown and "Conversation: about 1,0" in shown


def test_the_context_command_is_in_the_help_and_runs_from_the_prompt(project, capsys):
    _client, session = lines_after_a_turn(project, USAGE)
    session.command("/context")
    assert "Last turn (1 request to the brain):" in session.terminal.err.getvalue()
    session.command("/help")
    assert "/context" in session.terminal.err.getvalue()


def test_a_new_request_forgets_the_last_turn_s_numbers(project):
    client = ScriptedBrain(["Done."])
    client.start_turn = lambda: client.requests.clear()
    client.requests = [request_with(USAGE)]
    session = session_for(project, client)
    session.ask("again")
    assert client.requests == []


def test_the_footer_names_a_slow_prefill_and_drops_it_first_when_narrow():
    room = tui.context.ContextRoom(3_100, 24_000)
    left, right = tui.footer_pieces("default", False, "arty/qwen3:14b", "main", room, 170, "slow: 9.0k new tokens read")
    assert "slow: 9.0k new tokens read" in "".join(text for _style, text, *_ in right)
    left, right = tui.footer_pieces("default", False, "arty/qwen3:14b", "main", room, 112, "slow: 9.0k new tokens read")
    assert "slow" not in "".join(text for _style, text, *_ in right)
    assert "arty/qwen3:14b" in "".join(text for _style, text, *_ in right)


def test_a_footer_without_a_slow_note_is_unchanged():
    room = tui.context.ContextRoom(8_400, 19_600)
    assert tui.footer_pieces("default", False, "arty/qwen3:14b", "main", room, 120) == \
        tui.footer_pieces("default", False, "arty/qwen3:14b", "main", room, 120, "")


def test_the_context_numbers_add_up_against_the_limit_they_are_shown_with(project):
    client, session = lines_after_a_turn(project, USAGE)
    session.messages.append({"role": "user", "content": "x" * 3_500})
    shown = context_view.split_lines(session)
    held = context.estimated_tokens(session.messages, client)
    schemas = context.tool_tokens(session.sent_definitions(), client)
    assert f"about {held:,} of {session.compact_limit():,} before a summary" in shown[0]
    assert f"Tool schemas: about {schemas:,}" in shown[3]
    assert f"Whole request: about {held + schemas:,} of the {context.window_tokens(client):,} token window" in shown[4]


def test_a_conversation_under_the_limit_is_never_shown_past_it(project):
    client, session = lines_after_a_turn(project, USAGE)
    limit = session.compact_limit()
    session.messages.append({"role": "user", "content": "x" * int((limit - 1_000) * context.CHARS_PER_TOKEN)})
    assert not session.is_too_long(session.messages)
    held = int(context_view.split_lines(session)[0].split("about ")[1].split(" of")[0].replace(",", ""))
    assert held <= limit
