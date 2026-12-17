import dataclasses
import json
import os
import sys
import threading
import time
import tracemalloc

import pytest

from arty_cli import agent, brain, codemode, extras, hooks, permissions, settings, stopkey, tools
from tests.portable import python_call
from tests.scripted import ScriptedBrain as SessionBrain
from tests.scripted import project, session_for, with_auto_sandbox
from tests.test_auto_mode import home


def call(name, call_id="c1", **arguments):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def script_call(script, call_id="c1"):
    return call(codemode.TOOL, call_id, script=script)


class ScriptedBrain:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []

    def reply(self, messages, tools, on_text):
        self.sent.append({"messages": [dict(message) for message in messages], "tools": tools})
        content, calls = self.replies.pop(0)
        return {"role": "assistant", "content": content, "tool_calls": calls}

    def tool_results(self, round_index):
        return [message["content"] for message in self.sent[round_index]["messages"] if message["role"] == "tool"]


class Screen:
    def __init__(self):
        self.text, self.activity, self.steps, self.outcomes = [], [], [], []

    def show_text(self, text):
        self.text.append(text)

    def show_activity(self, line):
        self.activity.append(line)

    def show_step(self, line):
        self.steps.append(line)

    def show_outcome(self, line, is_problem):
        self.outcomes.append(line)


class Asker:
    def __init__(self, answer=permissions.YES):
        self.answer = answer
        self.asked = []

    def __call__(self, question, preview="", scope=""):
        self.asked.append((question, preview, scope))
        return self.answer


def offered_with_scripts(extra=None):
    return agent.offered_definitions(extra or extras.NONE, code_mode=True)


def run_script_turn(tmp_path, script, gate=None, screen=None, extra=None, done=None):
    workspace = gate.workspace if gate is not None else tools.Workspace(tmp_path)
    gate = gate or permissions.Gate(workspace, Asker())
    scripted = ScriptedBrain(("", [script_call(script)]), ("Done.", []))
    agent.run_turn([{"role": "user", "content": "go"}], scripted, workspace, gate, screen or Screen(),
                   offered=offered_with_scripts(extra), extras=extra, done=done)
    return scripted.tool_results(1)[0]


def run_direct_turn(workspace, gate, name, arguments, extra=None):
    scripted = ScriptedBrain(("", [call(name, **arguments)]), ("Done.", []))
    agent.run_turn([{"role": "user", "content": "go"}], scripted, workspace, gate, Screen(),
                   offered=offered_with_scripts(extra), extras=extra)
    return scripted.tool_results(1)[0]


class FakeTools:
    def __init__(self, refused=()):
        self.calls = []
        self.refused = set(refused)

    def __call__(self, name, arguments):
        self.calls.append((name, arguments))
        if name in self.refused:
            return permissions.REFUSED, True
        return f"result of {name}", False


PARAMETERS = {"read_file": ["path", "offset", "limit"], "run_command": ["command", "timeout_seconds"],
              "write_file": ["path", "content", "overwrite"]}


def described(name, arguments, result):
    return f"{name} {json.dumps(arguments)}" + ("" if result is None else f": {result}")


def run_alone(script, fake=None, **options):
    fake = fake or FakeTools()
    outcome = codemode.run(script, PARAMETERS, fake, described, agent.NOT_FROM_SCRIPTS, **options)
    return outcome, fake


