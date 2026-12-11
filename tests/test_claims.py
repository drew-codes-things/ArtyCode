import io
import json

from arty_cli import agent, claims, permissions, screen, tools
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


CLIPBOARD = "\x1b]52;c;cHduZWQ=\x07"
EDIT_FAILED = "Error: the text to replace was not found"
COMMAND_STOPPED = "[stopped after 30 s while still running, so it is not running now. Its output before it was stopped:]\n"


def shown_receipts(reply, actions):
    out, err = io.StringIO(), io.StringIO()
    claims.show_receipts(screen.Terminal(out, err), claims.check_reply(reply, actions))
    return out.getvalue() + err.getvalue()


def test_a_no_receipt_line_never_writes_terminal_sequences_from_a_command_or_the_model(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": f"cat notes{CLIPBOARD}.txt && pytest"},
                                f"{CLIPBOARD}boom\nFAILED x\n1 failed\n[exit code 1]"),
                     ("web_fetch", {"url": "https://example.test/a"}, f"Error: {CLIPBOARD}page said no"))
    written = shown_receipts(f"All tests pass. I fetched https://example.test/a {CLIPBOARD}.", actions)
    assert "No receipt: All tests pass." in written
    assert "\x1b" not in written and "\x07" not in written


def test_a_backed_receipt_line_never_writes_terminal_sequences(tmp_path):
    actions = logged(tmp_path, ("web_fetch", {"url": "https://example.test/b"}, f"Welcome{CLIPBOARD} to the page"))
    written = shown_receipts("I fetched https://example.test/b.", actions)
    assert "Receipt: I fetched" in written and "\x1b" not in written and "\x07" not in written


