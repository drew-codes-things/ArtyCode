import json
import os

import pytest

from arty_cli import agent, checks, cli, contract, finish, permissions, rules
from tests import scripted
from tests.scripted import project
from tests.portable import ON_WINDOWS, python_call
from tests.test_checks import ScriptedBrain, Screen, call, ruled_workspace
from tests.test_cli import FakeBrain, ready
from tests.test_engine import saved_with_old_prompt

PASSING = "print('=== 3 passed ===')\n"
FAILING = "print('=== 2 failed, 3 passed ===')\nraise SystemExit(1)\n"
LINT_FAILING = "print('app.py:1: E999 broken')\nraise SystemExit(1)\n"
TEST_COMMAND = python_call("-m", "pytest")
LINT_COMMAND = python_call("-m", "ruff", "check", ".")
BUILD_COMMAND = python_call("-m", "build")
EDIT = ("", [call("write_file", "e1", path="app.py", content="x = 1\n")])
SECOND_EDIT = ("", [call("write_file", "e2", path="more.py", content="y = 2\n")])


def run(command, call_id="r1"):
    return ("", [call("run_command", call_id, command=command)])


def project_with(tmp_path, **programs):
    for name, source in programs.items():
        (tmp_path / f"{name}.py").write_text(source)
    return ruled_workspace(tmp_path)


def turn_in(workspace, *replies, mode=permissions.ALLOW_ALL):
    scripted = ScriptedBrain(*replies)
    messages = [{"role": "user", "content": "do the job"}]
    gate = permissions.Gate(workspace, lambda question, preview="", scope="": "y", mode=mode)
    answer = agent.run_turn(messages, scripted, workspace, gate, Screen())
    return answer, messages, scripted


def contract_requests(messages):
    return [m["content"] for m in messages if m["role"] == "user" and m["content"].startswith("Done contract:")]


@pytest.mark.parametrize("command, kind", [
    ("pytest -q", contract.TEST), ("npm test", contract.TEST), ("ruff check .", contract.LINT),
    ("python -m mypy src", contract.LINT), ("npm run lint", contract.LINT), ("cargo clippy", contract.LINT),
    ("go vet ./...", contract.LINT), ("cargo build", contract.BUILD), ("cargo check", contract.BUILD),
    ("npm run build", contract.BUILD), ("make", contract.BUILD), ("make build", contract.BUILD),
    ("tsc --noEmit", contract.BUILD), ("python -m build", contract.BUILD), ("go build ./...", contract.BUILD),
    ("cd sub && ruff check .", contract.LINT), ("ruff format .", ""), ("ruff format --check .", contract.LINT),
    ("ls", ""), ("git status", ""), ("cat build.py", ""), ("echo build", ""), ("python app.py", ""),
    ("python -m pytest --version", ""), ("ruff --version", ""), ("ruff check --help", ""), ("make -n", ""),
    ("make --just-print build", ""), ("tsc --version", ""), ("make clean", ""), ("make install", ""),
])
def test_which_commands_are_checks_and_of_what_kind(command, kind):
    assert contract.kind_of(command) == kind


def test_a_claim_with_a_failing_test_is_sent_back_once_by_the_existing_check_and_reported(tmp_path):
    workspace = project_with(tmp_path, pytest=FAILING)
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), ("Done.", []), ("Done.", []))
    assert contract_requests(messages) == []
    assert any(checks.FAILING_LEAD in str(message.get("content")) for message in messages)
    assert answer.startswith("Not done:") and "2 failed, 3 passed" in answer.splitlines()[0]
    assert answer.endswith("Done.")


def test_a_claim_with_a_check_unrun_after_an_edit_is_blocked(tmp_path):
    workspace = project_with(tmp_path, pytest=PASSING, ruff=PASSING)
    answer, messages, _brain = turn_in(workspace, EDIT, run(LINT_COMMAND), SECOND_EDIT, run(TEST_COMMAND, "r2"),
                                       ("Done.", []), ("Done.", []), ("Done.", []), ("Done.", []))
    [first, _second] = contract_requests(messages)
    assert "ruff" in first and contract.NOT_RUN in first and "pytest" not in first
    assert answer.startswith("Not done:") and contract.NOT_RUN in answer.splitlines()[0]