HOSTILE_SCRIPTS = [
    ("dunder attribute", "return ''.__class__", "can follow a dot"),
    ("dunder chain", "return [].__class__.__base__.__subclasses__()", "can follow a dot"),
    ("getattr chain", "return getattr(getattr('', '__cl' + 'ass__'), '__base__')", "no function or tool called getattr"),
    ("builtins by name", "return __builtins__", "names starting with _"),
    ("import by call", "return __import__('os')", "names starting with _"),
    ("import statement", "import os\nreturn os.getcwd()", "import isn't allowed"),
    ("from import", "from os import system", "import isn't allowed"),
    ("eval", "return eval('1')", "no function or tool called eval"),
    ("exec", "exec('x = 1')", "no function or tool called exec"),
    ("open", "return open('/etc/passwd')", "no function or tool called open"),
    ("type", "return type('')", "no function or tool called type"),
    ("globals", "return globals()", "no function or tool called globals"),
    ("format method", "return '{0.__class__}'.format('')", "can follow a dot, not .format"),
    ("format_map", "return '{x}'.format_map({'x': 1})", "can follow a dot, not .format_map"),
    ("percent format", "return '%s %s' % ('a', 'b')", "% on text isn't allowed"),
    ("ascii conversion", "x = 1\nreturn f'{x!a}'", "only !s and !r"),
    ("huge format width", "x = 1\nreturn f'{x:>{10 ** 6}}'", "isn't allowed in a script"),
    ("attribute in f-string", "x = ''\nreturn f'{x.__class__}'", "can follow a dot"),
    ("def", "def again():\n    return again()\nreturn again()", "def isn't allowed"),
    ("lambda", "again = lambda: 1\nreturn again()", "lambda isn't allowed"),
    ("class", "class Box:\n    pass", "class isn't allowed"),
    ("try", "try:\n    x = 1\nexcept Exception:\n    x = 2", "try isn't allowed"),
    ("with", "with x:\n    pass", "with isn't allowed"),
    ("walrus", "return (x := 1)", ":= isn't allowed"),
    ("star unpacking", "return [*'abc']", "* unpacking isn't allowed"),
    ("double star", "return dict(**{'a': 1})", "** unpacking isn't allowed"),
    ("generator", "return sum(x for x in [1])", "a generator expression isn't allowed"),
    ("set", "return {1, 2}", "a set isn't allowed"),
    ("function as a value", "x = [len, read_file]\nreturn x", "is a function"),
    ("call a subscript", "x = ['a']\nreturn x[0]()", "only functions and tools can be called"),
    ("bytes", "return b'x'", "bytes values aren't allowed"),
    ("endless while", "while True:\n    pass", "rounds in all"),
    ("nested huge loops", "n = 0\nfor a in range(10000):\n    for b in range(10000):\n        n += 1\nreturn n",
     "rounds in all"),
    ("comprehension loop", "return [a * b for a in range(10000) for b in range(10000)]", "rounds in all"),
    ("deep source nesting", "return " + "[" * 60 + "]" * 60, "nests too deeply"),
    ("deep data nesting", "x = []\nfor n in range(500):\n    x = [x]\nreturn x", "nests more than"),
    ("value holds itself", "x = [1]\nx.append(x)\nreturn str(x)", "nests more than"),
    ("giant repeat", "return 'a' * 10 ** 9", "would grow past"),
    ("giant list repeat", "return [0] * 10 ** 9", "would grow past"),
    ("doubling text", "s = 'a' * 1000\nwhile True:\n    s = s + s", "would grow past"),
    ("replace explosion", "s = 'a' * 1000\nreturn s.replace('a', 'a' * 1000)", "would grow past"),
    ("join explosion", "s = 'a' * 100000\nreturn s.join(['b'] * 20)", "would grow past"),
    ("giant power", "return 9 ** 9 ** 9", "would grow past"),
    ("giant number", "x = 2\nfor n in range(20):\n    x = x * x\nreturn x", "grew past"),
    ("giant range", "return range(10 ** 12)", "would grow past"),
    ("round digits", "return round(5, -10 ** 18)", "at most"),
    ("break outside a loop", "break", "only work inside a loop"),
    ("dict key list", "d = {}\nd[[1]] = 2", "dict keys must be"),
    ("tool not offered", "return notebook_edit('a.ipynb', 1)", "no function or tool called notebook_edit"),
    ("tool by name not offered", "return use_tool('notebook_edit', {})", "no tool called notebook_edit"),
    ("itself", "return run_tools(script='return 1')", "run_tools can't be called from a script"),
    ("itself by name", "return use_tool('run_tools', {'script': 'return 1'})", "run_tools can't be called"),
    ("explore helper", "return explore(task='look')", "explore can't be called from a script"),
    ("helper", "return helper(name='x', task='y')", "helper can't be called from a script"),
    ("plan", "return present_plan(plan='x')", "present_plan can't be called from a script"),
    ("rebinding a tool", "read_file = 1", "is a function here"),
    ("too long", "x = 1\n" * 5000, "longer than"),
    ("empty", "   ", "empty"),
]


@pytest.mark.parametrize("label, script, problem", HOSTILE_SCRIPTS, ids=[case[0] for case in HOSTILE_SCRIPTS])
def test_hostile_scripts_stop_with_a_reason_and_call_no_tool(label, script, problem):
    outcome, fake = run_alone(script)
    assert problem in outcome.problem
    assert fake.calls == [] and not outcome.returned


SMALL_TEXT = codemode.Limits(text_chars=1_000)
CHECKED_BEFORE_BUILT = "would grow past"
CHECKED_JOINS = [
    ("join over a text", "s = 'ab' * 10\nreturn s.join('b' * 100)"),
    ("join over a dict", "parts = [str(n) for n in range(100)]\nreturn ('a' * 20).join(dict(zip(parts, parts)))"),
    ("join over a list", "return ('a' * 20).join(['b'] * 100)"),
]


