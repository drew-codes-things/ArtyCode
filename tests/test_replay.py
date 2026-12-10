import json
import stat
from pathlib import Path

import pytest

from arty_cli import receipts, replay, sessions, tools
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


def write_session(folder: Path, stem: str, messages: list[dict], journal: list[dict] | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stem}.json"
    path.write_text(json.dumps({"model": "m", "messages": messages}))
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


def test_slash_replay_export_without_a_file_name_writes_into_the_project_folder(tmp_path, project):
    folder = three_turn_folder(tmp_path)
    session = session_for(project, ScriptedBrain([]), saved=sessions.Saved("x", folder / "20261210-090000-000001.json"))
    session.command("/replay export")
    written = list(project.glob("arty-replay-*.json"))
    assert len(written) == 1
    assert len(json.loads(written[0].read_text())["turns"]) == 3


def test_slash_replay_export_says_so_when_the_file_cannot_be_written(tmp_path, project):
    folder = three_turn_folder(tmp_path)
    session = session_for(project, ScriptedBrain([]), saved=sessions.Saved("x", folder / "20261210-090000-000001.json"))
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder")
    session.command(f"/replay export 1 {blocker / 'out.json'}")
    assert "Couldn't write the replay file" in shown(session)
