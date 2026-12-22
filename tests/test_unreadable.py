import contextlib
import io
import os
import sys
from types import SimpleNamespace

import pytest

from arty_cli import (api_session, cli, codesearch, commands, held_windows, hooks, lint, mcp, memory, mcp_sign_in, mentions, own_files, permissions, repomap, sandbox,
                      settings, screen, sign_ins, skills, tools, tui)
from tests.test_cli import FakeBrain, ready

pytestmark = [pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                                 reason="needs files this account cannot open"),
              pytest.mark.usefixtures("pathlib_checks")]
NO_ACCESS, LIST_ONLY, NO_ENTRY = 0, 0o444, 0o600
SHUT_FOLDERS = (NO_ACCESS, LIST_ONLY, NO_ENTRY)


@contextlib.contextmanager
def locked(path, bits=NO_ACCESS):
    before = path.stat().st_mode
    path.chmod(bits)
    try:
        yield path
    finally:
        path.chmod(before)


def made(path, text="x\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def started(capsys):
    code = cli.main(["-p", "hello"])
    return code, capsys.readouterr().err


@pytest.mark.parametrize("target, bits", [("secret.py", NO_ACCESS), ("sub", LIST_ONLY)])
def test_an_unreadable_source_does_not_stop_the_start(ready, capsys, target, bits):
    made(ready / "sub" / "inner.py")
    made(ready / "secret.py")
    with locked(ready / target, bits):
        assert started(capsys)[0] == 0


def test_a_note_that_links_into_a_locked_folder_does_not_stop_the_start(ready, capsys):
    made(ready / "private" / "rules.md")
    (ready / "ARTY.md").symlink_to(ready / "private" / "rules.md")
    with locked(ready / "private"):
        code, shown = started(capsys)
    assert code == 0 and "ARTY.md" in shown


def test_a_personal_note_file_that_cannot_be_read_does_not_stop_the_start(ready, capsys):
    with locked(made(settings.config_dir() / "ARTY.md")):
        assert started(capsys)[0] == 0


def test_adding_a_note_to_an_unreadable_file_is_refused_in_words(tmp_path):
    with locked(made(tmp_path / "ARTY.md")), pytest.raises(own_files.Refused, match="can't be read"):
        memory.add_note(SimpleNamespace(root=tmp_path), "remember this")


def trusted(project):
    memory.trust(settings.config_dir(), project, cli.setup_fingerprint(tools.Workspace(project)))


@pytest.mark.parametrize("bits", [NO_ACCESS, LIST_ONLY])
@pytest.mark.parametrize("place, inside", [("skills", "one/SKILL.md"), ("commands", "go.md"), ("helpers", "a.md")])
def test_a_locked_setup_folder_does_not_stop_the_start(ready, capsys, place, inside, bits):
    made(ready / ".arty" / place / inside)
    trusted(ready)
    with locked(ready / ".arty" / place, bits):
        code, shown = started(capsys)
    assert code == 0 and f".arty/{place}" in shown


@pytest.mark.parametrize("target", ["skills", "commands/go.md", "helpers/a.md", "skills/one/SKILL.md"])
def test_a_personal_setup_file_that_cannot_be_read_does_not_stop_the_start(ready, capsys, target):
    for inside in ("skills/one/SKILL.md", "commands/go.md", "helpers/a.md"):
        made(settings.config_dir() / inside)
    with locked(settings.config_dir() / target):
        assert started(capsys)[0] == 0


@pytest.mark.parametrize("target", ["commands", "commands/go.md"])
def test_a_personal_command_that_cannot_be_read_is_left_out(tmp_path, target):
    made(tmp_path / "commands" / "go.md")
    with locked(tmp_path / target):
        assert "/go" not in commands.find(tools.Workspace(tmp_path), tmp_path, include_project=False)


def test_a_locked_folder_inside_a_skill_does_not_stop_loading_it(tmp_path):
    made(tmp_path / "one" / "SKILL.md")
    made(tmp_path / "one" / "extra" / "data.txt")
    found = {"one": skills.Skill("one", "", tmp_path / "one", "body", "yours")}
    with locked(tmp_path / "one" / "extra", LIST_ONLY):
        assert skills.loaded(found, "one").startswith("body")


DENY_READS = '{"permissions": {"deny": ["read_file"]}}'


def answering(answer, asked):
    def ask(question, *_rest):
        asked.append(question)
        return answer
    return ask


def gate_over(project, answer, asked, mode=permissions.DEFAULT, include_project=True):
    workspace = tools.Workspace(project)
    gate = permissions.Gate(workspace, answering(answer, asked), mode=mode)
    gate.rules, notes = permissions.load_rules(settings.config_dir(), workspace, include_project)
    return gate, notes


def rules_file(ready, which):
    base = ready / ".arty" if which != "personal" else settings.config_dir()
    return made(base / "settings.json", DENY_READS)


@pytest.mark.parametrize("which, blocked", [("personal", "file"), ("project", "file"), ("project", "folder")])
def test_unreadable_rules_make_every_action_ask(ready, which, blocked):
    path = rules_file(ready, which)
    made(ready / "a.txt")
    asked = []
    with locked(path if blocked == "file" else path.parent):
        gate, notes = gate_over(ready, permissions.ALWAYS, asked, mode=permissions.ALLOW_ALL,
                                include_project=which != "personal")
        assert gate.check("read_file", {"path": "a.txt"}) is None
        assert gate.check("read_file", {"path": "a.txt"}) is None
    assert len(asked) == 2
    assert len(notes) == 1 and "settings.json" in notes[0] and "every action" in notes[0]


def test_unreadable_rules_refuse_everything_in_auto_mode(ready):
    asked = []
    with locked(rules_file(ready, "personal")):
        gate, _notes = gate_over(ready, permissions.YES, asked, mode=permissions.AUTO)
        assert gate.check("read_file", {"path": "a.txt"}) or gate.rule_refusal("read_file", {"path": "a.txt"})
    assert asked == []


def test_an_unreadable_settings_file_is_not_reported_again_for_hooks_or_servers(ready):
    workspace = tools.Workspace(ready)
    with locked(rules_file(ready, "project")):
        assert hooks.load(settings.config_dir(), workspace, True)[1] == []
        assert mcp.configs(settings.config_dir(), workspace, True) == ([], [])
        config = settings.Settings()
        assert settings.with_project_profiles(config, ready, True) == config


def test_an_unreadable_server_file_starts_no_server_and_says_so(ready):
    with locked(made(ready / ".arty" / "mcp.json", "{}")):
        found, problems = mcp.configs(settings.config_dir(), tools.Workspace(ready), True)
    assert found == [] and len(problems) == 1


@pytest.mark.parametrize("which", ["personal", "project"])
def test_unreadable_switches_fall_back_to_the_strict_side(ready, which):
    with locked(rules_file(ready, which)):
        personal = settings.config_dir()
        assert not lint.wanted(personal, ready, True)
        assert not repomap.wanted(personal, ready, True)
        assert sandbox.chosen(personal, ready, True, False).mode == sandbox.REQUIRED


@pytest.mark.parametrize("target", [".arty", ".arty/settings.json", ".arty/mcp.json"])
@pytest.mark.parametrize("was_trusted", [True, False])
def test_a_locked_project_setup_does_not_stop_the_start(ready, capsys, target, was_trusted):
    made(ready / ".arty" / "settings.json", "{}")
    made(ready / ".arty" / "mcp.json", "{}")
    if was_trusted:
        trusted(ready)
    with locked(ready / target):
        assert started(capsys)[0] == 0


def test_a_locked_setup_folder_counts_as_setup_to_ask_about(ready):
    made(ready / ".arty" / "commands" / "go.md")
    with locked(ready / ".arty"):
        assert cli.has_project_setup(tools.Workspace(ready))


def test_locking_a_trusted_settings_file_counts_as_a_change(ready):
    path = made(ready / ".arty" / "settings.json", "{}")
    before = cli.setup_fingerprint(tools.Workspace(ready))
    with locked(path):
        assert cli.setup_fingerprint(tools.Workspace(ready)) != before


def answered(project, monkeypatch, answer):
    monkeypatch.setattr(cli.screen, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y" if cli.CHANGED_QUESTION in prompt else answer)
    workspace = tools.Workspace(project)
    terminal = cli.Terminal(io.StringIO(), io.StringIO())
    assert cli.project_notes_allowed(workspace, settings.config_dir(), terminal)
    return workspace, terminal.err.getvalue() + terminal.out.getvalue()


def project_commands(workspace):
    found = commands.find(workspace, settings.config_dir())
    return {name for name, command in found.items() if command.source == commands.PROJECT_SOURCE}


@pytest.mark.parametrize("target, bits", [("commands", NO_ACCESS), ("commands", LIST_ONLY), ("commands/go.md", NO_ACCESS),
                                          ("", NO_ACCESS)])
def test_what_the_trust_question_could_not_show_is_asked_about_after_unlocking(ready, monkeypatch, target, bits):
    made(ready / "ARTY.md")
    made(ready / ".arty" / "commands" / "go.md")
    with locked(ready / ".arty" / target, bits):
        workspace, shown = answered(ready, monkeypatch, "y")
        assert "can't be read" in shown or "Couldn't read" in shown
    assert project_commands(workspace) == set()
    workspace, shown = answered(ready, monkeypatch, "n")
    assert "go.md" in shown and project_commands(workspace) == set()
    workspace, shown = answered(ready, monkeypatch, "y")
    assert "go.md" in shown and project_commands(workspace) == {"/go"}
    assert "go.md" not in answered(ready, monkeypatch, "n")[1]


def test_a_folder_locked_after_it_was_trusted_is_asked_about_again(ready, monkeypatch):
    made(ready / ".arty" / "commands" / "go.md")
    answered(ready, monkeypatch, "y")
    with locked(ready / ".arty" / "commands"):
        answered(ready, monkeypatch, "n")
    workspace, shown = answered(ready, monkeypatch, "n")
    assert "go.md" in shown and project_commands(workspace) == set()


@pytest.mark.parametrize("target", ["ARTY.md", ".arty/skills/one/SKILL.md"])
def test_an_unreadable_note_or_skill_is_not_loaded_before_it_is_shown(ready, monkeypatch, target):
    made(ready / "AGENTS.md")
    made(ready / target, "LATE rule.\n")
    with locked(ready / target):
        workspace, _shown = answered(ready, monkeypatch, "y")
    loaded = memory.instructions(workspace, settings.config_dir()) + str(
        skills.find(settings.config_dir(), workspace, True))
    assert "LATE rule." not in loaded
    workspace, shown = answered(ready, monkeypatch, "y")
    loaded = memory.instructions(workspace, settings.config_dir()) + str(
        skills.find(settings.config_dir(), workspace, True))
    assert target.rsplit("/", 1)[-1] in shown and "LATE rule." in loaded


@pytest.mark.parametrize("folder_bits, typed", [(NO_ACCESS, "@locked/file.txt"), (LIST_ONLY, "@locked/file.txt"),
                                                (NO_ACCESS, "@locked/")])
def test_mentioning_something_locked_gives_a_short_note(tmp_path, folder_bits, typed):
    made(tmp_path / "locked" / "file.txt")
    with locked(tmp_path / "locked", folder_bits):
        content, notes, _paths = mentions.expand_noting(f"read {typed}", tools.Workspace(tmp_path))
    assert content == f"read {typed}"
    assert notes == [f"not attached: {typed[1:]}: it can't be read"]


@pytest.mark.parametrize("bits, partial", [(NO_ACCESS, "locked/"), (LIST_ONLY, "locked/")])
def test_completing_inside_a_locked_folder_does_not_raise(tmp_path, bits, partial):
    made(tmp_path / "locked" / "sub" / "file.txt")
    with locked(tmp_path / "locked", bits):
        tui.project_paths(tmp_path, partial)


@pytest.mark.parametrize("blocked, bits", [("secret.py", NO_ACCESS), ("sub", NO_ACCESS), ("sub", LIST_ONLY)])
def test_search_code_skips_what_it_cannot_read_and_says_so(tmp_path, blocked, bits):
    made(tmp_path / "open.py", "def wanted():\n    pass\n")
    made(tmp_path / "secret.py", "def wanted_too():\n    pass\n")
    made(tmp_path / "sub" / "inner.py", "def wanted_three():\n    pass\n")
    with locked(tmp_path / blocked, bits):
        found = codesearch.search_code(tools.Workspace(tmp_path), "wanted")
    assert "open.py:1" in found and "1 file or folder could not be read" in found


@pytest.mark.parametrize("bits, asked", [(NO_ACCESS, "sub/inner.py"), (LIST_ONLY, "sub/inner.py"), (NO_ACCESS, "sub")])
def test_search_code_of_a_locked_place_says_it_could_not_be_read(tmp_path, bits, asked):
    made(tmp_path / "sub" / "inner.py", "def wanted():\n    pass\n")
    with locked(tmp_path / "sub", bits):
        found = codesearch.search_code(tools.Workspace(tmp_path), "wanted", asked)
    assert "could not be read" in found


def moved_away_after_opening(monkeypatch, project, elsewhere):
    real_next = tools.next_held_folder

    def moved(held, part, make, place):
        opened = real_next(held, part, make, place)
        if part == "d":
            os.rename(project / "d", elsewhere / "d")
        return opened

    monkeypatch.setattr(tools, "next_held_folder", moved)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs the held folder's place")
def test_a_write_refused_for_a_moved_parent_makes_no_folder(tmp_path, monkeypatch):
    project, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    (project / "d").mkdir(parents=True)
    elsewhere.mkdir()
    moved_away_after_opening(monkeypatch, project, elsewhere)
    with pytest.raises(tools.ToolError, match="changed while ArtyCode was writing"):
        tools.write_text_beneath(project / "d" / "new" / "f.txt", "x", project)
    assert list((elsewhere / "d").iterdir()) == []


class PortableFolders(held_windows.HeldFolders):
    def __init__(self):
        self.handles, self.place = [], ""

    def start(self, base):
        self.place = str(base)

    def enter(self, part, make):
        os.mkdir(self.inside(part))
        self.place = self.inside(part)

    def refuse_unless_at(self, expected):
        pass


def test_a_windows_write_refused_for_its_name_makes_no_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(held_windows, "HeldFolders", PortableFolders)
    with pytest.raises(OSError), held_windows.held_parent(tmp_path, ("new", "file:stream"), True):
        pass
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("blocked, bits", [("secret.txt", NO_ACCESS), ("sub", NO_ACCESS), ("sub", LIST_ONLY)])
def test_search_skips_what_it_cannot_read_and_says_so(tmp_path, blocked, bits):
    for name in ("open.txt", "secret.txt", "sub/inner.txt"):
        made(tmp_path / name, "wanted\n")
    with locked(tmp_path / blocked, bits):
        found = tools.search(tools.Workspace(tmp_path), "wanted")
    assert "open.txt:1" in found and "1 file or folder could not be read" in found


@pytest.mark.parametrize("asked", ["sub", "sub/inner.txt"])
def test_search_of_a_locked_place_says_it_could_not_be_read(tmp_path, asked):
    made(tmp_path / "sub" / "inner.txt", "wanted\n")
    with locked(tmp_path / "sub"):
        found = tools.search(tools.Workspace(tmp_path), "wanted", asked)
    assert "No matches" in found and "could not be read" in found


def test_a_trust_file_that_cannot_be_opened_means_ask_and_says_it_was_not_saved(ready, monkeypatch):
    made(ready / "ARTY.md")
    trusted(ready)
    record = settings.config_dir() / memory.TRUST_FILE
    before = record.read_text()
    with locked(record):
        assert memory.trust_state(settings.config_dir(), ready) == memory.UNKNOWN
        workspace, shown = answered(ready, monkeypatch, "y")
        assert "ARTY.md" in shown
        assert any("Couldn't save" in problem for problem in workspace.left_out)
    assert record.read_text() == before


def test_the_start_goes_on_when_the_trust_file_cannot_be_opened(ready, capsys, monkeypatch):
    made(ready / "ARTY.md")
    trusted(ready)
    monkeypatch.setattr(cli.screen, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *_prompt: "y")
    with locked(settings.config_dir() / memory.TRUST_FILE):
        code, shown = started(capsys)
    assert code == 0 and "Couldn't save" in shown


@pytest.mark.parametrize("call, arguments", [("read_file", {"path": "a.txt"}), ("run_command", {"command": "make"})])
def test_questions_offer_only_this_one_time_while_settings_are_unreadable(ready, call, arguments):
    scopes = []

    def ask(question, preview="", scope=""):
        scopes.append(scope)
        return permissions.YES

    with locked(rules_file(ready, "personal")):
        gate, _notes = gate_over(ready, permissions.YES, [])
        gate.ask = ask
        assert gate.check(call, arguments) is None
        assert gate.confirm("A hook asks you to confirm") is None
    assert scopes == [permissions.ASK_EACH_TIME, permissions.ASK_EACH_TIME]


def test_a_one_time_question_is_not_sent_to_api_clients_as_keep_or_put_back():
    assert api_session.kind_of(screen.EACH_TIME_ANSWERS) == api_session.PERMISSION_KIND
    assert api_session.kind_of(screen.KEEP_ANSWERS) == api_session.KEEP_KIND


@pytest.mark.parametrize("bits", SHUT_FOLDERS)
def test_a_place_behind_a_shut_folder_is_locked_and_not_missing(tmp_path, bits):
    made(tmp_path / "shut" / "inside")
    with locked(tmp_path / "shut", bits):
        if bits & 0o100 == 0:
            for check in (own_files.is_file, own_files.is_there):
                with pytest.raises(PermissionError):
                    check(tmp_path / "shut" / "inside")
            assert sandbox.nearest_reachable(tmp_path / "shut" / "inside") == tmp_path / "shut"
    assert not own_files.is_there(tmp_path / "absent") and sandbox.nearest_reachable(tmp_path / "absent") is None
    assert not own_files.is_file(tmp_path / "shut") and own_files.is_there(tmp_path / "shut")
    assert not own_files.is_file(tmp_path / "shut" / "inside" / "below")


@pytest.mark.parametrize("bits", SHUT_FOLDERS)
def test_a_subfolder_that_cannot_be_entered_is_skipped(tmp_path, bits):
    made(tmp_path / "shut" / "AGENTS.md")
    with locked(tmp_path / "shut", bits):
        assert memory.is_skipped_folder(tmp_path, tmp_path / "shut")


def linked_into_a_shut_folder(tmp_path, path, text="{}"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(made(tmp_path / "shut" / path.name, text))
    return tmp_path / "shut"


@pytest.mark.parametrize("bits", [NO_ACCESS, NO_ENTRY])
def test_settings_behind_a_shut_folder_are_not_read_as_empty(tmp_path, bits):
    path = tmp_path / "personal" / "config.json"
    with locked(linked_into_a_shut_folder(tmp_path, path), bits):
        with pytest.raises(settings.SettingsError, match="Can't read"):
            settings.stored_object(path)


def test_saving_a_rule_does_not_replace_settings_it_cannot_see(tmp_path):
    path = tmp_path / "personal" / "settings.json"
    folder = linked_into_a_shut_folder(tmp_path, path, '{"permissions": {"deny": ["bash(rm *)"]}}')
    said = []
    with locked(folder, NO_ENTRY):
        assert not permissions.RuleFile(path, said.append).add_allow("bash(ls)")
    assert path.is_symlink() and "Couldn't save" in said[0]


def test_a_sign_in_file_that_cannot_be_seen_is_not_read_as_empty(tmp_path):
    path = tmp_path / "personal" / sign_ins.SIGN_INS_FILE
    store = sign_ins.Store(path.parent)
    with locked(linked_into_a_shut_folder(tmp_path, path), NO_ENTRY):
        for ask in (lambda: store.get("one"), lambda: store.remove("one"), store.table):
            with pytest.raises(sign_ins.SignInError):
                ask()


def test_server_settings_that_cannot_be_seen_are_not_read_as_empty(tmp_path):
    path = mcp_sign_in.personal_settings_path(tmp_path / "personal")
    with locked(linked_into_a_shut_folder(tmp_path, path), NO_ENTRY):
        with pytest.raises(mcp_sign_in.SignInStopped):
            mcp_sign_in.personal_table(tmp_path / "personal")


def denying_workspace(tmp_path):
    made(tmp_path / "project" / permissions.PROJECT_SETTINGS, '{"permissions": {"deny": ["bash(rm *)"]}}')
    return SimpleNamespace(root=tmp_path / "project")


@pytest.mark.parametrize("reading", ["is_locked", "settings_text"])
def test_deny_rules_that_lock_up_while_being_read_are_kept_or_reported(tmp_path, monkeypatch, reading):
    workspace = denying_workspace(tmp_path)
    path = workspace.root / permissions.PROJECT_SETTINGS
    real = getattr(own_files, reading)

    def locking(asked, *rest):
        if reading == "settings_text":
            asked.chmod(NO_ACCESS)
            return real(asked, *rest)
        answer = real(asked, *rest)
        if asked == path:
            asked.chmod(NO_ACCESS)
        return answer

    monkeypatch.setattr(own_files, reading, locking)
    try:
        rules, _ = permissions.load_rules(tmp_path / "personal", workspace, True)
    finally:
        path.chmod(0o600)
    assert rules.unread or "bash(rm *)" in rules.deny


@pytest.mark.parametrize("bits", [NO_ACCESS, LIST_ONLY, NO_ENTRY])
def test_git_hooks_that_cannot_be_seen_are_protected_with_their_whole_folder(tmp_path, bits):
    made(tmp_path / ".git" / "hooks" / "pre-commit")
    with locked(tmp_path / ".git", bits):
        assert sandbox.protected_places(tmp_path) == [tmp_path / ".git"]


def test_a_place_that_cannot_be_seen_is_protected_by_the_folder_holding_it(tmp_path):
    made(tmp_path / "home" / "shut" / "start.sh")
    with locked(tmp_path / "home" / "shut", NO_ENTRY):
        found = sandbox.places_to_protect([tmp_path / "home" / "shut" / "start.sh"], tmp_path / "project",
                                          tmp_path / "home")
    assert found == [tmp_path / "home" / "shut"]


def test_a_secret_that_cannot_be_seen_is_left_out_of_the_hidden_ones(tmp_path):
    made(tmp_path / "shut" / "key")
    with locked(tmp_path / "shut", NO_ENTRY):
        assert sandbox.hidden_paths(tmp_path, (tmp_path / "shut" / "key",)) == []