@pytest.mark.parametrize("label, script", CHECKED_JOINS, ids=[case[0] for case in CHECKED_JOINS])
def test_a_join_is_checked_before_the_joined_text_is_built(label, script):
    outcome, _fake = run_alone(script, limits=SMALL_TEXT)
    assert f"{CHECKED_BEFORE_BUILT} 1000 characters" in outcome.problem


def test_a_small_join_over_a_text_or_a_dict_still_works():
    outcome, _fake = run_alone("return ['-'.join('abc'), ','.join({'x': 1, 'y': 2})]")
    assert outcome.value == ["a-b-c", "x,y"]


def test_an_f_string_is_checked_before_its_parts_are_joined():
    outcome, _fake = run_alone("x = 'a' * 600\nreturn f'{x}{x}'", limits=SMALL_TEXT)
    assert f"{CHECKED_BEFORE_BUILT} 1000 characters" in outcome.problem


def test_print_builds_only_as_much_as_it_has_room_for():
    script = "x = 'a' * 400000\nprint(" + ", ".join(["x"] * 20) + ")"
    tracemalloc.start()
    try:
        outcome, _fake = run_alone(script)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert outcome.printed == ["a" * 4000 + "\n" + codemode.PRINTED_CUT]
    assert peak < 2_000_000


def test_print_with_a_long_separator_is_cut_to_its_room():
    outcome, _fake = run_alone("print('a', 'b', sep='-' * 5000)\nprint('more')")
    assert outcome.printed == ["a" + "-" * 3999 + "\n" + codemode.PRINTED_CUT]


def test_print_still_joins_with_sep_and_end():
    outcome, _fake = run_alone("print('a', 1, [2], sep=', ', end='!\\n')\nprint('b', end='')")
    assert outcome.printed == ["a, 1, [2]!", "b"]


HUGE_KEY = "M = 2305843009213693951\n"
HUGE_KEYS = [
    ("literal", "return {M: 1}"),
    ("item", "d = {}\nd[M] = 1"),
    ("negative item", "d = {}\nd[-M] = 1"),
    ("changed item", "d = {M - 1: 0}\nd[M - 1] += 1\nd[M] += 1"),
    ("dict of pairs", "return dict([[M, 1]])"),
    ("dict of zip", "r = range(0, 3 * M, M)\nreturn dict(zip(r, r))"),
    ("update", "r = range(0, 3 * M, M)\nd = {}\nd.update(zip(r, r))"),
    ("setdefault", "d = {}\nd.setdefault(M, 1)"),
    ("get", "return {}.get(M)"),
    ("pop", "return {}.pop(M, 0)"),
    ("comprehension", "return {k: 1 for k in [M]}"),
]


@pytest.mark.parametrize("label, script", HUGE_KEYS, ids=[case[0] for case in HUGE_KEYS])
def test_a_whole_number_too_big_to_hash_apart_is_refused_as_a_dict_key(label, script):
    outcome, _fake = run_alone(HUGE_KEY + script)
    assert "can't be a dict key" in outcome.problem


def test_update_and_dict_take_any_named_key():
    outcome, _fake = run_alone("d = {'a': 1}\nd.update({'b': 2}, value=3)\nd.update([['c', 4]])\n"
                               "return [d, dict(value=5)]")
    assert outcome.value == [{"a": 1, "b": 2, "value": 3, "c": 4}, {"value": 5}]


def test_whole_number_keys_below_the_hash_size_still_work():
    outcome, _fake = run_alone(HUGE_KEY + "d = {M - 1: 1, -(M - 1): 2}\nd.update([[3, 4]])\nreturn d")
    modulus = sys.hash_info.modulus
    assert outcome.value == {modulus - 1: 1, 1 - modulus: 2, 3: 4}


COUNTED_FIRST = [
    ("enumerate over a text", "return enumerate('a' * 50)"),
    ("zip over texts", "return zip('a' * 50, 'b' * 60)"),
]


@pytest.mark.parametrize("label, script", COUNTED_FIRST, ids=[case[0] for case in COUNTED_FIRST])
def test_enumerate_and_zip_count_their_items_before_building_them(label, script):
    outcome, _fake = run_alone(script, limits=codemode.Limits(items=10))
    assert f"{CHECKED_BEFORE_BUILT} 10 items" in outcome.problem


def test_enumerate_and_zip_still_pair_items():
    outcome, _fake = run_alone("return [enumerate('ab', 1), zip([1, 2, 3], 'xy')]")
    assert outcome.value == [[[1, "a"], [2, "b"]], [[1, "x"], [2, "y"]]]


