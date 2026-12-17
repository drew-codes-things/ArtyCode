import json
import os
import shutil
import subprocess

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
    contract.noted(turn.declared, LINT_COMMAND, "", "app.py:1: E999\n[exit code 1]", 2)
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
    declared = contract.Declared()
    tools_ = sorted(contract.LINT_PROGRAMS)
    for number, program in enumerate(tools_):
        contract.noted(declared, f"{program} .", "", "ok\n[exit code 0]", number + 1)
    assert len(declared) == contract.MAX_DECLARED
    assert ("", f"{tools_[-1]} .") in declared and ("", f"{tools_[0]} .") not in declared


def test_a_stopped_check_counts_as_failing():
    declared = contract.Declared()
    contract.noted(declared, "pytest", "", "[stopped after 120 s]", 5)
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
    contract.noted(checks.current_turn(session.workspace).declared, command, "", "ok\n[exit code 0]", 1)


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


FAILS_ON_A = "import sys\nbad = any(word.endswith('a.py') for word in sys.argv)\nprint('=== 2 failed ===' if bad else '=== 1 passed ===')\nraise SystemExit(1 if bad else 0)\n"
WRITES_COVERAGE = "open('.coverage', 'w').write('data')\nprint('=== 1 passed ===')\n"
WRITES_OUTPUT = "import os\nos.makedirs('lib', exist_ok=True)\nopen('lib/out.js', 'w').write('built')\n"
NEEDS_GIT = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def narrow_run(*words, call_id="n1"):
    return run(python_call("-m", "pytest", *words), call_id)


def not_done_line(answer):
    assert answer.startswith("Not done:")
    return answer.splitlines()[0]


def test_a_failing_run_is_not_dropped_by_a_narrower_pass_after_an_edit(tmp_path):
    workspace = project_with(tmp_path, pytest=BY_ARGUMENTS)
    answer, _messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), SECOND_EDIT, narrow_run("-k", "one"),
                                        ("All fixed.", []), ("All fixed.", []), ("All fixed.", []))
    assert contract.NOT_RUN in not_done_line(answer) and TEST_COMMAND in not_done_line(answer)
    assert not checks.contract_is_green(workspace)


def test_a_failing_file_is_not_dropped_by_a_passing_other_file(tmp_path):
    workspace = project_with(tmp_path, pytest=FAILS_ON_A)
    answer, _messages, _brain = turn_in(workspace, EDIT, narrow_run("tests/a.py"), SECOND_EDIT,
                                        narrow_run("tests/b.py", call_id="n2"), ("Done.", []), ("Done.", []),
                                        ("Done.", []))
    assert "tests/a.py" in not_done_line(answer)


def test_a_failing_check_run_with_cd_is_not_dropped_by_the_same_tool_at_the_root(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "pytest.py").write_text(FAILING)
    workspace = project_with(tmp_path, pytest=PASSING)
    in_sub = run(f"cd sub && {TEST_COMMAND}", "s1")
    answer, _messages, _brain = turn_in(workspace, EDIT, in_sub, SECOND_EDIT, run(TEST_COMMAND, "r2"),
                                        ("Done.", []), ("Done.", []), ("Done.", []))
    assert "(in sub)" in not_done_line(answer)
    assert {entry.get("cwd", "") for entry in checks.contract_entries(workspace)} == {"", "sub"}


def test_a_failure_carried_from_the_last_request_is_not_dropped_by_a_narrower_pass(tmp_path):
    workspace = project_with(tmp_path, pytest=BY_ARGUMENTS)
    turn_in(workspace, run(TEST_COMMAND), ("Outcome: BLOCKED, two tests fail.", []))
    answer, _messages, _brain = turn_in(workspace, EDIT, narrow_run("-k", "one"), ("Done.", []), ("Done.", []),
                                        ("Done.", []))
    assert contract.NOT_RUN in not_done_line(answer) and TEST_COMMAND in not_done_line(answer)


