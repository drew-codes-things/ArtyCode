import json
import os
import stat
from pathlib import Path

import pytest

from arty_cli import receipts, replay, sessions, tools
from tests.scaling import assert_grows_linearly
from tests.scripted import ScriptedBrain, project, session_for

ORIGINAL = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
PASSING_RUN = "2 passed in 0.10s\n[exit code 0]"
FAILING_RUN = "FAILED tests/test_calc.py::test_add\n1 failed, 1 passed in 0.12s\n[exit code 1]"
TEST_COMMAND = "python -m pytest tests"
TOKEN = "gh" "p_abcdefghijklmn" "opqrstuvwxyz0123" "456789"
EDIT = ("edit_file", {"path": "calc.py", "old_text": "a - b", "new_text": "a + b"})
READ_CALC = ("read_file", {"path": "calc.py"})


class ProcessDied(BaseException):
    pass


@pytest.fixture(autouse=True)
def home_is_a_temporary_folder(monkeypatch, tmp_path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return fake_home


def call(number: int, name: str, arguments: dict) -> dict:
    return {"id": f"c{number}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def exchange(number: int, name: str, arguments: dict, result: str) -> list[dict]:
    return [{"role": "assistant", "content": "", "tool_calls": [call(number, name, arguments)]},
            {"role": "tool", "tool_call_id": f"c{number}", "content": result}]


def stored_turn(request: str, *steps, answer: str = "Done.") -> list[dict]:
    messages = [{"role": "user", "content": request}]
    for number, (name, arguments, result) in enumerate(steps, 1):
        messages += exchange(number, name, arguments, result)
    return messages + [{"role": "assistant", "content": answer}]


def write_session(folder: Path, stem: str, messages: list[dict], journal: list[dict] | None = None,
                  boundaries: int | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stem}.json"
    stored = {"model": "m", "messages": messages}
    if boundaries is not None:
        stored["boundaries"] = boundaries
    path.write_text(json.dumps(stored))
    if journal is not None:
        write_journal(folder, stem, journal)
    return path


def write_journal(folder: Path, stem: str, records: list[dict]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stem}{receipts.RECEIPT_SUFFIX}"
    path.write_text("".join(json.dumps({**record, "at": "2026-12-10T09:00:00"}) + "\n" for record in records))
    return path


def edit_records(number: str, path: Path, before: str, after: str, finished: bool = True) -> list[dict]:
    started = {"id": number, "step": receipts.STARTED, "tool": "edit_file", "target": f'"{path.name}"', "path": str(path),
               "path_hidden": False, "before": tools.digest_of(before), "after": tools.digest_of(after), "lines": 2}
    ended = [{"id": number, "step": receipts.COMPLETED, "summary": f'"{path.name}", 2 lines'}] if finished else []
    return [started, *ended]


def three_turn_folder(tmp_path) -> Path:
    folder = tmp_path / "sessions" / "key"
    calc = tmp_path / "project" / "calc.py"
    write_session(folder, "20261210-090000-000001", [
        *stored_turn("make add work", ("edit_file", EDIT[1], "Edited calc.py"),
                     ("run_command", {"command": TEST_COMMAND}, PASSING_RUN)),
        *stored_turn("now handle strings", ("edit_file", {"path": "calc.py", "old_text": "a + b", "new_text": "a + b"},
                                           "Edited calc.py"),
                     ("run_command", {"command": TEST_COMMAND}, FAILING_RUN), answer="Tests fail."),
        *stored_turn("explain it", ("read_file", {"path": "calc.py"}, "1 def add")),
    ], edit_records("a1", calc, ORIGINAL, FIXED) + edit_records("a2", calc, FIXED, FIXED))
    return folder


def test_turns_are_listed_in_order_with_their_status(tmp_path):
    turns = replay.timeline(three_turn_folder(tmp_path))
    assert [turn.request for turn in turns] == ["make add work", "now handle strings", "explain it"]
    assert [turn.status for turn in turns] == [replay.PASSED, replay.FAILED, replay.PASSED]
    assert [turn.number for turn in turns] == [1, 2, 3]


def test_a_failed_turn_shows_command_changed_files_exit_code_and_last_good_check(tmp_path):
    failed = replay.timeline(three_turn_folder(tmp_path))[1]
    shown = "\n".join(replay.detail_lines(failed))
    assert TEST_COMMAND in shown
    assert "exit code 1" in shown
    assert "calc.py" in shown
    assert "1 failed, 1 passed" in shown
    assert "last good check" in shown.lower()
    assert "2 failed" not in shown
    assert failed.last_good.command == TEST_COMMAND
    assert failed.last_good.turn == 1
    assert (failed.last_good.exit_code, failed.last_good.counts) == (0, "0 failed, 2 passed")


def test_a_turn_with_no_earlier_good_check_says_so(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-090000-000001", stored_turn("run it", ("run_command", {"command": TEST_COMMAND},
                                                                          FAILING_RUN)))
    failed = replay.timeline(folder)[0]
    assert failed.last_good is None
    assert "no earlier passing check" in "\n".join(replay.detail_lines(failed)).lower()


def test_a_failure_that_a_later_run_fixed_does_not_make_the_turn_failed(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-090000-000001", stored_turn(
        "fix it", ("run_command", {"command": TEST_COMMAND}, FAILING_RUN), ("run_command", {"command": TEST_COMMAND},
                                                                           PASSING_RUN)))
    assert replay.timeline(folder)[0].status == replay.PASSED


def test_a_failing_command_without_tests_makes_the_turn_failed(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-090000-000001", stored_turn(
        "build it", ("run_command", {"command": "make build"}, "make: *** [build] Error 2\n[exit code 2]")))
    turn = replay.timeline(folder)[0]
    assert turn.status == replay.FAILED
    assert turn.steps[0].exit_code == 2


def test_notes_the_program_adds_do_not_start_turns(tmp_path):
    folder = tmp_path / "sessions" / "key"
    messages = stored_turn("fix it", ("run_command", {"command": TEST_COMMAND}, FAILING_RUN))
    messages += [{"role": "user", "content": "Before you finish: the last test run still fails (1 failed)."},
                 {"role": "user", "content": "(I ran `ls` myself. Output:)\nx"},
                 {"role": "user", "content": receipts.MODEL_LEAD + "\n- something"}]
    write_session(folder, "20261210-090000-000001", messages)
    assert len(replay.timeline(folder, extra_leads=("(I ran `",))) == 1


