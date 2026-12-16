from pathlib import Path

import pytest

from arty_cli import agent, permissions, rules, settings, tools, turn_revert
from tests import scripted
from tests.portable import python_call
from tests.scripted import project
from tests.test_checks import Screen, ScriptedBrain as ChecksBrain, call, ruled_workspace

assert project

PASSING = "print('=== 3 passed ===')\n"
FAILING = "print('=== 2 failed, 3 passed ===')\nraise SystemExit(1)\n"
TEST_COMMAND = python_call("-m", "pytest")
RUN_TESTS = [("run_command", {"command": TEST_COMMAND})]
READ_TESTS = [("read_file", {"path": "pytest.py"})]
BREAK_TESTS = [("write_file", {"path": "pytest.py", "content": FAILING, "overwrite": True})]


def session_with(project, steps, mode=permissions.ALLOW_ALL, answer="y"):
    (project / "pytest.py").write_text(PASSING)
    session = scripted.session_for(project, scripted.ScriptedBrain(steps), mode=mode)
    session.workspace.rules = rules.Rules()
    asked, notes = [], []
    session.gate.ask = lambda question, preview="", scope="": asked.append(question) or answer
    shown = session.terminal.note
    session.terminal.note = lambda text, style="": notes.append(text) or shown(text, style)
    return session, asked, notes


def break_the_tests_in_a_second_request(session):
    session.ask("check the tests")
    session.ask("change things")


def regress_steps(*extra):
    return [RUN_TESTS, "ok", READ_TESTS, BREAK_TESTS, *extra, RUN_TESTS]


def test_a_regression_the_contract_could_not_fix_is_put_back_after_one_question(project):
    session, asked, notes = session_with(project, regress_steps())
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == PASSING
    assert len(asked) == 1 and "pytest.py" in asked[0]
    assert any("Put back" in note and "pytest.py" in note for note in notes)


def test_saying_no_keeps_the_edits(project):
    session, asked, _notes = session_with(project, regress_steps(), answer="n")
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == FAILING and len(asked) == 1


def test_auto_mode_puts_back_on_its_own_and_says_so_in_one_line(project):
    session, asked, notes = session_with(project, regress_steps())
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == PASSING
    assert asked == [] and len([note for note in notes if "Put back" in note]) == 1


def test_plan_mode_changes_nothing(project):
    session, asked, notes = session_with(project, regress_steps())
    session.ask("check the tests")
    (project / "pytest.py").write_text(FAILING)
    session.gate.mode = permissions.PLAN
    session.ask("change things")
    assert asked == [] and not any("Put back" in note for note in notes)
    assert (project / "pytest.py").read_text() == FAILING


def test_a_check_that_was_already_failing_before_the_request_is_not_a_regression(project):
    session, asked, _notes = session_with(project, [RUN_TESTS, "ok", READ_TESTS, [("write_file", {
        "path": "pytest.py", "content": FAILING + "# again\n".replace("#", "x ="), "overwrite": True})], RUN_TESTS])
    (project / "pytest.py").write_text(FAILING)
    session.ask("check the tests")
    (project / "pytest.py").write_text(FAILING)
    session.ask("change things")
    assert asked == []


def test_a_check_with_no_earlier_pass_is_not_a_regression(project):
    session, asked, _notes = session_with(project, [READ_TESTS, BREAK_TESTS, RUN_TESTS])
    session.ask("change things")
    assert asked == [] and (project / "pytest.py").read_text() == FAILING


def test_the_setting_off_leaves_the_edits_and_asks_nothing(project):
    session, asked, _notes = session_with(project, regress_steps())
    session.workspace.auto_revert = False
    break_the_tests_in_a_second_request(session)
    assert asked == [] and (project / "pytest.py").read_text() == FAILING


def test_a_file_changed_outside_arty_during_the_request_is_left_alone_and_reported(project):
    other = project / "other.py"

    def edited_by_the_user(_prompt):
        other.write_text("by the user\n")
        return "Done."

    steps = [RUN_TESTS, "ok", READ_TESTS, BREAK_TESTS, [("write_file", {"path": "other.py", "content": "mine\n"})],
             edited_by_the_user, RUN_TESTS]
    session, _asked, notes = session_with(project, steps, answer="y")
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == PASSING
    assert other.read_text() == "by the user\n"
    assert any("other.py" in note and "outside ArtyCode" in note for note in notes)


def test_files_changed_by_a_command_are_listed_and_not_touched(project):
    make = python_call("-c", "open('made.txt', 'w').write('x')")
    steps = [RUN_TESTS, "ok", READ_TESTS, BREAK_TESTS, [("run_command", {"command": make})], RUN_TESTS]
    session, _asked, notes = session_with(project, steps)
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == PASSING
    assert (project / "made.txt").exists()
    assert any("made.txt" in note and "command" in note for note in notes)


def test_undo_turn_puts_back_the_files_the_last_request_changed(project):
    session, _asked, notes = session_with(project, [READ_TESTS, BREAK_TESTS, "done"])
    session.ask("change things")
    assert (project / "pytest.py").read_text() == FAILING
    session.undo("turn")
    assert (project / "pytest.py").read_text() == PASSING
    assert any("Put back" in note for note in notes)
    session.redo()
    assert (project / "pytest.py").read_text() == FAILING


def test_undo_turn_with_nothing_changed_says_so(project):
    session, _asked, notes = session_with(project, ["hello"])
    session.ask("hi")
    session.undo("turn")
    assert any(turn_revert.NOTHING_TO_PUT_BACK in note for note in notes)


def edit_miss(call_id, old="nothing like this"):
    return ("", [call("edit_file", call_id, path="app.py", old_text=old, new_text="x = 2\n")])


def stuck_turn(tmp_path, failing_edits):
    (tmp_path / "app.py").write_text("x = 1\n")
    workspace = ruled_workspace(tmp_path)
    steps = [("", [call("read_file", "r1", path="app.py")])]
    steps += [edit_miss(f"e{number}", f"missing {number}") for number in range(failing_edits)]
    steps.append(("Giving up.", []))
    brain = ChecksBrain(*steps)
    messages = [{"role": "user", "content": "do the job"}]
    gate = permissions.Gate(workspace, lambda question, preview="", scope="": "y")
    agent.run_turn(messages, brain, workspace, gate, Screen())
    return [message["content"] for message in messages if message["role"] == "user"
            and message["content"].startswith(agent.REWRITE_LEAD)]


def test_three_failed_edits_to_one_file_steer_the_model_to_rewrite_it(tmp_path):
    notices = stuck_turn(tmp_path, 3)
    assert len(notices) == 1 and "app.py" in notices[0] and "write_file" in notices[0]
    assert "not from the user" in notices[0]


def test_two_failed_edits_do_not_steer(tmp_path):
    assert stuck_turn(tmp_path, 2) == []


def test_the_rewrite_steer_is_said_once_per_file(tmp_path):
    assert len(stuck_turn(tmp_path, 5)) == 1


def test_auto_revert_is_on_unless_switched_off():
    assert settings.is_on(settings.Settings(), "auto_revert") is True
    assert settings.is_on(settings.Settings(auto_revert="off"), "auto_revert") is False
    assert settings.ENVIRONMENT_NAMES["auto_revert"] == "ARTY_CLI_AUTO_REVERT"
    assert tools.Workspace(Path(".")).auto_revert is True