def test_passing_checks_after_the_last_edit_allow_done(tmp_path):
    workspace = project_with(tmp_path, pytest=PASSING, ruff=PASSING, build=PASSING)
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), run(LINT_COMMAND, "r2"),
                                       run(BUILD_COMMAND, "r3"), ("All good.", []))
    assert answer == "All good." and contract_requests(messages) == []
    assert checks.contract_is_green(workspace)
    assert [entry["state"] for entry in checks.contract_entries(workspace)] == [contract.PASSED] * 3


def test_fixing_the_check_after_the_existing_send_back_ends_the_turn_normally(tmp_path):
    workspace = project_with(tmp_path, pytest=FAILING)
    fix = run(python_call("-c", f"open('pytest.py', 'w').write({PASSING!r})"), "f1")
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), ("Done.", []), fix,
                                       run(TEST_COMMAND, "r2"), ("Fixed.", []))
    assert answer == "Fixed." and contract_requests(messages) == []


def test_a_failing_lint_or_build_blocks_as_well(tmp_path):
    workspace = project_with(tmp_path, ruff=LINT_FAILING)
    answer, messages, _brain = turn_in(workspace, EDIT, run(LINT_COMMAND), ("Done.", []), ("Done.", []),
                                       ("Done.", []), ("Done.", []))
    assert "E999 broken" in contract_requests(messages)[0] and answer.startswith("Not done:")


def test_the_rounds_are_bounded(tmp_path):
    workspace = project_with(tmp_path, ruff=LINT_FAILING)
    replies = [EDIT, run(LINT_COMMAND)] + [("Done.", [])] * 12
    answer, messages, scripted = turn_in(workspace, *replies)
    assert len(contract_requests(messages)) == 2
    assert len(scripted.replies) > 0 and answer.startswith("Not done:")


def test_a_report_that_says_it_is_unverified_or_blocked_is_left_as_written(tmp_path):
    workspace = project_with(tmp_path, pytest=FAILING)
    report = "Outcome: BLOCKED, two tests fail because the spec contradicts itself."
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), (report, []), (report, []), (report, []))
    assert contract_requests(messages) == []
    assert answer == report
    assert not checks.contract_is_green(workspace)


def test_plan_mode_is_untouched(tmp_path):
    workspace = project_with(tmp_path, pytest=FAILING)
    checks.start_turn(workspace)
    turn = checks.current_turn(workspace)
    turn.changed_at = 1
    contract.noted(turn.declared, LINT_COMMAND, "", "app.py:1: E999\n[exit code 1]", 2, 1)
    messages = []
    assert checks.contract_sent_back(workspace, True, messages, "Done.") is False and messages == []
    assert checks.contract_statement(workspace, True, "Done.") == ""
    assert checks.contract_sent_back(workspace, False, messages, "Done.") is True


def test_a_turn_that_changes_nothing_is_not_forced_to_run_checks(tmp_path):
    workspace = project_with(tmp_path, pytest=FAILING)
    answer, messages, _brain = turn_in(workspace, run(TEST_COMMAND), ("They fail: two tests.", []))
    assert answer == "They fail: two tests." and contract_requests(messages) == []
    assert not checks.contract_is_green(workspace)
    assert [entry["state"] for entry in checks.contract_entries(workspace)] == [contract.FAILED]


def test_a_turn_with_no_checks_declared_keeps_the_earlier_behaviour(tmp_path):
    workspace = project_with(tmp_path)
    answer, messages, _brain = turn_in(workspace, EDIT, run(python_call("-c", "print(1)")), ("Done.", []))
    assert answer == "Done." and contract_requests(messages) == []


def test_a_check_known_from_an_earlier_request_must_run_again_after_a_new_edit(tmp_path):
    workspace = project_with(tmp_path, pytest=PASSING)
    first, _messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), ("Done.", []))
    assert first == "Done."
    answer, messages, _brain = turn_in(workspace, SECOND_EDIT, ("Done.", []), ("Done.", []), ("Done.", []),
                                       ("Done.", []))
    assert contract.NOT_RUN in contract_requests(messages)[0] and answer.startswith("Not done:")


def test_the_rules_being_off_switches_the_contract_off(tmp_path):
    workspace = project_with(tmp_path, pytest=FAILING)
    workspace.rules = rules.Rules(rules.TELL_ONLY)
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), ("Done.", []))
    assert answer == "Done." and checks.contract_entries(workspace) == []


