import shutil
from pathlib import Path

import pytest

from arty_cli import (agent, checks, cli, finish, hooks, permissions, rules, sessions, settings, tools,
                      turn_revert)
from arty_cli import extras as extras_module
from tests import scripted
from tests.portable import python_call
from tests.scripted import project
from tests.test_cli import ready, started_workspaces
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


PASSING_TOO = "print('=== 4 passed ===')\n"
REWRITE_TESTS = [("write_file", {"path": "pytest.py", "content": PASSING_TOO, "overwrite": True})]
MAKE_Q = [("write_file", {"path": "q.py", "content": "q = 1\n"})]
MAKE_R = [("write_file", {"path": "r.py", "content": "r = 1\n"})]


def two_requests_then_a_put_back(project, *later):
    steps = [RUN_TESTS, MAKE_Q, READ_TESTS, REWRITE_TESTS, RUN_TESTS, "ok", READ_TESTS, BREAK_TESTS, RUN_TESTS,
             *["Done."] * 2, *later]
    session, asked, notes = session_with(project, steps)
    session.gate.mode = permissions.AUTO
    session.ask("first")
    session.ask("second")
    assert (project / "pytest.py").read_text() == PASSING_TOO
    return session, asked, notes


def test_a_put_back_keeps_the_earlier_requests_checkpoints_so_undo_turn_leaves_their_work(project):
    session, _asked, notes = two_requests_then_a_put_back(project)
    session.undo("turn")
    assert (project / "q.py").exists()
    assert turn_revert.NOTHING_TO_PUT_BACK in notes[-1]
    assert not any(turn_revert.TOO_MANY_LINE in note for note in notes)


def test_rewind_one_after_a_put_back_undoes_the_first_request_too(project):
    session, _asked, _notes = two_requests_then_a_put_back(project)
    session.rewind("1")
    assert (project / "pytest.py").read_text() == PASSING
    assert not (project / "q.py").exists()


def test_rewind_two_after_a_put_back_removes_a_later_request_s_file(project):
    session, _asked, _notes = two_requests_then_a_put_back(project)
    session.client.steps.extend([MAKE_R, "added"])
    session.ask("third")
    assert (project / "r.py").exists()
    session.rewind("2")
    assert not (project / "r.py").exists()
    assert (project / "q.py").exists() and (project / "pytest.py").read_text() == PASSING_TOO


def test_the_last_checkpoint_is_found_by_identity_not_by_equal_value(tmp_path):
    workspace = tools.Workspace(tmp_path)
    (tmp_path / "p.py").write_text("C")
    (tmp_path / "q.py").write_text("y")
    first = tools.Checkpoint(tmp_path / "p.py", "A", "B")
    other = tools.Checkpoint(tmp_path / "q.py", "x", "y")
    back = tools.Checkpoint(tmp_path / "p.py", "B", "A")
    last = tools.Checkpoint(tmp_path / "p.py", "A", "B")
    own = tools.Checkpoint(tmp_path / "p.py", "B", "C")
    workspace.checkpoints = [first, other, back, last, own]
    plan = turn_revert.plan_for(workspace, last)
    assert [change.path.name for change in plan.revert] == ["p.py"]


def test_undo_turn_refuses_when_the_last_request_s_start_is_gone_but_not_through_the_cap(project):
    session, _asked, notes = session_with(project, [MAKE_Q, "ok", MAKE_R, "ok"])
    session.ask("first")
    session.ask("second")
    session.undo()
    session.undo()
    session.undo("turn")
    assert turn_revert.START_LOST_LINE in notes[-1]


def test_a_start_that_fell_off_the_cap_puts_back_what_is_kept_and_says_so(project, monkeypatch):
    monkeypatch.setattr(tools, "MAX_CHECKPOINTS", 2)
    many = [("write_file", {"path": f"{name}.py", "content": "x = 1\n"}) for name in ("b", "c", "d")]
    session, _asked, notes = session_with(project, [MAKE_Q, "ok", many[0:1], many[1:2], many[2:3], "ok"])
    session.workspace.rules = None
    session.ask("first")
    session.ask("second")
    session.undo("turn")
    assert any(turn_revert.TOO_MANY_LINE in note for note in notes)
    assert not (project / "c.py").exists() and not (project / "d.py").exists()
    assert (project / "b.py").exists()