class ClientLeft(Exception):
    pass


def test_an_exception_from_a_tool_that_is_not_a_script_error_passes_through():
    class Leaving(FakeTools):
        def __call__(self, name, arguments):
            raise ClientLeft("the client stopped reading")

    with pytest.raises(ClientLeft):
        run_alone("read_file('a')", Leaving())


@pytest.mark.parametrize("script, word", [("x = 1\nreturn 1 << 2", "<<"), ("x = 1\nreturn ~x", "~"),
                                          ("x = 1\nreturn x @ x", "@")])
def test_a_refused_operator_names_its_line(script, word):
    outcome, _fake = run_alone(script)
    assert outcome.problem == f"{word} isn't allowed in a script" and outcome.line == 2


def test_problems_say_nothing_about_python_internals():
    digits, _fake = run_alone("return int('9' * 5000)")
    overflow, _fake = run_alone("return 2.0 ** 10000")
    assert "sys." not in digits.problem and "4300 digits" in digits.problem
    assert overflow.problem == "a number grew too big"


def test_comprehension_names_stay_inside_it_as_in_python():
    outcome, _fake = run_alone("a = 'kept'\nx = [a for a in [1, 2]]\ny = {b: c for b, c in [[1, 2]]}\n"
                               "return [a, x, y]")
    assert outcome.value == ["kept", [1, 2], {1: 2}]
    missing, _fake = run_alone("x = [b for b in [1]]\nreturn b")
    assert "b isn't set" in missing.problem


def test_a_script_that_keeps_its_own_time_is_stopped_by_the_clock():
    ticks = iter(range(1_000_000))
    outcome, _fake = run_alone("n = 0\nwhile n < 5000:\n    n += 1", clock=lambda: next(ticks) * 0.01)
    assert "seconds of its own time" in outcome.problem


def test_time_spent_inside_tools_does_not_count_against_the_script():
    now = [0.0]

    class SlowTools(FakeTools):
        def __call__(self, name, arguments):
            now[0] += 100
            return super().__call__(name, arguments)

    outcome, fake = run_alone("a = read_file('a')\nb = read_file('b')\nreturn [a, b]", SlowTools(), clock=lambda: now[0])
    assert outcome.problem == "" and outcome.value == ["result of read_file", "result of read_file"]
    assert len(fake.calls) == 2


def test_a_script_may_call_only_so_many_tools():
    outcome, fake = run_alone("for n in range(100):\n    read_file('a')", limits=codemode.Limits(tool_calls=3))
    assert "more than 3 tools" in outcome.problem and len(fake.calls) == 3


def test_a_script_that_does_too_much_work_is_stopped():
    outcome, _fake = run_alone("x = []\nfor n in range(5000):\n    x = x + [n]", limits=codemode.Limits(steps=50_000))
    assert "steps of work" in outcome.problem


def test_a_refused_call_raises_inside_the_script_and_nothing_after_it_runs():
    outcome, fake = run_alone("read_file('a')\nrun_command('make deploy')\nwrite_file('b', 'x')",
                              FakeTools(refused={"run_command"}))
    assert outcome.refusal == permissions.REFUSED and outcome.line == 2
    assert [name for name, _arguments in fake.calls] == ["read_file", "run_command"]
    text = codemode.result_text(outcome, 4000)
    assert text.startswith(permissions.REFUSED) and "nothing after it ran" in text


def test_tool_errors_are_values_the_script_can_look_at():
    class Failing(FakeTools):
        def __call__(self, name, arguments):
            self.calls.append((name, arguments))
            return "Error: no such file", False

    outcome, _fake = run_alone("found = read_file('missing.txt')\nreturn found.startswith('Error')", Failing())
    assert outcome.value is True


def test_ordinary_scripts_work():
    script = ("lines = 'a\\nb\\nTODO c'.splitlines()\n"
              "todo = [line for line in lines if 'TODO' in line]\n"
              "counts = {}\n"
              "for word in ['x', 'y', 'x']:\n"
              "    counts[word] = counts.get(word, 0) + 1\n"
              "pairs = [f'{key}={value}' for key, value in counts.items()]\n"
              "return {'todo': todo, 'pairs': sorted(pairs), 'sum': sum(range(5)), 'first': lines[0].upper()}")
    outcome, _fake = run_alone(script)
    assert outcome.problem == ""
    assert outcome.value == {"todo": ["TODO c"], "pairs": ["x=2", "y=1"], "sum": 10, "first": "A"}


