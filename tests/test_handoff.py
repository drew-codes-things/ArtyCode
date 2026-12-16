import io
import json
import stat

import pytest

from arty_cli import api_session, cli, context, conversation, handoff, permissions, receipts, tools
from tests.acp_client import FakeClient, StreamingBrain
from tests.scripted import SUMMARY_MARK, ScriptedBrain, is_summary_request, project, session_for
from tests.test_cli import FakeBrain, LongReadBrain, ready, roomy_results
from tests.test_tui_cli import FakeInterface, interactive
from tests.test_tui_cli import session_for as tui_session

__all__ = ["project", "ready", "interactive"]
WRITE_CALC = ("write_file", {"path": "calc.py", "content": "def add(a, b):\n    return a + b\n"})
RUN_ECHO = ("run_command", {"command": "echo 3 passed"})
SECRET = "hunter2hunter2secret"
SECRET_LINE = f"password={SECRET}"


class RecordingBrain(ScriptedBrain):
    def __init__(self, *given, **named):
        super().__init__(*given, **named)
        self.offers = []

    def reply(self, messages, tools, on_text):
        if not is_summary_request(messages):
            self.offers.append([definition["function"]["name"] for definition in tools])
        return super().reply(messages, tools, on_text)


class FailingBrain(ScriptedBrain):
    def reply(self, messages, tools, on_text):
        if is_summary_request(messages):
            raise cli.brain.BrainError("The brain is busy")
        return super().reply(messages, tools, on_text)


def worked_session(project, brain_class=ScriptedBrain, steps=None, **options):
    brain = brain_class(steps if steps is not None else [[WRITE_CALC], [RUN_ECHO], "Done."], **options)
    session = session_for(project, brain)
    session.ask("make calc.py")
    return session, brain


def intact_pairs(messages):
    for index, message in enumerate(messages):
        if message.get("role") == "tool":
            assert index > 0
            owner = next(found for found in reversed(messages[:index])
                         if found.get("role") == "assistant" and found.get("tool_calls"))
            assert message["tool_call_id"] in {call["id"] for call in owner["tool_calls"]}
        calls = message.get("tool_calls") or []
        answers = messages[index + 1:index + 1 + len(calls)]
        assert [answer.get("tool_call_id") for answer in answers] == [call["id"] for call in calls]


def kept_part(session):
    after = session.messages[2:]
    ack = {"role": "assistant", "content": conversation.SUMMARY_ACK}
    return after[1:] if after and after[0] == ack else after


def fill_to(session, tokens):
    while context.estimated_tokens(session.messages, session.client) < tokens:
        session.messages.append({"role": "user", "content": "filler words " * 5})
        session.messages.append({"role": "assistant", "content": "ok then " * 5})


def test_a_large_window_triggers_at_a_named_share_of_the_context_limit(project):
    session = session_for(project, ScriptedBrain([], window=context.LARGE_WINDOW_TOKENS))
    full = context.compact_limit(session.client, session.sent_definitions())
    assert 0 < context.HANDOFF_SHARE < 1
    assert session.compact_limit() == int(full * context.HANDOFF_SHARE)


def test_a_small_window_triggers_exactly_where_it_did_before_handoffs(project):
    for window in (6_144, 8_192, 24_576, context.LARGE_WINDOW_TOKENS - 1):
        session = session_for(project, ScriptedBrain([], window=window))
        assert session.compact_limit() == context.compact_limit(session.client, session.sent_definitions())


def test_a_conversation_under_the_share_is_not_compacted_before_the_next_call(project):
    brain = ScriptedBrain(["Fine."], window=8_192)
    session = session_for(project, brain)
    fill_to(session, session.compact_limit() - 300)
    session.ask("hello")
    assert SUMMARY_MARK not in brain.log


def test_a_conversation_over_the_share_is_compacted_before_the_next_call(project):
    brain = ScriptedBrain(["Fine."], window=8_192, summary="Carry on with hello.")
    session = session_for(project, brain)
    fill_to(session, session.compact_limit() + 10)
    session.ask("hello")
    assert brain.log == [SUMMARY_MARK, "answer"]
    asked = brain.prompts[-1]
    assert "Carry on with hello." in asked[1]["content"]
    assert context.estimated_tokens(asked, brain) < session.compact_limit()
    assert asked[-1]["content"] == "hello"