def test_the_failing_check_leaves_only_when_the_same_command_in_the_same_folder_passes(tmp_path):
    workspace = project_with(tmp_path, pytest=BY_ARGUMENTS)
    fix = run(python_call("-c", "open('pytest.py', 'w').write('print(1)')"), "f1")
    answer, _messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), fix, run(TEST_COMMAND, "r2"),
                                        ("Fixed.", []))
    assert answer == "Fixed." and checks.contract_is_green(workspace)


def test_a_check_that_writes_files_does_not_make_a_tests_only_request_a_changed_one(tmp_path):
    workspace = project_with(tmp_path, pytest=WRITES_COVERAGE)
    answer, messages, _brain = turn_in(workspace, run(TEST_COMMAND), ("All pass.", []))
    assert answer == "All pass." and sent_back_texts_of(messages) == []
    assert checks.contract_is_green(workspace) and checks.current_turn(workspace).changed_at == 0


def sent_back_texts_of(messages):
    return [m["content"] for m in messages if m["role"] == "user" and m["content"].startswith(checks.FINISH_LEAD)]


def test_two_checks_that_write_files_do_not_make_each_other_unrun(tmp_path):
    workspace = project_with(tmp_path, pytest=WRITES_COVERAGE, build=WRITES_OUTPUT)
    replies = [EDIT]
    for number in range(4):
        replies += [run(TEST_COMMAND, f"t{number}"), run(BUILD_COMMAND, f"b{number}")]
    answer, _messages, _brain = turn_in(workspace, *replies, ("All good.", []))
    assert answer == "All good." and checks.contract_is_green(workspace)
    assert sorted(entry_states(workspace).values()) == [contract.PASSED, contract.PASSED]