def test_a_report_of_blocked_is_never_put_back(project):
    steps = [RUN_TESTS, "ok", READ_TESTS, BREAK_TESTS, RUN_TESTS, *["Outcome: BLOCKED, the network is down."] * 4]
    session, asked, notes = session_with(project, steps)
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert asked == [] and (project / "pytest.py").read_text() == FAILING
    assert not any("Put back" in note for note in notes)


FLAKY = ("import pathlib\nflag = pathlib.Path('once.flag')\nif flag.exists():\n    flag.unlink()\n"
         "    print('=== 2 failed, 3 passed ===')\n    raise SystemExit(1)\nprint('=== 3 passed ===')\n")


def test_a_check_that_passes_when_run_again_is_not_put_back(project):
    flaky = [("write_file", {"path": "pytest.py", "content": FLAKY, "overwrite": True}),
             ("write_file", {"path": "once.flag", "content": "x"})]
    session, asked, notes = session_with(project, [RUN_TESTS, "ok", READ_TESTS, flaky, RUN_TESTS])
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert asked == [] and (project / "pytest.py").read_text() == FLAKY
    assert not any("Put back" in note for note in notes)


def test_a_real_regression_is_run_again_once_before_it_is_put_back(project):
    session, _asked, notes = session_with(project, regress_steps())
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert any(turn_revert.RERUN_LINE.split("{")[0] in note for note in notes)
    assert (project / "pytest.py").read_text() == PASSING


def test_a_put_back_can_be_restored_after_a_later_edit_with_undo_turn_back(project):
    session, _asked, _notes = session_with(project, regress_steps())

    def only_when_asked(prompt):
        if "something else" not in str(prompt[-1].get("content")):
            session.client.steps.insert(0, only_when_asked)
            return "Done."
        session.client.steps.extend(["ok"])
        return MAKE_R

    session.client.steps.append(only_when_asked)
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == PASSING
    session.ask("something else")
    session.undo("turn back")
    assert (project / "pytest.py").read_text() == FAILING


def test_a_put_back_survives_in_the_saved_conversation_for_a_restart(project):
    session, _asked, _notes = session_with(project, regress_steps())
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    saved = sessions.Store(project.parent / "sessions").read(session.saved.path)
    assert [change.path.name for group in saved.put_backs for change in group] == ["pytest.py"]
    assert oct(session.saved.path.stat().st_mode & 0o777) == "0o600"


def test_auto_puts_nothing_back_when_any_file_would_be_left_alone(project):
    other = project / "other.py"

    def edited_by_the_user(_prompt):
        other.write_text("by the user\n")
        return "Done."

    steps = [RUN_TESTS, "ok", READ_TESTS, BREAK_TESTS, [("write_file", {"path": "other.py", "content": "mine\n"})],
             edited_by_the_user, RUN_TESTS]
    session, asked, notes = session_with(project, steps)
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == FAILING and other.read_text() == "by the user\n"
    assert asked == [] and any(turn_revert.ALL_OR_NOTHING_LINE.split("{")[0] in note for note in notes)


def rewrite_notices_for(tmp_path, paths, text):
    (tmp_path / "app.py").write_text(text)
    workspace = ruled_workspace(tmp_path)
    steps = [("", [call("read_file", "r1", path="app.py")])]
    steps += [("", [call("edit_file", f"e{number}", path=path, old_text=f"missing {number}", new_text="x\n")])
              for number, path in enumerate(paths)]
    steps.append(("Giving up.", []))
    brain = ChecksBrain(*steps)
    messages = [{"role": "user", "content": "do the job"}]
    gate = permissions.Gate(workspace, lambda question, preview="", scope="": "y")
    agent.run_turn(messages, brain, workspace, gate, Screen())
    return [message["content"] for message in messages if message["role"] == "user"
            and message["content"].startswith(agent.REWRITE_LEAD)]