def test_arguments_go_to_tools_in_order_or_by_name():
    outcome, fake = run_alone("read_file('a.py', 3)\nread_file(path='b.py', limit=2)\nuse_tool('read_file', {'path': 'c'})")
    assert outcome.problem == ""
    assert [arguments for _name, arguments in fake.calls] == [{"path": "a.py", "offset": 3}, {"path": "b.py", "limit": 2},
                                                              {"path": "c"}]


def test_the_last_line_is_the_answer_when_nothing_is_returned():
    outcome, _fake = run_alone("x = 2\nx * 21")
    assert outcome.value == 42
    printed, _fake = run_alone("print('hi', [1])\nx = 1")
    assert printed.value is None and printed.printed == ["hi [1]"]
    assert codemode.result_text(printed, 4000).startswith(codemode.NOTHING_RETURNED)


def test_a_script_through_the_agent_returns_only_its_answer_and_a_list_of_calls(tmp_path):
    for name in ("a.py", "b.py", "c.py"):
        (tmp_path / name).write_text(f"SECRET_BODY_{name}\n" + ("# TODO\n" if name != "b.py" else ""))
    screen = Screen()
    result = run_script_turn(tmp_path, "found = []\nfor path in ['a.py', 'b.py', 'c.py']:\n"
                                       "    if 'TODO' in read_file(path):\n        found.append(path)\nreturn found",
                             screen=screen)
    assert result.startswith(f"{codemode.RETURNED_LEAD}\n['a.py', 'c.py']")
    assert "Tool calls (3):" in result and "- Read a.py: 2 lines" in result
    assert "SECRET_BODY" not in result
    assert screen.steps == [codemode.STEP_LABEL, "Read a.py", "Read b.py", "Read c.py"]
    assert "found = []" in screen.activity
    assert screen.outcomes[-1] == "answered after 3 tool calls"


def test_argument_names_are_repaired_in_a_script_as_they_are_for_a_direct_call(tmp_path):
    (tmp_path / "a.txt").write_text("alpha\n")
    result = run_script_turn(tmp_path, "return read_file(PATH='a.txt')")
    assert result.startswith(f"{codemode.RETURNED_LEAD}\n") and "alpha" in result


