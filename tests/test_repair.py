import json

import pytest

from arty_cli import agent, brain, permissions, repair, settings, tools
from tests.fake_messages import MODEL, message_stream, messages_server
from tests.test_agent import Screen, ScriptedBrain, call

DEFINITIONS = tools.DEFINITIONS
SEARCH_PAIR = [tools.function("search_file", "d", {"pattern": tools.TEXT}, ["pattern"]),
               tools.function("search_files", "d", {"pattern": tools.TEXT}, ["pattern"])]

REAL_WORLD_BROKEN = {
    "trailing comma": '{"path": "a.txt", }',
    "single quotes": "{'path': 'a.txt'}",
    "code fence": '```json\n{"path": "a.txt"}\n```',
    "unclosed code fence": '```json\n{"path": "a.txt"}',
    "missing last brace": '{"path": "a.txt"',
    "stringified": json.dumps(json.dumps({"path": "a.txt"})),
    "stringified twice": json.dumps(json.dumps(json.dumps({"path": "a.txt"}))),
    "fenced and trailing comma": '```\n{"path": "a.txt",}\n```',
}


def broken_call(name, raw, call_id="c1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": raw}}


def results_sent(scripted, round_index):
    return [m["content"] for m in scripted.sent[round_index]["messages"] if m["role"] == "tool"]


def run(tmp_path, scripted, gate=None, screen=None, messages=None):
    workspace = tools.Workspace(tmp_path)
    gate = gate or permissions.Gate(workspace, lambda q, p="", s="": "y")
    screen = screen or Screen()
    messages = messages or [{"role": "system", "content": "You are ArtyCode."}, {"role": "user", "content": "go"}]
    answer = agent.run_turn(messages, scripted, workspace, gate, screen)
    return answer, messages, screen, workspace


@pytest.mark.parametrize("raw", REAL_WORLD_BROKEN.values(), ids=REAL_WORLD_BROKEN.keys())
def test_broken_arguments_from_small_models_are_read(raw):
    assert repair.loose_json(raw) == {"path": "a.txt"}


def test_a_value_with_a_raw_newline_and_a_single_quoted_value_keep_their_text():
    raw = "{'path': 'a.py', 'text': 'line one\nline two', 'note': \"it's\",}"
    assert repair.loose_json(raw) == {"path": "a.py", "text": "line one\nline two", "note": "it's"}


def test_a_truncated_list_is_closed_but_a_value_cut_in_the_middle_is_not_guessed():
    assert repair.loose_json('{"items": [{"text": "a", "status": "done"}') == {"items": [{"text": "a",
                                                                                         "status": "done"}]}
    for cut in ('{"path": "a.t', '{"path":', '{"path": "a.txt", "x"', "{oops", "[1, 2]", '"just words"', "{path: 1}"):
        with pytest.raises(ValueError):
            repair.loose_json(cut)


def test_a_near_miss_tool_name_is_repaired_only_when_one_tool_matches():
    names = [found["function"]["name"] for found in DEFINITIONS]
    assert repair.matched_name("Read_File", names) == "read_file"
    assert repair.matched_name("readFile", names) == "read_file"
    assert repair.matched_name("read_fil", names) == "read_file"
    assert repair.matched_name("search_filez", ["search_file", "search_files"]) is None
    assert repair.matched_name("delete_everything", names) is None
    assert repair.matched_name("write_file", ["read_file"]) is None
    assert repair.matched_name("", names) is None


def test_no_built_in_tool_name_is_taken_for_another_built_in_tool():
    names = [found["function"]["name"] for found in DEFINITIONS]
    for name in names:
        assert repair.matched_name(name, names) == name
        assert repair.matched_name(name, [other for other in names if other != name]) is None


def test_a_near_miss_parameter_name_is_repaired_only_when_one_parameter_matches():
    properties = tools.PROPERTIES["read_file"]
    assert repair.repaired_keys({"pth": "a"}, properties) == {"path": "a"}
    assert repair.repaired_keys({"Path": "a"}, properties) == {"path": "a"}
    assert repair.repaired_keys({"itm": 1}, {"items": tools.TEXT, "itemz": tools.TEXT}) == {"itm": 1}
    assert repair.repaired_keys({"item": 1}, {"items": tools.TEXT, "itemz": tools.TEXT}) == {"item": 1}
    assert repair.repaired_keys({"path": "x", "pth": "y"}, properties) == {"path": "x", "pth": "y"}
    assert repair.repaired_keys({"nonsense": 1}, properties) == {"nonsense": 1}


