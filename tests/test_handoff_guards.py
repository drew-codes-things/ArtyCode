import json

from arty_cli import cli, context, handoff, helpers, permissions, sessions, settings, tools
from tests.scripted import SUMMARY_MARK, ScriptedBrain, is_summary_request, project, session_for
from tests.test_handoff import FailingBrain, fill_to

__all__ = ["project"]
SIX_HEADINGS = "".join(f"{name}: {'details about the work so far ' * 8}\n" for name in handoff.SECTIONS)
ASK = "please carry on with the next step of the job and say what you did " * 3


def facts_sent(brain) -> str:
    return next(prompt[-2]["content"] for prompt in reversed(brain.prompts) if is_summary_request(prompt))


def test_a_small_window_does_not_hand_off_on_almost_every_ask(project):
    brain = ScriptedBrain(["Fine."] * 8, window=6_144, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    for number in range(5):
        session.ask(f"{ASK * 6}{number}")
    assert brain.log.count(SUMMARY_MARK) <= 1


def test_instructions_that_fill_the_limit_never_start_an_automatic_handoff(project):
    (project / "ARTY.md").write_text("Follow the house style for every change you make. " * 170)
    brain = ScriptedBrain(["Fine."] * 8, window=8_192, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    for number in range(5):
        session.ask(f"{ASK}{number}")
    assert brain.log.count(SUMMARY_MARK) == 0
    assert session.terminal.err.getvalue().count(handoff.DECLINED_NOTE) == 1


def test_a_handoff_that_freed_almost_nothing_is_not_repeated_until_the_conversation_has_grown(project):
    brain = ScriptedBrain(["Fine."] * 12, window=6_144, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    session.ask("start")
    assert session.compact()
    for number in range(4):
        session.ask(f"{ASK * 6}{number}")
    assert brain.log.count(SUMMARY_MARK) <= 2


def test_a_handoff_lands_well_under_the_limit(project):
    brain = ScriptedBrain(["Fine."], window=24_576, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    fill_to(session, session.compact_limit() + 10)
    session.ask("hello")
    assert SUMMARY_MARK in brain.log
    assert context.estimated_tokens(session.messages, brain) <= int(session.compact_limit() * handoff.LAND_SHARE)


def test_a_huge_note_is_cut_to_a_share_of_the_limit(project):
    brain = ScriptedBrain(["Fine."], window=24_576, summary="long note words " * 4_000)
    session = session_for(project, brain)
    session.ask("hello")
    session.compact()
    assert context.text_tokens(session.messages[1]["content"]) <= session.compact_limit() * handoff.NOTE_SHARE + 200


def write_ghost(mode):
    return [("write_file", {"path": "ghost.py", "content": "x = 1\n"})]


def test_a_write_refused_in_plan_mode_is_not_listed_as_changed(project):
    brain = ScriptedBrain([write_ghost(None), "Planned."])
    session = session_for(project, brain, mode=permissions.PLAN)
    session.ask("make ghost.py")
    assert not (project / "ghost.py").exists()
    session.compact()
    assert "ghost.py" not in facts_sent(brain).split(handoff.CALLS_HEADING)[0]
    assert handoff.FILES_HEADING not in session.messages[1]["content"]


def test_a_write_the_user_refused_is_not_listed_as_changed(project):
    brain = ScriptedBrain([write_ghost(None), "Not done."])
    session = session_for(project, brain, mode=permissions.DEFAULT)
    session.terminal.ask = lambda *given, **named: permissions.NO
    session.gate.confirm = lambda *given, **named: permissions.NO
    session.ask("make ghost.py")
    assert not (project / "ghost.py").exists()
    session.compact()
    assert handoff.FILES_HEADING not in session.messages[1]["content"]


def test_a_write_that_was_undone_is_not_listed_as_changed(project):
    brain = ScriptedBrain([[("write_file", {"path": "undone.py", "content": "x = 1\n"})], "Made it."])
    session = session_for(project, brain)
    session.ask("make undone.py")
    session.command("/undo")
    assert not (project / "undone.py").exists()
    session.compact()
    assert "undone.py" not in facts_sent(brain).split(handoff.CALLS_HEADING)[0]
    assert handoff.FILES_HEADING not in session.messages[1]["content"]


def test_a_cleared_conversation_forgets_the_files_it_changed(project):
    brain = ScriptedBrain([[("write_file", {"path": "a.py", "content": "x = 1\n"})], "Made a.",
                           [("write_file", {"path": "b.py", "content": "y = 1\n"})], "Made b."])
    session = session_for(project, brain)
    session.ask("make a.py")
    session.command("/clear")
    session.ask("make b.py")
    session.compact()
    listed = facts_sent(brain).split(handoff.CALLS_HEADING)[0]
    assert "b.py" in listed and "a.py" not in listed


def test_a_result_the_pruner_stubbed_is_still_in_the_saved_transcript(project):
    (project / "big.txt").write_text("".join(f"line {number} of the big file\n" for number in range(60))
                                     + "UNIQUEMARK zebra17\n")
    for number in range(6):
        (project / f"more{number}.txt").write_text("".join(f"{number} filler line {row} to take up room\n"
                                                           for row in range(240)))
    steps = [[("read_file", {"path": "big.txt"})]] + [[("read_file", {"path": f"more{number}.txt"})]
                                                      for number in range(6)] + ["Read them all."]
    session = session_for(project, ScriptedBrain(steps, window=16_384))
    session.ask("read big.txt and then the others")
    session.compact()
    found = tools.run("search_transcripts", {"query": "uniquemark"}, session.workspace)
    assert "zebra17" in found and "No matches" not in found


def test_a_clear_starts_a_new_goal(project):
    brain = FailingBrain(["One.", "Two."])
    session = session_for(project, brain)
    session.ask("first goal")
    session.command("/clear")
    session.ask("second goal")
    session.compact()
    assert "Goal: second goal" in session.messages[1]["content"]


def test_resuming_points_the_transcripts_and_the_goal_at_the_resumed_session(project):
    store = sessions.Store(settings.config_dir() / "sessions")
    older = session_for(project, FailingBrain(["One."]), saved=store.start(project))
    older.ask("older goal")
    newer = session_for(project, FailingBrain(["Two."]), saved=store.start(project))
    newer.ask("newer goal")
    newer.resume(older.saved.id)
    assert newer.transcripts.session_id == older.saved.id
    newer.compact()
    assert "Goal: older goal" in newer.messages[1]["content"]


class InterruptedBrain(ScriptedBrain):
    def reply(self, messages, tools, on_text):
        if is_summary_request(messages):
            raise KeyboardInterrupt
        return super().reply(messages, tools, on_text)


def test_stopping_a_handoff_before_a_request_carries_on_with_the_request(project):
    brain = InterruptedBrain(["Fine."], window=8_192)
    session = session_for(project, brain)
    fill_to(session, session.compact_limit() + 10)
    before = len(session.messages)
    assert session.ask("hello")
    assert len(session.messages) == before + 2
    assert handoff.STOPPED_NOTE in session.terminal.err.getvalue()


def test_the_handoff_before_a_request_says_it_is_working(project):
    brain = ScriptedBrain(["Fine."], window=8_192)
    session = session_for(project, brain)
    fill_to(session, session.compact_limit() + 10)
    session.ask("hello")
    assert handoff.WORKING_NOTE in session.terminal.err.getvalue()


def test_helpers_cannot_be_given_the_transcript_search():
    assert handoff.TRANSCRIPT_TOOL not in helpers.ALLOWED_TOOLS