def test_sessions_are_joined_oldest_first_and_numbered_through(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-100000-000001", stored_turn("second", ("read_file", {"path": "x"}, "x")))
    write_session(folder, "20261210-090000-000001", stored_turn("first", ("read_file", {"path": "x"}, "x")))
    turns = replay.timeline(folder)
    assert [(turn.number, turn.request) for turn in turns] == [(1, "first"), (2, "second")]


def test_an_empty_or_missing_folder_gives_an_empty_timeline(tmp_path):
    assert replay.timeline(tmp_path / "nothing") == []


def test_a_damaged_session_file_and_a_damaged_journal_line_are_skipped(tmp_path):
    folder = three_turn_folder(tmp_path)
    (folder / "20261210-080000-000001.json").write_text("{not json")
    journal = folder / f"20261210-090000-000001{receipts.RECEIPT_SUFFIX}"
    journal.write_text(journal.read_text() + "{broken\n")
    assert len(replay.timeline(folder)) == 3


def died_after_the_edit(monkeypatch):
    real = tools.run
    monkeypatch.setattr(receipts.Journal, "stop", lambda *given: None)

    def run(name, arguments, workspace):
        result = real(name, arguments, workspace)
        if name == "read_file":
            return result
        raise ProcessDied

    monkeypatch.setattr(tools, "run", run)


def died_before_the_edit(monkeypatch):
    real = tools.run
    monkeypatch.setattr(receipts.Journal, "stop", lambda *given: None)

    def run(name, arguments, workspace):
        if name == "read_file":
            return real(name, arguments, workspace)
        raise ProcessDied

    monkeypatch.setattr(tools, "run", run)


def session_that_died(project, monkeypatch, dies):
    (project / "calc.py").write_text(ORIGINAL)
    first = session_for(project, ScriptedBrain([[READ_CALC], "Read it."] + [[READ_CALC, EDIT]]))
    assert first.ask("read calc.py")
    dies(monkeypatch)
    with pytest.raises(ProcessDied):
        first.ask("fix it")
    monkeypatch.undo()
    return first.saved


def test_a_file_change_whose_response_was_lost_before_the_save_is_shown_as_incomplete(project, monkeypatch):
    saved = session_that_died(project, monkeypatch, died_after_the_edit)
    assert (project / "calc.py").read_text() == FIXED
    turns = replay.timeline(saved.path.parent)
    assert [turn.status for turn in turns] == [replay.PASSED, replay.INCOMPLETE]
    lost = turns[1]
    assert lost.saved is False
    step = lost.steps[0]
    assert (step.tool, step.state) == ("edit_file", replay.UNFINISHED)
    assert step.exit_code is None
    assert "calc.py" in step.path
    assert step.on_disk == replay.MATCHES_THE_CHANGE
    shown = "\n".join(replay.detail_lines(lost))
    assert "incomplete" in shown.lower()
    assert "calc.py" in shown
    assert "matches the change" in shown


def test_a_change_that_never_reached_the_disk_is_shown_as_not_made(project, monkeypatch):
    saved = session_that_died(project, monkeypatch, died_before_the_edit)
    lost = replay.timeline(saved.path.parent)[1]
    assert lost.status == replay.INCOMPLETE
    assert lost.steps[0].on_disk == replay.AS_BEFORE
    assert (project / "calc.py").read_text() == ORIGINAL


def test_a_change_edited_again_by_someone_else_is_shown_as_matching_neither(project, monkeypatch):
    saved = session_that_died(project, monkeypatch, died_before_the_edit)
    (project / "calc.py").write_text("something else\n")
    assert replay.timeline(saved.path.parent)[1].steps[0].on_disk == replay.MATCHES_NEITHER


def test_a_finished_step_whose_session_save_was_lost_still_shows_up(project, monkeypatch):
    (project / "calc.py").write_text(ORIGINAL)
    session = session_for(project, ScriptedBrain([[READ_CALC, EDIT], "Fixed."]))

    def lose_the_save(self, *given, **options):
        raise ProcessDied

    monkeypatch.setattr(sessions.Saved, "save", lose_the_save)
    with pytest.raises(ProcessDied):
        session.ask("fix it")
    monkeypatch.undo()
    assert not session.saved.path.exists()
    turns = replay.timeline(session.saved.path.parent)
    assert len(turns) == 1
    assert turns[0].status == replay.INCOMPLETE
    assert turns[0].steps[0].state == replay.FINISHED
    assert turns[0].steps[0].on_disk == replay.MATCHES_THE_CHANGE
    assert turns[0].request == replay.REQUEST_NOT_SAVED


def test_a_command_with_no_recorded_end_is_incomplete_and_no_exit_code_is_invented(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_journal(folder, "20261210-090000-000001", [
        {"id": "c1", "step": receipts.STARTED, "tool": "run_command", "target": "make deploy"}])
    turn = replay.timeline(folder)[0]
    assert turn.status == replay.INCOMPLETE
    assert turn.steps[0].exit_code is None
    assert turn.steps[0].state == replay.UNFINISHED
    assert "exit code" not in "\n".join(replay.detail_lines(turn)).replace("exit code not recorded", "")


def test_a_saved_turn_whose_last_call_has_no_result_is_incomplete(tmp_path):
    folder = tmp_path / "sessions" / "key"
    messages = [{"role": "user", "content": "deploy it"},
                {"role": "assistant", "content": "", "tool_calls": [call(1, "run_command", {"command": "make deploy"})]}]
    write_session(folder, "20261210-090000-000001", messages)
    turn = replay.timeline(folder)[0]
    assert turn.status == replay.INCOMPLETE
    assert turn.steps[0].state == replay.UNFINISHED


def export_of(tmp_path, turns) -> dict:
    target = tmp_path / "out" / "replay.json"
    replay.export(turns, target)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    return json.loads(target.read_text())


def test_an_export_holds_the_timeline_as_json(tmp_path):
    exported = export_of(tmp_path, replay.timeline(three_turn_folder(tmp_path)))
    assert [turn["status"] for turn in exported["turns"]] == [replay.PASSED, replay.FAILED, replay.PASSED]
    failed = exported["turns"][1]
    assert failed["steps"][-1]["exit_code"] == 1
    assert failed["last_good"]["command"] == TEST_COMMAND


def test_an_export_hides_secrets_in_every_text_field(tmp_path):
    folder = tmp_path / "sessions" / "key"
    secret_command = f"curl -H 'Authorization: Bearer abcdefghijklmnop1234' https://x.test --token {TOKEN} --password hunter2hunter2"
    leaky_run = "DATABASE_URL=postgres://user:s3cretpw@db/app\nAPI_KEY=hunter2hunter2\n1 failed, 0 passed\n[exit code 1]"
    write_session(folder, "20261210-090000-000001", stored_turn(
        f"deploy with {TOKEN}", ("run_command", {"command": f"{TEST_COMMAND} && {secret_command}"}, leaky_run)))
    text = json.dumps(export_of(tmp_path, replay.timeline(folder)))
    for secret in (TOKEN, "abcdefghijklmnop1234", "hunter2hunter2", "s3cretpw"):
        assert secret not in text
    assert "DATABASE_URL" in text
    assert "1 failed" in text


@pytest.mark.parametrize("line,hidden", [
    ("OPENAI_BASE=https://api.example.test/v1", "https://api.example.test/v1"),
    ("SESSION_SALT = 'abc 123 def'", "abc 123 def"),
    ("export DB_HOST=10.1.2.3", "10.1.2.3"),
    ("AWS_REGION=eu-west-2", "eu-west-2"),
])
def test_env_looking_assignments_lose_their_values(line, hidden):
    cleaned = replay.redacted(line)
    assert hidden not in cleaned
    assert cleaned.split("=")[0].strip().split()[-1] in cleaned


def test_redaction_keeps_ordinary_text_and_code_equals(tmp_path):
    text = "x == y and total=3 in test_add (1 failed)"
    assert replay.redacted(text) == text


def test_redaction_reuses_the_receipt_scrubber(tmp_path):
    assert TOKEN not in replay.redacted(f"token {TOKEN}")
    assert receipts.HIDDEN in replay.redacted(f"token {TOKEN}")


def test_an_export_of_one_incomplete_turn_keeps_its_disk_state(project, monkeypatch, tmp_path):
    saved = session_that_died(project, monkeypatch, died_after_the_edit)
    lost = replay.timeline(saved.path.parent)[1]
    exported = export_of(tmp_path, [lost])
    step = exported["turns"][0]["steps"][0]
    assert exported["turns"][0]["status"] == replay.INCOMPLETE
    assert step["on_disk"] == replay.MATCHES_THE_CHANGE
    assert step["exit_code"] is None


def shown(session) -> str:
    return session.terminal.err.getvalue()


def test_slash_replay_lists_turns_and_a_number_opens_one(tmp_path, project):
    folder = three_turn_folder(tmp_path)
    saved = sessions.Saved("20261210-090000-000001", folder / "20261210-090000-000001.json")
    session = session_for(project, ScriptedBrain([]), saved=saved)
    session.command("/replay")
    listed = shown(session)
    assert "1. " in listed and "now handle strings" in listed and "failed" in listed
    session.command("/replay 2")
    assert "exit code 1" in shown(session)
    assert "last good check" in shown(session).lower()


def test_slash_replay_with_a_bad_number_is_explained(tmp_path, project):
    folder = three_turn_folder(tmp_path)
    session = session_for(project, ScriptedBrain([]), saved=sessions.Saved("x", folder / "20261210-090000-000001.json"))
    session.command("/replay 9")
    assert "No turn 9" in shown(session)


def test_slash_replay_export_writes_a_redacted_file_and_says_where(tmp_path, project):
    folder = three_turn_folder(tmp_path)
    session = session_for(project, ScriptedBrain([]), saved=sessions.Saved("x", folder / "20261210-090000-000001.json"))
    target = tmp_path / "out.json"
    session.command(f"/replay export 2 {target}")
    assert json.loads(target.read_text())["turns"][0]["number"] == 2
    assert str(target) in shown(session)


def test_slash_replay_in_an_empty_project_says_there_is_nothing(project):
    session = session_for(project, ScriptedBrain([]))
    session.command("/replay")
    assert "Nothing to replay" in shown(session)


def test_replay_is_in_help_and_the_slash_menu(project):
    session = session_for(project, ScriptedBrain([]))
    assert "/replay" in session.slash_choices()


def test_nothing_is_written_under_the_home_folder(tmp_path, project, home_is_a_temporary_folder):
    folder = three_turn_folder(tmp_path)
    session = session_for(project, ScriptedBrain([]), saved=sessions.Saved("x", folder / "20261210-090000-000001.json"))
    session.command("/replay")
    session.command("/replay 2")
    assert list(home_is_a_temporary_folder.iterdir()) == []
    assert not (tmp_path / "state").exists()


def test_slash_replay_export_says_so_when_the_file_cannot_be_written(tmp_path, project):
    folder = three_turn_folder(tmp_path)
    session = session_for(project, ScriptedBrain([]), saved=sessions.Saved("x", folder / "20261210-090000-000001.json"))
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder")
    session.command(f"/replay export 1 {blocker / 'out.json'}")
    assert "Couldn't write the replay file" in shown(session)


CLEARING_COMMANDS = ["/clear", "/compact", "/rewind 1"]


def work_then_command_then_hello(project, command):
    (project / "calc.py").write_text(ORIGINAL)
    run = ("run_command", {"command": "echo built"})
    brain = ScriptedBrain([[READ_CALC, EDIT, run], "Fixed.", "Hi."])
    session = session_for(project, brain)
    assert session.ask("fix calc")
    session.command(command)
    assert session.ask("say hello")
    return session


@pytest.mark.parametrize("command", CLEARING_COMMANDS)
def test_finished_work_before_a_clear_compact_or_rewind_is_history_not_a_crash(project, command):
    session = work_then_command_then_hello(project, command)
    turns = replay.timeline(session.saved.path.parent, root=project)
    assert [turn.status for turn in turns] == [replay.PASSED, replay.PASSED]
    assert [turn.number for turn in turns] == [1, 2]
    assert turns[0].request == replay.REQUEST_CLEARED
    assert turns[0].saved is True
    assert turns[1].request == "say hello"
    assert replay.REQUEST_NOT_SAVED not in [turn.request for turn in turns]
    assert "never saved" not in "\n".join(replay.detail_lines(turns[0]))


def test_work_lost_after_a_clear_is_still_an_unsaved_turn_after_the_saved_one(project, monkeypatch):
    (project / "calc.py").write_text(ORIGINAL)
    session = session_for(project, ScriptedBrain([[READ_CALC, EDIT], "Fixed.", [READ_CALC, EDIT]]))
    assert session.ask("fix calc")
    session.command("/clear")
    (project / "calc.py").write_text(ORIGINAL)
    died_after_the_edit(monkeypatch)
    with pytest.raises(ProcessDied):
        session.ask("again")
    monkeypatch.undo()
    turns = replay.timeline(session.saved.path.parent, root=project)
    assert [turn.request for turn in turns] == ["fix calc", replay.REQUEST_NOT_SAVED]
    assert [turn.status for turn in turns] == [replay.PASSED, replay.INCOMPLETE]


def test_a_compaction_in_the_middle_of_a_turn_keeps_the_steps_after_it(project):
    brain = ScriptedBrain([[READ_CALC], "Read."])
    (project / "calc.py").write_text(ORIGINAL)
    session = session_for(project, brain)
    assert session.ask("look")
    session.mark_history_boundary()
    carry = "Carry on with the work from there: the conversation got too long, so this is where it stands."
    session.messages[:] = [session.messages[0], {"role": "user", "content": carry}]
    session.messages += exchange(7, "run_command", {"command": "echo late"}, "late\n[exit code 0]")
    session.messages.append({"role": "assistant", "content": "Done."})
    session.remember()
    turns = replay.timeline(session.saved.path.parent, root=project)
    assert [step.target for turn in turns for step in turn.steps] == ["echo late"]


def test_results_are_paired_with_calls_by_position_when_ids_are_missing(tmp_path):
    folder = tmp_path / "sessions" / "key"
    messages = [{"role": "user", "content": "check"},
                {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "", "type": "function", "function": {"name": "run_command",
                                                                "arguments": json.dumps({"command": TEST_COMMAND})}},
                    {"id": "", "type": "function", "function": {"name": "run_command",
                                                                "arguments": json.dumps({"command": "ls"})}}]},
                {"role": "tool", "tool_call_id": "", "content": FAILING_RUN},
                {"role": "tool", "tool_call_id": "", "content": "a.py\n[exit code 0]"},
                {"role": "assistant", "content": "Done."}]
    write_session(folder, "20261210-090000-000001", messages)
    turn = replay.timeline(folder)[0]
    assert turn.status == replay.FAILED
    assert [step.exit_code for step in turn.steps] == [1, 0]