def test_text_blocks_are_read_with_the_same_repair():
    content = ('I will read it.\n```tool\n{"name": "Read_File", "arguments": {"pth": "a.txt",}}\n```\n'
               '```python\nprint("hi")\n```\n```json\n{"name": "rm", "arguments": {}}\n```')
    calls, problems = repair.text_calls(content, DEFINITIONS)
    assert problems == []
    assert [(c["function"]["name"], json.loads(c["function"]["arguments"])) for c in calls] == [
        ("read_file", {"path": "a.txt"})]


def test_a_tool_block_that_cannot_be_read_is_reported_not_guessed():
    calls, problems = repair.text_calls('```tool\n{"name": "read_file", "arguments": {"path": "a.t\n```', DEFINITIONS)
    assert calls == [] and len(problems) == 1
    calls, problems = repair.text_calls('```tool\n{"name": "nothing_like_it", "arguments": {}}\n```', DEFINITIONS)
    assert calls == [] and "no tool called nothing_like_it" in problems[0]


def test_a_broken_call_is_repaired_and_run_and_the_conversation_keeps_the_repaired_form(tmp_path):
    (tmp_path / "a.txt").write_text("hello\n")
    scripted = ScriptedBrain(("", [broken_call("read_file", '```json\n{"path": "a.txt",}\n```')]), ("Read it.", []))
    answer, messages, _, _ = run(tmp_path, scripted)
    assert "1\thello" in results_sent(scripted, 1)[0]
    recorded = [m for m in messages if m.get("tool_calls")][0]["tool_calls"][0]["function"]
    assert recorded["arguments"] == json.dumps({"path": "a.txt"})
    assert answer == "Read it."


def test_a_wrong_case_tool_name_and_a_near_miss_parameter_run_as_the_right_call(tmp_path):
    (tmp_path / "a.txt").write_text("hello\n")
    scripted = ScriptedBrain(("", [broken_call("Read_File", "{'pth': 'a.txt'}")]), ("Done.", []))
    run(tmp_path, scripted)
    assert "1\thello" in results_sent(scripted, 1)[0]


def test_an_ambiguous_or_unknown_name_is_not_run_and_the_model_is_told_the_names(tmp_path):
    scripted = ScriptedBrain(("", [broken_call("delete_everything", "{}")]), ("Sorry.", []))
    run(tmp_path, scripted)
    result = results_sent(scripted, 1)[0]
    assert result.startswith(repair.UNKNOWN_TOOL_LEAD) and "read_file" in result and "Use one of these names" in result


def test_an_ambiguous_near_miss_is_left_alone(tmp_path):
    fixed = repair.repaired_call(broken_call("search_filez", '{"pattern": "x"}'), SEARCH_PAIR)
    assert fixed["function"]["name"] == "search_filez"


def test_arguments_that_stay_invalid_come_back_with_the_expected_shape(tmp_path):
    scripted = ScriptedBrain(("", [broken_call("read_file", '{"path": "a.t')]), ("Sorry.", []))
    run(tmp_path, scripted)
    result = results_sent(scripted, 1)[0]
    assert result.startswith("Error") and "valid JSON" in result
    assert 'Expected arguments for read_file: {"path": text (required)' in result


def test_a_repaired_call_still_meets_the_permission_gate(tmp_path):
    (tmp_path / "build").mkdir()
    scripted = ScriptedBrain(("", [broken_call("Run_Command", "{'cmd': 'rm -rf build',}")]), ("Left it.", []))
    workspace = tools.Workspace(tmp_path)
    run(tmp_path, scripted, gate=permissions.Gate(workspace, permissions.refuse))
    assert results_sent(scripted, 1) == [agent.REFUSED]
    assert (tmp_path / "build").is_dir()


def test_an_empty_reply_is_retried_with_a_nudge_then_the_turn_goes_on(tmp_path):
    scripted = ScriptedBrain(("", []), ("", []), ("Here you go.", []))
    answer, _, _, _ = run(tmp_path, scripted)
    assert answer == "Here you go."
    assert scripted.sent[1]["messages"][-1] == {"role": "user", "content": repair.NUDGE_AFTER_EMPTY}


def test_empty_replies_stop_after_the_retry_limit_with_an_honest_message(tmp_path):
    scripted = ScriptedBrain(*[("", [])] * (repair.MAX_EMPTY_RETRIES + 1))
    answer, messages, _, _ = run(tmp_path, scripted)
    assert answer == repair.EMPTY_STOPPED.format(count=repair.MAX_EMPTY_RETRIES + 1)
    assert messages[-1] == {"role": "assistant", "content": answer}
    assert len(scripted.sent) == repair.MAX_EMPTY_RETRIES + 1


class CutBrain(ScriptedBrain):
    def reply(self, messages, tools, on_text):
        reply = super().reply(messages, tools, on_text)
        return {**reply, "finish_reason": repair.LENGTH} if reply["content"].startswith("CUT") else reply


