import threading
import time

import pytest

from arty_cli import cli, codesearch, repomap, tools
from tests.scaling import assert_costs_like, assert_grows_linearly
from tests.scripted import OPEN_DESCRIPTORS, ScriptedBrain, project, session_for
from tests.work_meter import IgnoreWork

__all__ = ["project"]


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def workspace_for(root):
    workspace = tools.Workspace(root)
    workspace.repo_map = repomap.RepoMap(root, root.parent / f"{root.name}-cache")
    return workspace


def ask(workspace, name, **arguments):
    return tools.run(name, arguments, workspace)


def ignore_each(root, paths):
    ignores = codesearch.Ignores(root)
    for path in paths:
        ignores.is_ignored(path)


SEGMENT_MATCHES = 300_000
PLAIN_LOOKUPS = 40_000
PLAIN_RULES_OF_EACH_KIND = 600


def bare_match(name, expression):
    return expression.match(name) is not None


def bare_lookup(names, suffixes, paths, inside, name):
    best = max(names.get(name, -1), paths.get(inside, -1))
    for start in range(len(name) + 1):
        best = max(best, suffixes.get(name[start:], -1))
    return best


def files_and_folders_under(root):
    return sum(1 for _ in root.rglob("*"))


def assert_plain_rules_cost_one_pass(work, root):
    assert work.most_verdicts_on_one_path() == 1
    assert work.most_segment_matches_in_one_pass() == work.most_path_steps_in_one_pass() == 0
    assert 0 < work.most_alternatives_in_one_pass() <= codesearch.MAX_RULES_PER_FILE * files_and_folders_under(root)


DEEP_TABLE = "TEXT = (\n" + "".join(f"    'line {number}' +\n" for number in range(1000)) + "    '')\n\n\ndef used():\n    return TEXT\n"
LONG_CHAIN = "value = a" + ".b" * 600 + "\n\n\ndef kept():\n    pass\n"
MANY_BRANCHES = "def pick(x):\n    if x == 0:\n        return 0\n" + "".join(
    f"    elif x == {number}:\n        return {number}\n" for number in range(1, 700)) + "\n\ndef after():\n    pass\n"


@pytest.mark.parametrize("source", [DEEP_TABLE, LONG_CHAIN, MANY_BRANCHES])
def test_a_valid_but_deeply_nested_python_file_never_stops_the_session(project, source):
    write(project, "table.py", source)
    session = session_for(project, ScriptedBrain(["Hello."]))
    session.workspace.repo_map = repomap.RepoMap(project, project.parent / "cache")
    assert isinstance(session, cli.Session)
    assert "table.py" in session.fresh()[0]["content"]
    session.ask("hello")
    assert session.messages[-1]["content"] == "Hello."


@pytest.mark.parametrize("source,name", [(DEEP_TABLE, "used"), (LONG_CHAIN, "kept"), (MANY_BRANCHES, "after")])
def test_the_tools_still_list_what_a_deeply_nested_file_defines(tmp_path, source, name):
    write(tmp_path, "table.py", source)
    workspace = workspace_for(tmp_path)
    assert f"table.py:" in ask(workspace, "impact", target=name)
    assert f"{name}" in ask(workspace, "search_code", query=name)


def test_one_segment_match_costs_about_one_regex_match():
    expression = codesearch.compiled_segment("*a*b*c")

    def match_repeatedly(match):
        for _ in range(SEGMENT_MATCHES):
            match("abc", expression)

    assert_costs_like(lambda: match_repeatedly(codesearch.segment_matches), lambda: match_repeatedly(bare_match))


def test_a_plain_rule_lookup_costs_about_a_few_dictionary_reads(tmp_path):
    numbers = range(PLAIN_RULES_OF_EACH_KIND)
    names = {f"name{number}": number for number in numbers}
    suffixes = {f".end{number}": number for number in numbers}
    paths = {f"folder/path{number}": number for number in numbers}
    lines = [*names, *(f"*{suffix}" for suffix in suffixes), *paths]
    matcher = codesearch.PlainMatcher(list(enumerate(map(codesearch.ignore_rule, lines))))
    ignores = codesearch.Ignores(tmp_path)
    inside, name = "src/app/module.py", "module.py"

    def look_up_repeatedly(lookup):
        for _ in range(PLAIN_LOOKUPS):
            lookup()

    assert matcher.lookup("folder/path7", "path7", ignores) == lines.index("folder/path7")
    assert_costs_like(lambda: look_up_repeatedly(lambda: matcher.lookup(inside, name, ignores)),
                      lambda: look_up_repeatedly(lambda: bare_lookup(names, suffixes, paths, inside, name)))