def test_a_pruned_passing_result_is_not_counted_as_a_failure(tmp_path):
    from arty_cli import prune
    folder = tmp_path / "sessions" / "key"
    stub = prune.stub_for("run_command", {"command": TEST_COMMAND}, PASSING_RUN)
    write_session(folder, "20261210-090000-000001", stored_turn("run tests", ("run_command", {"command": TEST_COMMAND},
                                                                              stub)))
    turn = replay.timeline(folder)[0]
    assert turn.status == replay.PASSED
    assert turn.steps[0].exit_code == 0
    assert "hidden" in turn.steps[0].outcome.lower()


def test_a_pruned_failing_result_is_still_a_failure(tmp_path):
    from arty_cli import prune
    folder = tmp_path / "sessions" / "key"
    stub = prune.stub_for("run_command", {"command": "make build"}, "boom\n[exit code 2]")
    write_session(folder, "20261210-090000-000001", stored_turn("build", ("run_command", {"command": "make build"}, stub)))
    assert replay.timeline(folder)[0].status == replay.FAILED


def test_an_edit_is_joined_to_its_own_journal_entry_by_the_whole_path(tmp_path):
    folder = tmp_path / "sessions" / "key"
    root = tmp_path / "proj"
    other = root / "data.py"
    failed_edit = ("edit_file", {"path": "a.py", "old_text": "x", "new_text": "y"}, "Error: the old text was not found in a.py")
    good_edit = ("edit_file", {"path": "data.py", "old_text": "x", "new_text": "y"}, "Edited data.py")
    write_session(folder, "20261210-090000-000001", stored_turn("edit both", failed_edit, good_edit),
                  edit_records("e1", other, "x", "y"))
    turn = replay.timeline(folder, root=root)[0]
    assert [step.state for step in turn.steps] == [replay.STEP_FAILED, replay.FINISHED]
    assert "not found" in turn.steps[0].outcome
    assert turn.steps[0].path == "a.py"
    assert turn.steps[1].path == "data.py"
    assert turn.changed_paths() == ("data.py",)


def test_a_dot_file_does_not_match_any_path_ending_in_its_name(tmp_path):
    folder = tmp_path / "sessions" / "key"
    root = tmp_path / "proj"
    edit = ("edit_file", {"path": ".env", "old_text": "x", "new_text": "y"}, "Error: no such file")
    write_session(folder, "20261210-090000-000001", stored_turn("edit env", edit), edit_records("e1", root / "venv", "x", "y"))
    turns = replay.timeline(folder, root=root)
    assert turns[0].steps[0].state == replay.STEP_FAILED
    assert turns[0].changed_paths() == ()


def test_matching_stays_fast_with_thousands_of_turns_and_unmatched_entries(tmp_path):
    import time
    folder = tmp_path / "sessions" / "key"
    count = 3000
    messages = []
    for number in range(count):
        messages += stored_turn(f"request {number}", ("run_command", {"command": f"echo {number}"}, "x\n[exit code 0]"))
    records = [{"id": f"u{number}", "step": receipts.STARTED, "tool": "run_command", "target": f"never matched {number}"}
               for number in range(count)]
    write_session(folder, "20261210-090000-000001", messages, records)
    started = time.monotonic()
    turns = replay.timeline(folder, root=tmp_path)
    assert time.monotonic() - started < 6
    assert len(turns) <= replay.MAX_TURNS


def test_a_very_long_history_is_read_in_bounded_time(tmp_path):
    import time
    folder = tmp_path / "sessions" / "key"
    count = replay.MAX_JOURNAL_ENTRIES * 3
    messages = []
    for number in range(count):
        messages += stored_turn(f"request {number}", ("run_command", {"command": f"echo {number}"}, "x\n[exit code 0]"))
    records = [{"id": f"u{number}", "step": receipts.STARTED, "tool": "run_command", "target": f"never matched {number}"}
               for number in range(count)]
    write_session(folder, "20261210-090000-000001", messages, records)
    started = time.monotonic()
    turns = replay.timeline(folder, root=tmp_path)
    assert time.monotonic() - started < 8
    assert len(turns) == replay.MAX_TURNS
    assert len(turns[-1].steps) <= replay.MAX_STEPS_PER_TURN


