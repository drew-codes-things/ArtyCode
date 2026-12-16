import pytest

from arty_cli import brain as brain_module
from arty_cli import context, handoff, sessions, tools
from tests.scripted import SUMMARY_MARK, ScriptedBrain, is_summary_request, project, session_for

__all__ = ["project"]
SIX_HEADINGS = "".join(f"{name}: {'details about the work so far ' * 8}\n" for name in handoff.SECTIONS)
STEP = "please carry on with the next step of the job " * 1_000
SMALL_WINDOW = 6_144
MOST_NOTE_CALLS_BEFORE_HANDOFFS = {1_000: 4, 1_500: 4, 2_000: 6, 3_000: 7}
MOST_NOTE_CALLS_ON_FIVE_ASKS = {1_500: 1, 2_000: 1, 3_000: 2}


class OverflowBrain(ScriptedBrain):
    def reply(self, messages, tools, on_text):
        if not is_summary_request(messages):
            used = context.estimated_tokens(messages, self) + context.tool_tokens(tools, self)
            if used > self.window - context.REPLY_ROOM_TOKENS:
                raise brain_module.WindowOverflow("too long", "m", self.window)
        return super().reply(messages, tools, on_text)


def ask_many(session, chars, asks):
    answered = 0
    for number in range(asks):
        done = session.ask(f"{STEP[:chars]}{number}")
        answered += bool(done) and session.messages[-1].get("content") == "Fine."
    return answered


@pytest.mark.parametrize("chars", sorted(MOST_NOTE_CALLS_BEFORE_HANDOFFS))
def test_a_small_window_never_writes_more_notes_than_it_did_before_handoffs(project, chars):
    brain = ScriptedBrain(["Fine."] * 20, window=SMALL_WINDOW, summary=SIX_HEADINGS)
    ask_many(session_for(project, brain), chars, 15)
    assert brain.log.count(SUMMARY_MARK) <= MOST_NOTE_CALLS_BEFORE_HANDOFFS[chars]


@pytest.mark.parametrize("chars", sorted(MOST_NOTE_CALLS_ON_FIVE_ASKS))
def test_the_original_small_window_repro_writes_at_most_what_it_did_before(project, chars):
    brain = ScriptedBrain(["Fine."] * 8, window=SMALL_WINDOW, summary=SIX_HEADINGS)
    ask_many(session_for(project, brain), chars, 5)
    assert brain.log.count(SUMMARY_MARK) <= MOST_NOTE_CALLS_ON_FIVE_ASKS[chars]


@pytest.mark.parametrize("instruction_tokens", [1_200, 1_800, 2_400])
@pytest.mark.parametrize("chars", [1_000, 2_000])
def test_a_window_the_model_refuses_is_always_compacted_so_every_ask_is_answered(project, instruction_tokens, chars):
    (project / "ARTY.md").write_text(("Follow the house style for every change you make. " * 400)[:int(instruction_tokens * 3.5)])
    brain = OverflowBrain(["Fine."] * 25, window=8_192, summary=SIX_HEADINGS)
    assert ask_many(session_for(project, brain), chars, 15) == 15