def git_project(tmp_path, **programs):
    workspace = project_with(tmp_path, **programs)
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text("name: one\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    identity = ["-c", "user.name=tester", "-c", "user.email=tester@example.invalid"]
    for words in (["init", "-q"], ["add", "."], [*identity, "commit", "-q", "-m", "start"]):
        subprocess.run(["git", *words], cwd=tmp_path, check=True, capture_output=True)
    return workspace


@NEEDS_GIT
def test_a_command_edit_inside_a_dot_folder_counts_as_a_change_in_a_git_project(tmp_path):
    workspace = git_project(tmp_path, ruff=LINT_FAILING)
    edit = run(python_call("-c", "open('.github/workflows/ci.yml', 'w').write('name: three\\n')"), "w1")
    answer, messages, _brain = turn_in(workspace, edit, run(LINT_COMMAND, "l1"), ("Done.", []), ("Done.", []),
                                       ("Done.", []), ("Done.", []))
    assert answer.startswith("Not done:") and len(contract_requests(messages)) == 2


@NEEDS_GIT
def test_in_a_git_project_a_check_writing_files_is_not_a_change_and_ignored_files_are_not_seen(tmp_path):
    workspace = git_project(tmp_path, pytest=WRITES_COVERAGE)
    (tmp_path / ".gitignore").write_text("cache.bin\n")
    writes_ignored = run(python_call("-c", "open('cache.bin', 'w').write('x')"), "w1")
    answer, _messages, _brain = turn_in(workspace, writes_ignored, run(TEST_COMMAND), ("All pass.", []))
    assert answer == "All pass." and checks.current_turn(workspace).changed_at == 0


@NEEDS_GIT
def test_a_second_edit_of_an_already_modified_file_is_seen_in_a_git_project(tmp_path):
    workspace = git_project(tmp_path, ruff=LINT_FAILING)
    edit = lambda text, number: run(python_call("-c", f"open('app.py', 'w').write({text!r})"), f"w{number}")
    turn_in(workspace, edit("x = 1\n", 1), ("Fine.", []))
    turn_in(workspace, edit("x = 22222\n", 2), run(LINT_COMMAND, "l1"), ("Done.", []), ("Done.", []), ("Done.", []),
            ("Done.", []))
    assert checks.current_turn(workspace).changed_at > 0


def test_a_failing_check_evicted_by_the_cap_keeps_the_run_red_until_it_passes():
    declared = contract.Declared()
    programs = sorted(contract.LINT_PROGRAMS)
    for number, program in enumerate(programs):
        contract.noted(declared, f"{program} .", "", "bad\n[exit code 1]", number + 1)
    assert len(declared) == contract.MAX_DECLARED
    entries = contract.report(declared, 0)
    dropped = [entry for entry in entries if entry["summary"] == contract.DROPPED_NOTE]
    evicted = programs[:len(programs) - contract.MAX_DECLARED]
    assert [entry["command"] for entry in dropped] == [f"{program} ." for program in evicted]
    assert not contract.is_green(declared, 0)
    contract.noted(declared, f"{programs[0]} .", "", "ok\n[exit code 0]", 99)
    still_dropped = [entry["command"] for entry in contract.report(declared, 0)
                     if entry["summary"] == contract.DROPPED_NOTE]
    assert still_dropped == [f"{program} ." for program in evicted[1:]]


def test_a_failing_test_in_another_folder_is_not_covered_by_the_follow_up_of_the_root_one(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "pytest.py").write_text(FAILING)
    workspace = project_with(tmp_path, pytest=FAILING)
    workspace.finish_check = finish.FinishCheck()
    in_sub = ("", [call("run_command", "s1", command=TEST_COMMAND, cwd="sub")])
    answer, messages, _brain = turn_in(workspace, EDIT, in_sub, run(TEST_COMMAND, "r2"), ("Done.", []),
                                       ("Done.", []), ("Done.", []), ("Done.", []))
    assert any("(in sub)" in request for request in contract_requests(messages))
    assert answer.startswith("Not done:")


def test_a_job_started_in_an_earlier_request_and_read_now_is_recorded(tmp_path):
    workspace = project_with(tmp_path, pytest=PASSING)
    started = ("", [call("run_command", "b1", command=TEST_COMMAND, background=True)])
    turn_in(workspace, started, ("Started.", []))
    read = ("", [call("command_output", "b2", job="1", wait_seconds=10)])
    answer, _messages, _brain = turn_in(workspace, read, ("It passed.", []))
    assert list(entry_states(workspace).values()) == [contract.PASSED] and answer == "It passed."


def test_a_job_from_an_earlier_request_read_after_an_edit_is_unrun(tmp_path):
    workspace = project_with(tmp_path, pytest=PASSING)
    started = ("", [call("run_command", "b1", command=TEST_COMMAND, background=True)])
    turn_in(workspace, started, ("Started.", []))
    read = ("", [call("command_output", "b2", job="1", wait_seconds=10)])
    answer, _messages, _brain = turn_in(workspace, EDIT, read, ("Done.", []), ("Done.", []), ("Done.", []),
                                        ("Done.", []))
    assert list(entry_states(workspace).values()) == [contract.UNRUN] and answer.startswith("Not done:")


FIXING_RUFF = "import sys\nif '--fix' in sys.argv:\n    open('app.py', 'w').write('broken = (')\nprint('ok')\n"
NEW_FILE = ("", [call("write_file", "e3", path="new.py", content="z = 1\n")])
IDENTITY = "git -c user.name=tester -c user.email=tester@example.invalid"


def in_git(tmp_path, *words):
    subprocess.run(["git", "-c", "user.name=tester", "-c", "user.email=tester@example.invalid", *words], cwd=tmp_path,
                   check=True, capture_output=True)


def other_branch(tmp_path):
    in_git(tmp_path, "checkout", "-q", "-b", "other")
    (tmp_path / "app.py").write_text("broken = (")
    in_git(tmp_path, "commit", "-qam", "other")
    in_git(tmp_path, "checkout", "-q", "-")


def finished_green(workspace, answer, said):
    return answer == said and checks.contract_is_green(workspace)


@NEEDS_GIT
def test_switching_branch_counts_as_a_change(tmp_path):
    workspace = git_project(tmp_path, pytest=PASSING)
    other_branch(tmp_path)
    answer, _messages, _brain = turn_in(workspace, run(TEST_COMMAND), run("git checkout -q other", "g1"),
                                        ("Done.", []), ("Done.", []), ("Done.", []), ("Done.", []))
    assert contract.NOT_RUN in not_done_line(answer)


@NEEDS_GIT
def test_an_edit_and_commit_in_one_command_counts_as_a_change(tmp_path):
    workspace = git_project(tmp_path, pytest=PASSING)
    edit_and_commit = run(f"{python_call('-c', 'open(chr(97) + chr(112) + chr(112) + chr(46) + chr(112) + chr(121), chr(119)).write(chr(98))')} && {IDENTITY} commit -qam wip", "g1")
    answer, _messages, _brain = turn_in(workspace, run(TEST_COMMAND), edit_and_commit, ("Done.", []), ("Done.", []),
                                        ("Done.", []))
    assert contract.NOT_RUN in not_done_line(answer)


@NEEDS_GIT
def test_committing_what_was_already_checked_is_not_a_change(tmp_path):
    workspace = git_project(tmp_path, pytest=PASSING)
    answer, _messages, _brain = turn_in(workspace, NEW_FILE, run(TEST_COMMAND), run(f"git add -A && {IDENTITY} commit -qm x", "g1"),
                                        ("All good.", []))
    assert finished_green(workspace, answer, "All good.")


@NEEDS_GIT
def test_a_check_that_rewrites_a_tracked_file_is_a_change_in_a_git_project(tmp_path):
    workspace = git_project(tmp_path, pytest=PASSING, ruff=FIXING_RUFF)
    fixing = run(python_call("-m", "ruff", "check", "--fix", "."), "l1")
    answer, _messages, _brain = turn_in(workspace, run(TEST_COMMAND), fixing, ("Done.", []), ("Done.", []),
                                        ("Done.", []))
    assert TEST_COMMAND in not_done_line(answer) and contract.NOT_RUN in not_done_line(answer)


@NEEDS_GIT
def test_a_check_followed_by_an_edit_in_one_command_makes_an_earlier_build_unrun(tmp_path):
    workspace = git_project(tmp_path, pytest=PASSING, build=PASSING)
    check_then_edit = run(f"{TEST_COMMAND} && {python_call('-c', 'open(chr(97) + chr(112) + chr(112) + chr(46) + chr(112) + chr(121), chr(119)).write(chr(98))')}", "c1")
    answer, _messages, _brain = turn_in(workspace, run(BUILD_COMMAND), check_then_edit, ("Done.", []), ("Done.", []),
                                        ("Done.", []))
    assert "-m build" in not_done_line(answer) and contract.NOT_RUN in not_done_line(answer)


REWRITES_SNAP_A = "open('snap_a.txt', 'w').write('A\\n')\nprint('=== 1 passed ===')\n"
REWRITES_SNAP_B = "open('snap_b.txt', 'w').write('B\\n')\n"


def committed_outputs_project(tmp_path):
    (tmp_path / "snap_a.txt").write_text("A\n")
    (tmp_path / "snap_b.txt").write_text("B\n")
    return git_project(tmp_path, pytest=REWRITES_SNAP_A, build=REWRITES_SNAP_B)


def alternating_runs(rounds):
    replies = []
    for number in range(rounds):
        replies += [run(TEST_COMMAND, f"t{number}"), run(BUILD_COMMAND, f"b{number}")]
    return replies


@NEEDS_GIT
def test_two_checks_rewriting_committed_files_with_the_same_content_stay_green_after_an_edit(tmp_path):
    workspace = committed_outputs_project(tmp_path)
    answer, _messages, _brain = turn_in(workspace, NEW_FILE, *alternating_runs(3), ("All good.", []))
    assert finished_green(workspace, answer, "All good.")


@NEEDS_GIT
def test_two_checks_rewriting_committed_files_with_the_same_content_stay_green_without_an_edit(tmp_path):
    workspace = committed_outputs_project(tmp_path)
    answer, _messages, _brain = turn_in(workspace, *alternating_runs(3), ("All good.", []))
    assert finished_green(workspace, answer, "All good.")
    assert checks.current_turn(workspace).changed_at == 0


@NEEDS_GIT
def test_a_check_that_changes_the_content_of_a_committed_file_still_counts(tmp_path):
    workspace = committed_outputs_project(tmp_path)
    (tmp_path / "pytest.py").write_text("open('snap_a.txt', 'w').write('changed\\n')\nprint('=== 1 passed ===')\n")
    in_git(tmp_path, "commit", "-qam", "pytest changes the file")
    answer, _messages, _brain = turn_in(workspace, run(BUILD_COMMAND), run(TEST_COMMAND), ("Done.", []),
                                        ("Done.", []), ("Done.", []), ("Done.", []))
    assert checks.current_turn(workspace).changed_at > 0 and answer.startswith("Not done:")


@NEEDS_GIT
def test_when_there_are_too_many_files_the_untracked_ones_are_dropped_first(tmp_path, monkeypatch):
    git_project(tmp_path)
    for name in ("u1.txt", "u2.txt", "u3.txt"):
        (tmp_path / name).write_text("x")
    monkeypatch.setattr(checks, "MAX_GIT_FILES", 3)
    kept = checks.all_git_files(tmp_path)
    assert {"app.py", ".github/workflows/ci.yml"} <= set(kept) and len(kept) == 3


REVERTS_APP = "open('app.py', 'w').write('x = 1\\n')\nprint('=== 1 passed ===')\n"
CRLF_SNAP_A = "open('snap_a.txt', 'wb').write(b'A\\r\\n')\nprint('=== 1 passed ===')\n"
CRLF_SNAP_B = "open('snap_b.txt', 'wb').write(b'B\\r\\n')\n"


def hidden_edit(tmp_path, mode):
    git_args = {"assume-unchanged": ["update-index", "--assume-unchanged", "app.py"],
                "skip-worktree": ["update-index", "--skip-worktree", "app.py"]}
    if mode == "ignore-stat":
        in_git(tmp_path, "config", "core.ignoreStat", "true")
        in_git(tmp_path, "add", "app.py")
    (tmp_path / "app.py").write_text("x = 2\n")
    if mode in git_args:
        in_git(tmp_path, *git_args[mode])
    if mode == "absent-skip-worktree":
        in_git(tmp_path, "update-index", "--skip-worktree", "app.py")
        (tmp_path / "app.py").unlink()


@NEEDS_GIT
@pytest.mark.parametrize("mode", ["assume-unchanged", "skip-worktree", "ignore-stat", "absent-skip-worktree"])
def test_a_check_that_rewrites_a_file_git_does_not_watch_counts_as_a_change(tmp_path, mode):
    workspace = git_project(tmp_path, pytest=REVERTS_APP, build=PASSING)
    hidden_edit(tmp_path, mode)
    answer, _messages, _brain = turn_in(workspace, run(BUILD_COMMAND), run(TEST_COMMAND), ("Done.", []),
                                        ("Done.", []), ("Done.", []), ("Done.", []))
    assert "-m build" in not_done_line(answer) and contract.NOT_RUN in not_done_line(answer)


@NEEDS_GIT
def test_a_check_that_recreates_a_deleted_tracked_file_counts_as_a_change(tmp_path):
    workspace = git_project(tmp_path, pytest=REVERTS_APP, build=PASSING)
    (tmp_path / "app.py").unlink()
    answer, _messages, _brain = turn_in(workspace, run(BUILD_COMMAND), run(TEST_COMMAND), ("Done.", []),
                                        ("Done.", []), ("Done.", []), ("Done.", []))
    assert "-m build" in not_done_line(answer)


@NEEDS_GIT
def test_crlf_rewrites_of_committed_files_stay_green_with_autocrlf(tmp_path):
    (tmp_path / "snap_a.txt").write_text("A\n")
    (tmp_path / "snap_b.txt").write_text("B\n")
    workspace = git_project(tmp_path, pytest=CRLF_SNAP_A, build=CRLF_SNAP_B)
    in_git(tmp_path, "config", "core.autocrlf", "true")
    answer, _messages, _brain = turn_in(workspace, *alternating_runs(3), ("All good.", []))
    assert finished_green(workspace, answer, "All good.")


def subfolder_project(tmp_path, top_app="x = 1\n", **programs):
    folder = tmp_path / "pkg"
    folder.mkdir(exist_ok=True)
    (tmp_path / "app.py").write_text(top_app)
    (folder / "app.py").write_text("x = 1\n")
    workspace = project_with(folder, **programs)
    for words in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "start"]):
        in_git(tmp_path, *words)
    return workspace