def test_a_long_answer_is_cut_to_the_result_budget(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.result_chars = 2_000
    result = run_script_turn(tmp_path, "return 'x' * 100000", gate=permissions.Gate(workspace, Asker()))
    assert len(result) < 2_500 and result.startswith(codemode.RETURNED_LEAD)


def permission_cases(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n")
    return [("run_command", {"command": "make deploy"}, "run_command(command='make deploy')"),
            ("read_file", {"path": str(outside)}, f"read_file(path={str(outside)!r})"),
            ("web_fetch", {"url": "https://example.org/x"}, "web_fetch(url='https://example.org/x')")]


@pytest.mark.parametrize("answer", [permissions.YES, permissions.NO])
def test_a_scripted_call_asks_the_same_question_and_gets_the_same_decision_as_a_direct_call(tmp_path, monkeypatch,
                                                                                           answer):
    project_folder = tmp_path / "project"
    project_folder.mkdir()
    ran = []
    for name in ("run_command", "read_file", "web_fetch"):
        monkeypatch.setitem(tools.HANDLERS, name, lambda workspace, _name=name, **arguments: ran.append(_name) or "ran")
    for name, arguments, scripted in permission_cases(tmp_path):
        direct_asker, script_asker = Asker(answer), Asker(answer)
        direct_workspace, script_workspace = tools.Workspace(project_folder), tools.Workspace(project_folder)
        direct = run_direct_turn(direct_workspace, permissions.Gate(direct_workspace, direct_asker), name, arguments)
        through_script = run_script_turn(tmp_path, f"return {scripted}",
                                         gate=permissions.Gate(script_workspace, script_asker))
        assert direct_asker.asked == script_asker.asked and len(direct_asker.asked) == 1
        if answer == permissions.YES:
            assert direct == "ran" and through_script.startswith(f"{codemode.RETURNED_LEAD}\nran")
        else:
            assert direct == agent.REFUSED and through_script.startswith(agent.REFUSED)
    assert len(ran) == (6 if answer == permissions.YES else 0)


def test_an_edit_in_a_script_shows_the_same_diff_question(tmp_path):
    for folder in ("direct", "scripted"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "a.py").write_text("x = 1\n")
    asked = {}
    for folder in ("direct", "scripted"):
        workspace = tools.Workspace(tmp_path / folder)
        tools.run("read_file", {"path": "a.py"}, workspace)
        asker = Asker()
        gate = permissions.Gate(workspace, asker)
        if folder == "direct":
            run_direct_turn(workspace, gate, "edit_file", {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"})
        else:
            run_script_turn(tmp_path, "edit_file('a.py', 'x = 1', 'x = 2')", gate=gate)
        asked[folder] = asker.asked
        assert (tmp_path / folder / "a.py").read_text() == "x = 2\n"
    assert asked["direct"] == asked["scripted"] and "x = 2" in asked["direct"][0][1]


def test_a_denied_call_stops_the_script_and_says_so(tmp_path):
    workspace = tools.Workspace(tmp_path)
    done = []
    result = run_script_turn(tmp_path, "run_command('make deploy')\nwrite_file('after.txt', 'x')",
                             gate=permissions.Gate(workspace, permissions.refuse), done=done)
    assert result.startswith(agent.REFUSED)
    assert "line 1" in result and "Run make deploy was not allowed" in result
    assert not (tmp_path / "after.txt").exists() and done == []


def test_auto_mode_refuses_a_denied_command_inside_a_script_without_asking(tmp_path):
    workspace = tools.Workspace(tmp_path)
    asker = Asker()
    gate = permissions.Gate(workspace, asker, mode=permissions.AUTO)
    gate.rules = permissions.Rules(deny=["run_command(rm:*)"])
    result = run_script_turn(tmp_path, "run_command('rm -rf build')\nwrite_file('after.txt', 'x')", gate=gate)
    assert result.startswith(permissions.RULE_DENIED) and "was not allowed" in result
    assert asker.asked == [] and not (tmp_path / "after.txt").exists()


def test_auto_mode_refuses_an_ask_rule_inside_a_script_as_it_does_directly(tmp_path):
    workspace = tools.Workspace(tmp_path)
    asker = Asker()
    gate = permissions.Gate(workspace, asker, mode=permissions.AUTO)
    gate.rules = permissions.Rules(ask=["run_command(git push:*)"])
    direct = run_direct_turn(workspace, gate, "run_command", {"command": "git push origin main"})
    scripted = run_script_turn(tmp_path, "run_command('git push origin main')", gate=gate)
    assert direct == permissions.RULE_ASKED_IN_AUTO and scripted.startswith(permissions.RULE_ASKED_IN_AUTO)
    assert asker.asked == []


def test_auto_mode_refuses_a_file_that_runs_code_later_inside_a_script(home):
    workspace = with_auto_sandbox(tools.Workspace(home / "project"))
    asker = Asker()
    gate = permissions.Gate(workspace, asker, mode=permissions.AUTO)
    result = run_script_turn(home / "project", "write_file('~/.bashrc', 'echo hi')\nwrite_file('after.txt', 'x')",
                             gate=gate)
    assert result.startswith(permissions.AUTO_LEFT_ALONE_LEAD) and "was not allowed" in result
    assert asker.asked == [] and not (home / ".bashrc").exists()
    assert not (home / "project" / "after.txt").exists()


def test_a_hook_that_blocks_a_call_inside_a_script_stops_it(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    workspace = tools.Workspace(tmp_path)
    tools.run("read_file", {"path": "a.py"}, workspace)
    block = tmp_path / "block.py"
    block.write_text("import sys\nsys.stderr.write('a.py is frozen')\nsys.exit(2)\n")
    hooked = extras.Extras(hooks=hooks.Hooks([hooks.Hook("PreToolUse", "edit_file", python_call(block), 30, "yours")],
                                             workspace))
    asker = Asker()
    result = run_script_turn(tmp_path, "edit_file('a.py', 'x = 1', 'x = 2')\nwrite_file('after.txt', 'x')",
                             gate=permissions.Gate(workspace, asker), extra=hooked)
    assert result.startswith(f"{agent.HOOK_BLOCKED} a.py is frozen")
    assert asker.asked == [] and (tmp_path / "a.py").read_text() == "x = 1\n" and not (tmp_path / "after.txt").exists()


def test_a_deny_rule_on_run_tools_stops_the_script_before_it_starts(tmp_path):
    workspace = tools.Workspace(tmp_path)
    gate = permissions.Gate(workspace, Asker(), mode=permissions.ALLOW_ALL)
    gate.rules = permissions.Rules(deny=[codemode.TOOL])
    result = run_script_turn(tmp_path, "write_file('after.txt', 'x')", gate=gate)
    assert result == permissions.RULE_DENIED and not (tmp_path / "after.txt").exists()


def test_an_ask_rule_on_run_tools_asks_before_the_script_starts(tmp_path):
    workspace = tools.Workspace(tmp_path)
    asker = Asker(permissions.NO)
    gate = permissions.Gate(workspace, asker, mode=permissions.ALLOW_ALL)
    gate.rules = permissions.Rules(ask=[codemode.TOOL])
    result = run_script_turn(tmp_path, "write_file('after.txt', 'x')", gate=gate)
    assert result.startswith(permissions.REFUSED_LEAD) and not (tmp_path / "after.txt").exists()
    assert [question for question, _preview, _scope in asker.asked] == [
        permissions.RULE_ASK_QUESTION.format(call=codemode.TOOL)]


def test_a_hook_that_asks_about_run_tools_asks_before_the_script_starts(tmp_path):
    workspace = tools.Workspace(tmp_path)
    decide = tmp_path / "decide.py"
    decide.write_text("import json\nprint(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', "
                      "'permissionDecision': 'ask', 'permissionDecisionReason': 'scripts need a look'}}))\n")
    hooked = extras.Extras(hooks=hooks.Hooks([hooks.Hook("PreToolUse", codemode.TOOL, python_call(decide), 30,
                                                         "yours")], workspace))
    asker = Asker(permissions.NO)
    gate = permissions.Gate(workspace, asker, mode=permissions.ALLOW_ALL)
    result = run_script_turn(tmp_path, "write_file('after.txt', 'x')", gate=gate, extra=hooked)
    assert result.startswith(permissions.REFUSED_LEAD) and not (tmp_path / "after.txt").exists()
    assert len(asker.asked) == 1 and "scripts need a look" in asker.asked[0][0]


def test_plan_mode_refuses_a_change_inside_a_script(tmp_path):
    workspace = tools.Workspace(tmp_path)
    result = run_script_turn(tmp_path, "write_file('new.txt', 'x')", gate=permissions.Gate(workspace, Asker(),
                                                                                         mode=permissions.PLAN))
    assert result.startswith(permissions.PLAN_REFUSAL) and not (tmp_path / "new.txt").exists()


def test_run_tools_is_not_offered_unless_turned_on_and_is_unknown_then(tmp_path):
    names = [definition["function"]["name"] for definition in agent.offered_definitions(extras.NONE)]
    assert codemode.TOOL not in names
    workspace = tools.Workspace(tmp_path)
    scripted = ScriptedBrain(("", [script_call("return 1")]), ("Done.", []))
    agent.run_turn([{"role": "user", "content": "go"}], scripted, workspace, permissions.Gate(workspace, Asker()),
                   Screen())
    assert scripted.tool_results(1)[0].startswith("Error: there is no tool called run_tools")


def test_a_helper_never_gets_run_tools(tmp_path):
    workspace = tools.Workspace(tmp_path)
    replies = {"main": [("", [call("explore", "e1", task="look")]), ("Done.", [])],
               "helper": [("", [script_call("return 1", "h1")]), ("nothing", [])]}
    seen = []

    class HelperBrain:
        def reply(self, messages, tools, on_text):
            side = "helper" if messages[0].get("content") == agent.EXPLORER_PROMPT else "main"
            if side == "helper":
                seen.append([message["content"] for message in messages if message["role"] == "tool"])
                assert codemode.TOOL not in [definition["function"]["name"] for definition in tools]
            content, calls = replies[side].pop(0)
            return {"role": "assistant", "content": content, "tool_calls": calls}

    agent.run_turn([{"role": "user", "content": "go"}], HelperBrain(), workspace, permissions.Gate(workspace, Asker()),
                   Screen(), offered=offered_with_scripts())
    assert seen[-1][0].startswith("Error: there is no tool called run_tools")


def test_the_session_offers_run_tools_only_to_a_model_with_it_turned_on(project):
    model = SessionBrain([])
    session = session_for(project, model)
    assert codemode.TOOL not in [definition["function"]["name"] for definition in session.offered()]
    model.uses_code_mode = lambda: True
    assert codemode.TOOL in [definition["function"]["name"] for definition in session.offered()]


def test_code_mode_is_set_per_model_in_your_own_settings_only(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"model_overrides": [{"model": "outside/work/small*", "code_mode": True},
                                                      {"model": "outside/work/small-off", "code_mode": False}]}))
    loaded = settings.load(config, environ={})
    assert loaded.code_mode_for("outside/work/small-7b") is True
    assert loaded.code_mode_for("outside/work/small-off") is False
    assert loaded.code_mode_for("outside/work/big") is None
    project_folder = tmp_path / "project"
    (project_folder / ".arty").mkdir(parents=True)
    (project_folder / ".arty" / "settings.json").write_text(
        json.dumps({"model_overrides": [{"model": "outside/work/big", "code_mode": True}]}))
    trusted = settings.with_project_profiles(loaded, project_folder, trusted=True)
    assert trusted.code_mode_for("outside/work/big") is None


def test_an_exact_entry_wins_and_between_patterns_the_higher_one_wins(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"model_overrides": [{"model": "outside/work/*", "code_mode": True},
                                                      {"model": "outside/work/small*", "code_mode": False},
                                                      {"model": "outside/work/small-7b", "code_mode": True}]}))
    loaded = settings.load(config, environ={})
    assert loaded.code_mode_for("outside/work/small-3b") is True
    assert loaded.code_mode_for("outside/work/small-7b") is True
    config.write_text(json.dumps({"model_overrides": [{"model": "outside/work/small*", "code_mode": False},
                                                      {"model": "outside/work/*", "code_mode": True}]}))
    assert settings.load(config, environ={}).code_mode_for("outside/work/small-3b") is False


def test_a_code_mode_that_is_not_true_or_false_is_refused(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"model_overrides": [{"model": "m", "code_mode": "yes"}]}))
    with pytest.raises(settings.SettingsError, match="code_mode"):
        settings.load(config, environ={})