def test_a_short_file_is_told_to_be_rewritten_whole(tmp_path):
    notices = rewrite_notices_for(tmp_path, ["app.py"] * 3, "x = 1\n")
    assert len(notices) == 1 and "write_file" in notices[0] and "whole file" in notices[0]


def test_a_file_too_long_for_one_read_is_told_to_replace_the_block_with_one_edit(tmp_path):
    notices = rewrite_notices_for(tmp_path, ["app.py"] * 3, "x = 1\n" * 2000)
    assert len(notices) == 1 and "edit_file" in notices[0] and "write_file" not in notices[0]


def test_failed_edits_are_counted_by_resolved_path(tmp_path):
    assert len(rewrite_notices_for(tmp_path, ["app.py", "./app.py", str(tmp_path / "app.py")], "x = 1\n")) == 1


def test_a_protected_path_is_not_sent_a_rewrite_notice(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("x\n")
    assert rewrite_notices_for(tmp_path, [".git/config"] * 3, "x = 1\n") == []


def test_auto_revert_is_on_unless_switched_off():
    assert settings.is_on(settings.Settings(), "auto_revert") is True
    assert settings.is_on(settings.Settings(auto_revert="off"), "auto_revert") is False
    assert settings.ENVIRONMENT_NAMES["auto_revert"] == "ARTY_CLI_AUTO_REVERT"
    assert tools.Workspace(Path(".")).auto_revert is True


def test_a_one_shot_run_never_puts_anything_back(ready, monkeypatch):
    made = started_workspaces(monkeypatch)
    cli.main(["-p", "hello"])
    assert made[0].auto_revert is False


def test_a_chat_keeps_the_setting_on(ready, monkeypatch):
    made = started_workspaces(monkeypatch)
    monkeypatch.setattr(cli, "chat", lambda *args, **kwargs: None)
    cli.main([])
    assert made[0].auto_revert is True


def in_folder_steps(command, folder, content, **options):
    run_it = [("run_command", {"command": command, **options})]
    target = f"{folder}/pytest.py"
    return [run_it, "ok", [("read_file", {"path": target})],
            [("write_file", {"path": target, "content": content, "overwrite": True})], run_it]


def folder_session(project, steps, folder="sub"):
    session, asked, notes = session_with(project, steps)
    (project / folder).mkdir(parents=True)
    (project / folder / "pytest.py").write_text(PASSING)
    session.gate.mode = permissions.AUTO
    return session, asked, notes


def test_a_check_run_after_cd_is_re_run_exactly_as_it_was_and_a_flaky_one_is_kept(project):
    steps = in_folder_steps(f"cd sub && {TEST_COMMAND}", "sub", FLAKY)
    session, _asked, notes = folder_session(project, steps)
    flaky = [("write_file", {"path": "sub/once.flag", "content": "x"})]
    session.client.steps.insert(4, flaky)
    break_the_tests_in_a_second_request(session)
    assert (project / "sub" / "pytest.py").read_text() == FLAKY
    assert any("passes when run again" in note for note in notes)
    assert len(tools_declared(session)) == 1


def tools_declared(session):
    return checks.current_turn(session.workspace).declared


def test_a_check_run_after_cd_that_really_regressed_is_put_back_without_a_phantom_check(project):
    session, _asked, _notes = folder_session(project, in_folder_steps(f"cd sub && {TEST_COMMAND}", "sub", FAILING))
    break_the_tests_in_a_second_request(session)
    assert (project / "sub" / "pytest.py").read_text() == PASSING
    assert len(tools_declared(session)) == 1


def test_an_explicit_cwd_with_a_cd_is_re_run_from_where_it_ran(project):
    steps = in_folder_steps(f"cd b && {TEST_COMMAND}", "a/b", FAILING, cwd="a")
    session, _asked, _notes = folder_session(project, steps, folder="a/b")
    break_the_tests_in_a_second_request(session)
    assert (project / "a" / "b" / "pytest.py").read_text() == PASSING
    assert len(tools_declared(session)) == 1


SLOW_AFTER_FIRST = ("import pathlib, time\nflag = pathlib.Path('slow.flag')\nif flag.exists():\n    time.sleep(30)\n"
                    "flag.write_text('x')\nprint('=== 2 failed ===')\nraise SystemExit(1)\n")


def test_a_re_run_that_hits_the_time_limit_keeps_the_edits_and_uses_the_original_limit(project):
    steps = [[("run_command", {"command": TEST_COMMAND, "timeout_seconds": 2})], "ok", READ_TESTS,
             [("write_file", {"path": "pytest.py", "content": SLOW_AFTER_FIRST, "overwrite": True})],
             [("run_command", {"command": TEST_COMMAND, "timeout_seconds": 2})]]
    session, _asked, notes = session_with(project, steps)
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == SLOW_AFTER_FIRST
    assert any("could not be run again" in note for note in notes)


def test_a_compound_check_is_not_re_run_and_the_edits_are_kept(project):
    command = f"{TEST_COMMAND} && echo x >> pushed.txt"
    run_it = [("run_command", {"command": command})]
    session, _asked, notes = session_with(project, [run_it, "ok", READ_TESTS, BREAK_TESTS, run_it])
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pushed.txt").read_text().count("x") == 1
    assert (project / "pytest.py").read_text() == FAILING
    assert any("could not be run again" in note for note in notes)


def test_a_put_back_check_is_unknown_so_a_later_regression_of_it_is_caught(project):
    steps = regress_steps() + ["Done."] * 3 + [READ_TESTS, BREAK_TESTS, RUN_TESTS]
    session, _asked, notes = session_with(project, steps)
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == PASSING
    session.client.steps[:] = [READ_TESTS, BREAK_TESTS, RUN_TESTS]
    session.ask("break it again")
    assert (project / "pytest.py").read_text() == PASSING
    assert len([note for note in notes if note.startswith("Put back")]) == 2


def put_back_group(session, changes):
    session.put_backs = [changes]
    session.undo("turn back")


def test_undo_turn_back_refuses_a_file_outside_the_project(project, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "x.py"
    outside.write_text("now")
    session, _asked, notes = session_with(project, [])
    put_back_group(session, [tools.Checkpoint(outside, "before", "now")])
    assert outside.read_text() == "now" and any("outside the project" in note for note in notes)


def test_undo_turn_back_refuses_a_file_in_the_git_or_arty_folders(project):
    (project / ".git").mkdir()
    (project / ".git" / "config").write_text("now")
    session, _asked, notes = session_with(project, [])
    put_back_group(session, [tools.Checkpoint(project / ".git" / "config", "before", "now")])
    assert (project / ".git" / "config").read_text() == "now"
    assert any("setup folders" in note for note in notes)


def test_a_saved_group_with_no_valid_entries_is_dropped():
    assert sessions.put_backs_from([[{"path": 3}], [{"path": "/a", "before": None, "after": "x"}]]) == [
        [tools.Checkpoint(Path("/a"), None, "x")]]


def test_a_regression_is_put_back_with_the_finish_check_on_and_the_re_run_adds_no_notice(project):
    steps = [RUN_TESTS, "ok", RUN_TESTS, READ_TESTS, BREAK_TESTS, RUN_TESTS]
    session, _asked, notes = session_with(project, steps)
    session.workspace.finish_check = finish.FinishCheck(enabled=True)
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == PASSING
    assert len([note for note in notes if "Tests check" in note]) <= 1
    assert not any("could not be run again" in note for note in notes)


def test_a_regression_is_put_back_when_a_post_tool_hook_adds_context(project, monkeypatch):
    real = extras_module.Extras.hook

    def with_context(self, event, payload, tool_name=""):
        return hooks.Outcome(context="lint ok") if event == "PostToolUse" else real(self, event, payload, tool_name)

    monkeypatch.setattr(extras_module.Extras, "hook", with_context)
    session, _asked, notes = session_with(project, regress_steps())
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == PASSING
    assert not any("could not be run again" in note for note in notes)


WRAPPED = [
    "sh -ce '{inner}'", "bash -cx '{inner}'", "sh -e -c '{inner}'", "bash -x -c '{inner}'",
    "bash --norc -c '{inner}'", "bash --login -c '{inner}'", "dash -e -c '{inner}'", "zsh -e -c '{inner}'",
    "timeout 60 bash -e -c '{inner}'", "env -i bash -e -c '{inner}'", "npx sh -e -c '{inner}'",
    "uv run bash -e -c '{inner}'", "SH=1 sh -e -c '{inner}'", "sh -c '{inner}'",
]
NOT_INSTALLED_HERE = ("zsh", "npx", "uv") + (() if shutil.which("timeout") else ("timeout",))
RUNNABLE = [form for form in WRAPPED if not form.startswith(NOT_INSTALLED_HERE)]


@pytest.mark.parametrize("form", WRAPPED)
def test_a_shell_wrapped_command_is_never_check_only(form):
    assert turn_revert.is_only_checks(form.format(inner=f"echo x >> pushed.txt; {TEST_COMMAND}")) is False


@pytest.mark.parametrize("command", ["pytest --x=<(echo x)", "pytest --x=>(cat)", "pytest `touch y`",
                                     "pytest $(touch y)", "cmd /c pytest", "powershell -Command pytest"])
def test_other_ways_to_run_extra_things_are_never_check_only(command):
    assert turn_revert.is_only_checks(command) is False


@pytest.mark.parametrize("command", ["pytest -q", "cd sub && pytest", "ruff check .", "./run-tests.sh -c ci.yml",
                                     "npm test -c x"])
def test_plain_checks_stay_check_only(command):
    assert turn_revert.is_only_checks(command) is True


@pytest.mark.parametrize("form", RUNNABLE)
def test_a_shell_wrapped_check_is_not_re_run(project, form):
    command = form.format(inner=f"echo x >> pushed.txt; {TEST_COMMAND}")
    run_it = [("run_command", {"command": command})]
    session, _asked, notes = session_with(project, [run_it, "ok", READ_TESTS, BREAK_TESTS, run_it])
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pushed.txt").read_text().count("x") == 2
    assert (project / "pytest.py").read_text() == FAILING
    assert any("could not be run again" in note for note in notes)


def test_a_process_substitution_check_is_not_re_run(project):
    command = f"{TEST_COMMAND} --x=<(echo x >> pushed.txt)"
    run_it = [("run_command", {"command": command})]
    session, _asked, notes = session_with(project, [run_it, "ok", READ_TESTS, BREAK_TESTS, run_it])
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pytest.py").read_text() == FAILING
    assert any("could not be run again" in note for note in notes)


def test_a_timed_out_re_run_is_not_cut_at_a_marker_in_its_partial_output():
    result = tools.timed_out_note(2, 60) + "collecting\n[exit code 1]\nstill going"
    assert turn_revert.raw_result(result) == result
    assert turn_revert.finished_normally(turn_revert.raw_result(result)) is False


def test_a_check_with_a_backtick_substitution_is_not_re_run(project):
    command = f"{TEST_COMMAND} `echo x >> pushed.txt`"
    run_it = [("run_command", {"command": command})]
    session, _asked, notes = session_with(project, [run_it, "ok", READ_TESTS, BREAK_TESTS, run_it])
    session.gate.mode = permissions.AUTO
    break_the_tests_in_a_second_request(session)
    assert (project / "pushed.txt").read_text().count("x") == 2
    assert (project / "pytest.py").read_text() == FAILING
    assert any("could not be run again" in note for note in notes)