REWRITES_PKG_APP = "open('app.py', 'w').write('x = 7\\n')\nprint('=== 1 passed ===')\n"


@NEEDS_GIT
@pytest.mark.parametrize("dirty, top_app", [(True, "x = 1\n"), (False, "x = 1\n"), (True, "x = 9\n")])
def test_a_project_inside_a_larger_repository_sees_a_check_rewriting_its_file(tmp_path, dirty, top_app):
    workspace = subfolder_project(tmp_path, top_app, pytest=REWRITES_PKG_APP, build=PASSING)
    if dirty:
        (tmp_path / "pkg" / "app.py").write_text("x = 2\n")
    answer, _messages, _brain = turn_in(workspace, run(BUILD_COMMAND), run(TEST_COMMAND), ("Done.", []),
                                        ("Done.", []), ("Done.", []), ("Done.", []))
    assert "-m build" in not_done_line(answer)


@NEEDS_GIT
def test_checks_rewriting_committed_files_with_the_same_content_stay_green_in_a_subfolder_project(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "snap_a.txt").write_text("A\n")
    (tmp_path / "pkg" / "snap_b.txt").write_text("B\n")
    workspace = subfolder_project(tmp_path, pytest=REWRITES_SNAP_A, build=REWRITES_SNAP_B)
    answer, _messages, _brain = turn_in(workspace, *alternating_runs(3), ("All good.", []))
    assert finished_green(workspace, answer, "All good.")