def test_a_long_run_of_distinct_tools_evicts_the_oldest_and_never_refuses_a_new_one():
    declared = {}
    tools_ = sorted(contract.LINT_PROGRAMS)
    for number, program in enumerate(tools_):
        contract.noted(declared, f"{program} .", "", "ok\n[exit code 0]", number + 1, 0)
    assert len(declared) == contract.MAX_DECLARED
    assert ("", f"{tools_[-1]} .") in declared and ("", f"{tools_[0]} .") not in declared


def test_a_stopped_check_counts_as_failing():
    declared = {}
    contract.noted(declared, "pytest", "", "[stopped after 120 s]", 5, 0)
    assert declared[("", "pytest")].failed


def scripted_client(*replies):
    queue = list(replies)

    class Client(FakeBrain):
        def reply(self, messages, tools, on_text):
            self.calls.append([dict(m) for m in messages])
            content, calls = queue.pop(0) if queue else ("Done.", [])
            return {"role": "assistant", "content": content, "tool_calls": calls}

    return Client


def printed_result(capsys):
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def headless(monkeypatch, ready, source, *extra):
    (ready / "pytest.py").write_text(source)
    monkeypatch.setattr(cli.brain, "Brain", scripted_client(EDIT, run(TEST_COMMAND), *[("Done.", [])] * 6))
    return cli.main(["-p", "fix it", "--output-format", "json", "--permission-mode", "allow-all", *extra])


def test_the_json_result_carries_the_check_states(ready, monkeypatch, capsys):
    assert headless(monkeypatch, ready, FAILING) == 0
    result = printed_result(capsys)
    assert result["checks_green"] is False
    [entry] = result["checks"]
    assert entry["kind"] == "test" and entry["state"] == "failed" and "2 failed" in entry["summary"]
    assert result["result"].startswith("Not done:")


def test_green_checks_are_reported_green_with_exit_zero(ready, monkeypatch, capsys):
    assert headless(monkeypatch, ready, PASSING, "--require-green-checks") == 0
    result = printed_result(capsys)
    assert result["checks_green"] is True and [entry["state"] for entry in result["checks"]] == ["passed"]


def test_the_exit_code_option_fails_a_run_that_ends_with_checks_not_green(ready, monkeypatch, capsys):
    assert headless(monkeypatch, ready, FAILING, "--require-green-checks") == cli.CHECKS_NOT_GREEN
    assert printed_result(capsys)["checks_green"] is False


def test_without_the_option_a_red_run_still_exits_zero(ready, monkeypatch, capsys):
    assert headless(monkeypatch, ready, FAILING) == 0


def test_a_question_that_ran_no_checks_has_an_empty_list_and_exit_zero(ready, monkeypatch, capsys):
    assert cli.main(["-p", "hello", "--output-format", "json", "--require-green-checks"]) == 0
    result = printed_result(capsys)
    assert result["checks"] == [] and result["checks_green"] is True


def test_the_stream_result_line_has_the_same_fields(ready, monkeypatch, capsys):
    monkeypatch.setattr(cli.brain, "Brain", scripted_client(EDIT, run(TEST_COMMAND), *[("Done.", [])] * 6))
    (ready / "pytest.py").write_text(FAILING)
    code = cli.main(["-p", "fix it", "--output-format", "stream-json", "--permission-mode", "allow-all",
                     "--require-green-checks"])
    result = printed_result(capsys)
    assert code == cli.CHECKS_NOT_GREEN and result["type"] == "result" and result["checks"][0]["state"] == "failed"


BY_ARGUMENTS = ("import sys\nbad = '-k' not in sys.argv\nprint('=== 2 failed ===' if bad else '=== 1 passed ===')\n"
                "raise SystemExit(1 if bad else 0)\n")
WRITE_APP = python_call("-c", "open('app.py', 'w').write('x = 9')")


def entry_states(workspace):
    return {(entry.get("cwd", ""), entry["command"]): entry["state"] for entry in checks.contract_entries(workspace)}


def test_the_same_command_in_another_folder_is_another_check(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "pytest.py").write_text(FAILING)
    workspace = project_with(tmp_path, pytest=PASSING)
    in_sub = ("", [call("run_command", "r1", command=TEST_COMMAND, cwd="sub")])
    answer, messages, _brain = turn_in(workspace, EDIT, in_sub, run(TEST_COMMAND, "r2"), ("Done.", []), ("Done.", []),
                                       ("Done.", []), ("Done.", []))
    assert sorted(entry_states(workspace).items()) == [(("", TEST_COMMAND), contract.PASSED),
                                                        (("sub", TEST_COMMAND), contract.FAILED)]
    assert answer.startswith("Not done:") and "(in sub)" in answer.splitlines()[0]
    assert not checks.contract_is_green(workspace)