def test_a_gitignore_with_a_slow_looking_pattern_is_answered_at_once(tmp_path):
    write(tmp_path, ".gitignore", "**a**a**a**a**a**c\n")
    write(tmp_path, "a" * 60 + "/" + "a" * 60 + "1.py", "def start():\n    pass\n")
    assert_costs_like(lambda: ignore_each(tmp_path, ["a" * 60 + "/" + "a" * 60 + "1.py"]),
                      lambda: ignore_each(tmp_path, ["b" * 60 + "/" + "b" * 60 + "1.py"]))
    assert "start" in ask(workspace_for(tmp_path), "impact", target="start")


def test_a_gitignore_with_a_backwards_range_does_not_break_the_tools(tmp_path):
    write(tmp_path, ".gitignore", "[z-a]x\n*.log\n")
    write(tmp_path, "app.py", "def start():\n    pass\n")
    workspace = workspace_for(tmp_path)
    assert "app.py:1" in ask(workspace, "impact", target="start")
    assert "app.py:1" in ask(workspace, "search_code", query="start")


@pytest.mark.parametrize("line,hidden,shown", [
    ("build_out/", "build_out/x.py", "keep/x.py"),
    ("/top.py", "top.py", "sub/top.py"),
    ("sub/*.py", "sub/a.py", "other/a.py"),
    ("**/gen/", "deep/gen/g.py", "deep/real/g.py"),
    ("docs/**", "docs/a/b.py", "src/b.py"),
    ("*.tmp.py\n!keep.tmp.py", "x.tmp.py", "keep.tmp.py"),
])
def test_gitignore_patterns_keep_their_meaning(tmp_path, line, hidden, shown):
    write(tmp_path, ".gitignore", line + "\n")
    ignores = codesearch.Ignores(tmp_path)
    assert ignores.is_ignored(hidden)
    assert not ignores.is_ignored(shown)


@pytest.mark.parametrize("name,line", [("big.js", "function f(){g()}\n"), ("big.go", "func f() { g() }\n")])
def test_many_calls_in_a_file_are_read_in_linear_time(tmp_path, name, line):
    def read(lines):
        path = write(tmp_path, name, line * lines)
        assert repomap.RepoMap(tmp_path, None).fresh_entry(path, [])["calls"] is not None

    assert_grows_linearly(read, 4000)


def test_a_file_that_runs_out_of_time_is_left_unread_not_half_written(tmp_path, monkeypatch):
    write(tmp_path, "a.js", "function f(){g()}\n" * 3000)
    write(tmp_path, "b.py", "def start():\n    pass\n")
    monkeypatch.setattr(repomap, "BUILD_SECONDS", -1.0)
    mapper = repomap.RepoMap(tmp_path, None)
    entries = mapper.entries()
    assert "a.js" not in entries and mapper.unread >= 1


def test_the_default_file_cap_is_back_to_three_thousand():
    assert repomap.MAX_FILES == 3000


def test_a_cut_off_file_list_is_said_in_the_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(repomap, "MAX_FILES", 5)
    for number in range(8):
        write(tmp_path, f"m{number}.py", f"def f{number}():\n    pass\n")
    assert "first 5 source files" in ask(workspace_for(tmp_path), "impact", target="f1")


def test_without_a_session_map_the_build_continues_between_calls(tmp_path, monkeypatch):
    for number in range(30):
        write(tmp_path, f"m{number:02}.py", f"def f{number}():\n    pass\n")
    workspace = tools.Workspace(tmp_path)
    monkeypatch.setattr(repomap, "BUILD_SECONDS", 0.0)
    assert "partly built" in ask(workspace, "impact", target="f1")
    monkeypatch.setattr(repomap, "BUILD_SECONDS", 60.0)
    answer = ask(workspace, "impact", target="f1")
    assert "partly built" not in answer and "m01.py:1" in answer


def test_search_code_with_an_explicit_path_still_hides_secrets_and_ignored_files(tmp_path):
    write(tmp_path, ".gitignore", "generated/\n")
    write(tmp_path, ".env", "TOKEN=abc\n")
    write(tmp_path, "generated/g.py", "def start():\n    pass\n")
    write(tmp_path, "app.py", "def start():\n    pass\n")
    workspace = workspace_for(tmp_path)
    assert ask(workspace, "search_code", query="TOKEN", path=".env").startswith("Error")
    assert ask(workspace, "search_code", query="start", path="generated").startswith("Error")
    assert ask(workspace, "search_code", query="start", path="generated/g.py").startswith("Error")
    assert "app.py:1" in ask(workspace, "search_code", query="start", path="app.py")