@NEEDS_GIT
def test_a_tracked_file_named_with_quotes_is_hashed_as_itself_not_as_its_twin(tmp_path):
    (tmp_path / '"a.txt"').write_text("one\n")
    (tmp_path / "a.txt").write_text("one\n")
    quoting = "open('\"a.txt\"', 'w').write('two\\n')\nprint('=== 1 passed ===')\n"
    workspace = git_project(tmp_path, pytest=quoting, build=PASSING)
    answer, _messages, _brain = turn_in(workspace, run(BUILD_COMMAND), run(TEST_COMMAND), ("Done.", []),
                                        ("Done.", []), ("Done.", []), ("Done.", []))
    assert "-m build" in not_done_line(answer)


@NEEDS_GIT
def test_the_hashes_match_git_hash_object_run_from_the_subfolder(tmp_path):
    subfolder_project(tmp_path, pytest=PASSING)
    (tmp_path / "pkg" / '"q.txt"').write_text("quoted\n")
    names = ["app.py", "pytest.py", '"q.txt"']
    wanted = {name: subprocess.run(["git", "hash-object", "--", name], cwd=tmp_path / "pkg", capture_output=True,
                                   text=True).stdout.strip() for name in names}
    assert checks.git_hashes(tmp_path / "pkg", names) == wanted