def test_compact_runs_on_demand_and_leaves_the_note_first(project):
    session, brain = worked_session(project, summary="Calc is written.")
    assert session.command("/compact")
    assert brain.log.count(SUMMARY_MARK) == 1
    assert session.messages[0]["role"] == "system"
    assert session.messages[1]["content"].startswith(conversation.SUMMARY_LEAD)
    assert "Calc is written." in session.messages[1]["content"]


def test_the_note_is_asked_for_with_a_fixed_prompt_that_names_every_section(project):
    session, brain = worked_session(project)
    session.compact()
    assert brain.prompts[-1][-1]["content"] == handoff.REQUEST == conversation.SUMMARY_REQUEST
    for section in handoff.SECTIONS:
        assert section in handoff.REQUEST
    assert len(handoff.SECTIONS) == 6


def test_the_note_is_given_the_real_files_and_tool_results_from_the_session(project):
    session, brain = worked_session(project)
    session.compact()
    facts = brain.prompts[-1][-2]["content"]
    assert facts.startswith(handoff.FACTS_LEAD)
    assert "calc.py" in facts and "run_command echo 3 passed" in facts and "exit code 0" in facts
    assert "ghost.py" not in facts
    note = session.messages[1]["content"]
    assert f"{handoff.FILES_HEADING}\n- calc.py" in note
    assert "run_command echo 3 passed" in note


def test_a_conversation_with_no_work_gets_no_invented_facts(project):
    brain = ScriptedBrain(["Hi."])
    session = session_for(project, brain)
    session.ask("hello")
    session.compact()
    assert handoff.FILES_HEADING not in session.messages[1]["content"]
    assert "none" in brain.prompts[-1][-2]["content"].lower()


@pytest.mark.parametrize("brain_class", [FailingBrain, ScriptedBrain])
def test_a_note_that_fails_or_comes_back_empty_is_replaced_by_a_mechanical_one(project, brain_class):
    options = {"summary": ""} if brain_class is ScriptedBrain else {}
    session, brain = worked_session(project, brain_class, **options)
    assert session.compact()
    note = session.messages[1]["content"]
    assert handoff.MECHANICAL_LEAD in note
    assert "Goal: make calc.py" in note
    assert f"{handoff.FILES_HEADING}\n- calc.py" in note
    assert "run_command echo 3 passed" in note
    assert "The brain is busy" in session.terminal.err.getvalue() or brain_class is ScriptedBrain


def test_the_mechanical_note_lists_only_the_last_calls(project):
    steps = [[("run_command", {"command": f"echo step{number}"})] for number in range(handoff.FALLBACK_CALLS + 4)]
    session, _brain = worked_session(project, FailingBrain, steps=steps + ["Done."])
    session.compact()
    note = session.messages[1]["content"]
    assert "echo step0" not in note and f"echo step{handoff.FALLBACK_CALLS + 3}" in note
    assert note.count("- run_command echo") == handoff.FALLBACK_CALLS


def test_an_automatic_compaction_survives_a_failing_note(project, monkeypatch):
    brain = FailingBrain(["Fine."], window=8_192)
    session = session_for(project, brain)
    fill_to(session, session.compact_limit() + 10)
    assert session.ask("hello")
    assert handoff.MECHANICAL_LEAD in session.messages[1]["content"]


@pytest.mark.parametrize("budget", [1, 120, 300, 700, 1_500, 10_000])
def test_recent_turns_stay_word_for_word_and_calls_stay_with_their_results(project, monkeypatch, budget):
    monkeypatch.setattr(handoff, "KEPT_RECENT_TOKENS", budget)
    steps = [[("run_command", {"command": "echo one"})], "A.", [("run_command", {"command": "echo two"}),
             ("run_command", {"command": "echo three"})], "B.", [("run_command", {"command": "echo four"})], "C."]
    brain = ScriptedBrain(steps)
    session = session_for(project, brain)
    for text in ("first", "second", "third"):
        session.ask(text)
    before = list(session.messages)
    assert session.compact()
    kept = kept_part(session)
    assert kept == (before[-len(kept):] if kept else [])
    assert len(kept) < len(before) - 1
    intact_pairs(session.messages)
    if budget >= 700:
        assert kept
    if budget == 1:
        assert not kept