def test_only_the_newest_turns_are_kept(tmp_path):
    folder = tmp_path / "sessions" / "key"
    messages = []
    for number in range(replay.MAX_TURNS + 25):
        messages += stored_turn(f"request {number}", ("run_command", {"command": "echo hi"}, "hi\n[exit code 0]"))
    write_session(folder, "20261210-090000-000001", messages)
    turns = replay.timeline(folder)
    assert len(turns) == replay.MAX_TURNS
    assert turns[-1].request == f"request {replay.MAX_TURNS + 24}"


MALFORMED_MESSAGES = [
    [{"role": "user", "content": [{"text": None}]}],
    [{"role": "user", "content": 5}],
    [{"role": "user", "content": "go"}, {"role": "assistant", "tool_calls": {"id": "x"}}],
    [{"role": "user", "content": "go"}, {"role": "assistant", "tool_calls": ["x", 5]}],
    [{"role": "user", "content": "go"}, {"role": "assistant", "tool_calls": [{"id": "c", "function": "run"}]}],
    [{"role": "user", "content": "go"}, {"role": "assistant", "tool_calls": [call(1, "run_command", {"command": ["ls"]})]},
     {"role": "tool", "tool_call_id": "c1", "content": None}],
    ["just a string", None, 5],
]


@pytest.mark.parametrize("messages", MALFORMED_MESSAGES)
def test_malformed_session_content_never_crashes_the_timeline(tmp_path, messages):
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-090000-000001", messages)
    write_session(folder, "20261210-100000-000001", stored_turn("fine", ("read_file", {"path": "x"}, "x")))
    turns = replay.timeline(folder)
    assert "fine" in [turn.request for turn in turns]


def test_a_malformed_journal_entry_never_crashes_the_timeline(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_journal(folder, "20261210-090000-000001", [
        {"id": "a", "step": receipts.STARTED, "tool": "edit_file", "target": {"x": 1}, "path": 5, "after": 3},
        {"id": "a", "step": receipts.COMPLETED, "summary": 7},
        {"id": "b", "step": receipts.STARTED, "tool": 9, "target": None}])
    assert len(replay.timeline(folder)) == 1


def test_a_session_that_cannot_be_read_is_skipped_with_a_message(tmp_path, monkeypatch):
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-090000-000001", stored_turn("good", ("read_file", {"path": "x"}, "x")))
    write_session(folder, "20261210-100000-000001", stored_turn("bad", ("read_file", {"path": "x"}, "x")))
    real = replay.raw_turns_from

    def explode_on_bad(messages, leads):
        if any("bad" == message.get("content") for message in messages if isinstance(message, dict)):
            raise ValueError("synthetic")
        return real(messages, leads)

    monkeypatch.setattr(replay, "raw_turns_from", explode_on_bad)
    problems = []
    turns = replay.timeline(folder, problems=problems)
    assert [turn.request for turn in turns] == ["good"]
    assert len(problems) == 1 and "20261210-100000-000001" in problems[0]


def test_a_new_file_whose_name_was_hidden_cannot_be_checked_on_disk(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_journal(folder, "20261210-090000-000001", [
        {"id": "r1", "step": receipts.STARTED, "tool": "write_file", "target": '"sk-[hidden].txt"',
         "path": str(tmp_path / "[hidden].txt"), "path_hidden": True, "before": None, "after": tools.digest_of("x\n"),
         "lines": 1}])
    step = replay.timeline(folder)[0].steps[0]
    assert step.on_disk == replay.NOT_CHECKABLE
    assert "as before" not in "\n".join(replay.detail_lines(replay.timeline(folder)[0]))


def test_a_read_only_command_that_exits_non_zero_does_not_fail_the_turn(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-090000-000001", stored_turn(
        "is there a TODO left?", ("run_command", {"command": "grep -rn TODO src"}, "[exit code 1]"), answer="No TODOs."))
    turn = replay.timeline(folder)[0]
    assert turn.status == replay.PASSED
    assert "Steps that went wrong" not in "\n".join(replay.detail_lines(turn))


LEAKS = {
    "openssh_key": "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW\n"
                   "QyNTUxOQAAACBq+W0d/Kx3vQ9mZpT4hL2sYc8NnR1bG5f/aB3cD4eF5gAAAJgx2Y3k\n-----END OPENSSH PRIVATE KEY-----",
    "cut_key": "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAv1+2Zq9/Xw2LmN4pR7sT1vY6uAbCd+EfGh12345/kLmNoPqR",
    "pgp": "-----BEGIN PGP PRIVATE KEY BLOCK-----\nlQOYBGN1c2UBCADPq2b+kL9/x7yW2zT0pR4sV6uE8aC1dF3gH5jK7lM9nB0vX2z\n-----END PGP PRIVATE KEY BLOCK-----",
    "mid_line_assignment": "cd app && SESSION_SALT=Zq9Xw2LmN4pR7 npm start",
    "env_prefix": "env HMAC_SALT=Zq9Xw2LmN4pR7 ./run",
    "docker_env": "docker run -e DB_URL_X=Zq9Xw2LmN4pR7 img",
    "two_letter_name": "PW=Zq9Xw2LmN4pR7",
    "netrc": "machine api.example.test login drew password Zq9Xw2LmN4pR7",
    "html_password": "<input name=password value=Zq9Xw2LmN4pR7>",
    "html_value_first": "<input value='Zq9Xw2LmN4pR7' type=password name=\"password\">",
    "oauth_code": "https://x.test/cb?code=Zq9Xw2LmN4pR7&state=1",
    "url_token_userinfo": "https://Zq9Xw2LmN4pR7sT1vY6u@github.com/o/r.git",
    "after_the_clip": "x" * 4100 + " OPENAI_API_KEY=sk-Zq9Xw2LmN4pR7",
}


@pytest.mark.parametrize("name", sorted(LEAKS))
def test_redaction_hides_what_the_review_found_leaking(name):
    cleaned = replay.redacted(LEAKS[name])
    for fragment in ("Zq9Xw2LmN4pR7", "b3BlbnNzaC1rZXk", "QyNTUxOQAAACBq", "MIIEowIBAAKCAQEAv1", "lQOYBGN1c2UBCADPq2b",
                     "kL9/x7yW2zT0"):
        assert fragment not in cleaned


def test_redaction_keeps_the_words_around_a_hidden_value():
    cleaned = replay.redacted("cd app && SESSION_SALT=Zq9Xw2LmN4pR7 npm start")
    assert cleaned.startswith("cd app && SESSION_SALT=") and cleaned.endswith("npm start")
    assert "https://x.test/cb?" in replay.redacted("https://x.test/cb?code=Zq9Xw2LmN4pR7&state=1")


def chat(project, tmp_path, name="20261210-090000-000001"):
    folder = three_turn_folder(tmp_path)
    return session_for(project, ScriptedBrain([]), saved=sessions.Saved("x", folder / f"{name}.json"))


def test_a_relative_export_name_lands_in_the_project_not_the_working_folder(tmp_path, project, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    session = chat(project, tmp_path)
    session.command("/replay export 1 out.json")
    assert (project / "out.json").exists()
    assert not (elsewhere / "out.json").exists()


def test_an_export_never_overwrites_a_file_unless_told_to(tmp_path, project):
    (project / "README.md").write_text("keep me\n")
    session = chat(project, tmp_path)
    session.command("/replay export 1 README.md")
    assert (project / "README.md").read_text() == "keep me\n"
    assert "overwrite" in shown(session)
    session.command("/replay export 1 README.md overwrite")
    assert json.loads((project / "README.md").read_text())["format"] == replay.EXPORT_FORMAT


def test_folders_an_export_creates_are_private(tmp_path, project):
    session = chat(project, tmp_path)
    session.command("/replay export 1 made/by/export/out.json")
    for folder in ("made", "made/by", "made/by/export"):
        assert stat.S_IMODE((project / folder).stat().st_mode) == 0o700
    assert "made" in shown(session)


def test_the_default_export_goes_to_the_state_folder_outside_the_project(tmp_path, project):
    from arty_cli import settings
    session = chat(project, tmp_path)
    session.command("/replay export")
    assert list(project.glob("arty-replay-*")) == []
    written = list((settings.state_dir() / "replays").glob("arty-replay-*.json"))
    assert len(written) == 1
    assert stat.S_IMODE(written[0].parent.stat().st_mode) == 0o700
    assert str(written[0]) in shown(session)


def test_an_export_names_paths_relative_to_the_project_and_hides_the_home_folder(tmp_path, project, home_is_a_temporary_folder):
    calc = project / "calc.py"
    inside_home = home_is_a_temporary_folder / "notes.txt"
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-090000-000001", stored_turn("edit", ("edit_file", {"path": "calc.py"}, "Edited"),
                                                                ("edit_file", {"path": str(inside_home)}, "Edited")),
                  edit_records("a", calc, ORIGINAL, FIXED) + edit_records("b", inside_home, "x", "y"))
    exported = export_of(tmp_path, replay.timeline(folder, root=project))
    text = json.dumps(exported)
    assert str(project) not in text and str(home_is_a_temporary_folder) not in text
    assert exported["turns"][0]["changed_files"] == ["calc.py", "~/notes.txt"]


