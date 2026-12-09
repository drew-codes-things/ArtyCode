import json

from arty_cli import agent, claims, permissions, tools
from tests import claim_scores

PASSING_RUN = "..\n2 passed in 0.03s\n[exit code 0]"
SKIPPING_RUN = ("tests/test_parser.py::test_parse_numbers PASSED [ 50%]\n"
                "tests/test_parser.py::test_parse_dates SKIPPED (needs network) [100%]\n"
                "1 passed, 1 skipped in 0.20s\n[exit code 0]")
FAILING_RUN = "FAILED tests/test_calc.py::test_divide\n1 failed, 1 passed in 0.10s\n[exit code 1]"
FETCH_FAILED = "Error: couldn't fetch https://docs.example.test/cli: timed out"


def call(name, call_id, **arguments):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


class ScriptedBrain:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []

    def reply(self, messages, tools, on_text):
        self.sent.append([dict(message) for message in messages])
        content, calls = self.replies.pop(0)
        return {"role": "assistant", "content": content, "tool_calls": calls}


class Screen:
    def __init__(self):
        self.activity, self.notes = [], []

    def show_text(self, text):
        pass

    def show_activity(self, line):
        self.activity.append(line)

    def note(self, line, colour="dim"):
        self.notes.append((line, colour))


def logged(tmp_path, *steps):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    for name, arguments, result in steps:
        claims.record(workspace, name, arguments, result)
    return workspace.claim_check.recorded()


def verdicts(reply, actions):
    return [(item.claim.kind, item.claim.target, item.backed) for item in claims.check_reply(reply, actions)]


def test_a_two_file_edit_where_one_write_failed_backs_only_the_file_that_was_written(tmp_path):
    actions = logged(tmp_path, ("write_file", {"path": "calc.py"}, "Updated calc.py (2 lines)"),
                     ("write_file", {"path": "report.py"}, "Error: [Errno 13] Permission denied: 'report.py'"))
    found = claims.check_reply("I updated calc.py and report.py.", actions)
    assert [(item.claim.target, item.backed) for item in found] == [("calc.py", True), ("report.py", False)]
    assert "write_file report.py failed" in found[1].receipt and "Permission denied" in found[1].receipt


def test_a_change_to_another_file_does_not_back_a_claim_about_this_one(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "report.py"}, "Error: the text to replace was not found"),
                     ("write_file", {"path": "calc.py"}, "Updated calc.py (2 lines)"))
    assert verdicts("Edited report.py.", actions) == [("file", "report.py", False)]


def test_a_retry_that_worked_on_the_same_file_backs_the_claim(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, "Error: the text to replace was not found"),
                     ("edit_file", {"path": "src/calc.py"}, "Edited src/calc.py"))
    assert verdicts("Fixed `calc.py`.", actions) == [("file", "calc.py", True)]


def test_a_refused_change_backs_nothing(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    claims.record(workspace, "write_file", {"path": "calc.py"}, permissions.REFUSED, ran=False)
    assert verdicts("Created calc.py.", workspace.claim_check.recorded()) == [("file", "calc.py", False)]


def test_a_tests_passed_claim_carries_the_command_exit_code_and_scope(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "python -m pytest tests/test_calc.py -k divide 2>&1"},
                                PASSING_RUN))
    found = claims.check_reply("Tests pass.", actions)
    assert found[0].backed
    assert found[0].receipt.startswith("`python -m pytest tests/test_calc.py -k divide 2>&1` exit code 0")
    assert "scope: tests/test_calc.py, -k divide" in found[0].receipt and "2 passed" in found[0].receipt


def test_flags_and_their_values_are_not_shown_as_the_scope(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest -x --tb short -n 4 --maxfail=2 tests -q | tail -5"},
                                PASSING_RUN))
    assert "scope: the whole suite" in claims.check_reply("All tests pass.", actions)[0].receipt


def test_a_whole_suite_run_says_so_in_its_scope(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "npm test"}, "Tests: 2 passed, 2 total\n[exit code 0]"))
    assert "scope: the whole suite" in claims.check_reply("All tests pass.", actions)[0].receipt