def test_the_brain_uses_code_mode_only_where_it_is_turned_on(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"api_key": "k", "base_url": "http://brain.test", "model": "arty/small",
                                  "model_overrides": [{"model": "arty/small", "code_mode": True}]}))
    loaded = settings.load(config, environ={})
    assert brain.Brain(loaded).uses_code_mode() is True
    assert brain.Brain(dataclasses.replace(loaded, model="arty/other")).uses_code_mode() is False


def test_a_script_runs_beside_parallel_helpers_and_two_scripts_keep_their_own_names(tmp_path):
    (tmp_path / "a.txt").write_text("alpha\n")
    workspace = tools.Workspace(tmp_path)
    main = [("", [call("explore", "e1", task="one"), script_call("x = 1\nreturn x", "s1"),
                  call("explore", "e2", task="two"), script_call("return x", "s2"),
                  call("read_file", "r1", path="a.txt")]), ("Done.", [])]
    helper_threads = []

    class ParallelBrain:
        def __init__(self):
            self.sent = []

        def reply(self, messages, tools, on_text):
            if messages[0].get("content") == agent.EXPLORER_PROMPT:
                helper_threads.append(threading.current_thread())
                return {"role": "assistant", "content": f"helper saw {messages[1]['content']}", "tool_calls": []}
            self.sent.append([dict(message) for message in messages])
            content, calls = main.pop(0)
            return {"role": "assistant", "content": content, "tool_calls": calls}

    model = ParallelBrain()
    agent.run_turn([{"role": "user", "content": "go"}], model, workspace, permissions.Gate(workspace, Asker()),
                   Screen(), offered=offered_with_scripts())
    results = [message["content"] for message in model.sent[1] if message["role"] == "tool"]
    assert results[0] == "helper saw one" and results[2] == "helper saw two"
    assert results[1].startswith(f"{codemode.RETURNED_LEAD}\n1")
    assert results[3].startswith("Error: the script stopped at line 1: x isn't set")
    assert "alpha" in results[4]
    assert all(thread is not threading.main_thread() for thread in helper_threads) and len(helper_threads) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="checks the stopped process by its id on a POSIX system")