def test_a_reply_cut_by_the_length_limit_is_not_used_and_is_retried(tmp_path):
    cut_call = broken_call("write_file", '{"path": "big.txt", "text": "start')
    scripted = CutBrain(("CUT part", [cut_call]), ("Smaller step done.", []))
    answer, _, _, _ = run(tmp_path, scripted)
    assert answer == "Smaller step done."
    assert not (tmp_path / "big.txt").exists()
    assert scripted.sent[1]["messages"][-1] == {"role": "user", "content": agent.CUT_SHORT_ANSWER}


def test_length_cut_replies_stop_after_the_retry_limit_with_an_honest_message(tmp_path):
    scripted = CutBrain(*[("CUT again", [])] * (repair.MAX_LENGTH_RETRIES + 1))
    answer, _, _, _ = run(tmp_path, scripted)
    assert answer == repair.LENGTH_STOPPED.format(count=repair.MAX_LENGTH_RETRIES + 1)


def unusable_rounds(count):
    return [("", [broken_call("no_such_tool_at_all", json.dumps({"n": number}), f"u{number}")]) for number in range(count)]


def test_a_model_that_keeps_failing_tool_calls_is_switched_to_the_text_format_once(tmp_path):
    (tmp_path / "a.txt").write_text("hello\n")
    block = '```tool\n{"name": "read_file", "arguments": {"path": "a.txt",}}\n```'
    scripted = ScriptedBrain(*unusable_rounds(repair.TEXT_FORMAT_AFTER_FAILURES), (block, []),
                             ("```tool\n{'name': 'read_file', 'arguments': {'path': 'a.txt'}}\n```", []),
                             ("It says hello.", []))
    answer, _, screen, workspace = run(tmp_path, scripted)
    assert answer == "It says hello."
    assert screen.activity.count(repair.TEXT_SWITCH_NOTICE) == 1
    switched = scripted.sent[repair.TEXT_FORMAT_AFTER_FAILURES]
    assert switched["tools"] == []
    assert repair.TEXT_PROMPT_MARK in switched["messages"][0]["content"]
    assert [m for m in scripted.sent[0]["messages"] if m["role"] == "system"][0]["content"] == "You are ArtyCode."
    assert not any(m.get("tool_calls") or m["role"] == "tool" for m in switched["messages"][-1:])
    assert any(m["role"] == "user" and m["content"].startswith("Result of read_file:") for m in
               scripted.sent[-1]["messages"])
    assert repair.state_of(workspace).text_mode


def test_calls_written_in_the_text_format_still_go_through_the_permission_gate(tmp_path):
    (tmp_path / "build").mkdir()
    scripted = ScriptedBrain(*unusable_rounds(repair.TEXT_FORMAT_AFTER_FAILURES),
                             ('```tool\n{"name": "run_command", "arguments": {"command": "rm -rf build"}}\n```', []),
                             ("Left it.", []))
    workspace = tools.Workspace(tmp_path)
    run(tmp_path, scripted, gate=permissions.Gate(workspace, permissions.refuse))
    last = scripted.sent[-1]["messages"][-1]
    assert last["role"] == "user" and agent.REFUSED in last["content"]
    assert (tmp_path / "build").is_dir()


def test_the_text_format_notice_is_shown_once_per_session(tmp_path):
    workspace = tools.Workspace(tmp_path)
    screen = Screen()
    gate = permissions.Gate(workspace, lambda q, p="", s="": "y")
    for _ in range(2):
        scripted = ScriptedBrain(*unusable_rounds(repair.TEXT_FORMAT_AFTER_FAILURES), ("Sorry.", []))
        agent.run_turn([{"role": "system", "content": "s"}, {"role": "user", "content": "go"}], scripted, workspace,
                       gate, screen)
    assert screen.activity.count(repair.TEXT_SWITCH_NOTICE) == 1


def test_an_unreadable_text_block_gets_a_clear_error_and_stops_after_the_limit(tmp_path):
    bad = '```tool\n{"name": "read_file", "arguments": {"path": "a.t\n```'
    scripted = ScriptedBrain(*unusable_rounds(repair.TEXT_FORMAT_AFTER_FAILURES),
                             *[(bad, [])] * (repair.MAX_TEXT_FORMAT_RETRIES + 1))
    answer, _, _, _ = run(tmp_path, scripted)
    assert answer.startswith("I stopped because the model kept writing its tool calls")
    assert "not valid JSON" in scripted.sent[repair.TEXT_FORMAT_AFTER_FAILURES + 1]["messages"][-1]["content"]


class RefusingBrain(ScriptedBrain):
    saved = False

    def tools_refused(self):
        return True

    def remember_text_tool_format(self):
        type(self).saved = True