def test_instructions_that_fill_the_room_skip_the_automatic_handoff_say_so_once_and_still_compact_on_overflow(project):
    (project / "ARTY.md").write_text("Follow the house style for every change you make. " * 170)
    brain = OverflowBrain(["Fine."] * 25, window=8_192, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    assert ask_many(session, 2_000, 15) == 15
    assert session.terminal.err.getvalue().count(handoff.DECLINED_NOTE) == 1


@pytest.mark.parametrize("window", [6_144, 8_192, 24_576, 40_960])
def test_a_handoff_lands_under_the_landing_share_even_when_asks_are_big(project, window):
    brain = ScriptedBrain(["Fine."] * 40, window=window, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    landed = []
    install = session.install_handoff

    def watching(*arguments, **keywords):
        result = install(*arguments, **keywords)
        landed.append(context.estimated_tokens(session.messages, brain))
        return result

    session.install_handoff = watching
    ask_many(session, window * 4 // 5, 25)
    assert landed
    assert max(landed) <= int(session.compact_limit() * handoff.LAND_SHARE)


def test_the_smallest_possible_landing_is_asserted_by_the_gate(project):
    brain = ScriptedBrain(["Fine."], window=SMALL_WINDOW, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    smallest = session.fixed_tokens(session.messages) + handoff.MIN_NOTE_TOKENS + handoff.OVERHEAD_TOKENS
    assert smallest <= session.compact_limit() * handoff.LAND_SHARE


def test_more_than_the_checkpoint_cap_of_writes_still_lists_every_path(project):
    brain = ScriptedBrain(["Fine."], window=24_576, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    for number in range(105):
        tools.write_file(session.workspace, f"f{number:03d}.txt", "x")
        session.after_round()
    listed = session.changed_files(session.messages)
    assert all(f"f{number:03d}.txt" in listed for number in range(105))


def test_the_originals_kept_for_the_archive_are_dropped_once_archived(project):
    brain = ScriptedBrain(["Fine."], window=24_576, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    session.ask("hello")
    session.originals[0] = {"role": "user", "content": "kept"}
    session.compact()
    assert session.originals == {}


def test_clearing_forgets_the_originals_and_the_declined_notice(project):
    brain = ScriptedBrain(["Fine."], window=24_576)
    session = session_for(project, brain)
    session.originals[0] = {"role": "user", "content": "kept"}
    session.declined_told = True
    session.clear()
    assert session.originals == {} and session.declined_told is False


def test_the_changes_cleared_by_clear_are_saved_with_the_session_and_stay_cleared_after_resume(project):
    brain = ScriptedBrain(["Fine."] * 4, window=24_576, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    tools.write_file(session.workspace, "old.txt", "x")
    session.clear()
    tools.write_file(session.workspace, "new.txt", "x")
    session.ask("go")
    saved = session.saved
    assert [kept.path for kept in saved.cleared_changes] == [session.workspace.resolve("old.txt")]
    reread = sessions.Store(saved.path.parent.parent).read(saved.path)
    fresh = session_for(project, ScriptedBrain(["Fine."], window=24_576))
    fresh.restored(reread)
    listed = fresh.changed_files(fresh.messages)
    assert "new.txt" in listed and "old.txt" not in listed


def test_the_note_request_says_the_changed_files_list_covers_file_tools_only():
    assert "file tools only" in handoff.REQUEST


def newest_prompt(brain):
    return next(prompt for prompt in reversed(brain.prompts) if not is_summary_request(prompt))


def whole_in(prompt, asked):
    return any(isinstance(message.get("content"), str) and asked in message["content"] for message in prompt)


def request_of(number, chars):
    body = ("please change the parser so that every field is validated before it is stored " * 600)[:chars]
    return f"BEGIN{number} {body} END{number}"


@pytest.mark.parametrize("window, instruction_tokens, chars", [
    (8_192, 0, 7_000), (8_192, 1_200, 4_000), (6_144, 0, 2_000), (12_288, 0, 16_000), (24_576, 0, 45_000)])
def test_the_current_request_is_carried_whole_through_an_overflow_handoff(project, window, instruction_tokens, chars):
    if instruction_tokens:
        (project / "ARTY.md").write_text(("Follow the house style for every change you make. " * 400)[:int(instruction_tokens * 3.5)])
    brain = OverflowBrain(["Fine."] * 20, window=window, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    fitted = 0
    asks = 8 if instruction_tokens else 3
    for number in range(asks):
        asked = request_of(number, chars)
        session.ask(asked)
        fitted += whole_in(newest_prompt(brain), asked)
    assert fitted == asks


def test_a_request_too_big_for_the_window_is_not_silently_cut(project):
    brain = OverflowBrain(["Fine."] * 4, window=6_144, summary=SIX_HEADINGS)
    session = session_for(project, brain)
    asked = request_of(0, 40_000)
    session.ask(asked)
    sent = [str(message.get("content")) for prompt in brain.prompts for message in prompt]
    assert not any("BEGIN0" in text and "END0" not in text for text in sent)
    assert any("still longer" in text for text in session.terminal.err.getvalue().splitlines())
    assert session.terminal.err.getvalue().count("still longer") == 1


def test_an_undone_file_is_not_listed_after_another_write(project):
    session = session_for(project, ScriptedBrain(["Fine."], window=24_576, summary=SIX_HEADINGS))
    tools.write_file(session.workspace, "undone.py", "x")
    session.after_round()
    session.workspace.undo_last()
    tools.write_file(session.workspace, "other.py", "x")
    session.after_round()
    listed = session.changed_files(session.messages)
    assert "other.py" in listed and "undone.py" not in listed


def test_a_rewound_file_is_not_listed(project):
    session = session_for(project, ScriptedBrain(["Fine."] * 3, window=24_576, summary=SIX_HEADINGS))
    session.ask("first")
    tools.write_file(session.workspace, "rewound.py", "x")
    session.after_round()
    session.rewind("1")
    session.ask("say hi")
    assert "rewound.py" not in session.changed_files(session.messages)


def test_clearing_keeps_files_evicted_before_it_out_of_the_list(project):
    session = session_for(project, ScriptedBrain(["Fine."], window=24_576, summary=SIX_HEADINGS))
    for number in range(100):
        tools.write_file(session.workspace, f"h{number:03d}.txt", "x")
    session.clear()
    for number in range(100, 103):
        tools.write_file(session.workspace, f"h{number:03d}.txt", "x")
    assert session.changed_files(session.messages) == ["h100.txt", "h101.txt", "h102.txt"]


def test_sixty_writes_then_a_clear_then_fifty_more_lists_only_the_fifty(project):
    session = session_for(project, ScriptedBrain(["Fine."], window=24_576, summary=SIX_HEADINGS))
    for number in range(60):
        tools.write_file(session.workspace, f"a{number:03d}.txt", "x")
    session.clear()
    for number in range(50):
        tools.write_file(session.workspace, f"b{number:03d}.txt", "x")
    assert session.changed_files(session.messages) == [f"b{number:03d}.txt" for number in range(50)]


def test_changes_that_fall_off_the_cap_keep_no_file_text(project):
    session = session_for(project, ScriptedBrain(["Fine."], window=24_576, summary=SIX_HEADINGS))
    for number in range(150):
        tools.write_file(session.workspace, "big.txt", f"BODYTEXT{number} " * 2000, overwrite=True)
    assert len(session.workspace.checkpoints) == tools.MAX_CHECKPOINTS
    assert "BODYTEXT" not in repr(session.workspace.evicted)
    assert session.changed_files(session.messages) == ["big.txt"]


def test_clipping_to_no_room_returns_nothing():
    assert tools.clipped("some output", 0) == ""
    assert tools.clipped("some output", -5) == ""
