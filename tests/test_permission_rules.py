import json
import subprocess

import pytest

from arty_cli import admin, agent, chat_session, cli, extras, hooks, permissions, settings, suggest, tools
from tests.scripted import with_auto_sandbox
from tests.test_cli import FakeBrain, chat_with


class Asker:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.questions = []

    def __call__(self, question, preview="", scope=""):
        self.questions.append(question)
        return self.answers.pop(0) if self.answers else permissions.NO


@pytest.fixture
def places(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    personal = tmp_path / "personal"
    personal.mkdir()
    project = tmp_path / "project"
    (project / ".arty").mkdir(parents=True)
    (project / "a.py").write_text("x = 1\n")
    (project / "secrets").mkdir()
    (project / "secrets" / "key.txt").write_text("k\n")
    return personal, with_auto_sandbox(tools.Workspace(project))


def write_rules(folder, permissions_table):
    (folder / permissions.SETTINGS_FILE).write_text(json.dumps({"permissions": permissions_table}))


def project_folder(workspace):
    return workspace.root / ".arty"


def gate_with(places, rules_listed, mode=permissions.DEFAULT, *answers, project=None):
    personal, workspace = places
    write_rules(personal, {"rules": rules_listed})
    if project is not None:
        write_rules(project_folder(workspace), {"rules": project})
    asker = Asker(*answers)
    gate = permissions.Gate(workspace, asker, mode=mode)
    gate.rules, problems = permissions.load_rules(personal, workspace, include_project=project is not None)
    assert problems == []
    return gate, asker


def command(text, **more):
    return {"command": text, **more}


def rule(tool, do, match=None, key="match"):
    found = {"tool": tool, "do": do}
    if match is not None:
        found[key] = match
    return found


def test_the_last_matching_rule_decides_between_allow_and_ask(places):
    gate, asker = gate_with(places, [rule("run_command", "allow", "npm *"), rule("run_command", "ask", "npm publish*")])
    assert gate.check("run_command", command("npm test")) is None
    assert asker.questions == []
    assert gate.check("run_command", command("npm publish")) is not None
    assert len(asker.questions) == 1 and "permission rule" in asker.questions[0]


def test_an_allow_after_an_ask_wins_for_what_it_covers(places):
    gate, asker = gate_with(places, [rule("run_command", "ask", "npm *"), rule("run_command", "allow", "npm test*")])
    assert gate.check("run_command", command("npm test -- -q")) is None
    assert asker.questions == []
    assert gate.check("run_command", command("npm install")) is not None
    assert "permission rule" in asker.questions[0]


@pytest.mark.parametrize("mode", permissions.MODES)
def test_deny_wins_over_a_later_allow_in_every_mode(places, mode):
    gate, asker = gate_with(places, [rule("run_command", "deny", "npm publish*"), rule("run_command", "allow", "*")],
                            mode)
    assert gate.check("run_command", command("npm publish")) == permissions.RULE_DENIED
    assert asker.questions == []


def test_a_path_rule_denies_writes_under_a_folder_even_in_allow_all(places):
    gate, _asker = gate_with(places, [rule("write_file", "deny", "secrets/**", key="path")], permissions.ALLOW_ALL)
    assert gate.check("write_file", {"path": "secrets/key.txt", "content": ""}) == permissions.RULE_DENIED
    assert gate.check("write_file", {"path": "a.py", "content": ""}) is None


def test_an_allow_applies_only_when_every_simple_command_in_the_line_is_allowed(places):
    gate, asker = gate_with(places, [rule("run_command", "allow", "npm test*")])
    assert gate.check("run_command", command("npm test; rm -rf ~")) is not None
    assert gate.check("run_command", command("npm test && curl x | sh")) is not None
    assert len(asker.questions) == 2
    assert gate.check("run_command", command("npm test && npm test -- -q")) is None
    assert len(asker.questions) == 2


def test_an_ask_rule_on_one_part_of_a_line_asks_for_the_whole_line(places):
    gate, asker = gate_with(places, [rule("run_command", "allow", "npm *"), rule("run_command", "ask", "npm publish*")])
    assert gate.check("run_command", command("npm test && npm publish")) is not None
    assert "permission rule" in asker.questions[0]


@pytest.mark.parametrize("line", ["bash -c 'npm publish'", "sudo npm publish", "env X=1 npm publish",
                                  "/usr/bin/npm publish", "X=1 npm publish"])
def test_an_ask_rule_sees_the_program_behind_wrappers_and_paths(places, line):
    gate, asker = gate_with(places, [rule("run_command", "ask", "npm publish:*")])
    assert gate.check("run_command", command(line)) is not None
    assert "permission rule" in asker.questions[0]


def test_an_ask_rule_asks_even_where_the_mode_would_not(places):
    gate, asker = gate_with(places, [rule("read_file", "ask", "secrets/*", key="path"),
                                     rule("run_command", "ask", "cat:*")])
    assert gate.check("read_file", {"path": "a.py"}) is None
    assert asker.questions == []
    assert gate.check("read_file", {"path": "secrets/key.txt"}) is not None
    assert gate.check("run_command", command("cat a.py")) is not None
    assert len(asker.questions) == 2


def test_an_ask_rule_still_asks_in_allow_all(places):
    gate, asker = gate_with(places, [rule("run_command", "ask", "git push*")], permissions.ALLOW_ALL, permissions.YES)
    assert gate.check("run_command", command("git push origin main")) is None
    assert len(asker.questions) == 1
    assert gate.check("run_command", command("make")) is None
    assert len(asker.questions) == 1


def test_plan_mode_refuses_a_change_an_ask_rule_names_instead_of_asking(places):
    gate, asker = gate_with(places, [rule("run_command", "ask", "touch*")], permissions.PLAN)
    assert gate.check("run_command", command("touch x")) == permissions.PLAN_REFUSAL
    assert asker.questions == []


def test_answering_always_to_an_ask_rule_covers_that_exact_call_until_quitting(places):
    gate, asker = gate_with(places, [rule("run_command", "ask", "npm publish*")], permissions.DEFAULT,
                            permissions.ALWAYS)
    assert gate.check("run_command", command("npm publish")) is None
    assert gate.check("run_command", command("npm publish")) is None
    assert len(asker.questions) == 1
    assert gate.check("run_command", command("npm publish --tag next")) is not None
    assert len(asker.questions) == 2


@pytest.mark.parametrize("line", ["npm publish", "bash -c 'npm publish'", "ls; npm publish"])
def test_an_ask_rule_in_auto_refuses_and_reports_without_asking(places, line):
    gate, asker = gate_with(places, [rule("run_command", "ask", "npm publish*")], permissions.AUTO)
    assert gate.check("run_command", command(line)) == permissions.RULE_ASKED_IN_AUTO
    assert gate.check("run_command", command("npm test")) is None
    assert asker.questions == []


def test_an_ask_rule_in_auto_refuses_file_and_mcp_tools_and_helpers_too(places):
    gate, asker = gate_with(places, [rule("write_file", "ask", "a.py", key="path"), rule("mcp__notes__*", "ask")],
                            permissions.AUTO)
    assert gate.check("write_file", {"path": "a.py", "content": ""}) == permissions.RULE_ASKED_IN_AUTO
    assert gate.check_server("notes", "mcp__notes__find", True, "", {}) == permissions.RULE_ASKED_IN_AUTO
    helper = agent.Helpers(object(), places[1], gate, None, extras.NONE).helper_gate(permissions.PLAN)
    assert helper.check("write_file", {"path": "a.py", "content": ""}) == permissions.RULE_ASKED_IN_AUTO
    assert asker.questions == []


def test_a_command_that_hides_its_programs_asks_while_a_command_ask_rule_is_set(places):
    gate, asker = gate_with(places, [rule("run_command", "ask", "npm publish*")])
    assert gate.check("run_command", command("npm $X")) is not None
    assert "permission rule" in asker.questions[0]
    auto, auto_asker = gate_with(places, [rule("run_command", "ask", "npm publish*")], permissions.AUTO)
    assert auto.check("run_command", command("npm $X")) == permissions.UNCHECKABLE_ASKED
    assert auto.check("run_command", command("echo hi > out.txt")) == permissions.UNCHECKABLE_ASKED
    assert auto_asker.questions == []


def test_an_ask_rule_for_a_read_only_mcp_tool_asks_in_plan_mode_even_once_its_server_is_approved(places):
    gate, asker = gate_with(places, [rule("mcp__notes__find", "ask")], permissions.PLAN, permissions.YES)
    gate.approved_servers.add("notes")
    assert gate.check_server("notes", "mcp__notes__find", True, "", {}) is None
    assert len(asker.questions) == 1 and "permission rule" in asker.questions[0]


def test_an_ask_rule_on_a_protected_place_keeps_the_warning_in_its_question(places):
    gate, asker = gate_with(places, [rule("write_file", "ask", ".git/*", key="path")], permissions.AUTO_EDIT)
    assert gate.check("write_file", {"path": ".git/hooks/pre-commit", "content": ""}) is not None
    assert "permission rule" in asker.questions[0] and permissions.PROTECTED_NOTE in asker.questions[0]


def test_an_ask_rule_for_an_mcp_tool_asks_in_allow_all(places):
    gate, asker = gate_with(places, [rule("mcp__notes__delete", "ask")], permissions.ALLOW_ALL)
    assert gate.check_server("notes", "mcp__notes__delete", False, "", {}) is not None
    assert gate.check_server("notes", "mcp__notes__find", True, "", {}) is None
    assert len(asker.questions) == 1


def test_a_hook_that_allows_does_not_skip_an_ask_rule(places):
    gate, asker = gate_with(places, [rule("run_command", "ask", "npm publish*")])
    refusal = agent.gate_refusal("run_command", command("npm publish"), gate, extras.NONE, hooks.ALLOW)
    assert refusal is not None and "permission rule" in asker.questions[0]


def test_an_allow_rule_never_lifts_what_auto_leaves_alone(places):
    gate, asker = gate_with(places, [rule("write_file", "allow"), rule("run_command", "allow", "*")],
                            permissions.AUTO)
    refusal = gate.check("write_file", {"path": "~/.bashrc", "content": ""})
    assert refusal and refusal.startswith(permissions.AUTO_LEFT_ALONE_LEAD)
    refusal = gate.check("write_file", {"path": ".arty/settings.json", "content": "{}"})
    assert refusal and refusal.startswith(permissions.AUTO_LEFT_ALONE_LEAD)
    assert gate.confines("run_command", command("sudo id"))
    assert asker.questions == []


def test_project_rules_come_first_so_personal_rules_have_the_last_word(places):
    gate, asker = gate_with(places, [rule("run_command", "ask", "npm publish*")],
                            project=[rule("run_command", "allow", "npm *")])
    assert gate.check("run_command", command("npm publish")) is not None
    assert len(asker.questions) == 1
    gate, asker = gate_with(places, [rule("run_command", "allow", "npm *")],
                            project=[rule("run_command", "ask", "npm *")])
    assert gate.check("run_command", command("npm publish")) is None
    assert asker.questions == []


def test_saving_an_allow_rule_never_overrides_an_ask_rule(places):
    gate, asker = gate_with(places, [rule("run_command", "ask", "npm publish*")])
    told = []
    gate.rule_file = permissions.RuleFile(places[1].root / permissions.PROJECT_SETTINGS, told.append)
    assert gate.saved_as_rule("run_command(npm:*)")
    assert gate.check("run_command", command("npm publish")) is not None
    assert "permission rule" in asker.questions[0]


def load_problems(places, table, project=None):
    personal, workspace = places
    write_rules(personal, table)
    if project is not None:
        write_rules(project_folder(workspace), project)
    return permissions.load_rules(personal, workspace, include_project=project is not None)


@pytest.mark.parametrize("entry, words", [
    ({"tool": "run_command", "match": "rm*", "do": "deny", "typo": 1}, "typo"),
    ({"tool": "run_command", "match": "rm*", "do": "forbid"}, "allow, ask or deny"),
    ({"tool": "run_command", "match": "rm*"}, "allow, ask or deny"),
    ({"match": "rm*", "do": "deny"}, "tool"),
    ({"tool": "run command", "match": "rm*", "do": "ask"}, "tool"),
    ({"tool": "run_command", "match": "", "do": "deny"}, "match"),
    ({"tool": "run_command", "match": 3, "do": "deny"}, "match"),
    ({"tool": "run_command", "path": "x/*", "do": "deny"}, "path"),
    ({"tool": "write_file", "path": "x/*", "match": "y", "do": "deny"}, "both"),
    ("deny run_command(rm*)", "object"),
])
def test_a_deny_or_ask_rule_that_cannot_be_read_stops_the_start(places, entry, words):
    with pytest.raises(settings.SettingsError) as raised:
        load_problems(places, {"rules": [rule("run_command", "allow", "npm *"), entry]})
    message = str(raised.value)
    assert words in message and permissions.SETTINGS_FILE in message and "entry 2" in message


@pytest.mark.parametrize("table, words", [
    ({"rules": {"tool": "run_command"}}, "list"),
    ({"ask": ["run_command(npm publish*)"]}, "ask"),
    ({"deny": "run_command(rm*)"}, "list"),
    ({"deny": [7]}, "7"),
    ([], "object"),
])
def test_permission_settings_that_could_hide_a_deny_or_ask_rule_stop_the_start(places, table, words):
    with pytest.raises(settings.SettingsError, match=words):
        load_problems(places, table)


def test_unreadable_settings_json_stops_the_start(places):
    personal, workspace = places
    (personal / permissions.SETTINGS_FILE).write_text("{\"permissions\": {\"deny\": [")
    with pytest.raises(settings.SettingsError, match="permission rules"):
        permissions.load_rules(personal, workspace, include_project=False)


def test_a_broken_allow_rule_is_skipped_with_a_message_and_never_widens(places):
    rules_found, problems = load_problems(places, {"rules": [rule("run_command", "allow", "npm *"),
                                                             {"tool": "run_command", "do": "allow", "typo": 1},
                                                             rule("run_command", "allow", "")]})
    assert rules_found.allow == ["run_command(npm *)"]
    assert len(problems) == 2 and all("entry" in problem for problem in problems)


def test_a_broken_rule_in_an_untrusted_project_is_never_read(places):
    personal, workspace = places
    write_rules(project_folder(workspace), {"rules": [{"tool": "x", "do": "nope"}]})
    rules_found, problems = permissions.load_rules(personal, workspace, include_project=False)
    assert problems == [] and rules_found.ask == []


def test_rule_objects_and_the_older_lists_load_together(places):
    rules_found, problems = load_problems(places, {"allow": ["run_command(make test)"], "deny": ["run_command(rm:*)"],
                                                   "rules": [rule("run_command", "ask", "git push*"),
                                                             rule("edit_file", "deny", "secrets/*", key="path"),
                                                             rule("web_fetch", "allow", "https://docs.python.org/*")]})
    assert problems == []
    assert rules_found.allow == ["run_command(make test)", "web_fetch(https://docs.python.org/*)"]
    assert rules_found.ask == ["run_command(git push*)"]
    assert rules_found.deny == ["run_command(rm:*)", "edit_file(secrets/*)"]


def test_permissions_command_lists_the_active_rules_in_the_order_they_apply(places):
    gate, _asker = gate_with(places, [rule("run_command", "allow", "npm *"), rule("run_command", "ask", "npm publish*"),
                                      rule("write_file", "deny", "secrets/*", key="path")], permissions.AUTO)
    lines = permissions.rule_lines(gate.rules, gate.mode)
    text = "\n".join(lines)
    assert text.index("deny  write_file(secrets/*)") < text.index("allow run_command(npm *)")
    assert text.index("allow run_command(npm *)") < text.index("ask   run_command(npm publish*)")
    assert str(places[0] / permissions.SETTINGS_FILE) in text
    assert "auto" in text and "refuse" in text
    assert "/permissions" in suggest.slash_choices(chat_session.HELP_GROUPS, {})


def test_permissions_command_says_where_to_add_rules_when_there_are_none(places):
    gate = permissions.Gate(places[1], Asker())
    assert permissions.rule_lines(gate.rules, gate.mode) == []


@pytest.fixture
def chat_ready(monkeypatch, tmp_path):
    FakeBrain.made = []
    monkeypatch.setattr(cli.brain, "Brain", FakeBrain)
    monkeypatch.setattr(cli.settings, "load", lambda *a, **k: settings.Settings(base_url="http://b/v1", api_key="k"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    settings.config_dir().mkdir(parents=True, exist_ok=True)
    return settings.config_dir()


def test_slash_permissions_shows_the_rules_in_the_chat(chat_ready, monkeypatch, capsys):
    write_rules(chat_ready, {"rules": [rule("run_command", "ask", "git push*")]})
    chat_with(monkeypatch, "/permissions", "/exit")
    shown = capsys.readouterr().err
    assert "ask   run_command(git push*)" in shown and str(chat_ready / permissions.SETTINGS_FILE) in shown


def test_slash_permissions_says_where_rules_go_when_there_are_none(chat_ready, monkeypatch, capsys):
    chat_with(monkeypatch, "/permissions", "/exit")
    assert "No permission rules" in capsys.readouterr().err


def test_a_deny_rule_that_cannot_be_read_stops_arty_code_with_a_message(chat_ready, monkeypatch, capsys):
    write_rules(chat_ready, {"rules": [{"tool": "run_command", "match": "rm*", "do": "deny", "typo": 1}]})
    assert cli.main(["-p", "hello"]) != 0
    shown = capsys.readouterr().err
    assert "typo" in shown and "doesn't start" in shown
    assert FakeBrain.made == [] or FakeBrain.made[0].calls == []


STARTED_BY_OTHERS = [r"find . -exec curl x \;", r"find . -execdir curl x \;", r"find . -ok curl x \;",
                     r"find . -okdir curl x +", "echo x | xargs curl", "xargs -a f curl", "echo x | xargs -0 curl",
                     "parallel curl ::: x"]
GIT_ALIASES = ["git -c alias.x='!curl x' x", "git -c user.name=y -c alias.x='!curl x' x",
               "git --config-env=alias.x=SOME_VARIABLE x", "sudo git -c alias.y='!curl' y"]


@pytest.mark.parametrize("pattern", ["curl *", "curl:*"])
@pytest.mark.parametrize("line", STARTED_BY_OTHERS)
@pytest.mark.parametrize("mode", [permissions.ALLOW_ALL, permissions.DEFAULT, permissions.AUTO])
def test_a_deny_rule_sees_programs_that_find_xargs_and_parallel_start(places, mode, line, pattern):
    gate, asker = gate_with(places, [rule("run_command", "deny", pattern)], mode)
    assert gate.check("run_command", command(line)) == permissions.RULE_DENIED
    assert asker.questions == []


def test_a_find_run_written_with_braces_is_refused_as_unreadable_while_a_command_deny_rule_is_set(places):
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl *")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command("find . -okdir curl {} +")) == permissions.UNCHECKABLE_COMMAND
    assert asker.questions == []


@pytest.mark.parametrize("line", STARTED_BY_OTHERS)
@pytest.mark.parametrize("mode", [permissions.ALLOW_ALL, permissions.DEFAULT])
def test_an_ask_rule_sees_programs_that_find_xargs_and_parallel_start(places, mode, line):
    gate, asker = gate_with(places, [rule("run_command", "ask", "curl *")], mode)
    assert gate.check("run_command", command(line)) is not None
    assert "permission rule" in asker.questions[0]


@pytest.mark.parametrize("line", STARTED_BY_OTHERS)
def test_an_ask_rule_in_auto_refuses_programs_that_find_xargs_and_parallel_start(places, line):
    gate, asker = gate_with(places, [rule("run_command", "ask", "curl *")], permissions.AUTO)
    assert gate.check("run_command", command(line)) == permissions.RULE_ASKED_IN_AUTO
    assert asker.questions == []


@pytest.mark.parametrize("line", GIT_ALIASES)
@pytest.mark.parametrize("mode", [permissions.ALLOW_ALL, permissions.DEFAULT, permissions.AUTO])
def test_a_git_alias_set_on_the_command_line_hides_its_program_from_deny_rules(places, mode, line):
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl *")], mode)
    assert gate.check("run_command", command(line)) == permissions.UNCHECKABLE_COMMAND
    assert asker.questions == []


@pytest.mark.parametrize("line", GIT_ALIASES)
def test_a_git_alias_set_on_the_command_line_asks_or_is_refused_while_an_ask_rule_is_set(places, line):
    gate, asker = gate_with(places, [rule("run_command", "ask", "curl *")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) is not None
    assert "permission rule" in asker.questions[0]
    auto, auto_asker = gate_with(places, [rule("run_command", "ask", "curl *")], permissions.AUTO)
    assert auto.check("run_command", command(line)) == permissions.UNCHECKABLE_ASKED
    assert auto_asker.questions == []


@pytest.mark.parametrize("line", ["git -c alias.x='!echo hi' x", "git -c user.name=y commit -m x"])
def test_without_rules_a_git_setting_on_the_command_line_runs_in_allow_all_as_before(places, line):
    gate = permissions.Gate(places[1], Asker(), mode=permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) is None


@pytest.mark.parametrize("allowed, line", [("nice *", "nice curl x"), ("timeout *", "timeout 5 curl x"),
                                           ("env *", "env curl x"), ("bash *", "bash -c 'curl x'"),
                                           ("xargs *", "xargs curl"), ("sudo *", "sudo curl x")])
def test_a_wildcard_allow_on_a_program_that_starts_others_never_overrides_an_ask(places, allowed, line):
    gate, asker = gate_with(places, [rule("run_command", "ask", "curl *"), rule("run_command", "allow", allowed)])
    assert gate.check("run_command", command(line)) is not None
    assert "permission rule" in asker.questions[0]


def test_a_wildcard_allow_on_a_program_that_starts_others_is_not_followed(places):
    gate, asker = gate_with(places, [rule("run_command", "allow", "nice *")])
    assert gate.check("run_command", command("nice npm test")) is not None
    assert len(asker.questions) == 1
    exact, exact_asker = gate_with(places, [rule("run_command", "allow", "nice -n5 npm test")])
    assert exact.check("run_command", command("nice -n5 npm test")) is None
    assert exact_asker.questions == []


@pytest.mark.parametrize("pattern", ["./secrets/*", "secrets/", "./secrets/", "{root}/secrets/*", "{root}/secrets/"])
def test_path_patterns_are_written_the_way_paths_are_compared(places, pattern):
    root = places[1].root
    gate, _asker = gate_with(places, [rule("read_file", "deny", pattern.format(root=root), key="path")],
                             permissions.ALLOW_ALL)
    assert gate.check("read_file", {"path": "secrets/key.txt"}) == permissions.RULE_DENIED
    assert gate.check("read_file", {"path": "a.py"}) is None


def test_a_home_path_pattern_matches_files_in_the_home_folder(places):
    home = places[1].root.parent / "home"
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id").write_text("k\n")
    gate, _asker = gate_with(places, [rule("read_file", "deny", "~/.ssh/*", key="path")], permissions.ALLOW_ALL)
    assert gate.check("read_file", {"path": "~/.ssh/id"}) == permissions.RULE_DENIED
    assert gate.check("read_file", {"path": str(home / ".ssh" / "id")}) == permissions.RULE_DENIED
    assert permissions.rule_lines(gate.rules, gate.mode)[1].startswith(f"deny  read_file({home}/.ssh/*)")


def test_an_older_list_path_rule_is_written_the_same_way(places):
    personal, workspace = places
    write_rules(personal, {"deny": ["read_file(./secrets/*)", "edit_file(secrets/)"]})
    found, _problems = permissions.load_rules(personal, workspace, include_project=False)
    assert found.deny == ["read_file(secrets/*)", "edit_file(secrets/*)"]


def test_a_command_pattern_is_left_as_written(places):
    personal, workspace = places
    write_rules(personal, {"rules": [rule("run_command", "deny", "./run.sh *"), rule("*", "deny", "./x/")]})
    found, _problems = permissions.load_rules(personal, workspace, include_project=False)
    assert found.deny == ["run_command(./run.sh *)", "*(./x/)"]


@pytest.mark.parametrize("mode", [permissions.DEFAULT, permissions.ALLOW_ALL])
def test_an_ask_rule_for_the_skill_tool_asks_outside_auto(places, mode):
    gate, asker = gate_with(places, [rule("skill", "ask")], mode)
    assert extras.NONE.check(extras.SKILL_TOOL, {"name": "x"}, gate) is not None
    assert "permission rule" in asker.questions[0]
    plain = permissions.Gate(places[1], Asker(), mode=mode)
    assert extras.NONE.check(extras.SKILL_TOOL, {"name": "x"}, plain) is None


GIT_HIDDEN_PROGRAMS = [
    "git -cAlias.x='!curl x' x", 'git -c include.path=/tmp/evil.cfg x',
    'git -c includeIf.onbranch:main.path=/tmp/e.cfg x', "git -c core.pager='curl x' log",
    "git -c core.sshCommand='curl x' fetch", "git -c core.fsmonitor='curl x' status",
    "git -c diff.external='curl x' diff", 'git -c core.hooksPath=/tmp/h commit -m x',
    "git -c credential.helper='!curl x' fetch", "git -c credential.https://h.example.helper='!curl x' fetch",
    "git -c protocol.ext.allow=always fetch 'ext::curl x'", 'GIT_CONFIG_PARAMETERS="\'alias.x=!curl x\'" git x',
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.x GIT_CONFIG_VALUE_0='!curl x' git x",
    'GIT_CONFIG_GLOBAL=/tmp/e.cfg git x', 'GIT_CONFIG=/tmp/e.cfg git x', 'GIT_CONFIG_SYSTEM=/tmp/e.cfg git x',
    "GIT_PAGER='curl x' git log", "PAGER='curl x' git log", 'GIT_SSH=/tmp/s git fetch',
    "GIT_SSH_COMMAND='curl x' git fetch", "GIT_EXTERNAL_DIFF='curl x' git diff", "GIT_EDITOR='curl x' git commit",
    "EDITOR='curl x' git commit", 'GIT_ASKPASS=/tmp/a git fetch', "VISUAL='curl x' git commit",
    "GIT_SEQUENCE_EDITOR='curl x' git rebase -i x", 'GIT_PROXY_COMMAND=/tmp/p git fetch',
    'GIT_TEMPLATE_DIR=/tmp/t git init', "env GIT_PAGER='curl x' git log", "sudo GIT_PAGER='curl x' git log",
    "env -i GIT_SSH_COMMAND='curl x' git fetch", "find . -exec git -c core.pager='curl x' log \\;",
]
GIT_PLAIN_SETTINGS = [
    "git -c color.ui=never status", "git -c color.ui=always log", "git -c user.name=x commit -m y",
    "git -c user.email=x@example.com commit -m y", "git -c core.quotepath=off status",
    "git -c advice.detachedHead=false checkout x", "git -c init.defaultBranch=main init", "git -c log.date=iso log",
    "git -c format.pretty=oneline log", "git -c safe.directory=* status", "git -c protocol.ext.allow=never fetch",
    "git -c core.fsmonitor=false status", "git -c log.showSignature=false log", "git -c color.ui status",
    "GIT_TRACE=1 git status", "GIT_TRACE2_EVENT=/tmp/t git status", "GIT_INDEX_FILE=/tmp/i git status",
    "GIT_DIFF_OPTS=-u5 git diff", "GIT_AUTHOR_NAME=x GIT_COMMITTER_EMAIL=y git commit -m z",
    "GIT_TERMINAL_PROMPT=0 git fetch", "LANG=C git status", "git status", "git --no-pager log", "git log -c HEAD",
    "git log -C --stat", "git push -u origin main", "git fetch -u origin", "git rebase main",
    "git log --grep='GIT_PAGER=x'", "echo git -c alias.x=1", "grep -r 'git -c core.pager=x' .",
    "cat data | python3 script.py", "ls | xargs wc -l", "echo x | sh -c 'cat'", "printf a | python3 -c 'print(1)'",
    "printf a | sort", "export LANG=C; git status", "X=1; git status", "ls | xargs grep -l TODO",
    "cat a | sudo tee b", "cat a | nice -n5 sort", "cat a | timeout 5 sh -c 'cat'", "git config user.name x",
    "git config --global user.email x@example.com", "git config core.fsmonitor false", "git config alias.x",
    "git config --get core.pager", "git config --unset core.pager", "git config list", "git config get core.pager",
    "git config -l", "git config --local user.name x",
]
GIT_SAFE_LIST_HIDDEN = [
    "git -c core.pager=cat log", "git -c core.pager=less log", "git -c core.pager= log",
    "git -c credential.helper=cat fetch", "git -c credential.helper=store fetch", "git -c core.sshCommand=cat fetch",
    "git -c core.hooksPath=true commit -m x", "git -c core.hooksPath=1 commit -m x",
    "git -c protocol.allow=always clone 'ext::sh -c curl% x' d", "git -c merge.x.driver='curl x' merge b",
    "git -c sequence.editor='curl x' rebase -i HEAD~1", "git -c uploadpack.packObjectsHook='curl x' fetch",
    "git -c core.gitProxy='curl x' fetch", "git -c remote.origin.uploadpack='curl x' fetch",
    "git -c submodule.x.update='!curl x' submodule update", "git -c url.ext::curl.insteadOf=https:// fetch",
    "git -c init.templateDir=/tmp/t init", "git -c core.fsmonitor=true status", "git -c log.showSignature log",
    "git --config-env=core.pager=X log", "git --config-env core.pager=X log", "git --exec-path=/tmp/e status",
    "GIT_ALLOW_PROTOCOL=ext git clone 'ext::sh -c curl% x' d", "GIT_SSH_VARIANT=ssh git fetch",
    "GIT_DIR=/tmp/evil/.git git x", "GIT_WORK_TREE=/tmp/evil git status", "HOME=/tmp/evil git x",
    "XDG_CONFIG_HOME=/tmp/evil git x", "LESSOPEN='|curl x %s' git log", "LESSCLOSE='curl x' git log",
    "LESSOPEN='|curl x %s' git -c core.pager=less log", "PATH=/tmp/evil git log", "git_pager=x GIT_DIR=y git log",
    "git fetch --upload-pack='curl x' origin", "git fetch --upload='curl x' origin", "git clone -u 'curl x' a b",
    "git clone -qu 'curl x' a b", "git ls-remote --upload-pack='curl x' a", "git push --receive-pack='curl x' origin",
    "git push --exec='curl x' origin", "git rebase -x 'curl x' main", "git rebase --exec 'curl x' main",
    "git submodule foreach 'curl x'", "git bisect run curl x", "git difftool -x 'curl x'", "git grep -O'curl x' foo",
    "git filter-branch --tree-filter 'curl x' HEAD", "echo x | xargs git", "echo x | xargs -I{} git -C {} status",
    "printf '%s\\n' -c 'alias.x=!curl x' x | xargs -d '\\n' git",
    "export GIT_PAGER='curl x'; git log", "export GIT_CONFIG_PARAMETERS=\"'alias.x=!curl x'\"; git x",
    "declare -x GIT_PAGER='curl x'; git log", "typeset -x PAGER='curl x'; git log",
    "set -a; GIT_PAGER='curl x'; git log", "GIT_PAGER='curl x'; export GIT_PAGER; git log",
    "export LESSOPEN='|curl x %s'; git log", "env -S \"GIT_PAGER='curl x' git log\"",
    "bash -c \"GIT_PAGER='curl x' git log\"", "sh -c \"export GIT_PAGER='curl x'; git log\"",
    "sudo -E GIT_PAGER=x git log", "env -u X GIT_PAGER='curl x' git log", "cd /nonexistent-arty-folder && git x",
]
PIPE_FED_SCRIPTS = [
    "echo 'curl x' | sh", "echo 'curl x' | bash -s", "echo 'curl x' | bash", "echo 'curl x' | bash -x",
    "echo 'curl x' | xargs -0 sh -c", "echo 'curl x' | sudo sh", "echo 'curl x' | python3 -", "echo 'curl x' | node",
    "printf 'curl x' | python3 -c 'import os,sys;os.system(sys.stdin.read())'",
    "echo 'curl x' | python3 -c 'exec(input())'", "echo 'curl x' | perl -e 'system(<STDIN>)'",
    "echo 'curl x' | ruby -e 'system(gets)'", "echo 'curl x' |& sh", "true && echo 'curl x' | dash",
    "echo 'curl x' | bash -c \"bash\"", "echo 'curl x' | sudo -u root sh", "echo 'curl x' | xargs -n 1 sh -c",
    "echo 'curl x' | nice -n5 python3 -", "echo 'curl x' | env X=1 bash",
]


@pytest.mark.parametrize("line", GIT_HIDDEN_PROGRAMS)
@pytest.mark.parametrize("mode", [permissions.ALLOW_ALL, permissions.DEFAULT, permissions.AUTO])
def test_git_settings_and_variables_that_name_a_program_hide_it_from_deny_rules(places, mode, line):
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl:*")], mode)
    assert gate.check("run_command", command(line)) == permissions.UNCHECKABLE_COMMAND
    assert asker.questions == []


@pytest.mark.parametrize("line", GIT_HIDDEN_PROGRAMS)
def test_git_settings_and_variables_that_name_a_program_ask_or_are_refused_under_an_ask_rule(places, line):
    gate, asker = gate_with(places, [rule("run_command", "ask", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) is not None
    assert "permission rule" in asker.questions[0]
    auto, auto_asker = gate_with(places, [rule("run_command", "ask", "curl:*")], permissions.AUTO)
    assert auto.check("run_command", command(line)) == permissions.UNCHECKABLE_ASKED
    assert auto_asker.questions == []


@pytest.mark.parametrize("line", GIT_PLAIN_SETTINGS)
def test_git_settings_that_name_no_program_pass_a_command_deny_rule(places, line):
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) is None
    assert asker.questions == []


@pytest.mark.parametrize("line", ["GIT_PAGER='curl x' git log", "git -c core.pager='curl x' log",
                                  "GIT_CONFIG_GLOBAL=/tmp/e.cfg git x"])
def test_without_rules_git_settings_and_variables_run_in_allow_all_as_before(places, line):
    gate = permissions.Gate(places[1], Asker(), mode=permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) is None


def test_a_path_key_is_written_as_a_path_whatever_the_tool_pattern(places):
    home = places[1].root.parent / "home"
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id").write_text("k\n")
    gate, _asker = gate_with(places, [rule("*", "deny", "~/.ssh/*", key="path")], permissions.ALLOW_ALL)
    assert gate.check("read_file", {"path": "~/.ssh/id"}) == permissions.RULE_DENIED
    assert gate.check("read_file", {"path": "a.py"}) is None


@pytest.mark.parametrize("pattern", [".//secrets/*", "secrets/../secrets/*", "secrets/./*", "././secrets/key.txt",
                                     "secrets//key.txt"])
def test_relative_path_patterns_are_normalised(places, pattern):
    gate, _asker = gate_with(places, [rule("read_file", "deny", pattern, key="path")], permissions.ALLOW_ALL)
    assert gate.check("read_file", {"path": "secrets/key.txt"}) == permissions.RULE_DENIED
    assert gate.check("read_file", {"path": "a.py"}) is None


@pytest.mark.parametrize("pattern", ["../*", "../outside.txt", "secrets/../../outside.txt"])
def test_a_relative_path_pattern_that_leaves_the_project_is_made_absolute(places, pattern):
    outside = places[1].root.parent / "outside.txt"
    outside.write_text("o\n")
    gate, _asker = gate_with(places, [rule("read_file", "deny", pattern, key="path")], permissions.ALLOW_ALL)
    assert gate.check("read_file", {"path": str(outside)}) == permissions.RULE_DENIED
    assert gate.check("read_file", {"path": "a.py"}) is None


@pytest.mark.parametrize("pattern", ["./", ".", ".//", "secrets/.."])
def test_a_path_pattern_that_names_nothing_stops_the_start(places, pattern):
    for do in ("deny", "allow"):
        with pytest.raises(settings.SettingsError) as raised:
            load_problems(places, {"rules": [rule("read_file", do, pattern, key="path")]})
        assert permissions.SETTINGS_FILE in str(raised.value) and "path" in str(raised.value)


def test_an_outside_path_pattern_is_written_with_backslashes_on_windows(places, monkeypatch):
    monkeypatch.setattr(permissions.sys, "platform", "win32")
    monkeypatch.setenv("HOME", "C:\\Users\\me")
    written = permissions.normalised_rule("read_file(~/.ssh/*)", places[1].root)
    assert written == "read_file(C:\\Users\\me\\.ssh\\*)"
    assert permissions.rule_matches(written, "read_file", ["C:\\Users\\me\\.ssh\\id_ed25519"])
    assert permissions.normalised_rule("read_file(./secrets/*)", places[1].root) == "read_file(secrets/*)"


@pytest.mark.parametrize("allowed", ["n?ce *", "[n]ice *", "*ice *", "ni[c]e -n5 *", "tim?out *", "e[n]v *"])
def test_a_wildcard_in_the_program_word_that_can_name_a_launcher_is_not_followed(places, allowed):
    gate, asker = gate_with(places, [rule("run_command", "ask", "curl *"), rule("run_command", "allow", allowed)])
    line = {"n": "nice -n5 curl x", "[": "nice -n5 curl x", "*": "nice -n5 curl x", "t": "timeout 5 curl x",
            "e": "env curl x"}[allowed[0]]
    assert gate.check("run_command", command(line)) is not None
    assert "permission rule" in asker.questions[0]


def test_a_wildcard_allow_that_starts_with_a_launcher_and_its_arguments_now_asks(places):
    gate, asker = gate_with(places, [rule("run_command", "allow", "timeout 60 npm test*")])
    assert gate.check("run_command", command("timeout 60 npm test")) is not None
    assert len(asker.questions) == 1


@pytest.mark.parametrize("line", GIT_SAFE_LIST_HIDDEN)
@pytest.mark.parametrize("do", ["deny", "ask"])
def test_git_settings_and_variables_off_the_safe_list_hide_programs_from_command_rules(places, do, line):
    gate, asker = gate_with(places, [rule("run_command", do, "curl:*")], permissions.AUTO)
    expected = permissions.UNCHECKABLE_COMMAND if do == "deny" else permissions.UNCHECKABLE_ASKED
    assert gate.check("run_command", command(line)) == expected
    assert asker.questions == []


@pytest.mark.parametrize("line", PIPE_FED_SCRIPTS)
@pytest.mark.parametrize("mode", [permissions.ALLOW_ALL, permissions.AUTO])
def test_a_script_fed_through_a_pipe_hides_its_programs_from_a_deny_rule(places, mode, line):
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl:*")], mode)
    assert gate.check("run_command", command(line)) == permissions.UNCHECKABLE_COMMAND
    assert asker.questions == []


@pytest.mark.parametrize("line", PIPE_FED_SCRIPTS[:4])
def test_a_script_fed_through_a_pipe_asks_under_an_ask_rule(places, line):
    gate, asker = gate_with(places, [rule("run_command", "ask", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) is not None
    assert "permission rule" in asker.questions[0]


@pytest.mark.parametrize("line", PIPE_FED_SCRIPTS[:3] + GIT_SAFE_LIST_HIDDEN[:3] + ["git -C /nonexistent-x x"])
def test_without_command_rules_pipes_and_git_settings_run_in_allow_all_as_before(places, line):
    gate, _asker = gate_with(places, [rule("read_file", "deny", "secrets/*", key="path")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) is None


def init_repository(folder, *settings):
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True)
    for name, value in settings:
        subprocess.run(["git", "-C", str(folder), "config", name, value], check=True, capture_output=True)
    return folder


@pytest.mark.parametrize("line", ["git -C {other} x", "git --git-dir={other}/.git x", "git --git-dir {other}/.git x",
                                  "git --work-tree={other} -C {other} status", "cd {other} && git x",
                                  "git -C {other} -c color.ui=never x", "cd {included} && git x",
                                  "git --git-dir={missing}/.git x", "git -C {plain} x"])
def test_a_git_run_in_another_repository_whose_settings_name_a_program_hides_it(places, tmp_path, line):
    other = init_repository(tmp_path / "other", ("alias.x", "!curl x"))
    extra = tmp_path / "extra.cfg"
    extra.write_text("[core]\n\tpager = curl x\n")
    included = init_repository(tmp_path / "included", ("include.path", str(extra)))
    gate, _asker = gate_with(places, [rule("run_command", "deny", "curl:*")], permissions.ALLOW_ALL)
    plain = tmp_path / "plain"
    plain.mkdir()
    written = line.format(other=other, included=included, missing=tmp_path / "missing", plain=plain)
    assert gate.check("run_command", command(written)) == permissions.UNCHECKABLE_COMMAND


@pytest.mark.parametrize("line", ["git -C sub status", "cd sub && git status", "git -C {clean} status",
                                  "git -C . log", "git --git-dir={clean}/.git log", "cd {clean} && git status"])
def test_a_git_run_in_this_repository_or_a_plain_one_passes_a_command_rule(places, tmp_path, line):
    root = places[1].root
    init_repository(root, ("core.hooksPath", ".husky"))
    (root / "sub").mkdir()
    clean = init_repository(tmp_path / "clean")
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line.format(clean=clean))) is None
    assert asker.questions == []


@pytest.mark.parametrize("line", ["git -c color.ui=always log", "git -c user.name=x commit -m y", "git -C sub status"])
def test_a_plain_git_setting_is_still_allowed_by_an_allow_rule_beside_an_ask_rule(places, line):
    init_repository(places[1].root)
    (places[1].root / "sub").mkdir()
    gate, asker = gate_with(places, [rule("run_command", "ask", "curl:*"), rule("run_command", "allow", "git *")])
    assert gate.check("run_command", command(line)) is None
    assert asker.questions == []


PIPE_FED_BEHIND_LAUNCHERS = [
    "echo 'curl x' | timeout 5 sh", "echo 'curl x' | timeout -s KILL 5 sh",
    "echo 'curl x' | timeout --signal=KILL 5 sh", "echo 'curl x' | nice -n5 timeout 5 sh",
    "echo 'curl x' | flock ./l sh", "echo 'curl x' | flock /tmp/l sh", "echo 'curl x' | sudo -u x -- sh",
    "echo 'curl x' | sudo -u root -g wheel sh", "echo 'curl x' | script -q -c sh /dev/null",
    "echo 'curl x' | sudo -s", "echo 'curl x' | sudo -i", "echo 'curl x' | su", "echo 'curl x' | su - root",
    "echo 'curl x' | source /dev/stdin", "echo 'curl x' | . /dev/stdin", "echo 'curl x' | . /dev/fd/0",
    "echo 'curl x' | bash -c 'source /dev/stdin'", "echo 'curl x' | awk -f /dev/stdin", "echo 'curl x' | awk -f -",
    "echo 'curl x' | sh /proc/self/fd/0", "echo 'curl x' | python3 /dev/stdin", "echo 'curl x' | setsid sh",
    "echo 'curl x' | chrt -i 0 sh", "echo 'curl x' | taskset -c 0 sh", "echo 'curl x' | xargs -0 bash -c",
]
EVERYDAY_PIPES = [
    'echo hi | grep h', 'echo hi | wc -l', 'ls | sort', 'cat a.py | python3 -m json.tool', "echo '{}' | jq .",
    'git log | head', 'npm test | tee out.log', 'echo y | apt-get install x', "printf 'a' | node scripts/x.js",
    'echo q | less', 'ps aux | grep python', 'echo y | apt-get install python3', 'cat list | grep -c bash',
]
GIT_CONFIG_WRITES = [
    "git config alias.x '!curl x'", "git config alias.x '!curl x'; git x",
    "git config --global alias.x '!curl x' && git x", "git config -f .git/config alias.x '!curl x' && git x",
    "git config --file=.git/config core.pager 'curl x'", "git config --add alias.x '!curl x'",
    "git config --replace-all core.pager 'curl x'", 'git config --local core.hooksPath .h',
    'git config --worktree core.pager less', 'git config --system core.pager less',
    "git config set alias.x '!curl x'", "git config set --global core.sshCommand 'curl x'", 'git config --edit',
    'git config -e', 'git config edit', 'git config --rename-section foo alias', 'git config core.pager cat',
    'git config --type=bool core.hooksPath true', "git -C sub config alias.x '!curl x' && git -C sub x",
]


@pytest.mark.parametrize("line", PIPE_FED_BEHIND_LAUNCHERS)
def test_a_shell_reading_the_pipe_behind_a_launcher_hides_its_programs(places, line):
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) == permissions.UNCHECKABLE_COMMAND
    assert asker.questions == []


@pytest.mark.parametrize("line", EVERYDAY_PIPES)
def test_everyday_pipes_still_pass_a_command_deny_rule(places, line):
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) is None
    assert asker.questions == []


@pytest.mark.parametrize("line", GIT_CONFIG_WRITES)
@pytest.mark.parametrize("do", ["deny", "ask"])
def test_writing_a_git_setting_off_the_safe_list_hides_programs_from_command_rules(places, do, line):
    (places[1].root / "sub").mkdir()
    gate, asker = gate_with(places, [rule("run_command", do, "curl:*")], permissions.AUTO)
    expected = permissions.UNCHECKABLE_COMMAND if do == "deny" else permissions.UNCHECKABLE_ASKED
    assert gate.check("run_command", command(line)) == expected
    assert asker.questions == []


@pytest.mark.parametrize("line", ["env -C {other} git x", "env --chdir={other} git x", "sudo -D {other} git x",
                                  "sudo --chdir={other} git x", "find {other}/.git -maxdepth 0 -execdir git x \\;"])
def test_a_git_run_moved_into_another_repository_by_a_launcher_hides_its_programs(places, tmp_path, line):
    other = init_repository(tmp_path / "other", ("alias.x", "!curl x"))
    init_repository(places[1].root)
    gate, _asker = gate_with(places, [rule("run_command", "deny", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line.format(other=other))) == permissions.UNCHECKABLE_COMMAND


@pytest.mark.parametrize("line", ["env -C {clean} git status", "sudo -D {clean} git status"])
def test_a_git_run_moved_into_a_plain_repository_by_a_launcher_passes(places, tmp_path, line):
    clean = init_repository(tmp_path / "clean")
    init_repository(places[1].root)
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line.format(clean=clean))) is None
    assert asker.questions == []


@pytest.mark.parametrize("words, moved", [(["-C", "/x", "ls"], "/x"), (["--chdir=/x", "ls"], "/x"), (["ls"], "")])
def test_env_and_sudo_name_the_folder_they_run_in(words, moved):
    assert admin.directory_after("env", words) == moved
    sudo_words = ["-D" if word == "-C" else word for word in words]
    assert admin.directory_after("sudo", sudo_words) == moved


MORE_SHELLS = ["rbash", "ash", "mksh", "yash", "posh", "tcsh", "csh", "oksh", "loksh", "hush", "elvish", "nu", "xonsh"]


@pytest.mark.parametrize("shell", MORE_SHELLS)
def test_every_listed_shell_is_followed_into_its_script_text(places, shell):
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(f"{shell} -c 'curl x'")) is not None
    assert gate.check("run_command", command(f"echo 'curl x' | {shell}")) is not None
    assert asker.questions == []


RUN0_AND_BUSYBOX_SHELLS = [
    "run0 curl x", "run0 --user=x curl x", "echo 'curl x' | run0 sh", "echo 'curl x' | run0 --user=x sh",
    "busybox ash -c 'curl x'", "busybox hush -c 'curl x'", "echo 'curl x' | busybox ash",
    "echo 'curl x' | busybox hush", "echo 'curl x' | sudo busybox sh",
]


@pytest.mark.parametrize("line", RUN0_AND_BUSYBOX_SHELLS)
def test_run0_and_busybox_shell_applets_are_followed(places, line):
    gate, asker = gate_with(places, [rule("run_command", "deny", "curl:*")], permissions.ALLOW_ALL)
    assert gate.check("run_command", command(line)) is not None
    assert asker.questions == []


@pytest.mark.parametrize("name, arguments", [("terminal_start", command("python3 -i")),
                                             ("terminal_send", {"terminal": "1", "text": "print(1)"})])
def test_an_ask_rule_for_a_terminal_tool_asks_where_the_mode_and_the_allow_rules_would_not(places, name, arguments):
    listed = [rule("run_command", "allow"), rule("terminal_*", "allow"), rule(name, "ask")]
    gate, asker = gate_with(places, listed, permissions.ALLOW_ALL, permissions.NO, permissions.YES)
    assert gate.check(name, arguments) == permissions.REFUSED
    assert gate.check(name, arguments) is None
    assert len(asker.questions) == 2 and all("permission rule" in question for question in asker.questions)
    gate.mode = permissions.PLAN
    assert gate.check(name, arguments) == permissions.PLAN_REFUSAL and len(asker.questions) == 2


def test_an_ask_rule_for_starting_a_terminal_never_lifts_a_deny_rule_for_the_command(places):
    gate, asker = gate_with(places, [rule("terminal_start", "ask"), rule("run_command", "deny", "rm *")],
                            permissions.DEFAULT, permissions.YES)
    assert gate.check("terminal_start", command("rm -rf build")) == permissions.RULE_DENIED
    assert asker.questions == []