@pytest.mark.skipif(ON_WINDOWS, reason="symlinks")
def test_a_symlink_is_measured_itself_not_by_what_it_points_at(tmp_path):
    (tmp_path / "target.txt").write_text("x" * 100)
    (tmp_path / "link").symlink_to("target.txt")
    assert checks.stat_of(tmp_path / "link")[1] == len("target.txt")


def rewriting(name_literal, text="two\n"):
    return f"open({name_literal}, 'w').write({text!r})\nprint('=== 1 passed ===')\n"


def check_pair_run(workspace):
    return turn_in(workspace, run(BUILD_COMMAND), run(TEST_COMMAND), ("Done.", []), ("Done.", []), ("Done.", []),
                   ("Done.", []))


@NEEDS_GIT
@pytest.mark.skipif(ON_WINDOWS, reason="symlinks")
def test_an_edit_made_through_a_link_to_a_file_outside_the_project_counts(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "shared.py").write_text("x = 1\n")
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "shared.py").symlink_to("../outside/shared.py")
    workspace = git_project(folder, pytest=PASSING, build=PASSING)
    (folder / "tweak.py").write_text("open('shared.py', 'a').write('x = 3\\n')\n")
    tweak = run(python_call("tweak.py"), "w1")
    answer, _messages, _brain = turn_in(workspace, run(BUILD_COMMAND), run(TEST_COMMAND), tweak, ("Done.", []),
                                        ("Done.", []), ("Done.", []), ("Done.", []))
    assert "-m build" in not_done_line(answer)