def test_a_carried_check_keeps_the_folder_it_runs_in(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "pytest.py").write_text(PASSING)
    workspace = project_with(tmp_path)
    in_sub = ("", [call("run_command", "r1", command=TEST_COMMAND, cwd="sub")])
    turn_in(workspace, in_sub, ("Fine.", []))
    answer, _messages, _brain = turn_in(workspace, EDIT, ("Done.", []), ("Done.", []), ("Done.", []), ("Done.", []))
    assert "(in sub)" in answer.splitlines()[0] and contract.NOT_RUN in answer.splitlines()[0]


def test_many_narrow_runs_do_not_hide_a_new_failing_check(tmp_path):
    workspace = project_with(tmp_path, pytest=PASSING, ruff=LINT_FAILING)
    narrow = [run(python_call("-m", "pytest", "-k", f"t{number}"), f"n{number}") for number in range(14)]
    answer, messages, _brain = turn_in(workspace, EDIT, *narrow, run(LINT_COMMAND, "l1"), ("Done.", []),
                                       ("Done.", []), ("Done.", []), ("Done.", []))
    states = entry_states(workspace)
    assert len(states) == 2 and contract.FAILED in states.values()
    assert answer.startswith("Not done:") and "ruff" in answer.splitlines()[0]
    assert len(answer.splitlines()[0]) < 400


def test_a_failing_full_run_stays_failing_after_a_narrower_pass(tmp_path):
    workspace = project_with(tmp_path, pytest=BY_ARGUMENTS)
    narrow = run(python_call("-m", "pytest", "-k", "one"), "n1")
    answer, _messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), narrow, ("Done.", []), ("Done.", []),
                                        ("Done.", []), ("Done.", []))
    assert sorted(entry_states(workspace).values()) == [contract.FAILED, contract.PASSED]
    assert answer.startswith("Not done:") and "2 failed" in answer.splitlines()[0]


def test_a_long_list_of_checks_in_the_final_line_is_cut(tmp_path):
    entries = [{"command": f"tool{number} .", "kind": contract.LINT, "state": contract.UNRUN} for number in range(7)]
    line = contract.statement_for(entries)
    assert line.count("`") == contract.MAX_LISTED * 2 and line.endswith("and 3 more.")


def test_a_check_that_ran_in_a_background_job_counts_at_the_step_it_started(tmp_path):
    workspace = project_with(tmp_path, pytest=PASSING)
    started = ("", [call("run_command", "b1", command=TEST_COMMAND, background=True)])
    read = ("", [call("command_output", "b2", job="1", wait_seconds=10)])
    read_again = ("", [call("command_output", "b3", job="1", wait_seconds=1)])
    answer, _messages, _brain = turn_in(workspace, EDIT, started, SECOND_EDIT, read, read_again, ("Done.", []),
                                        ("Done.", []), ("Done.", []), ("Done.", []))
    assert list(entry_states(workspace).values()) == [contract.UNRUN]
    assert answer.startswith("Not done:") and contract.NOT_RUN in answer.splitlines()[0]


def test_a_background_check_started_after_the_last_edit_counts_when_read(tmp_path):
    workspace = project_with(tmp_path, pytest=PASSING)
    started = ("", [call("run_command", "b1", command=TEST_COMMAND, background=True)])
    read = ("", [call("command_output", "b2", job="1", wait_seconds=10)])
    answer, _messages, _brain = turn_in(workspace, EDIT, started, read, ("All good.", []))
    assert list(entry_states(workspace).values()) == [contract.PASSED] and answer == "All good."


def test_a_command_that_could_not_run_is_said_once_and_does_not_burn_send_backs(tmp_path):
    if ON_WINDOWS:
        pytest.skip("shell script")
    script = tmp_path / "golangci-lint"
    script.write_text("#!/bin/sh\nexit 127\n")
    script.chmod(0o755)
    workspace = ruled_workspace(tmp_path)
    answer, messages, _brain = turn_in(workspace, EDIT, run("./golangci-lint run"), ("Done.", []), ("Done.", []),
                                       ("Done.", []), ("Done.", []))
    requests = contract_requests(messages)
    assert len(requests) == 1 and contract.COULD_NOT_RUN_NOTE in requests[0]
    assert answer.startswith("Not done:") and contract.COULD_NOT_RUN_NOTE in answer.splitlines()[0]
    assert list(entry_states(workspace).values()) == [contract.COULD_NOT_RUN]