def test_esc_mid_script_stops_the_script_and_its_running_tool(tmp_path):
    pid_file = tmp_path / "pid.txt"
    sleeper = tmp_path / "sleeper.py"
    sleeper.write_text("import os, pathlib, sys, time\n"
                       "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
                       "time.sleep(60)\n")
    command = python_call(sleeper, pid_file)
    workspace = tools.Workspace(tmp_path)
    done = []

    def press_esc():
        deadline = time.monotonic() + 20
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        stopkey.interrupt_main_thread()

    presser = threading.Thread(target=press_esc, daemon=True)
    scripted = ScriptedBrain(("", [script_call(f"run_command({command!r})\nwrite_file('after.txt', 'x')")]))
    started = time.monotonic()
    presser.start()
    with pytest.raises(KeyboardInterrupt):
        agent.run_turn([{"role": "user", "content": "go"}], scripted, workspace,
                       permissions.Gate(workspace, Asker(), mode=permissions.ALLOW_ALL), Screen(),
                       offered=offered_with_scripts(), done=done)
    presser.join(5)
    assert time.monotonic() - started < 30
    assert not (tmp_path / "after.txt").exists()
    assert done == [f"run_command {command} ({agent.STOPPED_PART_WAY})"]
    pid = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and process_is_running(pid):
        time.sleep(0.05)
    assert not process_is_running(pid)


def process_is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    status = f"/proc/{pid}/status"
    if os.path.exists(status):
        with open(status, encoding="utf-8") as found:
            return "zombie" not in found.read()
    return True