def test_the_budget_for_recent_turns_is_counted_in_tokens(project, monkeypatch):
    brain = ScriptedBrain(["A.", "B.", "C."])
    session = session_for(project, brain)
    for text in ("first " * 200, "second " * 200, "third"):
        session.ask(text)
    monkeypatch.setattr(handoff, "KEPT_RECENT_TOKENS", 200)
    session.compact()
    kept = kept_part(session)
    assert kept and context.estimated_tokens(kept, brain) <= 200
    assert all("first" not in str(message["content"]) for message in kept)


def test_the_system_prompt_and_project_notes_are_untouched(project):
    (project / "ARTY.md").write_text("Always use tabs.\n")
    session, _brain = worked_session(project)
    before = dict(session.messages[0])
    assert "Always use tabs." in before["content"]
    session.compact()
    assert session.messages[0] == before


def test_pinned_start_context_and_scoped_notes_survive_even_when_old(project, monkeypatch):
    monkeypatch.setattr(handoff, "KEPT_RECENT_TOKENS", 1)
    brain = ScriptedBrain(["A.", "B.", "C."])
    session = session_for(project, brain)
    start = {"role": "user", "content": f"{conversation.START_CONTEXT_LEAD}\nbranch is main"}
    scoped = {"role": "user", "content": f"{conversation.SCOPED_LEAD}\nNotes from {project}/sub/ARTY.md: be brief"}
    ack = {"role": "assistant", "content": conversation.NOTE_ACK}
    session.messages.extend([start, ack, scoped])
    for text in ("first", "second", "third"):
        session.ask(text)
    session.compact()
    assert start in session.messages and ack in session.messages and scoped in session.messages
    assert all(message["content"] != "first" for message in session.messages)


def test_the_whole_conversation_is_saved_privately_before_it_is_replaced(project):
    session, _brain = worked_session(project)
    before = [message for message in session.messages if message["role"] != "system"]
    session.compact()
    folder = session.saved.path.parent / handoff.TRANSCRIPTS_FOLDER
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    (file,) = list(folder.glob("*.json"))
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    stored = json.loads(file.read_text(encoding="utf-8"))
    assert [entry["message"] for entry in stored["messages"]] == before
    assert stored["messages"][0]["turn"] == 1


def test_each_compaction_makes_its_own_transcript(project):
    session, _brain = worked_session(project)
    session.compact()
    session.ask("and again")
    session.compact()
    folder = session.saved.path.parent / handoff.TRANSCRIPTS_FOLDER
    assert len(list(folder.glob("*.json"))) == 2


def test_a_session_that_cannot_store_a_transcript_still_compacts_and_says_so(project, monkeypatch):
    session, _brain = worked_session(project)

    def refuse(self, messages):
        raise OSError("disk full")

    monkeypatch.setattr(handoff.Transcripts, "save", refuse)
    assert session.compact()
    shown = session.terminal.err.getvalue()
    assert "not saved" in shown and "disk full" in shown


def old_detail_session(project, monkeypatch, brain_class=ScriptedBrain, later=(), **options):
    monkeypatch.setattr(handoff, "KEPT_RECENT_TOKENS", 1)
    (project / "notes.txt").write_text("the vault door code is zebra-17\n")
    steps = [[("read_file", {"path": "notes.txt"})], "Read it.", "Ok.", "Fine.", *later]
    brain = brain_class(steps, **options)
    session = session_for(project, brain)
    for text in ("read the notes", "next", "and next"):
        session.ask(text)
    session.compact()
    return session, brain


def test_a_detail_that_compaction_removed_is_found_by_the_search_tool(project, monkeypatch):
    session, _brain = old_detail_session(project, monkeypatch)
    assert "zebra-17" not in json.dumps(session.messages)
    found = tools.run("search_transcripts", {"query": "zebra-17"}, session.workspace)
    assert "zebra-17" in found and "turn 1" in found and "read_file" in found
    assert len(found) < 1_000


def test_an_earlier_handoff_note_is_not_returned_as_if_it_were_the_original(project, monkeypatch):
    session, _brain = old_detail_session(project, monkeypatch, summary="The code zebra-17 is in notes.txt.")
    session.ask("one more")
    session.compact()
    found = tools.run("search_transcripts", {"query": "zebra-17"}, session.workspace)
    assert "tool read_file" in found and found.count("\n") == 0 and "handoff" not in found.lower()


