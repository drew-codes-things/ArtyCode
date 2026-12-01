import json
import os
import stat

import pytest

from arty_cli import receipts, sessions, tools
from tests.scripted import ScriptedBrain, project, session_for

EDIT = ("edit_file", {"path": "calc.py", "old_text": "a - b", "new_text": "a + b"})
READ_CALC = ("read_file", {"path": "calc.py"})
ORIGINAL = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TOKEN = "gh" "p_abcdefghijklmn" "opqrstuvwxyz0123" "456789"
BEARER = "Authorization: Bearer abcdefghijklmnop1234"
KEYED = "API_KEY=hunter2hunter2"


class ProcessDied(BaseException):
    pass


def die_after_side_effect(monkeypatch):
    real = tools.run

    def run(name, arguments, workspace):
        result = real(name, arguments, workspace)
        if name == "read_file":
            return result
        raise ProcessDied

    monkeypatch.setattr(tools, "run", run)


def die_before_side_effect(monkeypatch):
    real = tools.run

    def run(name, arguments, workspace):
        if name == "read_file":
            return real(name, arguments, workspace)
        raise ProcessDied

    monkeypatch.setattr(tools, "run", run)


def store_of(project):
    return sessions.Store(project.parent / "sessions")


def resumed(project, saved, brain=None):
    return session_for(project, brain or ScriptedBrain([]), saved=store_of(project).load(project, saved.id))


def session_that_died_during(project, monkeypatch, step, dies):
    (project / "calc.py").write_text(ORIGINAL)
    first = session_for(project, ScriptedBrain([[READ_CALC], "Read it."] + [[READ_CALC, step]]))
    assert first.ask("read calc.py")
    dies(monkeypatch)
    with pytest.raises(ProcessDied):
        first.ask("fix it")
    monkeypatch.undo()
    return first.saved


def model_notes(session):
    return [message["content"] for message in session.messages if receipts.MODEL_LEAD in str(message.get("content"))]


def test_an_edit_that_happened_is_found_and_the_model_is_told_it_did(project, monkeypatch):
    saved = session_that_died_during(project, monkeypatch, EDIT, die_after_side_effect)
    assert (project / "calc.py").read_text() == FIXED
    session = resumed(project, saved)
    shown = session.terminal.err.getvalue()
    assert "This change to calc.py did happen" in shown
    assert "(did happen)" in model_notes(session)[0]
    assert "never tell the user it finished" in model_notes(session)[0]


def test_an_edit_that_did_not_happen_is_found_and_left_for_the_user_to_decide(project, monkeypatch):
    saved = session_that_died_during(project, monkeypatch, EDIT, die_before_side_effect)
    assert (project / "calc.py").read_text() == ORIGINAL
    session = resumed(project, saved)
    assert "This change to calc.py did not happen" in session.terminal.err.getvalue()
    assert "(did not happen)" in model_notes(session)[0]
    assert (project / "calc.py").read_text() == ORIGINAL


def test_an_edit_whose_file_was_changed_by_someone_else_is_uncertain(project, monkeypatch):
    saved = session_that_died_during(project, monkeypatch, EDIT, die_before_side_effect)
    (project / "calc.py").write_text("something else entirely\n")
    session = resumed(project, saved)
    assert "may or may not have happened" in session.terminal.err.getvalue()
    assert "(uncertain)" in model_notes(session)[0]


def test_a_command_left_uncertain_is_never_run_again_and_the_model_must_ask(project, monkeypatch):
    command = ("run_command", {"command": "touch made.txt"})
    saved = session_that_died_during(project, monkeypatch, command, die_after_side_effect)
    assert (project / "made.txt").exists()
    brain = ScriptedBrain(["I will ask you first."])
    session = resumed(project, saved, brain)
    assert "may or may not have run" in session.terminal.err.getvalue()
    note = model_notes(session)[0]
    assert "(uncertain)" in note and "ask them first" in note
    (project / "made.txt").unlink()
    assert session.ask("carry on")
    assert not (project / "made.txt").exists()
    assert brain.log == ["answer"]


def test_a_settled_finding_is_not_reported_again(project, monkeypatch):
    saved = session_that_died_during(project, monkeypatch, EDIT, die_after_side_effect)
    resumed(project, saved)
    again = resumed(project, saved)
    assert again.terminal.err.getvalue() == ""
    assert len(model_notes(again)) == 1


