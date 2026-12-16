import json

import pytest

from arty_cli import agent, checks, cli, contract, permissions, rules
from tests.portable import python_call
from tests.test_checks import ScriptedBrain, Screen, call, ruled_workspace
from tests.test_cli import FakeBrain, ready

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


def project(tmp_path, **programs):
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
])
def test_which_commands_are_checks_and_of_what_kind(command, kind):
    assert contract.kind_of(command) == kind


def test_a_claim_with_a_failing_check_is_blocked_and_reported(tmp_path):
    workspace = project(tmp_path, pytest=FAILING)
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), ("Done.", []), ("Done.", []), ("Done.", []),
                                       ("Done.", []))
    assert len(contract_requests(messages)) == 2
    assert "is failing (" in contract_requests(messages)[0] and "2 failed, 3 passed" in contract_requests(messages)[0]
    assert answer.startswith("Not done:") and "pytest" in answer.splitlines()[0] and answer.endswith("Done.")


def test_a_claim_with_a_check_unrun_after_an_edit_is_blocked(tmp_path):
    workspace = project(tmp_path, pytest=PASSING, ruff=PASSING)
    answer, messages, _brain = turn_in(workspace, EDIT, run(LINT_COMMAND), SECOND_EDIT, run(TEST_COMMAND, "r2"),
                                       ("Done.", []), ("Done.", []), ("Done.", []), ("Done.", []))
    [first, _second] = contract_requests(messages)
    assert "ruff" in first and contract.NOT_RUN in first and "pytest" not in first
    assert answer.startswith("Not done:") and contract.NOT_RUN in answer.splitlines()[0]


def test_passing_checks_after_the_last_edit_allow_done(tmp_path):
    workspace = project(tmp_path, pytest=PASSING, ruff=PASSING, build=PASSING)
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), run(LINT_COMMAND, "r2"),
                                       run(BUILD_COMMAND, "r3"), ("All good.", []))
    assert answer == "All good." and contract_requests(messages) == []
    assert checks.contract_is_green(workspace)
    assert [entry["state"] for entry in checks.contract_entries(workspace)] == [contract.PASSED] * 3


def test_fixing_the_check_after_the_existing_send_back_ends_the_turn_normally(tmp_path):
    workspace = project(tmp_path, pytest=FAILING)
    fix = run(python_call("-c", f"open('pytest.py', 'w').write({PASSING!r})"), "f1")
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), ("Done.", []), fix,
                                       run(TEST_COMMAND, "r2"), ("Fixed.", []))
    assert answer == "Fixed." and contract_requests(messages) == []


def test_a_failing_lint_or_build_blocks_as_well(tmp_path):
    workspace = project(tmp_path, ruff=LINT_FAILING)
    answer, messages, _brain = turn_in(workspace, EDIT, run(LINT_COMMAND), ("Done.", []), ("Done.", []),
                                       ("Done.", []), ("Done.", []))
    assert "E999 broken" in contract_requests(messages)[0] and answer.startswith("Not done:")


def test_the_rounds_are_bounded(tmp_path):
    workspace = project(tmp_path, pytest=FAILING)
    replies = [EDIT, run(TEST_COMMAND)] + [("Done.", [])] * 12
    answer, messages, scripted = turn_in(workspace, *replies)
    assert len(contract_requests(messages)) == 2
    assert len(scripted.replies) > 0 and answer.startswith("Not done:")


def test_a_report_that_says_it_is_unverified_or_blocked_is_left_as_written(tmp_path):
    workspace = project(tmp_path, pytest=FAILING)
    report = "Outcome: BLOCKED, two tests fail because the spec contradicts itself."
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), (report, []), (report, []), (report, []))
    assert contract_requests(messages) == []
    assert answer == report
    assert not checks.contract_is_green(workspace)


def test_plan_mode_is_untouched(tmp_path):
    workspace = project(tmp_path, pytest=FAILING)
    checks.start_turn(workspace)
    turn = checks.current_turn(workspace)
    turn.changed_at = 1
    contract.noted(turn.declared, TEST_COMMAND, "=== 2 failed ===\n[exit code 1]", 2)
    messages = []
    assert checks.contract_sent_back(workspace, True, messages, "Done.") is False and messages == []
    assert checks.contract_statement(workspace, True, "Done.") == ""
    assert checks.contract_sent_back(workspace, False, messages, "Done.") is True


def test_a_turn_that_changes_nothing_is_not_forced_to_run_checks(tmp_path):
    workspace = project(tmp_path, pytest=FAILING)
    answer, messages, _brain = turn_in(workspace, run(TEST_COMMAND), ("They fail: two tests.", []))
    assert answer == "They fail: two tests." and contract_requests(messages) == []
    assert checks.contract_is_green(workspace)
    assert [entry["state"] for entry in checks.contract_entries(workspace)] == [contract.FAILED]


def test_a_turn_with_no_checks_declared_keeps_the_earlier_behaviour(tmp_path):
    workspace = project(tmp_path)
    answer, messages, _brain = turn_in(workspace, EDIT, run(python_call("-c", "print(1)")), ("Done.", []))
    assert answer == "Done." and contract_requests(messages) == []


def test_a_check_known_from_an_earlier_request_must_run_again_after_a_new_edit(tmp_path):
    workspace = project(tmp_path, pytest=PASSING)
    first, _messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), ("Done.", []))
    assert first == "Done."
    answer, messages, _brain = turn_in(workspace, SECOND_EDIT, ("Done.", []), ("Done.", []), ("Done.", []),
                                       ("Done.", []))
    assert contract.NOT_RUN in contract_requests(messages)[0] and answer.startswith("Not done:")


def test_the_rules_being_off_switches_the_contract_off(tmp_path):
    workspace = project(tmp_path, pytest=FAILING)
    workspace.rules = rules.Rules(rules.TELL_ONLY)
    answer, messages, _brain = turn_in(workspace, EDIT, run(TEST_COMMAND), ("Done.", []))
    assert answer == "Done." and checks.contract_entries(workspace) == []


def test_a_long_run_of_distinct_checks_is_capped(tmp_path):
    declared = {}
    for number in range(contract.MAX_DECLARED + 5):
        contract.noted(declared, f"pytest tests/test_{number}.py", "1 passed\n[exit code 0]", number + 1)
    assert len(declared) == contract.MAX_DECLARED


def test_a_stopped_check_counts_as_failing(tmp_path):
    declared = {}
    contract.noted(declared, "pytest", "[stopped after 120 s]", 5)
    assert declared["pytest"].failed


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