@pytest.mark.parametrize("name", [".git-credentials", ".vault-token", "token.txt", "service-account.json", "x.pem", ".npmrc"])
def test_the_shared_secret_list_hides_these_names(name):
    assert codesearch.is_secret_name(name)


def test_a_method_read_without_a_call_is_a_reference_not_a_call(tmp_path):
    write(tmp_path, "a.py", "class Box:\n    def size(self):\n        return 1\n\n    def peek(self):\n        return self.size\n\n\n"
                            "def use(box):\n    return box.size()\n")
    answer = ask(workspace_for(tmp_path), "impact", target="Box.size", depth=1)
    assert "a.py:10 use" in answer and "Box.peek  (referenced, not called)" in answer


def test_tests_behind_ambiguous_callers_are_not_followed_and_the_answer_says_so(tmp_path):
    write(tmp_path, "a.py", "class A:\n    def run(self):\n        pass\n")
    write(tmp_path, "b.py", "class B:\n    def run(self):\n        pass\n")
    write(tmp_path, "use.py", "def go(thing):\n    thing.run()\n")
    write(tmp_path, "tests/test_use.py", "from use import go\n\n\ndef test_go():\n    go(1)\n")
    answer = ask(workspace_for(tmp_path), "impact", target="A.run")
    assert "test_go" not in answer
    assert "ambiguous callers" in answer and "not followed" in answer