def test_a_server_that_says_tools_are_unsupported_switches_at_once_and_remembers(tmp_path):
    (tmp_path / "a.txt").write_text("hello\n")
    scripted = RefusingBrain(('```tool\n{"name": "read_file", "arguments": {"path": "a.txt"}}\n```', []),
                             ("Done reading.", []))
    answer, _, screen, _ = run(tmp_path, scripted)
    assert answer == "Done reading."
    assert screen.activity.count(repair.TEXT_UNSUPPORTED_NOTICE) == 1
    assert RefusingBrain.saved
    assert all(sent["tools"] == [] for sent in scripted.sent)


class RememberingBrain(ScriptedBrain):
    def uses_text_tool_format(self):
        return True


def test_a_model_remembered_as_needing_text_starts_in_it(tmp_path):
    scripted = RememberingBrain(("Hello.", []))
    _, _, screen, workspace = run(tmp_path, scripted)
    assert scripted.sent[0]["tools"] == []
    assert repair.TEXT_PROMPT_MARK in scripted.sent[0]["messages"][0]["content"]
    assert screen.activity.count(repair.TEXT_REMEMBERED_NOTICE) == 1
    assert repair.state_of(workspace).text_mode


def test_a_turn_that_ends_after_a_failed_call_does_not_claim_success(tmp_path):
    scripted = ScriptedBrain(("", [call("read_file", path="missing.txt")]), ("All done, the file is fine!", []))
    answer, messages, _, _ = run(tmp_path, scripted)
    assert answer.startswith("All done, the file is fine!")
    assert "I did not finish: my last step failed (read_file: Error" in answer
    assert messages[-1]["content"] == answer


def test_a_turn_that_recovers_after_a_failed_call_gets_no_warning(tmp_path):
    (tmp_path / "a.txt").write_text("x\n")
    scripted = ScriptedBrain(("", [call("read_file", path="missing.txt")]), ("", [call("read_file", path="a.txt")]),
                             ("Read it.", []))
    answer, _, _, _ = run(tmp_path, scripted)
    assert answer == "Read it."


def test_a_refused_repair_ends_the_turn_with_the_not_finished_note(tmp_path):
    scripted = ScriptedBrain(("", [broken_call("read_file", '{"path": "a.t')]), ("Done!", []))
    answer, _, _, _ = run(tmp_path, scripted)
    assert "I did not finish: my last step failed (read_file: Error: the arguments for read_file" in answer


def chunk(**delta):
    return f"data: {json.dumps({'choices': [{'delta': delta, 'finish_reason': None}]})}"


def test_a_streamed_reply_that_stopped_at_the_length_limit_says_so():
    lines = [chunk(content="partial"), "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "length"}]}),
             "data: [DONE]"]
    reply = brain.read_reply(iter(lines), lambda text: None)
    assert reply["finish_reason"] == repair.LENGTH
    normal = [chunk(content="ok"), "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]}),
              "data: [DONE]"]
    assert "finish_reason" not in brain.read_reply(iter(normal), lambda text: None)


def test_a_messages_reply_that_hit_max_tokens_says_so():
    with messages_server(posts=[(200, message_stream([{"type": "text", "text": "cut"}], stop_reason="max_tokens"))]
                         ) as (url, _):
        client = brain.Brain(settings.Settings(outside_url=url, outside_key="mk_messages_0123456789",
                                               outside_protocol="messages", model=f"outside/{MODEL}"))
        reply = client.reply([{"role": "user", "content": "hi"}], [], lambda text: None)
    assert reply["finish_reason"] == repair.LENGTH


def test_the_text_format_choice_is_saved_for_the_model_and_read_back(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    client = brain.Brain(settings.Settings(outside_url="http://127.0.0.1:1", outside_key="k",
                                           outside_protocol="messages", model="outside/small-one"))
    assert not client.uses_text_tool_format()
    client.remember_text_tool_format()
    assert client.uses_text_tool_format()
    again = brain.Brain(settings.load(environ={"XDG_CONFIG_HOME": str(tmp_path)}))
    assert settings.load(environ={"XDG_CONFIG_HOME": str(tmp_path)}).override_for("outside/small-one").tool_format == "text"
    assert again.settings.override_for("outside/small-one").tool_format == "text"


def test_a_bad_tool_format_in_the_settings_file_is_refused(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"model_overrides": [{"model": "x", "tool_format": "xml"}]}))
    with pytest.raises(settings.SettingsError, match="tool_format"):
        settings.load(path, {})


def test_a_failed_file_change_is_left_to_the_claims_check_not_flagged_twice(tmp_path):
    (tmp_path / "a.txt").write_text("one\n")
    scripted = ScriptedBrain(("", [call("read_file", path="a.txt")]),
                             ("", [call("edit_file", "c2", path="a.txt", old_text="zzz", new_text="y")]),
                             ("I could not change it.", []))
    answer, _, _, _ = run(tmp_path, scripted)
    assert answer == "I could not change it."