RUN_TOUCH = ("run_command", {"command": "touch built.txt"})
EDIT_BACK = ("edit_file", {"path": "calc.py", "old_text": "a + b", "new_text": "a - b"})
BOUNDARY_COMMANDS = ["/clear", "/compact", "/rewind 1"]


def history_and_saved(turns):
    return [(turn.request, turn.saved) for turn in turns]


@pytest.mark.parametrize("between", BOUNDARY_COMMANDS)
def test_the_same_command_before_and_after_a_boundary_is_not_a_phantom_crash(project, between):
    session = session_for(project, ScriptedBrain([[RUN_TOUCH], "Built.", [RUN_TOUCH], "Built again."]))
    session.ask("build it")
    session.command(between)
    session.ask("build it again")
    turns = replay.timeline(session.saved.path.parent, root=project)
    assert replay.REQUEST_NOT_SAVED not in [turn.request for turn in turns]
    assert [turn.status for turn in turns] == [replay.PASSED, replay.PASSED]
    assert turns[-1].request == "build it again"


@pytest.mark.parametrize("between", ["/clear", "/compact"])
def test_the_same_file_edited_before_and_after_a_boundary_keeps_both_turns(project, between):
    (project / "calc.py").write_text(ORIGINAL)
    session = session_for(project, ScriptedBrain([[READ_CALC, EDIT], "Fixed.", [READ_CALC, EDIT_BACK], "Back."]))
    session.ask("fix add")
    session.command(between)
    session.ask("put it back")
    turns = replay.timeline(session.saved.path.parent, root=project)
    assert replay.REQUEST_NOT_SAVED not in [turn.request for turn in turns]
    assert [turn.status for turn in turns] == [replay.PASSED, replay.PASSED]
    assert len(turns) == 2


def test_a_clear_followed_straight_away_by_replay_shows_the_work_once(project):
    session = session_for(project, ScriptedBrain([[RUN_TOUCH], "Built."]))
    session.ask("build it")
    session.command("/clear")
    turns = replay.timeline(session.saved.path.parent, root=project)
    assert len(turns) == 1
    assert turns[0].status == replay.PASSED


def test_a_rewind_keeps_the_turns_before_it_and_lets_the_new_one_repeat_the_command(project):
    brain = ScriptedBrain([[RUN_TOUCH], "One.", [RUN_TOUCH], "Two.", [RUN_TOUCH], "Three."])
    session = session_for(project, brain)
    session.ask("first")
    session.ask("second")
    session.command("/rewind 2")
    session.ask("third")
    turns = replay.timeline(session.saved.path.parent, root=project)
    assert replay.REQUEST_NOT_SAVED not in [turn.request for turn in turns]
    assert [turn.request for turn in turns if turn.saved and turn.request in ("first", "third")] == ["first", "third"]


def test_a_journal_with_no_boundary_records_shows_old_work_as_history_not_a_crash(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-090000-000001", stored_turn("newer", ("run_command", {"command": "make b"},
                                                                         "ok\n[exit code 0]")),
                  [{"id": "a", "step": receipts.STARTED, "tool": "run_command", "target": "make a"},
                   {"id": "a", "step": receipts.COMPLETED, "summary": "ok"},
                   {"id": "b", "step": receipts.STARTED, "tool": "run_command", "target": "make b"},
                   {"id": "b", "step": receipts.COMPLETED, "summary": "ok"}])
    turns = replay.timeline(folder)
    assert [turn.request for turn in turns] == [replay.REQUEST_CLEARED, "newer"]
    assert all(turn.saved for turn in turns)


def test_a_journal_with_no_boundary_records_still_flags_a_lost_repeat_of_the_last_command(tmp_path):
    folder = tmp_path / "sessions" / "key"
    write_session(folder, "20261210-090000-000001", stored_turn("saved", ("run_command", {"command": "make b"},
                                                                         "ok\n[exit code 0]")),
                  [{"id": "b", "step": receipts.STARTED, "tool": "run_command", "target": "make b"},
                   {"id": "b", "step": receipts.COMPLETED, "summary": "ok"},
                   {"id": "c", "step": receipts.STARTED, "tool": "run_command", "target": "make b"}])
    turns = replay.timeline(folder)
    assert [turn.request for turn in turns] == ["saved", replay.REQUEST_NOT_SAVED]
    assert turns[1].status == replay.INCOMPLETE


def stub_and_journal(tmp_path, result, journal_end):
    from arty_cli import prune
    folder = tmp_path / "sessions" / "key"
    command = TEST_COMMAND
    stub = prune.stub_for("run_command", {"command": command}, result)
    write_session(folder, "20261210-090000-000001", stored_turn("run tests", ("run_command", {"command": command}, stub)),
                  [{"id": "a", "step": receipts.STARTED, "tool": "run_command", "target": command},
                   {"id": "a", "step": journal_end, "summary": "x"}])
    return replay.timeline(folder)[0]


def test_a_pruned_failing_command_with_a_journal_entry_is_still_failed(tmp_path):
    turn = stub_and_journal(tmp_path, FAILING_RUN, receipts.COMPLETED)
    assert turn.status == replay.FAILED
    assert turn.steps[0].exit_code == 1


def test_a_pruned_passing_command_with_a_journal_entry_is_passed(tmp_path):
    turn = stub_and_journal(tmp_path, PASSING_RUN, receipts.COMPLETED)
    assert turn.status == replay.PASSED


def test_the_last_exit_code_in_a_stub_is_the_one_used(tmp_path):
    from arty_cli import prune
    folder = tmp_path / "sessions" / "key"
    command = "echo 'exit code 0' && make build"
    stub = prune.stub_for("run_command", {"command": command}, "boom\n[exit code 2]")
    write_session(folder, "20261210-090000-000001", stored_turn("build", ("run_command", {"command": command}, stub)))
    step = replay.timeline(folder)[0].steps[0]
    assert step.exit_code == 2 and step.state == replay.STEP_FAILED


MORE_LEAKS = {
    "key_body_without_begin": "\n".join(["QyNTUxOQAAACBq+W0d/Kx3vQ9mZpT4hL2sYc8NnR1bG5f/aB3cD4eF5gAAAJgx2Y3k"] * 3)
                              + "\n-----END OPENSSH PRIVATE KEY-----",
    "putty_key": "PuTTY-User-Key-File-3: ssh-ed25519\nPrivate-Lines: 1\nQyNTUxOQAAACBq+W0d/Kx3vQ9mZpT4hL2sYc8NnR1bG5f\nPrivate-MAC: ab",
    "env_flag_equals": "docker run --env=SESSION_SALT=Zq9Xw2LmN4pR7sT1 img",
    "env_flag_glued": "docker run -eSESSION_SALT=Zq9Xw2LmN4pR7sT1 img",
    "env_flag_lowercase": "docker run -e session_salt=Zq9Xw2LmN4pR7sT1 img",
    "lowercase_mid_line": "cd app && session_salt=Zq9Xw2LmN4pR7sT1 npm start",
    "html_type_password_only": '<input type="password" value="Zq9Xw2LmN4pR7sT1">',
    "html_escaped_quotes": '<input name=\\"password\\" value=\\"Zq9Xw2LmN4pR7sT1\\">',
    "netrc_default": "default login drew password Zq9Xw2LmN4pR7sT1",
    "netrc_account": "machine h account a password Zq9Xw2LmN4pR7sT1",
    "json_salt_key": '{"SESSION_SALT": "Zq9Xw2LmN4pR7sT1"}',
    "yaml_salt_key": "session_salt: Zq9Xw2LmN4pR7sT1",
    "env_flag_space": "docker run --env SESSION_SALT=Zq9Xw2LmN4pR7sT1 img",
    "podman_flag": "podman run -e db_salt=Zq9Xw2LmN4pR7sT1 img",
    "token_user_with_digits": "https://Zq9Xw2LmN4pR7sT1vY6u@github.com/o/r.git",
    "user_and_password": "https://drewcodes:Zq9Xw2LmN4@github.com/o/r.git",
    "known_prefix_user": "git clone https://ghp_Zq9Xw2LmN4pR7sT1vY6u@github.com/o/r.git",
}