def test_the_search_ignores_case_needs_every_word_and_says_when_nothing_matches(project, monkeypatch):
    session, _brain = old_detail_session(project, monkeypatch)
    assert "zebra-17" in tools.run("search_transcripts", {"query": "VAULT code"}, session.workspace)
    assert "No matches" in tools.run("search_transcripts", {"query": "vault giraffe"}, session.workspace)
    assert tools.run("search_transcripts", {"query": "  "}, session.workspace).startswith("Error")


def test_the_search_with_nothing_saved_says_so(project):
    session = session_for(project, ScriptedBrain([]))
    assert "No transcripts" in tools.run("search_transcripts", {"query": "anything"}, session.workspace)


def test_the_slash_command_searches_too(project, monkeypatch):
    session, _brain = old_detail_session(project, monkeypatch)
    session.command("/transcripts zebra-17")
    assert "zebra-17" in session.terminal.err.getvalue()


def test_the_model_is_offered_the_search_only_once_something_is_saved_and_can_use_it(project, monkeypatch):
    session, brain = old_detail_session(project, monkeypatch, RecordingBrain,
                                        later=[[("search_transcripts", {"query": "zebra-17"})], "It was zebra-17."])
    assert all(handoff.TRANSCRIPT_TOOL not in offered for offered in brain.offers)
    session.ask("what was the door code?")
    assert handoff.TRANSCRIPT_TOOL in brain.offers[-1]
    assert any("zebra-17" in result for result in brain.tool_results())


def test_a_resumed_session_with_transcripts_offers_the_search_from_the_start(project, monkeypatch):
    session, _brain = old_detail_session(project, monkeypatch)
    brain = RecordingBrain(["Hi."])
    again = session_for(project, brain, saved=session.saved)
    again.ask("hello")
    assert handoff.TRANSCRIPT_TOOL in brain.offers[0]


def test_the_search_tool_never_asks_permission(project):
    workspace = tools.Workspace(project)
    gate = permissions.Gate(workspace, lambda *given: permissions.NO, mode=permissions.DEFAULT)
    assert gate.check(handoff.TRANSCRIPT_TOOL, {"query": "x"}) is None


def test_secrets_the_scrubber_removes_stay_out_of_saved_transcripts_and_search(project, monkeypatch):
    assert SECRET not in receipts.scrubbed(SECRET_LINE)
    monkeypatch.setattr(handoff, "KEPT_RECENT_TOKENS", 1)
    leak = ("run_command", {"command": f"echo {SECRET_LINE}"})
    brain = ScriptedBrain([[leak], "Done.", "Ok.", "Fine."])
    session = session_for(project, brain)
    for text in (f"use {SECRET_LINE} please", "next", "and next"):
        session.ask(text)
    session.compact()
    folder = session.saved.path.parent / handoff.TRANSCRIPTS_FOLDER
    assert all(SECRET not in file.read_text(encoding="utf-8") for file in folder.glob("*.json"))
    assert SECRET not in tools.run("search_transcripts", {"query": "password"}, session.workspace)
    assert "please" in tools.run("search_transcripts", {"query": "please"}, session.workspace)


def test_the_user_sees_one_line_with_what_was_freed_and_where_the_transcript_went(project):
    session, _brain = worked_session(project)
    session.compact()
    lines = [line for line in session.terminal.err.getvalue().splitlines() if handoff.COMPACTED_MARK in line]
    assert len(lines) == 1
    folder = session.saved.path.parent / handoff.TRANSCRIPTS_FOLDER
    assert str(next(folder.glob("*.json"))) in lines[0] and "tokens" in lines[0]
    assert "Summarised." not in session.terminal.err.getvalue()


def test_mid_request_compaction_keeps_pairs_the_note_and_a_transcript(project, monkeypatch):
    from tests.test_follow_ups import forced_summary
    session, brain, carried = forced_summary(project, monkeypatch)
    for prompt in brain.prompts:
        intact_pairs(prompt)
    assert handoff.FILES_HEADING in carried and "calc.py" in carried
    assert any((session.saved.path.parent / handoff.TRANSCRIPTS_FOLDER).glob("*.json"))
    assert session.terminal.err.getvalue().count(handoff.COMPACTED_MARK) >= 1