def test_the_finding_is_saved_so_quitting_straight_away_does_not_lose_it(project, monkeypatch):
    saved = session_that_died_during(project, monkeypatch, EDIT, die_after_side_effect)
    resumed(project, saved)
    stored = json.loads(saved.path.read_text())
    assert any(receipts.MODEL_LEAD in str(message.get("content")) for message in stored["messages"])


def test_read_only_tools_write_no_receipts(project):
    (project / "calc.py").write_text(ORIGINAL)
    steps = [[READ_CALC, ("list_files", {"pattern": "*.py"}), ("search", {"pattern": "add"}),
              ("run_command", {"command": "ls"}), ("todo_write", {"items": [{"text": "x", "status": "done"}]})],
             "Done."]
    session = session_for(project, ScriptedBrain(steps))
    assert session.ask("look around")
    assert not session.workspace.receipts.path.exists()


def test_a_finished_change_has_a_started_and_a_completed_receipt(project):
    (project / "calc.py").write_text(ORIGINAL)
    session = session_for(project, ScriptedBrain([[READ_CALC, EDIT], "Done."]))
    assert session.ask("fix it")
    records = session.workspace.receipts.records()
    assert [record["step"] for record in records] == [receipts.STARTED, receipts.COMPLETED]
    assert records[0]["tool"] == "edit_file" and records[0]["target"] == "calc.py"
    assert records[0]["before"] == tools.digest_of(ORIGINAL) and records[0]["after"] == tools.digest_of(FIXED)
    assert records[1]["summary"].startswith("Edited calc.py")
    assert session.workspace.receipts.unfinished() == []


def test_a_failed_change_is_recorded_as_failed(project):
    (project / "calc.py").write_text(ORIGINAL)
    command = ("run_command", {"command": "exit 3"})
    session = session_for(project, ScriptedBrain([[command], "Done."]))
    assert session.ask("run it")
    steps = [record["step"] for record in session.workspace.receipts.records()]
    assert steps == [receipts.STARTED, receipts.COMPLETED]
    assert "exit code 3" in session.workspace.receipts.records()[1]["summary"]


def test_receipts_survive_a_restart_and_a_torn_last_line_is_skipped(project, monkeypatch):
    saved = session_that_died_during(project, monkeypatch, EDIT, die_after_side_effect)
    path = receipts.Journal.beside(saved).path
    with open(path, "ab") as handle:
        handle.write(b'{"id": "torn", "step": "sta')
    fresh = receipts.Journal(path)
    assert [record["tool"] for record in fresh.unfinished()] == ["edit_file"]


def test_receipts_and_summaries_hold_no_secrets(project):
    command = f"echo '{BEARER}'; echo {TOKEN}; echo {KEYED}"
    session = session_for(project, ScriptedBrain([[("run_command", {"command": command})], "Done."]))
    assert session.ask("print things")
    raw = session.workspace.receipts.path.read_text()
    for secret in (TOKEN, "abcdefghijklmnop1234", "hunter2hunter2"):
        assert secret not in raw
    assert receipts.HIDDEN in raw


def test_a_long_result_is_cut_in_the_receipt(project):
    command = ("run_command", {"command": "seq 1 5000"})
    session = session_for(project, ScriptedBrain([[command], "Done."]))
    assert session.ask("count")
    assert len(session.workspace.receipts.records()[1]["summary"]) < receipts.SUMMARY_CHARS + 60


@pytest.mark.skipif(os.name == "nt", reason="file modes")
def test_the_receipt_file_is_private(project):
    command = ("run_command", {"command": "touch made.txt"})
    session = session_for(project, ScriptedBrain([[command], "Done."]))
    assert session.ask("make it")
    assert stat.S_IMODE(session.workspace.receipts.path.stat().st_mode) == 0o600


@pytest.mark.parametrize("text, hidden", [
    ("password: swordfish1", "swordfish1"),
    ("export GITHUB_TOKEN=abc" "123def456", "abc123def456"),
    ("curl -H 'Authorization: Bearer sometokenvalue99'", "sometokenvalue99"),
    ("key s" "k-abcdefghijklmnopqrstu", "s" "k-abcdefghijklmnopqrstu"),
    ("0123456789abcdef" "0123456789abcdef" "0123", "0123456789abcdef" "0123456789abcdef" "0123"),
])
def test_scrubbed_hides_secrets(text, hidden):
    assert hidden not in receipts.scrubbed(text)


def test_scrubbed_keeps_ordinary_text():
    plain = "Edited calc.py (3 lines) and the token count went down"
    assert receipts.scrubbed(plain) == plain