def test_a_failing_test_the_finish_check_already_followed_up_is_not_sent_back_again(tmp_path):
    workspace = project_with(tmp_path, pytest=FAILING)
    workspace.finish_check = finish.FinishCheck()
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), ("Done.", []), ("Done.", []))
    assert contract_requests(messages) == [] and answer.startswith("Not done:")


def test_a_file_changed_only_by_a_command_counts_as_a_change(tmp_path):
    workspace = project_with(tmp_path, ruff=LINT_FAILING)
    answer, messages, _brain = turn_in(workspace, run(WRITE_APP, "w1"), run(LINT_COMMAND, "l1"), ("Done.", []),
                                       ("Done.", []), ("Done.", []), ("Done.", []))
    assert not checks.contract_is_green(workspace)
    assert len(contract_requests(messages)) == 2 and answer.startswith("Not done:")


def test_a_command_that_changes_nothing_is_not_a_change(tmp_path):
    workspace = project_with(tmp_path, ruff=LINT_FAILING)
    answer, messages, _brain = turn_in(workspace, run(LINT_COMMAND, "l1"), ("Lint fails.", []))
    assert answer == "Lint fails." and contract_requests(messages) == []


def conversation_with_rules(project):
    session = scripted.session_for(project, scripted.ScriptedBrain([]))
    session.workspace.rules = rules.Rules()
    return session


def carried_commands(session):
    return sorted(run.command for run in checks.known_checks(session.workspace).values())


def remembered_a_check(session, command):
    checks.start_turn(session.workspace)
    contract.noted(checks.current_turn(session.workspace).declared, command, "", "ok\n[exit code 0]", 1, 0)


def test_clearing_the_conversation_forgets_the_carried_checks(project):
    session = conversation_with_rules(project)
    remembered_a_check(session, LINT_COMMAND)
    assert carried_commands(session) == [LINT_COMMAND]
    session.clear()
    assert carried_commands(session) == []


def test_resuming_another_conversation_forgets_the_carried_checks(project):
    saved = saved_with_old_prompt(project)
    session = conversation_with_rules(project)
    session.personal = project.parent
    remembered_a_check(session, LINT_COMMAND)
    session.command(f"/resume {saved.id}")
    assert carried_commands(session) == []


def test_rewinding_trims_the_carried_checks_to_what_was_known_before_that_request(project):
    brain = scripted.ScriptedBrain([[("run_command", {"command": TEST_COMMAND})], "ok",
                                    [("run_command", {"command": LINT_COMMAND})], "ok"])
    (project / "pytest.py").write_text(PASSING)
    (project / "ruff.py").write_text(PASSING)
    session = scripted.session_for(project, brain)
    session.workspace.rules = rules.Rules()
    session.ask("run the tests")
    session.ask("run the lint")
    assert carried_commands(session) == sorted([TEST_COMMAND, LINT_COMMAND])
    session.rewind("2")
    assert carried_commands(session) == [TEST_COMMAND]
    session.rewind("1")
    assert carried_commands(session) == []


def test_the_result_is_red_in_json_when_a_failing_check_ran_in_a_request_that_changed_nothing(ready, monkeypatch,
                                                                                                capsys):
    (ready / "pytest.py").write_text(FAILING)
    monkeypatch.setattr(cli.brain, "Brain", scripted_client(run(TEST_COMMAND), *[("It fails.", [])] * 4))
    code = cli.main(["-p", "run the tests", "--output-format", "json", "--permission-mode", "allow-all",
                     "--require-green-checks"])
    result = printed_result(capsys)
    assert code == cli.CHECKS_NOT_GREEN and result["checks_green"] is False
    assert result["result"] == "It fails."


def test_a_command_edit_then_a_failing_test_is_red_in_the_exit_code(ready, monkeypatch, capsys):
    (ready / "pytest.py").write_text(FAILING)
    monkeypatch.setattr(cli.brain, "Brain", scripted_client(run(WRITE_APP, "w1"), run(TEST_COMMAND), ("Done.", []),
                                                            ("Done.", []), ("Done.", [])))
    code = cli.main(["-p", "fix it", "--output-format", "json", "--permission-mode", "allow-all",
                     "--require-green-checks"])
    result = printed_result(capsys)
    assert code == cli.CHECKS_NOT_GREEN and result["checks_green"] is False
    assert result["result"].startswith("Not done:")