@pytest.mark.skipif(ON_WINDOWS, reason="symlinks")
def test_a_link_retargeted_to_a_different_file_of_the_same_size_and_time_is_seen(tmp_path):
    (tmp_path / "a.txt").write_text("aaaa")
    (tmp_path / "b.txt").write_text("bbbbbb")
    (tmp_path / "c.txt").write_text("cc")
    link = tmp_path / "link"
    link.symlink_to("a.txt")
    first = checks.stat_of(link)
    link.unlink()
    link.symlink_to("b.txt")
    os.utime(link, ns=(first[0], first[0]), follow_symlinks=False)
    assert checks.stat_of(link) != first


@NEEDS_GIT
def test_a_dirty_file_with_a_line_break_in_its_name_is_seen_when_a_check_rewrites_it(tmp_path):
    (tmp_path / "b\nc.txt").write_text("one\n")
    workspace = git_project(tmp_path, pytest=rewriting("'b\\nc.txt'"), build=PASSING)
    (tmp_path / "b\nc.txt").write_text("edited\n")
    answer, _messages, _brain = check_pair_run(workspace)
    assert "-m build" in not_done_line(answer)


@NEEDS_GIT
def test_a_file_whose_name_ends_in_a_carriage_return_is_seen(tmp_path):
    (tmp_path / "a.txt\r").write_text("one\n")
    workspace = git_project(tmp_path, pytest=rewriting("'a.txt\\r'"), build=PASSING)
    answer, _messages, _brain = check_pair_run(workspace)
    assert "-m build" in not_done_line(answer)


@NEEDS_GIT
@pytest.mark.skipif(ON_WINDOWS, reason="raw byte names")
def test_a_file_whose_name_is_not_valid_text_is_seen(tmp_path):
    scripted.require_raw_byte_names(tmp_path)
    (tmp_path.joinpath(os.fsdecode(b"\xff.txt"))).write_text("one\n")
    workspace = git_project(tmp_path, pytest=rewriting("b'\\xff.txt'"), build=PASSING)
    answer, _messages, _brain = check_pair_run(workspace)
    assert "-m build" in not_done_line(answer)