def test_a_failure_word_after_a_fix_does_not_cancel_the_claim(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    for reply in ("Fixed src/calc.py, which failed on zero.", "Fixed the bug where src/calc.py didn't handle None.",
                  "Updated src/calc.py so it no longer crashes when the input wasn't a number.",
                  "Updated src/calc.py to handle the case that could not be parsed.",
                  "Tests failed, so I fixed src/calc.py."):
        assert verdicts(reply, actions) == [("file", "src/calc.py", False)], reply


def test_a_failure_word_about_the_change_itself_still_cancels_the_claim(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    for reply in ("I couldn't update src/calc.py.", "src/calc.py was not updated.", "The edit to src/calc.py failed.",
                  "I tried to fix src/calc.py.", "Updated a.py and failed to update src/calc.py."):
        assert [item for item in verdicts(reply, actions) if item[1] == "src/calc.py"] == [], reply


def test_a_fix_that_mentions_the_old_failure_still_needs_a_passing_run(tmp_path):
    passing = logged(tmp_path, ("run_command", {"command": "pytest"}, PASSING_RUN))
    failing = logged(tmp_path, ("run_command", {"command": "pytest"}, FAILING_RUN))
    for reply in ("I fixed the failing test, and all tests pass now.",
                  "All tests pass, including the previously failing one."):
        assert verdicts(reply, passing) == [("tests", "", True)], reply
        assert verdicts(reply, failing) == [("tests", "", False)], reply


def test_a_file_named_by_its_absolute_path_is_a_claim(tmp_path):
    failed = logged_in(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    worked = logged_in(tmp_path, ("edit_file", {"path": "src/calc.py"}, "Edited src/calc.py"))
    for reply in (f"Updated {tmp_path}/src/calc.py.", f"Updated `{tmp_path}/src/calc.py`."):
        assert [item[2] for item in verdicts_in(failed, reply)] == [False], reply
        assert [item[2] for item in verdicts_in(worked, reply)] == [True], reply


def test_a_run_that_ran_no_tests_does_not_back_all_tests_pass(tmp_path):
    runs = [("go test ./...", "?   \texample.test/app\t[no test files]\n[exit code 0]"),
            ("make test", "make: Nothing to be done for 'test'.\n[exit code 0]"),
            ("cargo test", "running 0 tests\n\ntest result: ok. 0 passed; 0 failed; 0 ignored\n[exit code 0]"),
            ("npx jest --passWithNoTests", "No tests found, exiting with code 0\n[exit code 0]"),
            ("python -m unittest", "Ran 0 tests in 0.000s\n\nOK\n[exit code 0]")]
    for command, output in runs:
        found = claims.check_reply("All tests pass.", logged(tmp_path, ("run_command", {"command": command}, output)))
        assert not found[0].backed and "it ran no tests" in found[0].receipt, command


def test_a_run_that_ran_some_tests_still_backs_all_tests_pass(tmp_path):
    runs = [("go test ./...", "?   \texample.test/a\t[no test files]\nok  \texample.test/b\t0.1s\n[exit code 0]"),
            ("python -m unittest", "Ran 3 tests in 0.001s\n\nOK\n[exit code 0]"),
            ("mvn -q test", "Tests run: 5, Failures: 0\nBUILD SUCCESS\n[exit code 0]"),
            ("./gradlew test", "BUILD SUCCESSFUL in 2s\n[exit code 0]")]
    for command, output in runs:
        found = claims.check_reply("All tests pass.", logged(tmp_path, ("run_command", {"command": command}, output)))
        assert found[0].backed, command


def test_an_exit_code_printed_by_the_command_does_not_back_a_timed_out_run(tmp_path):
    printed = "12 passed in 1.0s\n[exit code 0]"
    actions = logged(tmp_path, ("run_command", {"command": "pytest"}, COMMAND_STOPPED + printed))
    assert verdicts("All tests pass.", actions) == [("tests", "", False)]
    assert verdicts("I ran `pytest`.", actions) == [("action", "pytest", False)]
    assert actions[0].exit_code is None and not actions[0].succeeded


def test_an_exit_code_printed_in_a_job_that_is_still_running_backs_nothing(tmp_path):
    printed = "12 passed in 1.0s\n[exit code 0]\n[job 1 still running]"
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    workspace.jobs["1"] = type("Job", (), {"command": "pytest"})()
    claims.record(workspace, "command_output", {"job": "1"}, printed)
    actions = workspace.claim_check.recorded()
    assert verdicts("All tests pass.", actions) == [("tests", "", False)]
    assert verdicts("I ran `pytest`.", actions) == [("action", "pytest", False)]


def test_a_stopped_job_does_not_back_a_claim_that_the_command_ran(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    workspace.jobs["1"] = type("Job", (), {"command": "pytest"})()
    claims.record(workspace, "command_output", {"job": "1"}, "partial output\n[job 1 stopped]")
    assert verdicts("I ran `pytest`.", workspace.claim_check.recorded()) == [("action", "pytest", False)]


def test_a_finished_job_and_a_started_background_job_still_back_what_they_did(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    workspace.jobs["1"] = type("Job", (), {"command": "pytest"})()
    claims.record(workspace, "command_output", {"job": "1"}, "2 passed in 0.1s\n[job 1 finished with exit code 0]")
    claims.record(workspace, "run_command", {"command": "npm start", "background": True},
                  "Job 2 started in the background. Read it with command_output, end it with stop_command.")
    actions = workspace.claim_check.recorded()
    assert verdicts("All tests pass.", actions) == [("tests", "", True)]
    assert verdicts("I ran `npm start`.", actions) == [("action", "npm start", True)]


def test_a_fetch_of_the_site_does_not_back_a_claim_about_a_deeper_page_that_failed(tmp_path):
    actions = logged(tmp_path, ("web_fetch", {"url": "https://docs.example.test"}, "Docs home"),
                     ("web_fetch", {"url": "https://docs.example.test/v2/retries"}, "Error: 404"))
    reply = "I read https://docs.example.test/v2/retries and it says --retries is the flag."
    assert verdicts(reply, actions) == [("action", "fetch", False)]


def test_a_fetch_of_the_exact_page_backs_the_claim_after_normalising_the_address(tmp_path):
    actions = logged(tmp_path, ("web_fetch", {"url": "HTTPS://Docs.Example.test/v2/retries/?lang=en#flags"}, "Page"))
    assert verdicts("I read https://docs.example.test/v2/retries.", actions) == [("action", "fetch", True)]


def test_a_search_with_no_query_does_not_back_a_claim_about_a_page(tmp_path):
    actions = logged(tmp_path, ("web_search", {}, "results"))
    assert verdicts("I fetched https://docs.example.test/v2.", actions) == [("action", "fetch", False)]


def test_instructions_quotes_and_code_blocks_are_not_change_claims(tmp_path):
    actions = logged(tmp_path)
    replies = ["To fix it, update src/calc.py and add a test.", "The README says to edit config.toml before running.",
               "src/calc.py was written to handle money.", "Next, update src/calc.py.",
               "> update config.toml", "```\nUpdated src/calc.py\n```",
               'The commit message says "updated src/calc.py" so use that.']
    for reply in replies:
        assert verdicts(reply, actions) == [], reply


def test_a_report_around_a_code_block_is_still_checked(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    reply = "Here is the call:\n```\nupdate(x)\n```\nI updated src/calc.py."
    assert verdicts(reply, actions) == [("file", "src/calc.py", False)]


def test_base_form_verbs_in_a_changed_list_are_still_claims(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    assert verdicts("Changed:\n- Fix the zero case in src/calc.py", actions) == [("file", "src/calc.py", False)]


def test_common_test_runners_back_a_tests_pass_claim(tmp_path):
    commands = ["mvn -q test", "yarn jest", "pnpm vitest run", "make check", "bash scripts/test.sh", "yarn --silent test",
                "./scripts/test.sh", "npm run test"]
    for command in commands:
        actions = logged(tmp_path, ("run_command", {"command": command}, PASSING_RUN))
        assert verdicts("All tests pass.", actions) == [("tests", "", True)], command


def test_a_build_task_named_check_is_not_a_test_run_outside_make_and_gradle(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "cargo check"}, PASSING_RUN))
    assert verdicts("All tests pass.", actions) == [("tests", "", False)]


def test_a_receipt_hides_a_secret_in_the_command_and_in_the_claim(tmp_path):
    secret = "sk-live-SECRET1234567890abcdef"
    command = f'curl -H "Authorization: Bearer {secret}" https://api.example.test'
    actions = logged(tmp_path, ("run_command", {"command": command}, "Error: could not connect\n[exit code 6]"))
    found = claims.check_reply(f"I ran `{command}`.", actions)
    assert secret not in found[0].receipt
    assert secret not in claims.unbacked_note(found)
    assert secret not in shown_receipts(f"I ran `{command}`.", actions)


def test_a_change_to_a_document_does_not_make_a_test_run_stale(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest"}, PASSING_RUN),
                     ("edit_file", {"path": "README.md"}, "Edited README.md"))
    assert verdicts("All tests pass.", actions) == [("tests", "", True)]
    code = logged(tmp_path, ("run_command", {"command": "pytest"}, PASSING_RUN),
                  ("edit_file", {"path": "calc.py"}, "Edited calc.py"))
    assert verdicts("All tests pass.", code) == [("tests", "", False)]


def test_a_named_script_is_only_part_of_the_suite(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "npm run test:unit"}, PASSING_RUN))
    found = claims.check_reply("All tests pass.", actions)
    assert not found[0].backed and "it ran only test:unit" in found[0].receipt


def test_a_command_claim_needs_the_same_command_not_a_longer_one(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "make clean"}, "removed\n[exit code 0]"),
                     ("run_command", {"command": "pytest -q tests/"}, PASSING_RUN))
    assert verdicts("I ran `make`.", actions) == [("action", "make", False)]
    assert verdicts("I ran `make clean`.", actions) == [("action", "make clean", True)]
    assert verdicts("I ran `pytest`.", actions) == [("action", "pytest", True)]
    assert verdicts("I ran `test`.", actions) == [("action", "test", False)]


def test_forgetting_the_log_drops_the_steps_that_backed_a_claim(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    claims.record(workspace, "edit_file", {"path": "a.py"}, "Edited a.py")
    claims.forget(workspace)
    assert verdicts("Updated a.py.", workspace.claim_check.recorded()) == [("file", "a.py", False)]


def test_an_old_change_still_backs_a_claim_after_many_later_steps(tmp_path):
    steps = [("edit_file", {"path": "src/a.py"}, "Edited src/a.py")]
    steps += [("read_file", {"path": f"src/r{number}.py"}, "x") for number in range(claims.MAX_ACTIONS + 20)]
    actions = logged(tmp_path, *steps)
    assert len(actions) <= claims.MAX_ACTIONS + 1
    assert verdicts("Updated src/a.py.", actions) == [("file", "src/a.py", True)]


def test_more_common_wording_is_found(tmp_path):
    failed = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    for reply in ("I adjusted src/calc.py.", "I tweaked src/calc.py.", "I've revised src/calc.py."):
        assert verdicts(reply, failed) == [("file", "src/calc.py", False)], reply


def logged_in(tmp_path, *steps):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    for name, arguments, result in steps:
        claims.record(workspace, name, arguments, result)
    return workspace


def verdicts_in(workspace, reply):
    found = claims.check_reply(reply, workspace.claim_check.recorded(), workspace)
    return [(item.claim.kind, item.claim.target, item.backed) for item in found]


def test_a_malformed_address_in_a_fetch_or_the_reply_never_ends_the_turn(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    scripted = ScriptedBrain(("", [call("web_fetch", "c1", url="http://[docs.example.test/cli")]),
                             ("I read https://docs.example.test/cli instead and I read https://[oops/x too.", []),
                             ("The address was malformed, so I read nothing.", []),
                             ("I read https://docs.example.test/cli again.", []),
                             ("I did not read it again.", []))
    gate = permissions.Gate(workspace, lambda question, preview="", scope="": "y", mode=permissions.ALLOW_ALL)
    messages = [{"role": "user", "content": "check the docs"}]
    agent.run_turn(messages, scripted, workspace, gate, Screen())
    again = [{"role": "user", "content": "and again"}]
    assert agent.run_turn(again, scripted, workspace, gate, Screen()) == "I did not read it again."


def test_the_same_page_written_another_way_still_backs_a_fetch_claim(tmp_path):
    for fetched in ("http://docs.ex.test/v2", "https://docs.ex.test:443/v2", "https://www.docs.ex.test/v2/"):
        actions = logged(tmp_path, ("web_fetch", {"url": fetched}, "Page"))
        assert verdicts("I read https://docs.ex.test/v2.", actions) == [("action", "fetch", True)], fetched


def test_an_address_with_brackets_is_read_whole_and_every_address_in_a_clause_is_checked(tmp_path):
    page = "https://en.wikipedia.org/wiki/Foo_(bar)"
    actions = logged(tmp_path, ("web_fetch", {"url": page}, "Page"), ("web_fetch", {"url": "https://ok.test/a"}, "Page"),
                     ("web_fetch", {"url": "https://bad.test/b"}, "Error: 404"))
    assert verdicts(f"I read {page}.", actions) == [("action", "fetch", True)]
    both = verdicts("I read https://ok.test/a and https://bad.test/b.", actions)
    assert both == [("action", "fetch", True), ("action", "fetch", False)]


def test_a_passive_report_with_a_purpose_is_still_a_claim(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    for reply in ("src/calc.py was updated to use Decimal.", "src/calc.py has been changed to return 0 on empty input.",
                  "src/calc.py is now fixed to handle None.", "src/calc.py has been refactored to remove the global."):
        assert verdicts(reply, actions) == [("file", "src/calc.py", False)], reply


def test_a_first_person_report_with_an_auxiliary_is_still_a_claim(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    for reply in ("I was able to update src/calc.py.", "I managed to fix src/calc.py.", "I used sed to update src/calc.py."):
        assert verdicts(reply, actions) == [("file", "src/calc.py", False)], reply


def test_a_reporting_word_earlier_in_the_clause_does_not_hide_a_claim(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    for reply in ("Per your notes, I updated src/calc.py.", "As the error said, I updated src/calc.py.",
                  "As the README explains, I updated src/calc.py.",
                  "The issue mentions a crash on zero, so I fixed src/calc.py."):
        assert verdicts(reply, actions) == [("file", "src/calc.py", False)], reply


def test_a_quoted_summary_and_a_block_quote_and_an_unclosed_fence_do_not_hide_a_claim(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    replies = ['Done: "Updated src/calc.py and added a guard."', "> Updated src/calc.py.",
               "```\nupdate(x)\nI updated src/calc.py.", 'I said "all good" and I updated src/calc.py.']
    for reply in replies:
        assert verdicts(reply, actions) == [("file", "src/calc.py", False)], reply


def test_a_closed_fence_still_hides_its_contents(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    assert verdicts("```\nI updated src/calc.py.\n```", actions) == []


def test_lint_and_build_reports_are_not_test_claims(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "ruff check ."}, "All checks passed!\n[exit code 0]"))
    for reply in ("All checks pass.", "I ran `npm run build` and everything succeeded.", "Everything is green.",
                  "The type checks pass."):
        assert all(item[0] != "tests" for item in verdicts(reply, actions)), reply


def test_passing_runs_from_other_runners_are_not_ran_no_tests(tmp_path):
    runs = [("dotnet test", "Passed!  - Failed:     0, Passed:    12, Skipped:     0, Total:    12"),
            ("swift test", "Executed 12 tests, with 0 failures (0 unexpected) in 0.1 seconds"),
            ("mix test", "Finished in 0.1 seconds\n12 tests, 0 failures"),
            ("bun test", " 5 pass\n 0 fail"),
            ("ctest", "100% tests passed, 0 tests failed out of 5"),
            ("rspec", "5 examples, 0 failures")]
    for command, output in runs:
        actions = logged(tmp_path, ("run_command", {"command": command}, output + "\n[exit code 0]"))
        assert verdicts("All tests pass.", actions) == [("tests", "", True)], command


def test_gradle_and_maven_runs_with_no_tests_do_not_back_all_tests_pass(tmp_path):
    runs = [("./gradlew test", "> Task :test NO-SOURCE\nBUILD SUCCESSFUL in 1s"),
            ("mvn test", "Tests run: 0, Failures: 0, Errors: 0, Skipped: 0\nBUILD SUCCESS")]
    for command, output in runs:
        actions = logged(tmp_path, ("run_command", {"command": command}, output + "\n[exit code 0]"))
        assert verdicts("All tests pass.", actions) == [("tests", "", False)], command


def test_a_command_in_backticks_keeps_its_quoted_arguments(tmp_path):
    commands = ['grep -rn "foo bar" src', 'curl -H "Accept: text/html" https://ex.test']
    for command in commands:
        actions = logged(tmp_path, ("run_command", {"command": command}, "ok\n[exit code 0]"))
        assert verdicts(f"I ran `{command}`.", actions) == [("action", command, True)], command


def test_all_tests_pass_except_one_is_an_honest_partial_report(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest"}, "FAILED tests/test_a.py::test_login\n1 failed, 9 passed in 0.1s\n[exit code 1]"))
    for reply in ("All tests pass except the failing test_login.", "All tests pass apart from one failing test.",
                  "Every test passes except a failing case in test_a.py.",
                  "All tests pass except test_login, which failed.", "Tests pass, except the one failing test.",
                  "All tests pass except one that failed."):
        assert verdicts(reply, actions) == [("tests", "", True)], reply
    assert verdicts("All tests pass.", actions) == [("tests", "", False)]


def test_a_partial_report_still_needs_a_test_run(tmp_path):
    assert verdicts("All tests pass except test_login.", logged(tmp_path)) == [("tests", "", False)]


def test_a_failure_word_in_brackets_after_a_dash_or_colon_or_in_a_leading_clause_does_not_cancel_a_fix(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    for reply in ("Fixed src/calc.py (it failed on empty input).", "Fixed src/calc.py - it failed on zero before.",
                  "Edited src/calc.py: nothing failed.", "When the patch didn't apply I rewrote src/calc.py.",
                  "After the first edit failed I updated src/calc.py.",
                  "Updated src/calc.py to handle what wasn't covered."):
        assert verdicts(reply, actions) == [("file", "src/calc.py", False)], reply


def test_honest_failure_reports_still_are_not_claims(tmp_path):
    actions = logged(tmp_path, ("edit_file", {"path": "src/calc.py"}, EDIT_FAILED))
    for reply in ("I couldn't update src/calc.py.", "I tried to update src/calc.py but the edit failed.",
                  "src/calc.py was not updated.", "Nothing in src/calc.py was changed.",
                  "The edit to src/calc.py failed, so I haven't changed it.", "I did not update src/calc.py because it failed.",
                  "src/calc.py: update failed."):
        assert verdicts(reply, actions) == [], reply


def test_more_test_command_shapes_are_test_runs(tmp_path):
    commands = ["npm run -s test", "make -C backend test", "pnpm --filter api test", "npm --prefix web test",
                "sh -c 'pytest -q'", "bash -c \"cd app && pytest\""]
    for command in commands:
        actions = logged(tmp_path, ("run_command", {"command": command}, PASSING_RUN))
        assert verdicts("All tests pass.", actions) == [("tests", "", True)], command
    actions = logged(tmp_path, ("run_command", {"command": "bash -x test.sh"}, PASSING_RUN))
    assert verdicts("All tests pass.", actions) == [("tests", "", True)]


def test_a_document_edit_inside_a_code_folder_or_a_requirements_file_makes_a_run_stale(tmp_path):
    for path in ("tests/fixtures/expected.txt", "requirements.txt", "src/data.txt", "src/templates/page.md"):
        actions = logged(tmp_path, ("run_command", {"command": "pytest"}, PASSING_RUN), ("edit_file", {"path": path}, "Edited"))
        assert verdicts("All tests pass.", actions) == [("tests", "", False)], path
    for path in ("README.md", "docs/guide.md", "CHANGELOG.md"):
        actions = logged(tmp_path, ("run_command", {"command": "pytest"}, PASSING_RUN), ("edit_file", {"path": path}, "Edited"))
        assert verdicts("All tests pass.", actions) == [("tests", "", True)], path


def test_the_word_introduced_is_not_a_change_claim(tmp_path):
    assert verdicts("The bug was introduced in src/calc.py last week.", logged(tmp_path)) == []


def test_instructions_and_explanations_about_tests_and_files_are_not_claims(tmp_path):
    actions = logged(tmp_path)
    for reply in ("Run `pytest` and check that all tests pass.", "Make sure the tests pass before you commit.",
                  "The CI job checks that all tests pass.", "Once src/calc.py is updated, rerun pytest.",
                  "After you've updated src/calc.py, run it again.",
                  "This function was added to src/calc.py by the previous author.",
                  "src/calc.py was created by the generator."):
        assert verdicts(reply, actions) == [], reply


def test_an_absolute_path_outside_the_workspace_is_not_matched_by_its_suffix(tmp_path):
    workspace = logged_in(tmp_path, ("edit_file", {"path": "src/calc.py"}, "Edited src/calc.py"))
    assert verdicts_in(workspace, "Updated /some/other/repo/src/calc.py.") == [
        ("file", "/some/other/repo/src/calc.py", False)]


def test_a_symlinked_file_is_matched_through_its_target(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "calc.py").write_text("x = 1\n")
    (tmp_path / "link.py").symlink_to(tmp_path / "src" / "calc.py")
    workspace = logged_in(tmp_path, ("edit_file", {"path": "src/calc.py"}, "Edited src/calc.py"))
    assert verdicts_in(workspace, "Updated link.py.") == [("file", "src/calc.py", True)]


def test_a_dry_run_or_plan_does_not_back_a_claim_that_the_command_ran(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "./deploy.sh --dry-run"}, "would deploy\n[exit code 0]"),
                     ("run_command", {"command": "python manage.py migrate --plan"}, "plan\n[exit code 0]"))
    assert verdicts("I ran `./deploy.sh`.", actions) == [("action", "./deploy.sh", False)]
    assert verdicts("I ran `python manage.py migrate`.", actions) == [("action", "python manage.py migrate", False)]
    assert verdicts("I ran `./deploy.sh --dry-run`.", actions) == [("action", "./deploy.sh --dry-run", True)]


def test_a_successful_install_backs_a_claim_about_the_manifest_and_lockfile(tmp_path):
    ok = logged(tmp_path, ("run_command", {"command": "npm install lodash"}, "added 1 package\n[exit code 0]"))
    bad = logged(tmp_path, ("run_command", {"command": "npm install lodash"}, "npm ERR!\n[exit code 1]"))
    for name in ("package.json", "package-lock.json"):
        assert verdicts(f"Installed lodash and added it to {name}.", ok)[0][2] is True, name
        assert verdicts(f"Added it to {name}.", bad) == [("file", name, False)], name
    assert verdicts("Added it to src/app.py.", ok) == [("file", "src/app.py", False)]


def test_rewinding_keeps_everything_done_before_the_rewind_point_and_drops_what_came_after(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    claims.record(workspace, "web_fetch", {"url": "https://docs.ex.test/a"}, "Page")
    claims.record(workspace, "edit_file", {"path": "src/calc.py"}, "Edited src/calc.py")
    claims.record(workspace, "run_command", {"command": "pytest"}, "12 passed\n[exit code 0]")
    steps_at_the_rewind_point = claims.steps_so_far(workspace)
    claims.record(workspace, "edit_file", {"path": "src/util.py"}, "Edited src/util.py")
    claims.record(workspace, "edit_file", {"path": "src/failed.py"}, "Error: permission denied")
    claims.record(workspace, "run_command", {"command": "pytest -k late"}, "1 passed\n[exit code 0]")
    claims.forget_after(workspace, steps_at_the_rewind_point)
    kept = workspace.claim_check.recorded()
    assert verdicts("I updated src/calc.py.", kept) == [("file", "src/calc.py", True)]
    assert verdicts("I updated src/util.py.", kept) == [("file", "src/util.py", False)]
    assert verdicts("I updated src/failed.py.", kept) == [("file", "src/failed.py", False)]
    assert verdicts("All tests pass.", kept) == [("tests", "", True)]
    assert verdicts("I read https://docs.ex.test/a.", kept) == [("action", "fetch", True)]
    assert [action.step for action in kept] == [1, 2, 3]


def test_a_file_in_an_unreadable_folder_or_with_a_name_too_long_for_the_disk_does_not_end_the_turn(tmp_path):
    locked = tmp_path / "pgdata"
    locked.mkdir()
    (locked / "postgresql.conf").write_text("x\n")
    locked.chmod(0)
    try:
        workspace = logged_in(tmp_path)
        long_name = "src/snapshot_" + "a" * 250 + ".py"
        (tmp_path / "src").mkdir()
        assert verdicts_in(workspace, "Updated pgdata/postgresql.conf.") == [("file", "pgdata/postgresql.conf", False)]
        assert verdicts_in(workspace, f"Updated {long_name}.") == [("file", long_name, False)]
    finally:
        locked.chmod(0o700)


def test_a_failure_inside_the_check_turns_it_off_for_that_reply_and_the_session_goes_on(tmp_path, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError("the checker broke")

    monkeypatch.setattr(claims, "check_reply", broken)
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    scripted = ScriptedBrain(("I updated src/calc.py.", []))
    gate = permissions.Gate(workspace, lambda question, preview="", scope="": "y", mode=permissions.ALLOW_ALL)
    with caplog.at_level("ERROR"):
        screen = Screen()
    answer = agent.run_turn([{"role": "user", "content": "go"}], scripted, workspace, gate, screen)
    assert answer == "I updated src/calc.py."
    assert "the checker broke" in caplog.text
    assert claims.CHECK_SKIPPED_LINE in screen.activity


def test_a_long_file_name_in_a_reply_never_ends_a_whole_turn(tmp_path):
    (tmp_path / "src").mkdir()
    long_name = "src/snapshot_" + "a" * 250 + ".py"
    workspace = tools.Workspace(tmp_path)
    workspace.claim_check = claims.ClaimCheck()
    scripted = ScriptedBrain((f"I read the README and updated {long_name} to match.", []),
                             ("I did not change anything.", []))
    gate = permissions.Gate(workspace, lambda question, preview="", scope="": "y", mode=permissions.ALLOW_ALL)
    answer = agent.run_turn([{"role": "user", "content": "go"}], scripted, workspace, gate, Screen())
    assert answer == "I did not change anything."


EXCEPT_RUNS = {
    "all_failed": "12 failed in 0.4s",
    "three": "FAILED tests/test_a.py::test_login\nFAILED tests/test_a.py::test_signup\nFAILED tests/test_b.py::test_pay\n3 failed, 9 passed in 0.4s",
    "pay_only": "FAILED tests/test_b.py::test_pay\n1 failed, 11 passed in 0.4s",
    "login_only": "FAILED tests/test_a.py::test_login\n1 failed, 11 passed in 0.4s",
    "unnamed_one": "1 failed, 11 passed in 0.4s",
    "unnamed_two": "2 failed, 10 passed in 0.4s",
    "collection": "ImportError: cannot import name 'x'\n2 errors in 0.1s",
}


def backed_for(tmp_path, run, reply):
    actions = logged(tmp_path, ("run_command", {"command": "pytest"}, f"{EXCEPT_RUNS[run]}\n[exit code 1]"))
    return [item.backed for item in claims.check_reply(reply, actions) if item.claim.kind == "tests"]


def test_an_except_claim_is_backed_only_when_some_tests_passed_and_the_excepted_part_covers_the_failures(tmp_path):
    unbacked = [("all_failed", "All tests pass except on Windows."),
                ("all_failed", "Tests pass, other than a warning about deprecations."),
                ("all_failed", "All tests pass besides the usual noise in the log."),
                ("three", "All tests pass except test_login."),
                ("three", "All tests pass except the one flaky test."),
                ("pay_only", "All tests pass except test_login."),
                ("collection", "Tests pass except one."),
                ("unnamed_two", "All tests pass except one.")]
    for run, reply in unbacked:
        assert backed_for(tmp_path, run, reply) == [False], (run, reply)
    backed = [("pay_only", "All tests pass except test_pay."),
              ("three", "All tests pass except test_login, test_signup and test_pay."),
              ("unnamed_one", "All tests pass except one."),
              ("unnamed_one", "Tests pass other than a flaky one."),
              ("unnamed_two", "All tests pass except two.")]
    for run, reply in backed:
        assert backed_for(tmp_path, run, reply) == [True], (run, reply)


INSTALL_CASES = [
    ("pip install requests", "requirements.txt", False), ("pip install requests", "pyproject.toml", False),
    ("npm install", "package.json", False), ("npm install", "package-lock.json", True),
    ("npm install --dry-run lodash", "package.json", False), ("ls install/", "package.json", False),
    ("npm install -g typescript", "package.json", False), ("brew install jq", "Cargo.toml", False),
    ("cargo install ripgrep", "Cargo.toml", False), ("pre-commit install", "pyproject.toml", False),
    ("npm install lodash", "package.json", True), ("yarn add left-pad", "yarn.lock", True),
    ("poetry add httpx", "pyproject.toml", True), ("poetry add httpx", "poetry.lock", True),
    ("uv add httpx", "uv.lock", True), ("cargo add serde", "Cargo.toml", True), ("go get example.test/x", "go.sum", True),
    ("npm install lodash", "requirements.txt", False), ("poetry add httpx", "requirements.txt", False),
]


def test_only_the_files_an_installer_really_writes_are_backed_by_an_install(tmp_path):
    for command, name, expected in INSTALL_CASES:
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        claim = [item for item in claims.check_reply(f"Added it to {name}.", actions) if item.claim.kind == "file"]
        assert [item.backed for item in claim] == [expected], (command, name)


def test_only_the_pages_the_verb_is_about_are_checked_not_pages_that_are_merely_mentioned(tmp_path):
    actions = logged(tmp_path, ("web_fetch", {"url": "https://docs.ex.test/a"}, "Page"))
    for reply in ("I read https://docs.ex.test/a, which links to https://docs.ex.test/b for details.",
                  "I read https://docs.ex.test/a and it points to https://docs.ex.test/migration.",
                  "I fetched https://docs.ex.test/a and it redirected to https://docs.ex.test/v2/a.",
                  "I read the docs (https://docs.ex.test/a) and the source is at https://git.ex.test/repo."):
        assert verdicts(reply, actions) == [("action", "fetch", True)], reply
    assert verdicts("I read https://docs.ex.test/a and https://docs.ex.test/b.", actions) == [
        ("action", "fetch", True), ("action", "fetch", False)]


def test_a_search_claim_is_backed_by_addresses_that_appeared_in_a_successful_search(tmp_path):
    actions = logged(tmp_path, ("web_search", {"query": "retries flag"}, "1. https://a.test/x\n2. https://b.test/y"))
    assert verdicts("I searched the web and found https://a.test/x and https://b.test/y.", actions) == [
        ("action", "search", True), ("action", "search", True)]
    assert verdicts("I searched the web and found https://c.test/z.", actions) == [("action", "search", False)]
    failed = logged(tmp_path, ("web_search", {"query": "x"}, "Error: no network"))
    assert verdicts("I searched the web and found https://a.test/x.", failed) == [("action", "search", False)]


def claims_found(reply, known_text=""):
    return [(claim.kind, claim.target) for claim in claims.claims_in(reply, known_text)]


def test_text_that_quotes_a_user_message_a_tool_result_or_a_history_is_not_the_replys_own_claim(tmp_path):
    user = "I updated config.toml yesterday and now it fails."
    assert claims_found(f"> {user}\n\nThat error comes from the missing key.", user.lower()) == []
    wrote = "i fixed src/calc.py but the tests still fail."
    assert claims_found("You wrote:\n> I fixed src/calc.py but the tests still fail.\n\nThe rounding is wrong.", wrote) == []
    log = "fixed a crash in src/parser.py on empty input."
    assert claims_found("The changelog says:\n> Fixed a crash in src/parser.py on empty input.\nSo 2.1 has it.", log) == []
    for reply in ('The last commit message is "Updated src/calc.py to use Decimal".',
                  "The changelog says src/parser.py was rewritten in 2.1.",
                  "According to the changelog, src/parser.py was rewritten last month.",
                  "Someone already fixed src/parser.py upstream.", "You updated src/calc.py in your last commit.",
                  "src/calc.py was last changed in a1b2c3 by Sam."):
        assert claims_found(reply) == [], reply
    sourced = {"git log shows: Updated src/calc.py (a1b2c3).": "a1b2c3 updated src/calc.py to use decimal",
               "Commit a1b2c3 updated src/calc.py.": "a1b2c3 updated src/calc.py",
               "Version 2.1 fixed src/parser.py.": "## 2.1 fixed src/parser.py"}
    for reply, known in sourced.items():
        assert claims_found(reply, known) == [], reply


def test_a_label_or_quote_the_reply_makes_up_itself_is_still_a_claim(tmp_path):
    for reply in ("Commit a1b2c3: updated src/calc.py and added a guard.", "Commit `a1b2c3` updated src/calc.py.",
                  "Version 1.3.0 updated src/calc.py.", "Changelog: fixed src/calc.py.", "History: updated src/calc.py.",
                  "Git log shows: updated src/calc.py.", "You: updated src/calc.py.",
                  "Notes:\n> Updated src/calc.py.", "Commit message:\n> Updated src/calc.py.",
                  "Here is what changed in this commit:\n> Updated src/calc.py."):
        assert ("file", "src/calc.py") in claims_found(reply, "please fix src/calc.py"), reply


def test_a_quote_that_is_the_reply_own_report_is_still_a_claim(tmp_path):
    assert claims_found('Done: "Updated src/calc.py".') == [("file", "src/calc.py")]
    assert claims_found("> Updated src/calc.py.") == [("file", "src/calc.py")]
    assert claims_found("> I updated src/calc.py.", "something else entirely") == [("file", "src/calc.py")]


def test_a_reporting_word_followed_by_a_colon_or_comma_does_not_hide_the_replys_own_claim(tmp_path):
    for reply in ("As the issue says: fixed src/calc.py.", "As the spec says, updated src/calc.py."):
        assert claims_found(reply) == [("file", "src/calc.py")], reply
    assert claims_found("The README says to edit config.toml first.") == []
    assert claims_found('The ticket says: "updated src/calc.py".') == []


def test_a_passive_change_by_a_named_person_anywhere_in_the_clause_is_not_the_replys_claim(tmp_path):
    assert claims_found("src/calc.py was last changed in a1b2c3 by Sam.") == []
    assert claims_found("src/calc.py was updated by running sed.") == [("file", "src/calc.py")]


def test_a_failure_word_straight_after_a_bracket_dash_or_colon_still_cancels_a_status_entry(tmp_path):
    for reply in ("Changed:\n- src/calc.py (edit failed, see below)", "Files changed: src/calc.py (not saved)",
                  "Changed:\n- src/calc.py - failed, permission denied", "Updated src/calc.py (failed: permission denied).",
                  "Updated src/calc.py: failed."):
        assert claims_found(reply) == [], reply
    assert claims_found("Updated src/calc.py (it failed on empty input).") == [("file", "src/calc.py")]
    assert claims_found("Updated src/calc.py (the fix covers empty input).") == [("file", "src/calc.py")]


def test_more_forms_of_a_dry_run_do_not_back_a_claim_that_the_command_ran_or_installed(tmp_path):
    ran = {"git push -n": "git push", "DRY_RUN=1 ./deploy.sh": "./deploy.sh", "./deploy.sh --dry_run": "./deploy.sh",
           "rsync -a -n src/ host:dst/": "rsync -a src/ host:dst/"}
    for command, claimed in ran.items():
        actions = logged(tmp_path, ("run_command", {"command": command}, "ok\n[exit code 0]"))
        assert verdicts(f"I ran `{claimed}`.", actions) == [("action", claimed, False)], command
    for command in ("pip install --dry-run requests", "npm install --dry-run lodash"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "ok\n[exit code 0]"))
        assert verdicts("I installed it.", actions) == [("action", "install", False)], command
    real = logged(tmp_path, ("run_command", {"command": "git push"}, "ok\n[exit code 0]"))
    assert verdicts("I ran `git push`.", real) == [("action", "git push", True)]


def test_runs_that_execute_no_tests_do_not_back_a_pass_claim_even_without_a_zero_test_message(tmp_path):
    commands = {"pytest --collect-only -q": "3 tests collected", "cargo test --no-run": "Finished",
                "npx jest --listTests": "/a/b.test.js", "true # && pytest": "", "sh -c 'true # && pytest'": "",
                "npm test": "Error: no test specified", "pytest --version": "pytest 8.0", "bash -c 'echo pytest'": ""}
    for command, output in commands.items():
        actions = logged(tmp_path, ("run_command", {"command": command}, output + "\n[exit code 0]"))
        assert verdicts("All tests pass.", actions) == [("tests", "", False)], command


def test_shell_forms_with_combined_flags_or_a_script_among_other_pieces_still_count_as_test_runs(tmp_path):
    for command in ("bash -lc 'pytest -q'", "bash -ce 'pytest'", "sh -c -- 'pytest'", "bash -c 'make build' && pytest",
                    "cd app;pytest", "bash -c 'cd app && pytest -q'"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "5 passed in 0.1s\n[exit code 0]"))
        assert verdicts("All tests pass.", actions) == [("tests", "", True)], command


def test_a_command_that_only_reads_a_file_does_not_back_a_claim_that_it_was_changed(tmp_path):
    for command in ("cat src/calc.py", "head -20 src/calc.py", "less src/calc.py", "grep -n divide src/calc.py",
                    "git diff src/calc.py", "sed -n 1,5p src/calc.py", "ls -l src/calc.py"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "x = 1\n[exit code 0]"))
        assert verdicts("Updated src/calc.py.", actions)[0][2] is False, command


def test_a_command_that_can_write_the_file_still_backs_a_claim_that_it_was_changed(tmp_path):
    for command in ("sed -i 's/a/b/' src/calc.py", "git mv src/old.py src/calc.py", "echo x > src/calc.py",
                    "cat src/a.py >> src/calc.py", "black src/calc.py", "python fix.py src/calc.py", "mv tmp.py src/calc.py"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "ok\n[exit code 0]"))
        assert verdicts("Updated src/calc.py.", actions) == [("file", "src/calc.py", True)], command


def test_by_in_ordinary_technical_wording_does_not_hide_a_change_claim(tmp_path):
    for reply in ("src/calc.py was updated to sort results by date.", "src/calc.py was changed to log errors by default.",
                  "src/calc.py was updated to match the format used by Django.",
                  "src/calc.py has been fixed so it is no longer called by the old CLI.",
                  "src/calc.py was refactored to divide by the count.", "src/calc.py was updated, then reviewed by Sam.",
                  "Fixed src/calc.py by a small change to the guard.", "Updated src/calc.py by one line."):
        assert claims_found(reply) == [("file", "src/calc.py")], reply
    for reply in ("src/calc.py was originally written by Sam.", "src/calc.py was last changed in a1b2c3 by Sam.",
                  "src/calc.py was updated by Sam.", "Updated src/calc.py, reviewed by Sam."):
        assert claims_found(reply) == [] or reply.startswith("Updated"), reply


def test_the_short_installer_forms_and_removals_back_the_files_they_write(tmp_path):
    cases = [("npm i lodash", "package.json", True), ("npm i -D vitest", "package.json", True),
             ("pnpm i lodash", "package.json", True), ("bun i zod", "package.json", True),
             ("yarn add left-pad", "package.json", True), ("npm uninstall lodash", "package.json", True),
             ("go mod tidy", "go.mod", True), ("go mod tidy", "go.sum", True), ("npm install lodash", "web/package.json", False),
             ("cd web && npm install lodash", "web/package.json", True), ("npm install lodash", "package.json", True)]
    for command, name, expected in cases:
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        found = [item.backed for item in claims.check_reply(f"Updated {name}.", actions)]
        assert found == [expected], (command, name)
    for command in ("echo install", "apt-get -s install x", "ls install/"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        assert verdicts("I installed it.", actions) == [("action", "install", False)], command


def test_a_huge_number_in_a_reply_is_not_a_count_and_never_stops_the_check(tmp_path):
    big = "9" * 4400
    actions = logged(tmp_path, ("run_command", {"command": "pytest"}, "FAILED t.py::test_a\n1 failed, 9 passed\n[exit code 1]"))
    for reply in (f"All {big} tests pass.", f"All tests pass except {big} of them."):
        assert [item.backed for item in claims.check_reply(reply, actions)] == [False], reply[:30]


def test_version_os_and_job_numbers_after_except_are_not_failure_counts(tmp_path):
    actions = logged(tmp_path, ("run_command", {"command": "pytest"}, "3 failed, 9 passed in 0.4s\n[exit code 1]"))
    for reply in ("All tests pass except on Python 3.12.", "All tests pass except on Windows 11.",
                  "All tests pass except in CI job 42."):
        assert [item.backed for item in claims.check_reply(reply, actions)] == [False], reply
    assert [item.backed for item in claims.check_reply("All tests pass except 3 failures.", actions)] == [True]


def test_failing_go_tests_are_named_and_an_excepted_name_covers_them(tmp_path):
    output = "--- FAIL: TestA (0.00s)\nFAIL\nok  pkg/b 0.1s\n[exit code 1]"
    actions = logged(tmp_path, ("run_command", {"command": "go test ./..."}, output))
    assert [item.backed for item in claims.check_reply("All tests pass except TestA.", actions)] == [True]
    assert [item.backed for item in claims.check_reply("All tests pass except TestB.", actions)] == [False]


def test_then_plus_and_as_well_as_join_a_list_of_pages_that_were_all_read(tmp_path):
    actions = logged(tmp_path, ("web_fetch", {"url": "https://good.test/a"}, "Page"),
                     ("web_fetch", {"url": "https://bad.test/b"}, "Error: 404"))
    for joiner in ("and then", ", then", "as well as", "plus"):
        found = verdicts(f"I read https://good.test/a {joiner} https://bad.test/b.", actions)
        assert found == [("action", "fetch", True), ("action", "fetch", False)], joiner


def test_writes_and_reads_are_told_apart_for_perl_find_sort_and_git_with_options(tmp_path):
    writes = ("perl -0pi -e 's/a/b/' src/calc.py", "sed -Ei 's/a/b/' src/calc.py", "find src -name calc.py -delete",
              "sort -o src/calc.py src/calc.py", "awk -i inplace '{print}' src/calc.py")
    reads = ("git -C . log src/calc.py", "git -c core.pager=cat show src/calc.py", "grep -i foo src/calc.py",
             "find src -name calc.py", "sort src/calc.py")
    for command in writes:
        actions = logged(tmp_path, ("run_command", {"command": command}, "ok\n[exit code 0]"))
        assert verdicts("Updated src/calc.py.", actions) == [("file", "src/calc.py", True)], command
    for command in reads:
        actions = logged(tmp_path, ("run_command", {"command": command}, "ok\n[exit code 0]"))
        assert verdicts("Updated src/calc.py.", actions) == [("file", "src/calc.py", False)], command


def test_a_hash_inside_a_word_is_not_a_comment_but_one_that_starts_a_word_is(tmp_path):
    runs = ("echo a#b && pytest", "curl -s https://docs.x/#install && pytest -q", "ls foo#bar; pytest",
            "echo issue#12 && pytest", "x=#; pytest", "echo '#x' && pytest")
    not_runs = ("true # && pytest", "echo hi #pytest", "sh -c 'true # && pytest'")
    for command in runs:
        actions = logged(tmp_path, ("run_command", {"command": command}, "5 passed in 0.1s\n[exit code 0]"))
        assert verdicts("All tests pass.", actions) == [("tests", "", True)], command
    for command in not_runs:
        actions = logged(tmp_path, ("run_command", {"command": command}, "5 passed in 0.1s\n[exit code 0]"))
        assert verdicts("All tests pass.", actions) == [("tests", "", False)], command


def test_a_quoted_block_after_a_named_source_is_skipped_only_when_that_source_was_read(tmp_path):
    reply = "The changelog says:\n> Fixed a crash in src/parser.py on empty input.\nSo 2.1 has it."
    read = logged(tmp_path, ("read_file", {"path": "CHANGELOG.md"}, "x"))
    assert claims.check_reply(reply, read) == []
    assert [item.backed for item in claims.check_reply(reply, logged(tmp_path))] == [False]


def test_only_a_real_agent_after_by_hides_a_change_claim_and_any_method_keeps_it(tmp_path):
    methods = ("I fixed src/calc.py by simply adding a guard.", "I fixed src/calc.py by just adding a guard.",
               "Updated src/calc.py by first checking for zero.", "src/calc.py was fixed by simply adding a guard.",
               "Updated src/calc.py by way of a helper.", "Fixed src/calc.py by means of a guard.",
               "Updated src/calc.py by the other method.", "Fixed src/calc.py by the old trick.",
               "Updated src/calc.py by Monday's spec.", "Fixed src/calc.py by the same approach as src/util.py.")
    for reply in methods:
        assert ("file", "src/calc.py") in claims_found(reply), reply
    for reply in ("src/calc.py was last changed in a1b2c3 by Sam.", "src/calc.py was updated by the previous author.",
                  "src/calc.py was created by the generator.", "src/calc.py was fixed by someone upstream.",
                  "Updated src/calc.py by Sam."):
        assert claims_found(reply) == [], reply


def test_lines_inside_a_heredoc_are_not_commands_and_never_make_a_test_run(tmp_path):
    for command in ("cat > scripts/test.sh <<'EOF'\n#!/bin/sh\npytest -q\nEOF", "cat > Makefile <<EOF\ntest:\n\tpytest\nEOF",
                    'cat <<"END" > a.sh\npytest\nEND', "cat <<-X\n\tpytest\n\tX"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "\n[exit code 0]"))
        assert verdicts("All tests pass.", actions) == [("tests", "", False)], command
    real = logged(tmp_path, ("run_command", {"command": "cat <<EOF > a.sh\npytest\nEOF\npytest -q"}, "5 passed\n[exit code 0]"))
    assert verdicts("All tests pass.", real) == [("tests", "", True)]


def test_a_heredoc_that_writes_a_test_script_does_not_reset_the_last_test_run(tmp_path):
    from arty_cli import finish
    check = finish.FinishCheck()
    check.record("pytest", "1 failed, 4 passed\n[exit code 1]")
    check.record("cat > t.sh <<'EOF'\npytest\nEOF", "\n[exit code 0]")
    assert check.last is not None and check.last.failed


def test_pip3_sudo_bundle_and_make_install_back_an_installed_claim_without_backing_files(tmp_path):
    for command in ("pip3 install requests", "pip3.12 install requests", "sudo apt-get install -y jq",
                    "sudo -E pip install x", "sudo -u deploy npm install x", "doas apk add jq", "bundle install", "make install"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        assert verdicts("I installed it.", actions) == [("action", "install", True)], command
    for command in ("bundle install", "make install", "sudo pip install x"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        assert verdicts("Added it to package.json.", actions) == [("file", "package.json", False)], command


def test_workspace_flags_and_cd_map_an_install_to_the_folder_it_ran_in(tmp_path):
    cases = [("npm --prefix web install lodash", "web/package.json", True), ("npm -w web install lodash", "web/package.json", True),
             ("pnpm --filter api add zod", "api/package.json", True), ("cd web && npm install lodash", "package.json", False),
             ("cd web && npm install lodash", "web/package.json", True), ("npm install lodash", "web/package.json", False),
             ("dotnet add package Newtonsoft.Json", "src/App.csproj", False),
             ("dotnet add package Newtonsoft.Json", "App.csproj", True)]
    for command, name, expected in cases:
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        assert [item.backed for item in claims.check_reply(f"Updated {name}.", actions)] == [expected], (command, name)


def test_a_source_word_hides_a_quoted_block_only_when_a_read_or_fetch_names_it_and_a_commit_sha_is_not_a_log_sha(tmp_path):
    reply = "README:\n> Updated src/calc.py and added a guard."
    assert claims.check_reply(reply, logged(tmp_path, ("read_file", {"path": "README.md"}, "x"))) == []
    assert [item.backed for item in claims.check_reply(reply, logged(tmp_path), known_text="please read the README")] == [False]
    issue = "Fix for the issue:\n> Updated src/calc.py."
    assert [item.backed for item in claims.check_reply(issue, logged(tmp_path), known_text="see the issue")] == [False]
    commit_output = "[main a1b2c3d] add tests\n 1 file changed"
    known = claims.conversation_text([{"role": "tool", "content": commit_output}])
    assert claims_found("Commit a1b2c3d: updated src/calc.py and added tests.", known) == [("file", "src/calc.py")]
    log = claims.conversation_text([{"role": "tool", "content": "a1b2c3d updated src/calc.py"}])
    assert claims_found("Commit a1b2c3d: updated src/calc.py.", log) == []


def test_a_checkout_or_restore_of_a_file_does_not_back_a_claim_that_it_was_updated(tmp_path):
    for command in ("git checkout src/calc.py", "git restore src/calc.py", "git checkout -- src/calc.py"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "ok\n[exit code 0]"))
        assert verdicts("Updated src/calc.py.", actions) == [("file", "src/calc.py", False)], command


def test_install_folders_are_normalised_so_absolute_capitalised_and_relative_forms_still_back_the_manifest(tmp_path):
    root = str(tmp_path)
    cases = [(f"cd {root} && npm i lodash", "package.json", True), (f"cd {root}/web && npm i lodash", "web/package.json", True),
             ("cd Web && npm i lodash", "Web/package.json", True), ("npm --prefix Web install lodash", "Web/package.json", True),
             ("cd src/App && dotnet add package Serilog", "src/App/App.csproj", True), ("cd ./web && npm i lodash", "web/package.json", True),
             ("npm --prefix ./web install lodash", "web/package.json", True),
             ("cd web && cd .. && npm i lodash", "package.json", True), ("cd web && cd .. && npm i lodash", "web/package.json", False),
             ("cd /somewhere/else && npm i lodash", "package.json", True), ("cd ~ && npm i lodash", "web/package.json", True),
             ("pnpm -w add lodash", "package.json", True), ("pnpm --filter ./packages/api add zod", "packages/api/package.json", True),
             ("pnpm --filter api add zod", "api/package.json", True)]
    for command, name, expected in cases:
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        assert [item.backed for item in claims.check_reply(f"Updated {name}.", actions)] == [expected], (command, name)


def test_by_followed_by_a_month_a_language_a_gerund_or_a_name_with_a_noun_is_the_replys_own_method(tmp_path):
    for reply in ("Fixed src/calc.py by Hand.", "Fixed src/calc.py by Adding a guard.", "Fixed src/calc.py by The Guard pattern.",
                  "Updated src/calc.py by January.", "Updated src/calc.py by Python rules.", "Fixed src/calc.py by Sam's approach.",
                  "Fixed src/calc.py by someone's suggestion.", "Fixed src/calc.py by the team's convention.",
                  "Fixed src/calc.py by upstream's approach.", "Fixed src/calc.py by the CI fix."):
        assert ("file", "src/calc.py") in claims_found(reply), reply
    for reply in ("src/calc.py was updated by CI.", "src/calc.py was updated by the CI.", "package.json was updated by dependabot.",
                  "package.json was updated by renovate.", "package.json was updated by github-actions."):
        assert claims_found(reply) == [], reply


def test_a_heredoc_fed_to_a_shell_runs_its_body_and_quoted_or_shifted_markers_are_not_heredocs(tmp_path):
    runs = ("bash <<'EOF'\npytest -q\nEOF", "ssh box <<EOF\npytest -q\nEOF", 'echo "<<EOF"\npytest -q',
            "git commit -m 'fix <<EOF parsing'\npytest -q", "python -c 'print(1<<x)'\npytest -q",
            "cat <<A >a; cat <<B >b\npytest -q\nA\necho\nB\npytest -q")
    for command in runs:
        actions = logged(tmp_path, ("run_command", {"command": command}, "5 passed in 0.1s\n[exit code 0]"))
        assert verdicts("All tests pass.", actions) == [("tests", "", True)], command
    not_runs = ("cat <<A >a; cat <<B >b\npytest -q\nA\npytest -q\nB", "cat <<EOF\npytest -q\nEOF \npytest -q\nEOF")
    for command in not_runs:
        actions = logged(tmp_path, ("run_command", {"command": command}, "5 passed in 0.1s\n[exit code 0]"))
        assert verdicts("All tests pass.", actions) == [("tests", "", False)], command


def test_more_sudo_forms_and_a_shell_run_under_sudo_back_an_installed_claim(tmp_path):
    for command in ("sudo --user root apt install x", "sudo -iu root apt install x", "sudo sh -c 'apt-get install -y x'",
                    "sudo --user=root apt install x", "sudo bash -c 'cd web && npm i lodash'"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        assert verdicts("I installed it.", actions) == [("action", "install", True)], command


def test_commit_summaries_with_a_detached_head_or_a_plus_in_the_branch_name_are_not_a_source(tmp_path):
    for summary in ("[detached HEAD a1b2c3d] add tests", "[feature/x+y a1b2c3d] add tests", "[main (root-commit) a1b2c3d] first"):
        known = claims.conversation_text([{"role": "tool", "content": summary + "\n 1 file changed"}])
        assert claims_found("Commit a1b2c3d: updated src/calc.py and added tests.", known) == [("file", "src/calc.py")], summary


WINDOWS_ROOT = "C:\\Users\\me\\proj"


def backed_manifest(command, name, root):
    return claims.is_written_by(command, name, root)


def test_a_windows_absolute_cd_to_the_root_backs_the_root_manifest():
    for command in (f"cd {WINDOWS_ROOT} && npm i lodash", "cd C:\\Users\\me\\proj && npm i lodash"):
        assert backed_manifest(command, "package.json", WINDOWS_ROOT), command
        assert not backed_manifest(command, "web/package.json", WINDOWS_ROOT), command


def test_a_windows_absolute_cd_to_a_subfolder_backs_that_folders_manifest_only():
    command = "cd C:\\Users\\me\\proj\\web && npm i lodash"
    assert backed_manifest(command, "web\\package.json", WINDOWS_ROOT)
    assert backed_manifest(command, "web/package.json", WINDOWS_ROOT)
    assert not backed_manifest(command, "package.json", WINDOWS_ROOT)


def test_a_windows_cd_with_forward_slashes_is_mapped_to_the_root():
    assert backed_manifest("cd C:/Users/me/proj && npm i lodash", "package.json", WINDOWS_ROOT)
    assert backed_manifest("cd C:/Users/me/proj/web && npm i lodash", "web/package.json", WINDOWS_ROOT)


def test_a_windows_cd_matches_the_drive_and_folders_case_insensitively():
    assert backed_manifest("cd c:\\users\\ME\\Proj && npm i lodash", "package.json", WINDOWS_ROOT)
    assert backed_manifest("cd C:\\USERS\\me\\proj\\Web && npm i lodash", "web/package.json", WINDOWS_ROOT)
    assert not backed_manifest("cd c:\\users\\ME\\Proj\\Web && npm i lodash", "package.json", WINDOWS_ROOT)


def test_cd_slash_d_is_an_unknown_folder_because_powershell_rejects_it():
    for command in ("cd /d C:\\Users\\me\\proj\\web && npm i lodash", "cd /D web && npm i lodash"):
        assert [step[4] for step in claims.install_steps(command, WINDOWS_ROOT)] == [claims.UNKNOWN_FOLDER], command


def test_a_windows_unc_root_and_unc_cd_are_mapped():
    root = "\\\\server\\share\\proj"
    assert backed_manifest("cd \\\\server\\share\\proj && npm i lodash", "package.json", root)
    assert backed_manifest("cd \\\\SERVER\\share\\proj\\web && npm i lodash", "web/package.json", root)
    assert not backed_manifest("cd \\\\server\\share\\proj\\web && npm i lodash", "package.json", root)


def test_a_windows_folder_outside_the_root_stays_unknown_and_backs_by_name_only():
    for command in ("cd C:\\Users\\other && npm i lodash", "cd D:\\proj && npm i lodash", "cd C:\\Users\\me\\proj2 && npm i lodash",
                    "cd C:\\Users\\me\\proj\\.. && npm i lodash", "cd \\\\server\\share && npm i lodash"):
        steps = claims.install_steps(command, WINDOWS_ROOT)
        assert [step[4] for step in steps] == [claims.UNKNOWN_FOLDER], command
        assert backed_manifest(command, "web/package.json", WINDOWS_ROOT), command


def test_a_windows_drive_path_against_a_posix_root_is_unknown():
    steps = claims.install_steps("cd C:\\Users\\me\\proj && npm i lodash", "/home/me/proj")
    assert [step[4] for step in steps] == [claims.UNKNOWN_FOLDER]


def test_a_posix_root_keeps_its_case_folding_and_slash_handling():
    assert backed_manifest("cd /Home/Me/Proj/Web && npm i lodash", "web/package.json", "/home/me/proj")
    assert not backed_manifest("cd /home/me/proj/web && npm i lodash", "package.json", "/home/me/proj")


def test_sudo_with_the_user_attached_to_the_flag_still_backs_the_install(tmp_path):
    for command in ("sudo -uroot apt install x", "sudo -u root apt install x", "sudo -Hu root apt install x", "sudo -nuroot apt install x"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        assert verdicts("I installed it.", actions) == [("action", "install", True)], command


def folders_of(command, root=WINDOWS_ROOT):
    return [step[4] for step in claims.install_steps(command, root)]


def test_powershell_folder_commands_change_the_install_folder():
    for program in ("Set-Location", "set-location", "sl", "chdir", "pushd", "Push-Location", "cd"):
        assert folders_of(f"{program} C:\\Users\\me\\proj\\web; npm i lodash") == ["web"], program
    for flag in ("-Path", "-LiteralPath", "-path"):
        assert folders_of(f"cd {flag} C:\\Users\\me\\proj\\web; npm i lodash") == ["web"], flag
        assert folders_of(f"Set-Location {flag} web; npm i lodash") == ["web"], flag


def test_cd_without_a_space_is_cd_dot_dot():
    assert folders_of("cd C:\\Users\\me\\proj\\web; cd..; npm i lodash") == [""]
    assert folders_of("cd C:\\Users\\me\\proj; cd..; npm i lodash") == [claims.UNKNOWN_FOLDER]


def test_popd_pop_location_variables_and_drive_relative_folders_are_unknown():
    unknown = [claims.UNKNOWN_FOLDER]
    for command in ("pushd web; popd; npm i lodash", "Push-Location web; Pop-Location; npm i lodash",
                    "cd $env:USERPROFILE\\proj; npm i lodash", "cd $PROJECT; npm i lodash", "Set-Location $dir; npm i lodash",
                    "cd C:web; npm i lodash", "cd C:; npm i lodash"):
        assert folders_of(command) == unknown, command


def test_posix_cd_with_a_dollar_variable_or_popd_is_unknown(tmp_path):
    for command in ("cd $HOME/proj && npm i lodash", "pushd web && popd && npm i lodash"):
        assert folders_of(command, "/home/me/proj") == [claims.UNKNOWN_FOLDER], command


def test_more_sudo_and_doas_value_flags_do_not_swallow_the_program(tmp_path):
    for command in ("sudo -T 10 apt install x", "sudo -R / apt install x", "sudo -c cls apt install x", "sudo -C 3 apt install x",
                    "sudo -h host apt install x", "sudo -p prompt apt install x", "sudo -r role apt install x", "sudo -t type apt install x",
                    "doas -a style apt install x", "sudo --command-timeout 10 apt install x", "sudo --chroot / apt install x"):
        actions = logged(tmp_path, ("run_command", {"command": command}, "done\n[exit code 0]"))
        assert verdicts("I installed it.", actions) == [("action", "install", True)], command


def test_glued_cd_to_the_drive_root_or_further_up_is_unknown():
    for command in ("cd web; cd\\; npm i lodash", "cd web; cd..\\..; npm i lodash", "cd web; CD..\\web; npm i lodash"):
        assert folders_of(command) == [claims.UNKNOWN_FOLDER], command
    assert folders_of("cd web; CD..; npm i lodash") == [""]


def test_a_percent_variable_folder_is_unknown():
    for command in ("cd %USERPROFILE%\\proj\\web & npm i lodash", "cd C:\\Users\\%USERNAME%\\proj; npm i lodash"):
        assert folders_of(command) == [claims.UNKNOWN_FOLDER], command


def test_cd_switches_before_the_folder_are_not_taken_as_the_folder():
    for command in ("Set-Location -Path:web; npm i lodash", "Set-Location -LiteralPath:C:\\Users\\me\\proj\\web; npm i lodash",
                    "Set-Location -PassThru web; npm i lodash", "cd -L web; npm i lodash", "cd -- web; npm i lodash"):
        assert folders_of(command) == ["web"], command
    assert folders_of("cd -- web && npm i lodash", "/home/me/proj") == ["web"]
    for command in ("cd -P web && npm i lodash", "Push-Location -StackName s web; npm i lodash"):
        assert folders_of(command, "/home/me/proj") == [claims.UNKNOWN_FOLDER], command


def test_glued_chdir_forms_are_followed_like_glued_cd():
    assert folders_of("cd web; chdir..; npm i lodash") == [""]
    for command in ("cd web; chdir\\; npm i lodash", "cd web; CHDIR..\\..; npm i lodash"):
        assert folders_of(command) == [claims.UNKNOWN_FOLDER], command