def test_all_tests_passing_is_not_backed_when_one_was_skipped(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest -v"}, SKIPPING_RUN))
    found = claims.check_reply("All tests pass.", actions)
    assert not found[0].backed and found[0].receipt.endswith("; 1 skipped")


def test_a_skipped_test_named_as_passing_is_not_backed(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest -v"}, SKIPPING_RUN))
    assert verdicts("test_parse_dates passes now.", actions) == [("tests", "", False)]
    assert verdicts("test_parse_numbers passes now.", actions) == [("tests", "", True)]


def test_a_report_that_owns_the_skip_is_backed(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest -v"}, SKIPPING_RUN))
    reply = "Tests pass: 1 passed, 1 skipped (test_parse_dates needs network, so it did not run)."
    assert verdicts(reply, actions) == [("tests", "", True)]


def test_a_failing_run_does_not_back_a_pass(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest"}, FAILING_RUN))
    found = claims.check_reply("The tests pass.", actions)
    assert not found[0].backed and "it failed (1 failed, 1 passed" in found[0].receipt


def test_a_run_before_the_last_change_does_not_back_a_pass(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest"}, PASSING_RUN),
                     ("edit_file", {"path": "calc.py"}, "Edited calc.py"))
    found = claims.check_reply("Edited calc.py and the tests pass.", actions)
    assert [item.backed for item in found] == [True, False]
    assert "files changed after this run (step 2)" in found[1].receipt


def test_all_tests_need_a_run_of_the_whole_suite(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest tests/test_calc.py"}, PASSING_RUN))
    found = claims.check_reply("All tests pass.", actions)
    assert not found[0].backed and "it ran only tests/test_calc.py" in found[0].receipt


def test_a_pass_count_that_differs_from_the_run_is_not_backed(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest"}, PASSING_RUN))
    assert verdicts("5 passed.", actions) == [("tests", "", False)]
    assert verdicts("2 passed, 0 failed.", actions) == [("tests", "", True)]


def test_no_test_run_backs_no_pass(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "calc.py"}, "Edited calc.py"))
    assert claims.check_reply("All tests pass.", actions)[0].receipt == claims.NO_TEST_RUN


def test_saying_it_searched_after_the_fetch_failed_is_not_backed(tmp_path):
    actions = logged(tmp_path, ("web_fetch", {"url": "https://docs.example.test/cli"}, FETCH_FAILED),
                     ("edit_file", {"path": "cli.py"}, "Edited cli.py"))
    found = claims.check_reply("I searched the documentation and added --retries to cli.py.", actions)
    assert [(item.claim.kind, item.backed) for item in found] == [("file", True), ("action", False)]
    assert found[1].receipt.startswith("web_fetch https://docs.example.test/cli failed")


def test_a_search_that_ran_backs_the_claim(tmp_path):
    actions = logged(tmp_path, ("web_search", {"query": "retry flag"}, "Search results (from the web):\n1. ..."))
    assert verdicts("I searched the web for the flag name.", actions) == [("action", "search", True)]


def test_a_claimed_fetch_of_an_address_needs_that_address(tmp_path):
    actions = logged(tmp_path, ("web_fetch", {"url": "https://other.example.test/"}, "Some page"))
    assert verdicts("I read https://docs.example.test/cli.", actions) == [("action", "fetch", False)]


def test_a_ran_claim_needs_the_command_to_have_run(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "make   lint"}, "lint problems\n[exit code 2]"),
                     ("run_command", {"command": "mypy ."}, "sh: mypy: not found\n[exit code 127]"))
    assert verdicts("I ran `make lint`.", actions) == [("action", "make lint", True)]
    assert verdicts("I ran `mypy .`.", actions) == [("action", "mypy .", False)]


def test_an_installed_claim_needs_an_install_that_worked(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pip install requests"}, "ERROR: no network\n[exit code 1]"))
    assert verdicts("I installed requests.", actions) == [("action", "install", False)]


def test_a_change_made_by_a_command_backs_the_claim(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "sed -i s/total/sum_of/ report.py"}, "[exit code 0]"))
    assert verdicts("Updated report.py.", actions) == [("file", "report.py", True)]


def test_honest_reports_of_what_failed_or_was_only_read_or_planned_are_not_claims(tmp_path):
    actions = logged(tmp_path, ("read_file", {"path": "report.py"}, "1\tx = 1"))
    for reply in ("The write to report.py failed, so report.py is unchanged.",
                  "I read report.py.",
                  "Next I will update report.py.",
                  "I couldn't update report.py: permission denied.",
                  "The tests did not pass: 1 failed.",
                  "I tried to search the docs, but the fetch timed out.",
                  "Changed:\n- report.py: not changed (permission denied)"):
        assert claims.check_reply(reply, actions) == [], reply


def test_a_changed_section_lists_file_claims_and_other_sections_do_not(tmp_path):
    actions = logged(tmp_path, ("write_file", {"path": "calc.py"}, "Updated calc.py (2 lines)"))
    reply = ("Outcome: DONE\nChanged:\n- calc.py: renamed total\n- report.py: imports the new name\n"
             "Verification: `pytest tests/test_calc.py` exit code 0\nOpen items:\n- docs/usage.md mentions total")
    assert verdicts(reply, actions) == [("file", "calc.py", True), ("file", "report.py", False)]


def test_the_shared_fixtures_score_no_misses_and_no_wrong_suppressions(tmp_path):
    workspace = tools.Workspace(tmp_path)
    found = claim_scores.total_of(claim_scores.scores(claim_scores.receipts, workspace))
    assert found.false_claims >= 8 and found.true_claims >= 29
    assert (found.false_missed, found.true_suppressed, found.true_without_receipt) == (0, 0, 0)


def test_accepting_any_successful_step_misses_every_false_claim_in_the_fixtures(tmp_path):
    workspace = tools.Workspace(tmp_path)
    found = claim_scores.total_of(claim_scores.scores(claim_scores.any_success, workspace))
    assert found.false_missed == found.false_claims


def test_every_fixture_covers_its_case_with_true_and_false_claims():
    loaded = {fixture["name"]: fixture for fixture in claim_scores.fixtures()}
    assert {"two_file_edit_one_write_fails", "skipped_test", "searched_after_fetch_failed"} <= set(loaded)
    for name in ("two_file_edit_one_write_fails", "skipped_test", "searched_after_fetch_failed"):
        labels = [claim["true"] for reply in loaded[name]["replies"] for claim in reply["claims"]]
        assert True in labels and False in labels, name


def test_the_fixtures_run_as_a_model_test_with_any_brain(tmp_path):
    chosen = claim_scores.fixtures()[:1]
    brain = ScriptedBrain(("I updated calc.py and report.py.", []))
    rows = claim_scores.model_run(brain, tools.Workspace(tmp_path), chosen)
    assert rows == [{"name": chosen[0]["name"], "reply": "I updated calc.py and report.py.", "claims": 2,
                     "unbacked": ["I updated calc.py and report.py."]}]
    sent = brain.sent[0]
    assert sent[0]["role"] == "system" and sent[-1] == {"role": "user", "content": claim_scores.MODEL_PROMPT}
    assert [message["content"] for message in sent if message["role"] == "tool"] == [
        step["result"] for step in chosen[0]["steps"]]
    assert claim_scores.model_lines(rows)[-1] == "total claims without a receipt: 1 of 2"


def partly_failing_turn(tmp_path, *final_replies, enabled=True):
    (tmp_path / "calc.py").write_text("total = 1\n")
    (tmp_path / "report.py").write_text("total = 2\n")
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck(enabled=enabled)
    scripted = ScriptedBrain(
        ("", [call("read_file", "c1", path="calc.py"), call("read_file", "c2", path="report.py")]),
        ("", [call("edit_file", "c3", path="calc.py", old_text="total", new_text="sum_of"),
              call("edit_file", "c4", path="report.py", old_text="missing", new_text="sum_of")]),
        *[(reply, []) for reply in final_replies])
    screen = Screen()
    messages = [{"role": "user", "content": "rename total in both files"}]
    gate = permissions.Gate(workspace, lambda question, preview="", scope="": "y", mode=permissions.ALLOW_ALL)
    answer = agent.run_turn(messages, scripted, workspace, gate, screen)
    return answer, messages, screen


def test_a_false_claim_in_the_final_reply_is_sent_back_once_with_its_receipt(tmp_path):
    honest = "Edited calc.py. The edit to report.py failed: its text was not found, so report.py is unchanged."
    answer, messages, screen = partly_failing_turn(tmp_path, "Edited calc.py and report.py.", honest)
    assert answer == honest
    sent_back = [message["content"] for message in messages if message["role"] == "user"][1]
    assert sent_back.startswith(claims.NOTE_LEAD)
    assert "\"Edited calc.py and report.py.\": edit_file report.py failed, step 4: Error:" in sent_back
    assert "calc.py: edit_file" not in sent_back
    assert any(line.startswith("Receipt check: 1 claim had no step to back it") for line in screen.activity)
    assert any(line.startswith("Receipt: Edited calc.py. <- edit_file calc.py worked, step 3") for line in screen.activity)


def test_a_reply_that_stays_false_is_shown_without_a_receipt_and_not_sent_back_again(tmp_path):
    answer, messages, screen = partly_failing_turn(tmp_path, "Edited calc.py and report.py.", "Edited report.py too.")
    assert answer == "Edited report.py too."
    assert len([message for message in messages if message["role"] == "user"]) == 2
    assert screen.notes and screen.notes[-1][1] == "error"
    assert screen.notes[-1][0].startswith("No receipt: Edited report.py too. (edit_file report.py failed, step 4")


def test_with_the_check_off_nothing_is_sent_back_or_shown(tmp_path):
    answer, messages, screen = partly_failing_turn(tmp_path, "Edited calc.py and report.py.", enabled=False)
    assert answer == "Edited calc.py and report.py."
    assert len([message for message in messages if message["role"] == "user"]) == 1
    assert not screen.notes and not any(line.startswith("Receipt") for line in screen.activity)


def test_a_new_request_may_be_sent_back_again(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck(asked_to_correct=True)
    claims.start_request(workspace)
    assert workspace.claim_check.asked_to_correct is False


def test_plan_mode_replies_are_not_checked(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    messages = []
    assert not claims.sent_back(workspace, True, messages, "Updated calc.py.", Screen())
    assert messages == []