def test_the_serve_event_for_a_compaction_keeps_its_shape(project):
    session, _brain = worked_session(project)
    out = io.StringIO()
    session.remote = session.terminal.remote = session.terminal.events = api_session.Channel(
        out, io.BytesIO(), permissions.ALLOW_ALL)
    session.compact()
    events = [json.loads(line) for line in out.getvalue().splitlines()]
    (marker,) = [event for event in events if event["type"] == "compacted"]
    assert set(marker) == {"type", "text"}
    assert "calc.py" in marker["text"] and not marker["text"].startswith(conversation.SUMMARY_LEAD)
    assert handoff.TRANSCRIPT_TOOL not in marker["text"]


def test_an_editor_prompt_that_compacts_still_ends_cleanly_with_valid_updates(project, monkeypatch):
    monkeypatch.setattr(conversation.Conversation, "compact_limit", lambda self: 1_800)
    client = FakeClient(StreamingBrain(["First answer is here.", "Second answer is here."]))
    try:
        client.initialize()
        session_id = client.new_session(project)
        assert client.prompt(session_id, "first " * 800)["result"] == {"stopReason": "end_turn"}
        assert client.prompt(session_id, "second")["result"] == {"stopReason": "end_turn"}
        kinds = {update["params"]["update"]["sessionUpdate"] for update in client.updates}
        assert kinds <= {"agent_message_chunk", "agent_thought_chunk", "tool_call", "tool_call_update", "plan",
                         "current_mode_update"}
        assert SUMMARY_MARK in client.brain.log
        assert "Second answer is here." in "".join(update["content"]["text"]
                                                   for update in client.updates_of("agent_message_chunk"))
    finally:
        client.close()


def test_a_request_with_p_compacts_mid_job_and_keeps_stdout_clean(ready, monkeypatch, capsys):
    (ready / "big.txt").write_text("word word word word\n" * 1000)
    (ready / "big2.txt").write_text("more more more more\n" * 1000)
    roomy_results(monkeypatch)
    monkeypatch.setattr(cli.brain, "Brain", LongReadBrain)
    assert cli.main(["-p", "read big.txt"]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "Hi there."
    assert captured.err.count(handoff.COMPACTED_MARK) == 1


def test_a_json_request_still_prints_one_valid_object_when_it_compacts(ready, monkeypatch, capsys):
    (ready / "big.txt").write_text("word word word word\n" * 1000)
    (ready / "big2.txt").write_text("more more more more\n" * 1000)
    roomy_results(monkeypatch)
    monkeypatch.setattr(cli.brain, "Brain", LongReadBrain)
    assert cli.main(["-p", "read big.txt", "--output-format", "json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["result"] == "Hi there."
    assert handoff.COMPACTED_MARK in captured.err


def test_a_stream_json_request_still_prints_valid_lines_when_it_compacts(ready, monkeypatch, capsys):
    (ready / "big.txt").write_text("word word word word\n" * 1000)
    (ready / "big2.txt").write_text("more more more more\n" * 1000)
    roomy_results(monkeypatch)
    monkeypatch.setattr(cli.brain, "Brain", LongReadBrain)
    assert cli.main(["-p", "read big.txt", "--output-format", "stream-json"]) == 0
    captured = capsys.readouterr()
    events = [json.loads(line) for line in captured.out.splitlines() if line.strip()]
    assert events and all("type" in event for event in events)
    assert handoff.COMPACTED_MARK not in captured.out


def test_the_plain_chat_prints_the_line_on_the_error_stream(ready, monkeypatch, capsys):
    monkeypatch.setattr(cli.brain, "Brain", FakeBrain)
    monkeypatch.setattr("sys.stdin", io.StringIO("hello\n/compact\n/exit\n"))
    assert cli.main([]) == 0
    captured = capsys.readouterr()
    assert handoff.COMPACTED_MARK in captured.err and handoff.COMPACTED_MARK not in captured.out


def test_the_interface_shows_the_line_too(interactive):
    session = tui_session(interactive)
    interface = FakeInterface("hello", "/compact")
    cli.chat_in_interface(session, interface, share=False)
    assert handoff.COMPACTED_MARK in session.terminal.err.getvalue() + interface.scroll.getvalue()