@pytest.mark.parametrize("name", sorted(MORE_LEAKS))
def test_redaction_hides_the_shapes_the_recheck_found_leaking(name):
    cleaned = replay.redacted(MORE_LEAKS[name])
    assert "Zq9Xw2LmN4" not in cleaned
    assert "QyNTUxOQAAACBq" not in cleaned


def test_redaction_stays_fast_on_hostile_text():
    import time
    samples = ["<input " * 600, ("-----BEGIN " + "A" * 60 + "\n") * 20_000, "a" * 2_000_000, "machine " * 5000,
               "NAME" * 200_000, "salt " * 100_000, "-----BEGIN RSA PRIVATE KEY-----\n" + "x" * 3_000_000]
    started = time.monotonic()
    for sample in samples:
        replay.redacted(sample)
    assert time.monotonic() - started < 8


def test_a_command_that_is_not_text_is_refused_before_anything_runs(project):
    seen = []
    session = session_for(project, ScriptedBrain([[("run_command", {"command": ["touch", "a.txt"]})], "Done."]),
                          mode="default")
    session.terminal.ask = lambda *given, **options: seen.append(given) or "yes"
    session.gate.ask = session.terminal.ask
    assert session.ask("make a file")
    results = [message["content"] for message in session.messages if message.get("role") == "tool"]
    assert "Error: command must be text" in results[0]
    assert not (project / "a.txt").exists()
    assert seen == []


def test_an_edit_through_a_symlinked_file_is_matched_to_its_journal_entry(project):
    real = project / "real"
    real.mkdir()
    (real / "calc.py").write_text(ORIGINAL)
    (project / "calc.py").symlink_to(real / "calc.py")
    session = session_for(project, ScriptedBrain([[READ_CALC, EDIT], "Fixed."]))
    session.ask("fix add")
    turns = replay.timeline(session.saved.path.parent, root=project)
    assert [turn.request for turn in turns] == ["fix add"]
    assert turns[0].changed_paths() == ()


def test_an_edit_through_a_symlinked_project_root_and_folder_is_matched(project, tmp_path):
    (project / "pkg").mkdir()
    (project / "pkg" / "calc.py").write_text(ORIGINAL)
    (project / "src").symlink_to(project / "pkg")
    link = tmp_path / "linkroot"
    link.symlink_to(project)
    edit = ("edit_file", {"path": "src/calc.py", "old_text": "a - b", "new_text": "a + b"})
    read = ("read_file", {"path": "src/calc.py"})
    session = session_for(link, ScriptedBrain([[read, edit], "Fixed."]))
    session.ask("fix add")
    turns = replay.timeline(session.saved.path.parent, root=link)
    assert [turn.request for turn in turns] == ["fix add"]


def test_a_large_history_says_it_is_being_read(tmp_path, project, monkeypatch):
    session = chat(project, tmp_path)
    monkeypatch.setattr(replay, "LARGE_HISTORY_BYTES", 10)
    session.command("/replay")
    assert "Reading" in shown(session)


def test_a_small_history_gives_no_reading_note(tmp_path, project):
    session = chat(project, tmp_path)
    session.command("/replay")
    assert "Reading" not in shown(session)


def test_a_dangling_symlink_folder_is_not_reported_as_an_existing_file(tmp_path, project):
    session = chat(project, tmp_path)
    (project / "dlinkdir").symlink_to(tmp_path / "gone")
    session.command("/replay export 1 dlinkdir/x.json")
    last = shown(session).strip().splitlines()[-1]
    assert "overwrite" not in last
    assert "Couldn't write the replay file" in last


def test_spaces_in_an_export_file_name_are_kept(tmp_path, project):
    session = chat(project, tmp_path)
    session.command("/replay export 1 my  two  spaces.json")
    assert (project / "my  two  spaces.json").exists()


def test_a_file_name_that_ends_in_the_word_overwrite_needs_the_flag_after_it(tmp_path, project):
    session = chat(project, tmp_path)
    session.command("/replay export 1 out.json")
    session.command("/replay export 1 out.json")
    assert "overwrite" in shown(session).splitlines()[-1]
    session.command("/replay export 1 out.json overwrite")
    assert "Wrote 1 turn" in shown(session).splitlines()[-1]


def test_the_readme_lists_replay_once():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert readme.count("| `/replay` |") == 1


READABLE = ["drewcodes@ and postgres@ stay: git clone https://drewcodes@github.com/o/r.git",
            "psql postgresql://postgres@db.example.test/app",
            "assert X == 3 and Y = 4",
            "grep -e level=1 file && sed -e s/a=b/c/ f",
            "basalt_count=7 and saltine=1 and halt=3",
            "-----BEGIN CERTIFICATE-----\nQyNTUxOQAAACBq+W0d/Kx3vQ9mZpT4hL2sYc8N\n-----END CERTIFICATE-----",
            "see the log above\nsome earlier test output\n-----END OPENSSH PRIVATE KEY-----"]


@pytest.mark.parametrize("text", READABLE)
def test_redaction_leaves_ordinary_text_readable(text):
    cleaned = replay.redacted(text)
    for kept in ("drewcodes@", "postgres@", "X == 3", "grep -e level=1", "sed -e s/a=b/c/", "basalt_count=7",
                 "saltine=1", "halt=3", "-----BEGIN CERTIFICATE-----", "some earlier test output", "see the log above"):
        if kept in text:
            assert kept in cleaned


def test_a_lone_key_end_hides_only_the_key_lines_above_it():
    body = "QyNTUxOQAAACBq+W0d/Kx3vQ9mZpT4hL2sYc8NnR1bG5f/aB3cD4eF5g"
    cleaned = replay.redacted(f"3 tests ran\nkept line\n{body}\n{body}\n-----END RSA PRIVATE KEY-----\nafter")
    assert "QyNTUxOQAAACBq" not in cleaned
    assert "3 tests ran" in cleaned and "kept line" in cleaned and cleaned.endswith("after")


def test_a_command_flag_for_env_is_only_hidden_for_tools_that_take_env_values():
    assert "Zq9Xw2LmN4" not in replay.redacted("docker run --env SESSION_SALT=Zq9Xw2LmN4pR7 img")
    assert "Zq9Xw2LmN4" in replay.redacted("grep -e session=Zq9Xw2LmN4pR7 file")


def test_a_key_name_needs_the_secret_word_as_a_whole_segment():
    assert "Zq9Xw2LmN4" not in replay.redacted("db_salt=Zq9Xw2LmN4pR7")
    assert "Zq9Xw2LmN4" not in replay.redacted("hmac: Zq9Xw2LmN4pR7")
    assert "Zq9Xw2LmN4" not in replay.redacted('{"signing-key": "Zq9Xw2LmN4pR7"}')
    assert "basalt_count=Zq9Xw2LmN4" in replay.redacted("basalt_count=Zq9Xw2LmN4")


def test_key_name_matching_stays_fast_on_long_segment_chains():
    import time
    started = time.monotonic()
    replay.redacted("a_" * 200_000 + "x=1")
    replay.redacted("-".join(["segment"] * 100_000) + ": value")
    assert time.monotonic() - started < 6


def attached_seqs(session):
    folder = session.saved.path.parent
    messages, reflected = replay.read_saved(session.saved.path)
    raw = replay.raw_turns_from(messages, ())
    entries, boundaries = replay.journal_events(
        receipts.Journal(folder / f"{session.saved.path.stem}{receipts.RECEIPT_SUFFIX}").records())
    replay.attach_journal(raw, entries, (), boundaries, replay.modified_time(session.saved.path), reflected)
    return [(turn.request, [None if step.journal is None else step.journal["seq"] for step in turn.steps]) for turn in raw]


def test_two_rewinds_do_not_hand_a_rewound_runs_journal_to_a_later_turn(project):
    brain = ScriptedBrain([[RUN_TOUCH], "A.", [RUN_TOUCH], "B.", [RUN_TOUCH], "C.", [RUN_TOUCH], "D."])
    session = session_for(project, brain)
    session.ask("A")
    session.ask("B")
    session.command("/rewind 2")
    session.ask("C")
    session.ask("D")
    session.command("/rewind 3")
    assert attached_seqs(session) == [("A", [0]), ("C", [2])]