def test_parallel_helpers_share_one_map_without_losing_entries(tmp_path):
    for number in range(40):
        write(tmp_path, f"m{number}.py", f"def f{number}():\n    pass\n")
    mapper = repomap.RepoMap(tmp_path, tmp_path.parent / "shared-cache")
    results = []
    threads = [threading.Thread(target=lambda: results.append(len(mapper.entries()))) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [40] * 6


def test_the_cache_is_saved_through_a_temporary_file(tmp_path, monkeypatch):
    write(tmp_path, "a.py", "def f():\n    pass\n")
    replaced = []
    import os
    original = os.replace
    monkeypatch.setattr(os, "replace", lambda source, target: replaced.append(str(target)) or original(source, target))
    mapper = repomap.RepoMap(tmp_path, tmp_path.parent / "atomic-cache")
    mapper.entries()
    assert replaced and replaced[0] == str(mapper.cache_path)


def stars_rule(count, tail="x.py"):
    return "/".join(["**"] * count) + "/" + tail


def test_a_thousand_rules_of_a_hundred_double_stars_are_answered_at_once(tmp_path, monkeypatch):
    write(tmp_path, ".gitignore", "\n".join(stars_rule(100, f"n{number}.py") for number in range(1000)) + "\n")
    write(tmp_path, "/".join(f"d{level}" for level in range(12)) + "/app.py", "def start():\n    pass\n")
    work = IgnoreWork(monkeypatch)
    answer = ask(workspace_for(tmp_path), "impact", target="start")
    assert "app.py:1" in answer and not answer.startswith("Error")
    assert 0 < work.most_path_steps_in_one_pass() <= codesearch.IGNORE_WORK_BUDGET


def test_a_rule_of_two_thousand_double_stars_gives_no_error_in_either_tool(tmp_path):
    write(tmp_path, ".gitignore", stars_rule(2000) + "\n" + "a/" * 200 + "b\n")
    write(tmp_path, "app.py", "def start():\n    pass\n")
    workspace = workspace_for(tmp_path)
    assert "app.py:1" in ask(workspace, "impact", target="start")
    assert "app.py:1" in ask(workspace, "search_code", query="start")


def test_the_parsed_rules_are_kept_between_calls_until_the_file_changes(tmp_path, monkeypatch):
    write(tmp_path, ".gitignore", "gen/\n")
    write(tmp_path, "app.py", "def start():\n    pass\n")
    write(tmp_path, "gen/g.py", "def start():\n    pass\n")
    workspace = workspace_for(tmp_path)
    ask(workspace, "impact", target="start")
    reads = []
    original = tools.read_text
    monkeypatch.setattr(tools, "read_text", lambda path: reads.append(path.name) or original(path))
    ask(workspace, "search_code", query="start")
    assert ".gitignore" not in reads
    (tmp_path / ".gitignore").write_text("gen/\napp.py\n")
    assert "app.py" not in ask(workspace, "search_code", query="start")


def test_a_character_class_negation_means_what_git_means(tmp_path):
    write(tmp_path, ".gitignore", "[^a]x.py\n")
    ignores = codesearch.Ignores(tmp_path)
    assert ignores.is_ignored("bx.py") and not ignores.is_ignored("ax.py")


CALLBACK_SOURCES = [
    ("class Button:\n    def on_click(self):\n        pass\n\n    def wire(self, bus):\n        bus.subscribe(self.on_click)\n",
     "Button.on_click", "Button.wire"),
    ("import threading\n\n\nclass Job:\n    def run(self):\n        pass\n\n    def start(self):\n"
     "        threading.Thread(target=self.run).start()\n", "Job.run", "Job.start"),
    ("import atexit\n\n\nclass Door:\n    def close(self):\n        pass\n\n    def open(self):\n"
     "        atexit.register(self.close)\n", "Door.close", "Door.open"),
    ("class Menu:\n    def on_click(self):\n        pass\n\n    def table(self):\n        return {'click': self.on_click}\n",
     "Menu.on_click", "Menu.table"),
]


@pytest.mark.parametrize("source,target,holder", CALLBACK_SOURCES)
def test_a_method_handed_over_through_self_is_a_reference(tmp_path, source, target, holder):
    write(tmp_path, "a.py", source)
    answer = ask(workspace_for(tmp_path), "impact", target=target, depth=1)
    assert holder in answer and "referenced, not called" in answer and "[likely]" not in answer


def test_reading_self_data_is_still_not_a_caller(tmp_path):
    write(tmp_path, "a.py", "class Box:\n    def size(self):\n        return 1\n\n    def peek(self):\n        return self.size\n\n\n"
                            "class Other:\n    def size(self):\n        return 2\n")
    answer = ask(workspace_for(tmp_path), "impact", target="Other.size", depth=1)
    assert "Box.peek" not in answer


def test_the_answer_never_claims_to_be_exact_about_references(tmp_path):
    write(tmp_path, "a.py", "def start():\n    pass\n")
    assert "Exact" not in ask(workspace_for(tmp_path), "impact", target="start")


def test_a_failed_save_leaves_no_temporary_file(tmp_path, monkeypatch):
    import os
    write(tmp_path, "a.py", "def f():\n    pass\n")
    cache = tmp_path.parent / "failing-cache"

    def refuse(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)
    mapper = repomap.RepoMap(tmp_path, cache)
    mapper.entries()
    assert "Couldn't save" in mapper.problem
    assert list(cache.glob("*.tmp")) == []


def alternating_rule(stars, tail="n.py"):
    return "/".join(["**", "x"] * stars) + "/" + tail


def test_a_rule_with_more_than_eight_double_stars_is_dropped(tmp_path):
    write(tmp_path, ".gitignore", alternating_rule(9, "z.py") + "\n" + alternating_rule(8, "y.py") + "\n")
    ignores = codesearch.Ignores(tmp_path)
    assert not ignores.is_ignored("/".join(["x"] * 9 + ["z.py"]))
    assert ignores.is_ignored("/".join(["x"] * 8 + ["y.py"]))


def test_a_thousand_costly_rules_in_a_deep_folder_stay_fast_and_say_so(tmp_path, monkeypatch):
    write(tmp_path, ".gitignore", "\n".join(alternating_rule(8, f"n{number}.py") for number in range(1000)) + "\n")
    deep = "/".join(f"d{level}" for level in range(30))
    for number in range(20):
        write(tmp_path, f"{deep}/app{number}.py", f"def start{number}():\n    pass\n")
    workspace = workspace_for(tmp_path)
    work = IgnoreWork(monkeypatch)
    for name, arguments in (("impact", {"target": "start3"}), ("search_code", {"query": "start3"})):
        answer = ask(workspace, name, **arguments)
        assert 0 < work.most_path_steps_in_one_pass() <= codesearch.IGNORE_WORK_BUDGET, name
        assert not answer.startswith("Error") and "app3.py:1" in answer
    assert "too costly to check fully" in ask(workspace, "impact", target="start3")


def test_nested_gitignores_with_many_rules_stay_fast(tmp_path, monkeypatch):
    folder = ""
    for level in range(31):
        folder = f"{folder}/n{level}" if folder else "n0"
        write(tmp_path, f"{folder}/.gitignore", "\n".join(alternating_rule(8, f"q{number}.py") for number in range(100)) + "\n")
    write(tmp_path, f"{folder}/app.py", "def start():\n    pass\n")
    workspace = workspace_for(tmp_path)
    work = IgnoreWork(monkeypatch)
    for name, arguments in (("impact", {"target": "start"}), ("search_code", {"query": "start"})):
        assert "app.py:1" in ask(workspace, name, **arguments)
        assert 0 < work.most_path_steps_in_one_pass() <= codesearch.IGNORE_WORK_BUDGET, name


def test_the_index_is_built_without_holding_the_map_lock(tmp_path, monkeypatch):
    write(tmp_path, "a.py", "def start():\n    pass\n")
    workspace = workspace_for(tmp_path)
    held = []
    original = codesearch.Index

    class Watching(original):
        def __init__(self, *arguments, **options):
            held.append(workspace.repo_map.lock._is_owned())
            super().__init__(*arguments, **options)

    monkeypatch.setattr(codesearch, "Index", Watching)
    ask(workspace, "impact", target="start")
    assert held == [False]


INHERITED = ("class Base:\n    def on_base(self):\n        pass\n\n\nclass Mixin:\n    def on_mix(self):\n        pass\n\n\n"
             "class Child(Base, Mixin):\n    def wire(self, bus):\n        bus.subscribe(self.on_base)\n        bus.subscribe(self.on_mix)\n")


@pytest.mark.parametrize("target", ["Base.on_base", "Mixin.on_mix"])
def test_a_method_inherited_and_handed_over_through_self_is_a_likely_reference(tmp_path, target):
    write(tmp_path, "a.py", INHERITED)
    answer = ask(workspace_for(tmp_path), "impact", target=target, depth=1)
    assert "Child.wire" in answer and "referenced, not called" in answer and "[likely]" in answer
    assert "inherited" in answer


def test_self_data_in_an_unrelated_class_is_not_a_caller_of_a_method_of_the_same_name(tmp_path):
    write(tmp_path, "a.py", "class Box:\n    def size(self):\n        return 1\n\n\nclass Unrelated:\n    def peek(self):\n        return self.size\n")
    assert "Unrelated.peek" not in ask(workspace_for(tmp_path), "impact", target="Box.size", depth=1)


def test_a_caret_only_means_negation_right_after_the_bracket_that_opens_a_class(tmp_path):
    write(tmp_path, ".gitignore", "[a[^b]x.py\n")
    ignores = codesearch.Ignores(tmp_path)
    assert ignores.is_ignored("^x.py") and not ignores.is_ignored("!x.py") and ignores.is_ignored("ax.py")


def test_the_rule_cache_key_includes_the_inode_and_change_time(tmp_path):
    place = write(tmp_path, ".gitignore", "a\n")
    stamp = codesearch.file_stamp(place)
    assert place.stat().st_ino in stamp and place.stat().st_ctime_ns in stamp


def test_a_changed_nested_gitignore_refreshes_the_index(tmp_path):
    write(tmp_path, "sub/.gitignore", "\n")
    write(tmp_path, "sub/a.py", "def start():\n    pass\n")
    workspace = workspace_for(tmp_path)
    assert "sub/a.py:1" in ask(workspace, "impact", target="start")
    write(tmp_path, "sub/.gitignore", "a.py\nextra to change the size\n")
    assert "No definition" in ask(workspace, "impact", target="start")


def test_a_failed_save_of_any_kind_leaves_no_temporary_file_and_no_open_descriptor(tmp_path, monkeypatch):
    import json
    import os
    write(tmp_path, "a.py", "def f():\n    pass\n")
    for breaking, name in ((json, "dumps"), (os, "fdopen")):
        cache = tmp_path.parent / f"cache-{name}"
        before = len(os.listdir(OPEN_DESCRIPTORS))

        def refuse(*arguments, **options):
            raise ValueError("cannot")

        monkeypatch.setattr(breaking, name, refuse)
        mapper = repomap.RepoMap(tmp_path, cache)
        mapper.entries()
        monkeypatch.undo()
        assert mapper.problem and list(cache.glob("*.tmp")) == []
        assert len(os.listdir(OPEN_DESCRIPTORS)) <= before


PYTHON_TEMPLATE = "\n".join(
    ["__pycache__/", "*.py[cod]", "*$py.class", "*.so", ".Python", "build/", "develop-eggs/", "dist/", "downloads/", "eggs/",
     ".eggs/", "lib64/", "parts/", "sdist/", "var/", "wheels/", "*.egg-info/", ".installed.cfg", "*.egg", "*.manifest",
     "*.spec", "pip-log.txt", "htmlcov/", ".tox/", ".coverage", ".cache", "nosetests.xml", "coverage.xml", "*.cover",
     "*.log", "*.mo", "*.pot", "local_settings.py", "db.sqlite3", "instance/", ".webassets-cache", "docs/_build/",
     "target/", ".ipynb_checkpoints", ".env", ".venv", "env/", "venv/", "ENV/", ".spyderproject", ".mypy_cache/",
     ".pytest_cache/", "tmp/", "generated/"] + [f"stock_{number}_*.tmp" for number in range(30)]) + "\n"
NODE_TEMPLATE = "\n".join(["node_modules/", "out/", ".next/", "*.tsbuildinfo", "npm-debug.log*", "coverage/", "dist/",
                            "*.pid", "*.seed", "lib-cov", ".nyc_output", ".grunt", "bower_components", ".lock-wscript",
                            "jspm_packages/", ".npm", ".eslintcache", "*.tgz", ".yarn-integrity", ".env.local"]
                           + [f"node_{number}_*.cache" for number in range(45)]) + "\n"


def test_an_ordinary_monorepo_never_leaks_ignored_folders_or_shows_the_budget_note(tmp_path):
    write(tmp_path, ".gitignore", PYTHON_TEMPLATE)
    write(tmp_path, "packages/web/.gitignore", NODE_TEMPLATE)
    for number in range(6000):
        write(tmp_path, f"packages/api/m{number // 100}/f{number}.txt", "plain\n")
    for number in range(300):
        write(tmp_path, f"packages/web/out/o{number}.txt", "LEAKMARK\n")
    write(tmp_path, "packages/web/src/ok.txt", "LEAKMARK kept\n")
    answer = ask(workspace_for(tmp_path), "search_code", query="LEAKMARK")
    assert "packages/web/out" not in answer and "packages/web/src/ok.txt" in answer
    assert "too costly" not in answer


def test_the_costly_rules_stay_fast_even_though_plain_rules_cost_nothing(tmp_path, monkeypatch):
    write(tmp_path, ".gitignore", "\n".join(alternating_rule(8, f"n{number}.py") for number in range(1000)) + "\nout/\n")
    deep = "/".join(f"d{level}" for level in range(30))
    for number in range(20):
        write(tmp_path, f"{deep}/app{number}.py", f"def start{number}():\n    pass\n")
    write(tmp_path, "out/hidden.py", "def start3():\n    pass\n")
    work = IgnoreWork(monkeypatch)
    answer = ask(workspace_for(tmp_path), "search_code", query="start3")
    assert 0 < work.most_path_steps_in_one_pass() <= codesearch.IGNORE_WORK_BUDGET
    assert "out/hidden.py" not in answer and "too costly" in answer


def test_two_helpers_searching_one_workspace_never_trip_over_the_shared_rules(tmp_path):
    for number in range(300):
        write(tmp_path, f"m{number}.py", f"def f{number}():\n    pass\n")
    for folder in range(300):
        write(tmp_path, f"d{folder}/.gitignore", "*.log\n")
        write(tmp_path, f"d{folder}/n.txt", "text\n")
    errors = []

    def loop(name, arguments):
        try:
            for _ in range(8):
                answer = ask(workspace, name, **arguments)
                assert not answer.startswith("Error"), answer
        except BaseException as error:
            errors.append(error)

    for _ in range(8):
        workspace = workspace_for(tmp_path)
        threads = [threading.Thread(target=loop, args=("search_code", {"query": "text"})),
                   threading.Thread(target=loop, args=("impact", {"target": "f1"}))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert errors == []


def test_a_generic_base_class_counts_as_an_ancestor(tmp_path):
    write(tmp_path, "a.py", "class Base:\n    def on_base(self):\n        pass\n\n\nclass Child(Base[int]):\n"
                            "    def wire(self, bus):\n        bus.subscribe(self.on_base)\n")
    answer = ask(workspace_for(tmp_path), "impact", target="Base.on_base", depth=1)
    assert "Child.wire" in answer and "[likely]" in answer


def numbered_rules(count):
    rules = []
    for number in range(count // 2):
        rules.append(f"*name{number}[0-9]x*.py")
        rules.append(f"/a/b{number}/c/*.txt")
    return "\n".join(rules) + "\n"


def make_spread_files(root, count):
    for number in range(count):
        write(root, f"s{number % 30}/t{number // 30}/f{number}.py", "g7 here\n" if number % 500 == 0 else "plain\n")


def test_four_thousand_plain_rules_over_three_thousand_files_finish_fast_and_say_so(tmp_path, monkeypatch):
    write(tmp_path, ".gitignore", numbered_rules(4000))
    make_spread_files(tmp_path, 3000)
    work = IgnoreWork(monkeypatch)
    answer = ask(workspace_for(tmp_path), "search_code", query="g7")
    assert_plain_rules_cost_one_pass(work, tmp_path)
    assert not answer.startswith("Error") and "too costly to check fully" in answer


def test_five_hundred_plain_rules_over_fifteen_thousand_files_finish_fast(tmp_path, monkeypatch):
    write(tmp_path, ".gitignore", numbered_rules(500))
    make_spread_files(tmp_path, 15000)
    work = IgnoreWork(monkeypatch)
    answer = ask(workspace_for(tmp_path), "search_code", query="g7")
    assert_plain_rules_cost_one_pass(work, tmp_path)
    assert not answer.startswith("Error")


def test_a_huge_gitignore_is_read_only_up_to_its_caps_and_says_so(tmp_path):
    write(tmp_path, ".gitignore", "\n".join(f"junk_{number}.tmp" for number in range(5000)) + "\nlate.py\n")
    write(tmp_path, "late.py", "def start():\n    pass\n")
    answer = ask(workspace_for(tmp_path), "search_code", query="start")
    assert "late.py:1" in answer and "too costly to check fully" in answer


def test_the_rule_store_lock_belongs_to_the_workspace(tmp_path):
    assert not hasattr(codesearch, "STORE_LOCK")
    assert tools.Workspace(tmp_path).ignore_lock is not tools.Workspace(tmp_path).ignore_lock


def test_a_realistic_template_set_over_fifteen_thousand_files_never_leaks_or_gives_up(tmp_path, monkeypatch):
    write(tmp_path, ".gitignore", PYTHON_TEMPLATE + NODE_TEMPLATE)
    write(tmp_path, "apps/web/.gitignore", NODE_TEMPLATE)
    for number in range(15000):
        write(tmp_path, f"packages/p{number % 30}/m{number // 30}/f{number}.txt", "plain\n")
    leaks = ["packages/p9/out/x.txt", "apps/web/.next/x.txt", "apps/web/coverage/x.txt", "packages/p9/target/x.txt",
             "run.log", "zz/tmp/x.txt", "zz/generated/x.txt", "apps/web/out/deep/x.txt"]
    for leak in leaks:
        write(tmp_path, leak, "LEAKMARK\n")
    write(tmp_path, "zz/kept.txt", "LEAKMARK kept\n")
    work = IgnoreWork(monkeypatch)
    answer = ask(workspace_for(tmp_path), "search_code", query="LEAKMARK")
    assert_plain_rules_cost_one_pass(work, tmp_path)
    assert "zz/kept.txt" in answer and "too costly" not in answer
    assert not [leak for leak in leaks if leak in answer]


def git_ignores(root, relative):
    import os
    import subprocess
    environment = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    result = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", "--no-index", "--", relative],
                            env=environment, capture_output=True, timeout=30)
    return result.returncode == 0


ORDER_CASES = [
    ("*.log\n!keep.log\n", ["a.log", "keep.log", "sub/keep.log", "b.txt"]),
    ("*.log\n!keep.log\nkeep.log\n", ["a.log", "keep.log", "sub/keep.log"]),
    ("out/\n!out/keep.txt\n", ["out/keep.txt", "out/other.txt", "keep.txt"]),
    ("/top.txt\nsub/*.md\n!sub/ok.md\n", ["top.txt", "x/top.txt", "sub/a.md", "sub/ok.md", "x/sub/a.md"]),
    ("*.log\n**/keep/*.log\n!**/keep/a.log\n", ["keep/a.log", "keep/b.log", "x/keep/a.log", "x/keep/b.log", "c.log"]),
    ("**/gen/\n!gen/ok.py\n*.py\n!ok.py\n", ["gen/ok.py", "x/gen/ok.py", "ok.py", "z.py", "q/ok.py"]),
    ("file?.txt\n[ab].dat\n[!ab]x.dat\n", ["file1.txt", "file12.txt", "a.dat", "c.dat", "cx.dat", "ax.dat"]),
    ("*\n!*/\n!*.py\n", ["gen/built.js", "notes.txt", "a.py", "gen/b.py", "gen/deep/c.py"]),
    ("*/\n", ["d/x.txt", "x.txt", "d/e/y.txt"]),
    ("*\n!keep.txt\n", ["keep.txt", "other.txt", "d/keep.txt"]),
    ("**\n", ["a.txt", "d/e.txt"]),
    ("**/\n", ["d/x.txt", "x.txt"]),
    ("[!]\n[]x\nz.txt\n", ["[!]", "[]x", "z.txt", "a", "!"]),
    ("*.min.*\n*foo*bar\n", ["a.min.js", "x/a.min.css", "foobar", "foo1bar", "ab.js"]),
    ("src/a[!b]*.py\n", ["src/a/x.py", "src/ac.py", "src/ab.py", "src/a.py"]),
    ("docs/v[!0]*\n", ["docs/v/readme.md", "docs/v1.md", "docs/v0.md"]),
    ("/out[+-0]x\n", ["out/x", "out,x", "out+x", "out0x"]),
    ("/[a-c][!a]*?\n", ["b/b/bb", "c/.c", "ab", "bb", "bc"]),
    ("[z-a]x.txt\n", ["zx.txt", "ax.txt", "-x.txt"]),
    ("*.[z-a]\n", ["f.z", "f.a"]),
    ("[a-cz-a]x.txt\n", ["bx.txt", "zx.txt", "dx.txt"]),
    ("[!z-a]x.txt\n", ["bx.txt", "zx.txt"]),
    ("[!]a]x.txt\n[^]b]y.txt\n", ["bx.txt", "ax.txt", "]x.txt", "cy.txt", "by.txt", "]y.txt"]),
]


@pytest.mark.parametrize("rules,paths", ORDER_CASES)
def test_ignore_order_and_negation_agree_with_git(tmp_path, rules, paths):
    import shutil
    import subprocess
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, timeout=30)
    write(tmp_path, ".gitignore", rules)
    for relative in paths:
        write(tmp_path, relative, "x\n")
    ignores = codesearch.Ignores(tmp_path)
    for relative in paths:
        assert ignores.is_ignored(relative) == git_ignores(tmp_path, relative), relative


def test_a_new_nested_gitignore_hides_files_in_the_same_session(tmp_path):
    write(tmp_path, "src/gen/made.py", "def made():\n    pass\n")
    workspace = workspace_for(tmp_path)
    assert "src/gen/made.py:1" in ask(workspace, "search_code", query="made")
    time.sleep(0.05)
    write(tmp_path, "src/gen/.gitignore", "made.py\n")
    answer = ask(workspace, "search_code", query="made")
    assert "Definitions named exactly that" not in answer


def test_two_star_rules_against_long_repetitive_names_stay_fast(tmp_path):
    write(tmp_path, ".gitignore", "\n".join(f"*a*X{number}" for number in range(2000)) + "\n")
    for number in range(1500):
        write(tmp_path, f"d{number % 20}/{'a' * 200}{number}.txt", "g7 here\n")
    assert_costs_like(lambda: ignore_each(tmp_path, [f"{'a' * 1000}{number}.txt" for number in range(4)]),
                      lambda: ignore_each(tmp_path, [f"{'b' * 1000}{number}.txt" for number in range(4)]))
    answer = ask(workspace_for(tmp_path), "search_code", query="g7")
    assert not answer.startswith("Error")


def test_many_two_star_rules_do_not_use_up_the_budget_for_other_rules(tmp_path):
    import shutil
    rules = [f"*foo*bar{number}" for number in range(40)] + ["*.min.*"]
    write(tmp_path, ".gitignore", "\n".join(rules) + "\n")
    names = []
    for number in range(7000):
        names.append(f"d{number % 30}/f{number}.js")
    for number in range(60):
        names.append(f"zz{number % 30}/x{number}.min.js")
    for relative in names:
        write(tmp_path, relative, "marker7 here\n")
    answer = ask(workspace_for(tmp_path), "search_code", query="marker7")
    assert "too costly to check fully" not in answer
    assert ".min.js" not in answer
    if shutil.which("git") is not None:
        import subprocess
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, timeout=30)
        ignores = codesearch.Ignores(tmp_path)
        for relative in names[-60:]:
            assert ignores.is_ignored(relative) == git_ignores(tmp_path, relative), relative


def test_adding_an_unrelated_file_does_not_throw_the_index_away(tmp_path):
    write(tmp_path, "app.py", "def start():\n    pass\n")
    workspace = workspace_for(tmp_path)
    ask(workspace, "impact", target="start")
    kept = workspace.repo_map.index_of[1]
    time.sleep(0.05)
    write(tmp_path, "notes.txt", "hello\n")
    ask(workspace, "impact", target="start")
    assert workspace.repo_map.index_of[1] is kept


def test_glob_tokens_ends_on_an_unterminated_class():
    assert codesearch.glob_tokens("a[")[0] == "a"