def test_a_rewind_then_an_unsaved_clear_keeps_the_journal_on_the_right_steps(project):
    brain = ScriptedBrain([[RUN_TOUCH], "A.", [RUN_TOUCH], "B.", [RUN_TOUCH], "C."])
    session = session_for(project, brain)
    session.ask("A")
    session.ask("B")
    session.command("/rewind 2")
    session.ask("C")
    session.command("/clear")
    assert attached_seqs(session) == [("A", [0]), ("C", [2])]


def test_two_clears_in_a_row_before_any_save_show_the_work_once(project):
    session = session_for(project, ScriptedBrain([[RUN_TOUCH], "Built."]))
    session.ask("build it")
    session.command("/clear")
    session.command("/clear")
    turns = replay.timeline(session.saved.path.parent, root=project)
    assert len(turns) == 1


def test_a_clear_then_a_crash_then_resume_keeps_each_journal_on_its_own_step(project):
    session = session_for(project, ScriptedBrain([[RUN_TOUCH], "Built."]))
    session.ask("build it")
    session.command("/clear")
    loaded = sessions.Store(project.parent / "sessions").load(project, session.saved.id)
    resumed = session_for(project, ScriptedBrain([[RUN_TOUCH], "Built again."]), saved=loaded)
    resumed.ask("build it again")
    assert attached_seqs(resumed) == [("build it", [0]), ("build it again", [1])]
    turns = replay.timeline(resumed.saved.path.parent, root=project)
    assert replay.REQUEST_NOT_SAVED not in [turn.request for turn in turns]


def test_a_save_counts_the_boundaries_it_reflects(project):
    session = session_for(project, ScriptedBrain([[RUN_TOUCH], "Built.", "Hi."]))
    session.ask("build it")
    assert replay.read_saved(session.saved.path)[1] == 0
    session.command("/compact")
    assert replay.read_saved(session.saved.path)[1] == 1
    session.command("/clear")
    assert replay.read_saved(session.saved.path)[1] == 1
    session.ask("hi")
    assert replay.read_saved(session.saved.path)[1] == 2


def test_a_save_on_a_coarse_clock_after_a_clear_is_not_read_as_unsaved(tmp_path):
    folder = tmp_path / "sessions" / "key"
    boundary_time = 1_765_357_201.5
    path = write_session(folder, "20261210-090000-000001",
                         stored_turn("after", ("run_command", {"command": "make"}, "ok\n[exit code 0]")),
                         [{"id": "a", "step": receipts.STARTED, "tool": "run_command", "target": "make"},
                          {"id": "a", "step": receipts.COMPLETED, "summary": "ok"},
                          {"id": "z", "step": receipts.BOUNDARY, "kept": 0, "calls": 1, "time": boundary_time},
                          {"id": "b", "step": receipts.STARTED, "tool": "run_command", "target": "make"},
                          {"id": "b", "step": receipts.COMPLETED, "summary": "ok"}], boundaries=1)
    os.utime(path, (boundary_time - 1.5, boundary_time - 1.5))
    turns = replay.timeline(folder)
    assert replay.REQUEST_NOT_SAVED not in [turn.request for turn in turns]
    assert [turn.request for turn in turns] == [replay.REQUEST_CLEARED, "after"]


def test_a_session_file_with_no_boundary_count_falls_back_to_the_file_time(tmp_path):
    folder = tmp_path / "sessions" / "key"
    path = write_session(folder, "20261210-090000-000001",
                         stored_turn("after", ("run_command", {"command": "make"}, "ok\n[exit code 0]")),
                         [{"id": "a", "step": receipts.STARTED, "tool": "run_command", "target": "make"},
                          {"id": "a", "step": receipts.COMPLETED, "summary": "ok"},
                          {"id": "z", "step": receipts.BOUNDARY, "kept": 0, "calls": 1, "time": 1_765_357_201.5},
                          {"id": "b", "step": receipts.STARTED, "tool": "run_command", "target": "make"},
                          {"id": "b", "step": receipts.COMPLETED, "summary": "ok"}])
    os.utime(path, (1_765_357_300, 1_765_357_300))
    assert [turn.request for turn in replay.timeline(folder)] == [replay.REQUEST_CLEARED, "after"]


def test_a_restore_record_cancels_boundaries_the_saved_file_never_reflected(tmp_path):
    entries, boundaries = replay.journal_events([
        {"id": "z1", "step": receipts.BOUNDARY, "kept": 0, "calls": 1, "time": 1.0},
        {"id": "z2", "step": receipts.BOUNDARY, "kept": 0, "calls": 0, "time": 2.0},
        {"id": "r", "step": receipts.RESTORE, "to": 1}])
    assert len(boundaries) == 1


def test_a_timed_out_command_whose_output_says_exit_code_0_is_not_passed(tmp_path):
    from arty_cli import prune
    folder = tmp_path / "sessions" / "key"
    command = "echo 'exit code 0' && sleep 999"
    stub = prune.stub_for("run_command", {"command": command}, tools.timed_out_note(120, 600) + "exit code 0\n")
    write_session(folder, "20261210-090000-000001", stored_turn("wait", ("run_command", {"command": command}, stub)),
                  [{"id": "a", "step": receipts.STARTED, "tool": "run_command", "target": command},
                   {"id": "a", "step": receipts.FAILED, "summary": "x"}])
    turn = replay.timeline(folder)[0]
    assert turn.status == replay.FAILED
    assert turn.steps[0].exit_code is None


def test_a_journal_written_by_an_older_scrubber_still_matches_its_step(tmp_path, monkeypatch):
    folder = tmp_path / "sessions" / "key"
    command = "git clone https://Zq9Xw2LmN4pR7sT1vY6u@github.com/o/r.git"
    older_target = "git clone https://Zq9Xw2LmN4pR7sT1vY6u@github.com/o/r.git"
    write_session(folder, "20261210-090000-000001",
                  stored_turn("clone it", ("run_command", {"command": command}, "done\n[exit code 0]")),
                  [{"id": "a", "step": receipts.STARTED, "tool": "run_command", "target": older_target},
                   {"id": "a", "step": receipts.COMPLETED, "summary": "done"}])
    assert [turn.request for turn in replay.timeline(folder)] == ["clone it"]


def test_a_long_command_journalled_by_this_version_still_matches_its_step(tmp_path):
    folder = tmp_path / "sessions" / "key"
    command = "pytest " + " ".join(f"tests/test_mod_{number}.py" for number in range(30))
    assert len(command) > 600
    target = receipts.planned_record(None, "run_command", {"command": command})["target"]
    write_session(folder, "20261210-090000-000001",
                  stored_turn("run the tests", ("run_command", {"command": command}, PASSING_RUN)),
                  [{"id": "a", "step": receipts.STARTED, "tool": "run_command", "target": target},
                   {"id": "a", "step": receipts.COMPLETED, "summary": "2 passed"}])
    turns = replay.timeline(folder)
    assert [turn.request for turn in turns] == ["run the tests"]
    assert turns[0].saved is True
    assert turns[0].steps[0].state == replay.FINISHED


def test_an_unclipped_older_target_is_still_rescrubbed_when_the_stored_form_misses(tmp_path):
    folder = tmp_path / "sessions" / "key"
    command = "git clone https://Zq9Xw2LmN4pR7sT1vY6u@github.com/o/r.git"
    write_session(folder, "20261210-090000-000001",
                  stored_turn("clone it", ("run_command", {"command": command}, "done\n[exit code 0]")),
                  [{"id": "a", "step": receipts.STARTED, "tool": "run_command", "target": command},
                   {"id": "a", "step": receipts.COMPLETED, "summary": "done"}])
    assert [turn.request for turn in replay.timeline(folder)] == ["clone it"]


JOINED_AND_CAMEL_KEYS = ["userSalt", "hashSalt", "authPepper", "pepperValue", "webhookHmac", "hmacSha256", "dbsalt",
                         "saltValue", "_salt", "salt_", "my__salt", "DBSALT", "Db_Salt", "jwtPrivateKey", "app.hmac.key"]


@pytest.mark.parametrize("name", JOINED_AND_CAMEL_KEYS)
@pytest.mark.parametrize("joiner", [": ", "=", " = "])
def test_camel_case_and_joined_secret_key_names_are_hidden(name, joiner):
    assert "Zq9Xw2LmN4" not in replay.redacted(f"{name}{joiner}Zq9Xw2LmN4")
    assert "Zq9Xw2LmN4" not in replay.redacted(f'{{"{name}": "Zq9Xw2LmN4"}}')


@pytest.mark.parametrize("sample", ["basalt_count=Zq9Xw2LmN4", "basalt: Zq9Xw2LmN4", "asphalt_color: Zq9Xw2LmN4",
                                    "Basalt=Zq9Xw2LmN4", "result: Zq9Xw2LmN4"])
def test_names_that_only_contain_the_letters_stay_readable(sample):
    assert "Zq9Xw2LmN4" in replay.redacted(sample)


def test_key_name_matching_is_linear_on_long_chains_called_directly():
    def work(size):
        replay.KEYED_VALUE.sub(replay.hide_secret_key_value, "salt-" * size + ": value")
        replay.KEYED_VALUE.sub(replay.hide_secret_key_value, "a_" * size + "salt=value")

    assert_grows_linearly(work, 4_000)


def test_an_unsaved_clear_then_lost_work_then_resume_leaves_the_lost_run_out_of_the_rerun(project, monkeypatch):
    session = session_for(project, ScriptedBrain([[RUN_TOUCH], "Built.", [RUN_TOUCH]]))
    session.ask("build it")
    session.command("/clear")
    died_after_the_edit(monkeypatch)
    with pytest.raises(ProcessDied):
        session.ask("build again")
    monkeypatch.undo()
    loaded = sessions.Store(project.parent / "sessions").load(project, session.saved.id)
    resumed = session_for(project, ScriptedBrain([[RUN_TOUCH], "Built once more."]), saved=loaded)
    resumed.ask("build once more")
    folder = resumed.saved.path.parent
    entries, _boundaries = replay.journal_events(
        receipts.Journal(folder / f"{resumed.saved.path.stem}{receipts.RECEIPT_SUFFIX}").records())
    assert [entry.get("dropped", False) for entry in entries] == [False, True, False]
    placed = dict(attached_seqs(resumed))
    assert placed["build it"] == [0]
    assert placed["build once more"] == [2]


def test_entries_between_a_dropped_boundary_and_its_restore_are_marked_dropped():
    records = [{"id": "a", "step": receipts.STARTED, "tool": "run_command", "target": "make"},
               {"id": "z", "step": receipts.BOUNDARY, "kept": 0, "calls": 1, "time": 1.0},
               {"id": "b", "step": receipts.STARTED, "tool": "run_command", "target": "make"},
               {"id": "r", "step": receipts.RESTORE, "to": 0},
               {"id": "c", "step": receipts.STARTED, "tool": "run_command", "target": "make"}]
    entries, boundaries = replay.journal_events(records)
    assert [entry.get("dropped", False) for entry in entries] == [False, True, False]
    assert boundaries == []


@pytest.mark.parametrize("command", [
    "apptainer exec --env=MYVAR=Zq9Xw2LmN4 img", "tool -eMYVAR=Zq9Xw2LmN4", "tool --env=dbpw=Zq9Xw2LmN4",
    "systemd-run -E MYVAR=Zq9Xw2LmN4 cmd", "buildah run -e MYVAR=Zq9Xw2LmN4 c", "singularity run --env MYVAR=Zq9Xw2LmN4 img",
    "apptainer exec --env MYVAR=Zq9Xw2LmN4 img", "docker run " + "-v a:b " * 120 + "-e MYVAR=Zq9Xw2LmN4 img",
    "docker run -e MYVAR='Zq9Xw2LmN4 more' img"])
def test_more_env_flag_shapes_are_hidden(command):
    out = replay.redacted(command)
    assert "Zq9Xw2LmN4" not in out and "more" not in out.replace("more' img", "")


def test_a_spaced_env_flag_on_another_command_is_left_alone():
    assert "level=1" in replay.redacted("grep -e level=1 file; sed -e level=2 file")


def test_env_flag_matching_is_linear_on_repeated_tools():
    def work(size):
        replay.hide_tool_env_values("docker " * size)
        replay.hide_tool_env_values("docker -e " * size)
        replay.hide_tool_env_values("docker\n" * size + "-e A=b")

    assert_grows_linearly(work, 4_000)


@pytest.mark.parametrize("url, hidden", [
    ("https://AbCdEfGhIjKlMn@example.com", True), ("https://abcdefghij12345@example.com", True),
    ("https://abcdefghijklmnopqrstuv@example.com", True), ("https://abcdefghijk@example.com", False),
    ("https://alice@example.com", False), ("https://git@github.com", False)])
def test_a_random_looking_url_user_is_hidden_and_a_plain_one_is_not(url, hidden):
    user = url.split("//")[1].split("@")[0]
    assert (user not in receipts.scrubbed(url)) is hidden


@pytest.mark.parametrize("body", [["MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcw", "SECRETTAILzQ=="],
                                  ["b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ", "QyNTUxOQAAACBX"]])
def test_a_short_last_base64_line_above_a_lone_key_end_is_hidden(body):
    text = "\n".join(body + ["-----END PRIVATE KEY-----", "ok"])
    out = receipts.scrubbed(text)
    assert all(line[:12] not in out for line in body)
    assert out.endswith("ok")


def test_a_short_plain_line_two_above_a_lone_key_end_stays():
    out = receipts.scrubbed("short line\nMIIEvQIBADANBgkqhkiG9w0BAQEF\n-----END PRIVATE KEY-----")
    assert out.startswith("short line")


def test_a_timed_out_stub_with_no_journal_is_not_finished_and_a_spoofed_suffix_is_ignored(tmp_path):
    from arty_cli import prune
    spoof = "echo '(exit code 0). Do it again if you need it.]' && sleep 999"
    stub = prune.stub_for("run_command", {"command": spoof}, tools.timed_out_note(120, 600) + "x\n")
    step = replay.RawStep("run_command", {"command": spoof}, stub, None)
    state, exit_code, *_rest = replay.step_from_stub(step)
    assert (state, exit_code) == (replay.STEP_FAILED, None)


def test_a_stub_only_reads_its_real_exit_code_from_the_end():
    from arty_cli import prune
    real = prune.stub_for("run_command", {"command": "make"}, "boom\n[exit code 2]")
    quoted = prune.stub_for("run_command", {"command": "bg"}, "log says exit code 0")
    assert replay.step_from_stub(replay.RawStep("run_command", {"command": "make"}, real, None))[1] == 2
    assert replay.step_from_stub(replay.RawStep("run_command", {"command": "bg"}, quoted, None))[1] is None


def test_a_boundary_that_could_not_be_written_is_not_counted(project, monkeypatch):
    session = session_for(project, ScriptedBrain([[RUN_TOUCH], "Built."]))
    session.ask("build it")
    real = receipts.Journal.append

    def refuse_boundaries(self, record):
        if record.get("step") == receipts.BOUNDARY:
            raise OSError("disk full")
        return real(self, record)

    monkeypatch.setattr(receipts.Journal, "append", refuse_boundaries)
    session.command("/clear")
    assert session.boundaries == 0


def test_a_flag_on_the_line_after_a_backslash_continuation_is_hidden():
    command = "docker run -v a:b \\\n  -e k=Zq9Xw2LmN4 \\\r\n  --env j=Zq9Xw2LmN5 img"
    out = replay.redacted(command)
    assert "Zq9Xw2LmN4" not in out and "Zq9Xw2LmN5" not in out


def test_a_flag_after_a_real_line_break_is_not_taken_for_the_earlier_tool():
    assert "level=1" in replay.redacted("docker ps\ngrep -e level=1 file")


@pytest.mark.parametrize("command", ["docker-compose run -e k=Zq9Xw2LmN4 web", "docker-compose run --env k=Zq9Xw2LmN4 web"])
def test_the_hyphenated_compose_tool_hides_env_values(command):
    assert "Zq9Xw2LmN4" not in replay.redacted(command)


@pytest.mark.parametrize("name", ["saltvalue", "peppervalue", "dbsaltvalue", "saltkey", "pepperkey", "privatekeypath",
                                  "signingkeyid", "hmacsha256"])
def test_lowercase_joined_names_with_the_secret_word_anywhere_are_hidden(name):
    assert "Zq9Xw2LmN4" not in replay.redacted(f"{name}=Zq9Xw2LmN4")


@pytest.mark.parametrize("name", ["salted_hash", "peppered_hash", "dbSaltedValue", "saltedpassword", "pepperedvalue"])
def test_salted_and_peppered_names_can_hold_hashes_so_they_are_hidden(name):
    assert "Zq9Xw2LmN4" not in replay.redacted(f"{name}=Zq9Xw2LmN4")


@pytest.mark.parametrize("name", ["basalt", "basalt_count", "asphalt_color", "peppermint", "saltine"])
def test_ordinary_words_that_hold_the_letters_stay_readable_as_names(name):
    assert "Zq9Xw2LmN4" in replay.redacted(f"{name}=Zq9Xw2LmN4")
