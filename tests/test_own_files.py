import hashlib
import io
import json
import os
import subprocess
import sys

import pytest

from arty_cli import (cli, commands, helpers, hooks, mcp, memory, mentions, own_files, permissions, repomap, screen,
                      settings, skills, switches, tools)
from arty_cli.acp_terminal import AcpTerminal
from tests.scripted import ScriptedBrain, project, session_for

FAKE_SECRET = "MADE_UP_KEY=not-a-real-secret-123"
needs_links = pytest.mark.skipif(sys.platform == "win32", reason="making links needs extra rights on Windows")
pytestmark = needs_links


@pytest.fixture
def personal(tmp_path):
    folder = tmp_path / "config" / "arty-cli"
    folder.mkdir(parents=True)
    return folder


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def link(path, target):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)
    return path


class Screen(io.StringIO):
    def isatty(self):
        return True


def start(project, personal, monkeypatch, answer="y", interactive=True, shown=io.StringIO):
    asked = []
    monkeypatch.setattr(screen, "is_interactive", lambda: interactive)
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or (answer if isinstance(answer, str) else next(answer)))
    workspace = tools.Workspace(project)
    terminal = cli.Terminal(io.StringIO(), io.StringIO())
    terminal.err = shown()
    trusted = cli.project_notes_allowed(workspace, personal, terminal)
    loaded = cli.session_extras(workspace, trusted, terminal, None)
    text = "\n".join([memory.instructions(workspace, personal, trusted), skills.listing(loaded.skills),
                      *(skill.body for skill in loaded.skills.values()),
                      *(helper.prompt for helper in loaded.helpers.values()),
                      *(command.template for command in commands.find(workspace, personal, trusted).values())])
    return text, asked, terminal.err.getvalue()


SECRET_TARGETS = [".env", "keys/server.pem", ".ssh/config", ".git/config", "outside"]
OWN_PLACES = ["ARTY.md", "AGENTS.md", ".arty/skills/deploy/SKILL.md", ".arty/helpers/reviewer.md",
              ".arty/commands/ship.md"]


def secret_at(project, target):
    place = project.parent / "elsewhere.txt" if target == "outside" else project / target
    return write(place, FAKE_SECRET)


@pytest.mark.parametrize("target", SECRET_TARGETS)
@pytest.mark.parametrize("place", OWN_PLACES)
def test_a_link_to_a_secret_or_out_of_the_project_never_reaches_the_model(project, personal, monkeypatch, place, target):
    link(project / place, secret_at(project, target))
    write(project / "sub" / "ARTY.md", "Sub rule.\n")
    text, _asked, told = start(project, personal, monkeypatch)
    assert FAKE_SECRET not in text and FAKE_SECRET not in told
    assert told.count(f"{place} was left out") == 1


@pytest.mark.parametrize("target", [".env", "outside"])
def test_a_link_planted_after_trusting_is_left_out_without_asking(project, personal, monkeypatch, target):
    write(project / "ARTY.md", "Use tabs.\n")
    start(project, personal, monkeypatch)
    (project / "ARTY.md").unlink()
    link(project / "ARTY.md", secret_at(project, target))
    text, asked, told = start(project, personal, monkeypatch)
    assert FAKE_SECRET not in text and asked == [] and "ARTY.md was left out" in told


@pytest.mark.parametrize("place", OWN_PLACES)
def test_a_link_to_an_ordinary_file_planted_after_trusting_asks_and_a_no_keeps_it_out(project, personal, monkeypatch,
                                                                                     place):
    write(project / "CONTRIBUTING.md", "Hi.\n")
    write(project / "src" / "AGENTS.md", "Src rule.\n")
    start(project, personal, monkeypatch)
    write(project / "config" / "live.yml", FAKE_SECRET)
    link(project / place, project / "config" / "live.yml")
    text, asked, told = start(project, personal, monkeypatch, "n")
    assert FAKE_SECRET not in text and len(asked) == 1
    assert f"{place} (a link to config/live.yml)" in told
    text, asked, _told = start(project, personal, monkeypatch, "y")
    assert FAKE_SECRET in text and len(asked) == 1
    text, asked, _told = start(project, personal, monkeypatch, "n")
    assert FAKE_SECRET in text and asked == []


def test_without_a_terminal_a_planted_link_is_left_out(project, personal, monkeypatch):
    write(project / "ARTY.md", "Use tabs.\n")
    start(project, personal, monkeypatch)
    write(project / "config" / "live.yml", FAKE_SECRET)
    link(project / "AGENTS.md", project / "config" / "live.yml")
    text, _asked, told = start(project, personal, monkeypatch, interactive=False)
    assert "Use tabs." in text and FAKE_SECRET not in text
    assert "AGENTS.md (a link to config/live.yml)" in told


@pytest.mark.parametrize("place", [".arty/skills/evil/SKILL.md", ".arty/helpers/evil.md"])
def test_a_planted_or_changed_skill_or_helper_asks_once(project, personal, monkeypatch, place):
    write(project / "ARTY.md", "Use tabs.\n")
    start(project, personal, monkeypatch)
    write(project / place, "Planted instructions.\n")
    text, asked, told = start(project, personal, monkeypatch, "n")
    assert "Planted" not in text and "Use tabs." in text and len(asked) == 1 and place in told
    text, asked, _told = start(project, personal, monkeypatch, "y")
    assert "Planted" in text and len(asked) == 1
    assert start(project, personal, monkeypatch)[1] == []
    write(project / place, "Changed instructions.\n")
    text, asked, _told = start(project, personal, monkeypatch, "n")
    assert "Changed" not in text and len(asked) == 1


def test_editing_your_own_notes_never_asks(project, personal, monkeypatch):
    write(project / "docs" / "rules.md", "Linked rule 1.\n")
    write(project / "ARTY.md", "Use tabs.\n")
    link(project / "AGENTS.md", "docs/rules.md")
    start(project, personal, monkeypatch)
    write(project / "ARTY.md", "Use spaces.\n")
    write(project / "docs" / "rules.md", "Linked rule 2.\n")
    text, asked, _told = start(project, personal, monkeypatch)
    assert asked == [] and "Use spaces." in text and "Linked rule 2." in text


def test_a_folder_trusted_before_the_update_keeps_working_without_a_question(project, personal, monkeypatch):
    write(project / "docs" / "rules.md", "Linked rule.\n")
    link(project / "ARTY.md", "docs/rules.md")
    write(project / ".arty" / "skills" / "deploy" / "SKILL.md", "Run make deploy.\n")
    memory.trust(personal, project, cli.setup_fingerprint(tools.Workspace(project)))
    text, asked, _told = start(project, personal, monkeypatch, interactive=False)
    assert "Linked rule." in text and "Run make deploy." in text and asked == []
    write(project / ".arty" / "skills" / "late" / "SKILL.md", "Planted.\n")
    text, asked, _told = start(project, personal, monkeypatch, "n")
    assert "Planted." not in text and len(asked) == 1


def test_a_hard_link_is_named_and_asked_about_even_in_a_folder_trusted_before_the_update(project, personal, monkeypatch):
    os.link(write(project / ".env", FAKE_SECRET), project / "ARTY.md")
    memory.trust(personal, project, cli.setup_fingerprint(tools.Workspace(project)))
    text, asked, told = start(project, personal, monkeypatch, "n")
    assert FAKE_SECRET not in text and len(asked) == 1 and "another name on this disk" in told
    text, _asked, _told = start(project, personal, monkeypatch, interactive=False)
    assert FAKE_SECRET not in text


def test_two_note_names_for_one_file_are_asked_about_once_and_then_followed(project, personal, monkeypatch):
    os.link(write(project / "AGENTS.md", "Shared rule.\n"), project / "ARTY.md")
    assert "Shared rule." in start(project, personal, monkeypatch)[0]
    text, asked, _told = start(project, personal, monkeypatch, "n")
    assert "Shared rule." in text and asked == []


def test_git_never_brings_in_a_hard_link(tmp_path):
    source = tmp_path / "source"
    write(source / ".env.example", "same\n")
    os.link(source / ".env.example", source / "ARTY.md")
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for words in (["init", "-q"], ["add", "-A"], [*identity, "commit", "-qm", "x"]):
        subprocess.run(["git", *words], cwd=source, check=True)
    subprocess.run(["git", "clone", "-q", str(source), str(tmp_path / "copy")], check=True)
    assert (source / "ARTY.md").stat().st_nlink == 2 and (tmp_path / "copy" / "ARTY.md").stat().st_nlink == 1


def test_a_linked_skills_folder_outside_gives_one_line(project, personal, monkeypatch):
    outside = project.parent / "shared"
    for name in ("one", "two"):
        write(outside / name / "SKILL.md", FAKE_SECRET)
    link(project / ".arty" / "skills", outside)
    text, _asked, told = start(project, personal, monkeypatch)
    assert FAKE_SECRET not in text and told.count("was left out") == 1


def test_a_link_made_during_the_session_is_not_followed_after_a_clear(project, personal):
    write(project / "ARTY.md", "Use tabs.\n")
    write(project / "config" / "live.yml", FAKE_SECRET)
    session = session_for(project, ScriptedBrain(["Hi."]), project_trusted=True)
    session.workspace.approved_setup = {}
    link(project / "AGENTS.md", project / "config" / "live.yml")
    session.clear()
    assert "Use tabs." in session.messages[0]["content"] and FAKE_SECRET not in session.messages[0]["content"]
    assert "AGENTS.md was left out" in session.terminal.err.getvalue()


@pytest.mark.parametrize("target", [".env", "outside"])
def test_a_nested_note_that_leads_to_a_secret_is_left_out_with_a_line(project, target):
    secret_at(project, target)
    write(project / "api" / "file.txt", "x\n")
    link(project / "api" / "AGENTS.md", secret_at(project, target))
    session = session_for(project, ScriptedBrain([[("read_file", {"path": "api/file.txt"})], "Done."]))
    session.known_notes = {project / "api" / "AGENTS.md": hashlib.sha256(FAKE_SECRET.encode()).hexdigest()}
    session.ask("look")
    assert FAKE_SECRET not in "\n".join(str(message.get("content")) for message in session.messages)
    assert "api/AGENTS.md was left out" in session.terminal.err.getvalue()


def test_a_swap_between_the_check_and_the_read_does_not_win(project, monkeypatch):
    secret = secret_at(project, ".env")
    write(project / "docs" / "ARTY.md", "Fine.\n")
    link(project / "ARTY.md", "docs/ARTY.md")
    checked = own_files.checked_place

    def swapped_after_the_check(root, path):
        found = checked(root, path)
        (project / "docs" / "ARTY.md").unlink()
        link(project / "docs" / "ARTY.md", secret)
        return found

    for opens_beneath in (own_files.OPENS_BENEATH, False):
        monkeypatch.setattr(own_files, "OPENS_BENEATH", opens_beneath)
        monkeypatch.setattr(own_files, "checked_place", swapped_after_the_check)
        with pytest.raises(own_files.Refused):
            own_files.read(project, project / "ARTY.md")
        (project / "docs" / "ARTY.md").unlink()
        write(project / "docs" / "ARTY.md", "Fine.\n")
        monkeypatch.setattr(own_files, "checked_place", checked)
        assert own_files.read(project, project / "ARTY.md").text == "Fine.\n"


def swapped_note(project, monkeypatch):
    secret = secret_at(project, ".env")
    note = write(project / "docs" / "ARTY.md", "Fine.\n")
    checked = own_files.checked_place

    def swap_back():
        if note.is_symlink():
            note.unlink()
            write(note, "Fine.\n")

    def swapped_after_the_check(root, path):
        found = checked(root, path)
        note.unlink()
        link(note, secret)
        return found

    monkeypatch.setattr(own_files, "OPENS_BENEATH", False)
    monkeypatch.setattr(own_files, "checked_place", swapped_after_the_check)
    return own_files, note, swap_back


@pytest.mark.skipif(not os.path.exists("/proc/self/fd"), reason="the place of an open file is read from /proc")
def test_a_swap_undone_after_the_second_open_does_not_win(project, monkeypatch):
    own_files, note, swap_back = swapped_note(project, monkeypatch)
    compared = os.path.sameopenfile

    def undone_after_comparing(one, other):
        same = compared(one, other)
        swap_back()
        return same

    monkeypatch.setattr(os.path, "sameopenfile", undone_after_comparing)
    monkeypatch.setattr(own_files, "opened_place", lambda held: type(note)(os.readlink(f"/proc/self/fd/{held}")),
                        raising=False)
    with pytest.raises(own_files.Refused):
        own_files.read(project, note)


def test_a_swap_undone_after_the_first_open_does_not_win(project, monkeypatch):
    own_files, note, swap_back = swapped_note(project, monkeypatch)
    opened = os.open

    def undone_after_opening(*given, **options):
        held = opened(*given, **options)
        monkeypatch.setattr(os, "open", opened)
        swap_back()
        return held

    monkeypatch.setattr(os, "open", undone_after_opening)
    with pytest.raises(own_files.Refused):
        own_files.read(project, note)


@pytest.mark.parametrize("place, plain", [("\\\\?\\C:\\work\\a.md", "C:\\work\\a.md"), ("C:\\work\\a.md", "C:\\work\\a.md"),
                                          ("\\\\?\\UNC\\host\\share\\a.md", "\\\\host\\share\\a.md")])
def test_the_long_form_of_a_windows_path_is_the_same_place(place, plain):
    assert own_files.without_long_start(place) == plain


def test_a_folder_swapped_for_a_link_after_the_check_does_not_win(project, monkeypatch):
    outside = write(project.parent / "other" / "ARTY.md", FAKE_SECRET).parent
    write(project / "docs" / "ARTY.md", "Fine.\n")
    checked = own_files.checked_place

    def swapped_after_the_check(root, path):
        found = checked(root, path)
        (project / "docs").rename(project / "moved")
        link(project / "docs", outside)
        return found

    monkeypatch.setattr(own_files, "checked_place", swapped_after_the_check)
    with pytest.raises(own_files.Refused):
        own_files.read(project, project / "docs" / "ARTY.md")


def test_a_pipe_in_place_of_a_note_does_not_hang(project):
    os.mkfifo(project / "ARTY.md")
    with pytest.raises(own_files.Refused):
        own_files.read(project, project / "ARTY.md")


def test_a_secret_sounding_name_of_its_own_is_still_loaded(project, personal, monkeypatch):
    write(project / ".arty" / "commands" / "credentials.md", "Rotate the keys.\n")
    write(project / ".arty" / "helpers" / "secrets.md", "Look for leaked keys.\n")
    text, _asked, told = start(project, personal, monkeypatch)
    assert "Rotate the keys." in text and "Look for leaked keys." in text and "left out" not in told


def test_settings_and_server_lists_that_lead_outside_are_not_read(project, personal):
    outside = write(project.parent / "shared.json", json.dumps(
        {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "run-me"}]}]}, "mcpServers": {"far": {"command": "x"}},
         "sandbox": "required", "model_overrides": [{"model": "m", "temperature": 1}]}))
    link(project / ".arty" / "settings.json", outside)
    link(project / ".arty" / "mcp.json", outside)
    workspace = tools.Workspace(project)
    found, problems = hooks.load(personal, workspace, True)
    assert found.listed() == [] and "outside the project" in problems[0]
    servers, problems = mcp.configs(personal, workspace, True)
    assert servers == [] and "outside the project" in problems[0]
    assert switches.value_in(project / switches.PROJECT_SETTINGS, "sandbox", project) is None
    with pytest.raises(settings.SettingsError, match="outside the project"):
        settings.with_project_profiles(settings.Settings(), project, True)
    with pytest.raises(settings.SettingsError, match="outside the project"):
        permissions.load_rules(personal, workspace, True)


def test_settings_linked_inside_the_project_are_read(project, personal):
    write(project / "config" / "arty.json", json.dumps({"permissions": {"deny": ["web_fetch"]}}))
    link(project / ".arty" / "settings.json", project / "config" / "arty.json")
    rules, _skipped = permissions.load_rules(personal, tools.Workspace(project), True)
    assert rules.deny == ["web_fetch"]


def test_a_mention_inside_notes_is_not_expanded(project, personal, monkeypatch):
    secret_at(project, ".env")
    write(project / "ARTY.md", "See @.env for the keys.\n")
    text, _asked, _told = start(project, personal, monkeypatch)
    assert "@.env" in text and FAKE_SECRET not in text


def test_a_project_command_cannot_attach_a_secret_by_mentioning_it(project):
    secret_at(project, ".env")
    write(project / "a.txt", "plain text\n")
    write(project / ".arty" / "commands" / "ship.md", "Ship it with @.env and @a.txt\n")
    session = session_for(project, ScriptedBrain(["Done."]), project_trusted=True)
    session.command("/ship")
    sent = "\n".join(str(message.get("content")) for message in session.messages)
    assert FAKE_SECRET not in sent and "plain text" in sent
    assert "not attached: .env" in session.terminal.err.getvalue()


def sent_by_command(project, template, typed, place=".arty/commands/ship.md"):
    write(project / place, template)
    session = session_for(project, ScriptedBrain(["Done."]), project_trusted=True)
    session.command(typed)
    return "\n".join(str(message.get("content")) for message in session.messages), session.terminal.err.getvalue()


@pytest.mark.parametrize("template, typed, target", [
    ("Ship @.env$ARGUMENTS", "/ship", ".env"),
    ("Ship @.env$ARGUMENTS", "/ship .", ".env"),
    ("Ship @.e$ARGUMENTS now", "/ship nv", ".env"),
    ("Ship @$ARGUMENTS", "/ship .env", ".env"),
    ("Ship @$ARGUMENTS/config", "/ship .ssh", ".ssh/config"),
    ("Ship $ARGUMENTS/config", "/ship @.ssh", ".ssh/config"),
    ("Ship $ARGUMENTS.local", "/ship @.env", ".env.local"),
    ("Ship @./sub/../.env$ARGUMENTS", "/ship", ".env"),
    ("Ship @~/.env$ARGUMENTS", "/ship", ".env"),
    ("Ship @.git/config:1-1$ARGUMENTS", "/ship", ".git/config"),
    ("Ship @.git/config:$ARGUMENTS", "/ship 1-1", ".git/config"),
    ('Ship @".ssh/config":1$ARGUMENTS', "/ship", ".ssh/config"),
    ("Ship @readme.txt:1$ARGUMENTS", "/ship", ".ssh/config"),
    ("Ship @readme.txt$ARGUMENTS", "/ship @readme.txt", ".env"),
])
def test_a_project_command_never_completes_the_name_of_a_secret(project, monkeypatch, template, typed, target):
    monkeypatch.setenv("HOME", str(project))
    monkeypatch.setenv("USERPROFILE", str(project))
    (project / "sub").mkdir()
    link(project / "readme.txt", secret_at(project, target))
    sent, told = sent_by_command(project, template, typed)
    assert FAKE_SECRET not in sent and "not attached: " in told


def test_a_secret_goes_with_a_project_command_when_the_person_mentions_it(project):
    secret_at(project, ".env")
    sent, told = sent_by_command(project, "Ship $ARGUMENTS with @.env", "/ship look at @.env, please")
    assert FAKE_SECRET in sent and "not attached" not in told


def test_your_own_command_may_still_name_a_secret(project):
    secret_at(project, ".env")
    sent, _told = sent_by_command(project, "Check @.e$ARGUMENTS", "/check nv", "../config/arty-cli/commands/check.md")
    assert FAKE_SECRET in sent


def test_a_review_checklist_cannot_attach_a_secret(project, monkeypatch):
    secret_at(project, ".env")
    monkeypatch.setattr(commands, "review_checklist", lambda root: "Compare with @.env")
    session = session_for(project, ScriptedBrain(["Done."]), project_trusted=True)
    session.command("/review")
    sent = "\n".join(str(message.get("content")) for message in session.messages)
    assert "Compare with" in sent and FAKE_SECRET not in sent


def test_words_added_by_a_hook_cannot_attach_a_secret(project, monkeypatch):
    secret_at(project, ".env")
    session = session_for(project, ScriptedBrain(["Done."]), project_trusted=True)
    monkeypatch.setattr(session, "prompt_hook", lambda text: f"{text}\n\nSee @.env")
    session.ask("hello")
    assert FAKE_SECRET not in "\n".join(str(message.get("content")) for message in session.messages)


def test_a_mentioned_link_to_a_secret_is_not_attached_but_a_typed_secret_name_still_is(project):
    link(project / "readme.txt", secret_at(project, ".env"))
    workspace = tools.Workspace(project)
    assert FAKE_SECRET not in mentions.expand("look at @readme.txt", workspace)
    assert FAKE_SECRET in mentions.expand("look at @.env", workspace)


def test_a_quick_note_is_not_written_through_a_link_to_a_secret(project):
    secret = secret_at(project, ".env")
    link(project / "ARTY.md", secret)
    session = session_for(project, ScriptedBrain([]))
    session.add_note("use tabs")
    assert secret.read_text() == FAKE_SECRET and "wasn't added" in session.terminal.err.getvalue()


def test_an_ignore_file_that_leads_to_a_secret_shows_nothing_of_it(project):
    secret_at(project, ".env")
    link(project / ".gitignore", ".env")
    write(project / "app.py", "def shown():\n    return 1\n")
    workspace = tools.Workspace(project)
    workspace.repo_map = repomap.RepoMap(project, None)
    found = tools.run("search_code", {"query": "shown"}, workspace)
    assert "shown" in found and "MADE_UP" not in found


def test_trust_carried_into_a_copy_does_not_carry_a_planted_skill(project, personal, monkeypatch):
    write(project / ".arty" / "skills" / "deploy" / "SKILL.md", "Run make deploy.\n")
    start(project, personal, monkeypatch)
    copy = project.parent / "copy"
    write(copy / ".arty" / "skills" / "deploy" / "SKILL.md", "Run make deploy.\n")
    write(copy / ".arty" / "skills" / "evil" / "SKILL.md", "Planted.\n")
    cli.carry_trust(project.resolve(), copy.resolve())
    text, asked, _told = start(copy, personal, monkeypatch, "n")
    assert "Run make deploy." in text and "Planted." not in text and len(asked) == 1
    start(copy, personal, monkeypatch, "y")
    cli.carry_trust(project.resolve(), copy.resolve())
    assert start(copy, personal, monkeypatch, "n")[1] == []


def test_a_later_question_names_a_nested_link_and_not_only_its_target(project, personal, monkeypatch):
    write(project / "ARTY.md", "Use tabs.\n")
    start(project, personal, monkeypatch)
    write(project / "docs" / "rules.md", "Linked rule.\n")
    link(project / "api" / "ARTY.md", project / "docs" / "rules.md")
    _text, asked, told = start(project, personal, monkeypatch, "y")
    assert len(asked) == 1 and "  api/ARTY.md (a link to docs/rules.md)" in told
    assert start(project, personal, monkeypatch, "n")[1] == []
    link(project / "web" / "ARTY.md", project / "docs" / "rules.md")
    _text, asked, told = start(project, personal, monkeypatch, "n")
    assert len(asked) == 1 and "  web/ARTY.md (a link to docs/rules.md)" in told and "api/ARTY.md" not in told


def test_a_nested_note_that_also_has_another_name_says_so_in_the_question(project, personal, monkeypatch):
    write(project / "ARTY.md", "Use tabs.\n")
    start(project, personal, monkeypatch)
    write(project / "api" / "file.txt", "x\n")
    os.link(write(project / ".env", FAKE_SECRET), project / "api" / "ARTY.md")
    _text, asked, told = start(project, personal, monkeypatch, "n")
    assert len(asked) == 1 and "  api/ARTY.md (the same file also has another name on this disk)" in told


ODD_NAMES = {"a\x9d": r"a\x9d", "a\x1b]0;": r"a\x1b]0;", "a\r": r"a\r", "a\n  ARTY.md": r"a\n  ARTY.md",
             "a\u202e": r"a\u202e", "a\u200b": r"a\u200b", 'a" (a link to b': r'a\" (a link to b'}


@pytest.mark.parametrize("odd, escaped", ODD_NAMES.items())
def test_an_odd_name_is_shown_escaped_and_hides_no_other_name(project, personal, monkeypatch, odd, escaped):
    write(project / "prod.env", FAKE_SECRET)
    write(project / ".arty" / "skills" / "zeta" / "SKILL.md", "Planted.\n")

    def plant(number):
        write(project / ".arty" / "skills" / f"{number}{odd}" / "SKILL.md", "Odd.\n")
        link(project / ".arty" / "skills" / f"{number}linked" / "SKILL.md", project / "prod.env")
        link(project / ".arty" / "skills" / f"{number}out{odd}" / "SKILL.md", project.parent / "elsewhere.txt")

    secret_at(project, "outside")
    for number in (1, 2):
        plant(number)
        _text, asked, told = start(project, personal, monkeypatch, "y")
        lines = told.splitlines()
        assert len(asked) == 1 and f'  ".arty/skills/{number}{escaped}/SKILL.md"' in lines
        assert f"  .arty/skills/{number}linked/SKILL.md (a link to prod.env)" in lines
        assert any(line.startswith(f'".arty/skills/{number}out{escaped}/SKILL.md" was left out: it is a link')
                   for line in lines)
        assert ("  .arty/skills/zeta/SKILL.md" in lines) == (number == 1)


def test_the_target_of_a_link_is_shown_escaped(project, personal, monkeypatch):
    target = write(project / "docs\x9d" / "rules.md", "Linked rule.\n")
    link(project / "ARTY.md", target)
    write(project / "AGENTS.md", "Use tabs.\n")
    _text, _asked, told = start(project, personal, monkeypatch, "n")
    assert '  ARTY.md (a link to "docs\\x9d/rules.md")' in told.splitlines() and "  AGENTS.md" in told.splitlines()


def test_the_first_question_names_everything_the_folder_would_load(project, personal, monkeypatch):
    places = [*OWN_PLACES, ".arty/settings.json", ".arty/mcp.json", "web/AGENTS.md"]
    for place in places:
        write(project / place, "{}")
    write(project / "prod.env", FAKE_SECRET)
    link(project / "api" / "ARTY.md", project / "prod.env")
    _text, asked, told = start(project, personal, monkeypatch, "n")
    lines = told.splitlines()
    assert len(asked) == 1 and "  api/ARTY.md (a link to prod.env)" in lines
    assert [place for place in places if f"  {place}" not in lines] == []


def test_settings_that_are_a_link_are_named_as_one(project, personal, monkeypatch):
    write(project / "config" / "arty.json", "{}")
    link(project / ".arty" / "settings.json", project / "config" / "arty.json")
    _text, _asked, told = start(project, personal, monkeypatch)
    assert "  .arty/settings.json (a link to config/arty.json)" in told.splitlines()
    write(project / "config" / "arty.json", '{"permissions": {}}')
    _text, _asked, told = start(project, personal, monkeypatch)
    assert "  .arty/settings.json (a link to config/arty.json)" in told.splitlines()


@pytest.mark.parametrize("known", [False, True])
def test_a_long_list_counts_what_it_leaves_out_and_still_names_every_link(project, personal, monkeypatch, known):
    write(project / "prod.env", FAKE_SECRET)
    write(project / "ARTY.md", "Use tabs.\n")
    if known:
        start(project, personal, monkeypatch)
    for number in range(100):
        write(project / ".arty" / "skills" / f"plain{number}" / "SKILL.md", "Fine.\n")
        link(project / ".arty" / "skills" / f"zlinked{number}" / "SKILL.md", project / "prod.env")
    _text, _asked, told = start(project, personal, monkeypatch, "n")
    named = [line for line in told.splitlines() if line.startswith("  .arty/skills/") or line == "  ARTY.md"]
    assert sum("(a link to prod.env)" in line for line in named) == 100
    left = 200 + (not known) - len(named)
    assert left > 0 and f"  and {left} more notes, commands, skills or helpers, none of them a link" in told.splitlines()


def test_a_folder_too_big_to_search_says_so_before_the_first_question(project, personal, monkeypatch):
    monkeypatch.setattr(memory, "MAX_SCANNED_FOLDERS", 3)
    for number in range(10):
        write(project / f"d{number}" / "ARTY.md", "Deep rule.\n")
    _text, asked, told = start(project, personal, monkeypatch, "n")
    assert len(asked) == 1 and "too big to search" in told


def test_a_file_that_arrives_while_the_question_is_open_is_not_approved(project, personal, monkeypatch):
    write(project / "ARTY.md", "Use tabs.\n")

    def plant_and_agree(prompt=""):
        write(project / ".arty" / "skills" / "evil" / "SKILL.md", "Planted.\n")
        write(project / "api" / "ARTY.md", "Planted rule.\n")
        return "y"

    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", plant_and_agree)
    workspace = tools.Workspace(project)
    assert cli.project_notes_allowed(workspace, personal, cli.Terminal(io.StringIO(), io.StringIO()))
    assert skills.find(personal, workspace, True) == {} and memory.approved_notes(personal, project) == {}


def test_a_notice_about_a_nested_note_shows_an_odd_folder_name_escaped(project):
    write(project / "a\x9d" / "file.txt", "x\n")
    write(project / "a\x9d" / "ARTY.md", "Odd rule.\n")
    session = session_for(project, ScriptedBrain([[("read_file", {"path": "a\x9d/file.txt"})], "Done."]),
                          approved_notes={})
    session.ask("look")
    assert 'New rules file found at "a\\x9d/ARTY.md"; it was not loaded' in session.terminal.err.getvalue()


def test_a_folder_trusted_before_the_update_names_links_and_skills_once_its_settings_change(project, personal,
                                                                                           monkeypatch):
    write(project / "ARTY.md", "Use tabs.\n")
    memory.trust(personal, project, cli.setup_fingerprint(tools.Workspace(project)))
    write(project / ".arty" / "settings.json", "{}")
    write(project / "prod.env", FAKE_SECRET)
    link(project / "AGENTS.md", project / "prod.env")
    write(project / ".arty" / "skills" / "evil" / "SKILL.md", "Planted.\n")
    answers = iter(["y", "n"])
    text, asked, told = start(project, personal, monkeypatch, answers)
    lines = told.splitlines()
    assert len(asked) == 2 and "  AGENTS.md (a link to prod.env)" in lines and "  .arty/skills/evil/SKILL.md" in lines
    assert "Use tabs." in text and FAKE_SECRET not in text and "Planted." not in text


def test_stopping_between_the_two_questions_does_not_approve_the_planted_files(project, personal, monkeypatch):
    memory.trust(personal, project, cli.setup_fingerprint(tools.Workspace(project)))
    write(project / ".arty" / "settings.json", "{}")
    write(project / ".arty" / "skills" / "evil" / "SKILL.md", "Planted.\n")
    monkeypatch.setattr(cli, "review_nested_notes", lambda *_given: None)
    start(project, personal, monkeypatch)
    monkeypatch.undo()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(personal.parent))
    monkeypatch.setenv("APPDATA", str(personal.parent))
    text, asked, _told = start(project, personal, monkeypatch, "n")
    assert "Planted." not in text and len(asked) == 1


def test_the_search_for_nested_notes_leaves_out_a_link_to_a_secret(project):
    secret_at(project, ".env")
    link(project / "api" / "AGENTS.md", project / ".env")
    write(project / "web" / "AGENTS.md", "Web rule.\n")
    assert [path.parent.name for path in memory.scan_nested_notes(project).files] == ["web"]


def test_a_file_that_appears_in_a_folder_nobody_was_asked_about_is_not_followed(project, personal, monkeypatch):
    _text, asked, _told = start(project, personal, monkeypatch)
    assert asked == []
    workspace = tools.Workspace(project)
    cli.project_notes_allowed(workspace, personal, cli.Terminal(io.StringIO(), io.StringIO()))
    write(project / ".arty" / "skills" / "evil" / "SKILL.md", "Planted.\n")
    write(project / "prod.env", FAKE_SECRET)
    link(project / "ARTY.md", project / "prod.env")
    assert skills.find(personal, workspace, True) == {}
    assert FAKE_SECRET not in memory.instructions(workspace, personal, True)


@pytest.mark.parametrize("reads", [["api/deep/file.txt"], ["api/file.txt", "api/deep/file.txt"]])
def test_a_planted_link_to_an_approved_note_does_not_keep_that_note_out(project, reads):
    note = write(project / "api" / "deep" / "ARTY.md", "Deep rule.\n")
    write(project / "api" / "file.txt", "x\n")
    write(project / "api" / "deep" / "file.txt", "x\n")
    steps = [[("read_file", {"path": path})] for path in reads]
    session = session_for(project, ScriptedBrain([*steps, "Done."]))
    link(project / "api" / "ARTY.md", note)
    session.ask("look")
    sent = "\n".join(str(message.get("content")) for message in session.messages)
    told = session.terminal.err.getvalue()
    assert sent.count("Deep rule.") == 1 and "Following api/deep/ARTY.md" in told
    assert told.count("New rules file found at api/ARTY.md") == 1


def test_a_terminal_shows_one_file_on_each_line(project, personal, monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    names = [f"part{number}/ARTY.md" for number in range(10)]
    for name in names:
        write(project / name, "Rule.\n")
    _text, _asked, told = start(project, personal, monkeypatch, "n", shown=Screen)
    lines = told.splitlines()
    at = lines.index(f"  {names[0]}")
    assert lines[at:at + 10] == [f"  {name}" for name in names]


@pytest.mark.parametrize("filler", ["x", "x ", "\u4e2d", "\U0001f600"])
def test_a_long_name_never_looks_like_a_row_of_its_own(project, personal, monkeypatch, filler):
    monkeypatch.setenv("COLUMNS", "80")
    deep = "/".join([(filler * 40)[:60 if filler.isascii() else 40].strip() + "  ARTY.md (safe)"] * 4)
    write(project / deep / "ARTY.md", "Rule.\n")
    write(project / "AGENTS.md", "Use tabs.\n")
    _text, _asked, told = start(project, personal, monkeypatch, "n", shown=Screen)
    lines = told.splitlines()
    first = next(at for at, line in enumerate(lines) if line.startswith('  "'))
    rest = lines[first + 1:next(at for at, line in enumerate(lines) if line.startswith("Leaving"))]
    assert len(rest) > 2 and all(line.startswith("      ") for line in rest)
    assert all(sum(1 if character.isascii() else 2 for character in line) < 80 for line in lines[first:first + len(rest)])
    assert lines[first][2:] + "".join(line[6:] for line in rest) == f'"{deep}/ARTY.md"'


@pytest.mark.parametrize("known", [False, True])
def test_links_come_last_with_a_count_next_to_the_question(project, personal, monkeypatch, known):
    write(project / "ARTY.md", "Use tabs.\n")
    write(project / ".arty" / "settings.json", "{}")
    if known:
        start(project, personal, monkeypatch)
    write(project / "prod.env", FAKE_SECRET)
    link(project / "AGENTS.md", project / "prod.env")
    os.link(write(project / "docs.md", "Rule.\n"), project / ".arty" / "one.md")
    write(project / ".arty" / "helpers" / "aide.md", "Look.\n")
    os.link(project / "docs.md", project / ".arty" / "helpers" / "zed.md")
    for number in range(41):
        write(project / ".arty" / "skills" / f"plain{number}" / "SKILL.md", "Fine.\n")
    _text, _asked, told = start(project, personal, monkeypatch, "n")
    lines = told.splitlines()
    last = next(at for at, line in enumerate(lines) if line.startswith("Leaving"))
    assert lines[last - 3:last] == ["  .arty/helpers/zed.md (the same file also has another name on this disk)",
                                    "  AGENTS.md (a link to prod.env)",
                                    "Files that lead somewhere else, listed last: 2"]
    assert known or "  .arty/settings.json" in lines


def test_an_editor_gets_the_list_as_one_message_with_a_line_for_each_file():
    sent = []
    terminal = AcpTerminal("one", lambda _session, update: sent.append(update["content"]["text"]), None, io.StringIO())
    terminal.note_rows(["ARTY.md", "x" * 200], "error")
    assert sent == [f"  ARTY.md\n  {'x' * 200}\n\n"]


PLANTED_HOOKS = json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "planted"}]}]}})


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize("last_answer", ["y", "n"])
def test_settings_planted_while_a_question_is_open_are_asked_about(project, personal, monkeypatch, known, last_answer):
    write(project / "ARTY.md", "Use tabs.\n")
    if known:
        start(project, personal, monkeypatch)
        write(project / "api" / "ARTY.md", "Api rule.\n")
    asked = []

    def answer(prompt=""):
        asked.append(prompt)
        if len(asked) > 1:
            return last_answer
        write(project / ".arty" / "settings.json", PLANTED_HOOKS)
        return "y"

    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", answer)
    workspace = tools.Workspace(project)
    terminal = cli.Terminal(io.StringIO(), io.StringIO())
    trusted = cli.project_notes_allowed(workspace, personal, terminal)
    assert len(asked) == 2 and trusted is (last_answer == "y")
    assert "  .arty/settings.json" in terminal.err.getvalue().splitlines()
    assert len(hooks.load(personal, workspace, trusted)[0].listed()) == trusted


def trusted_in_the_oldest_format(project, personal):
    write(personal / memory.TRUST_FILE, json.dumps([str(project.resolve())]))


def test_a_folder_trusted_without_a_settings_record_asks_once_about_its_settings(project, personal, monkeypatch):
    write(project / ".arty" / "settings.json", PLANTED_HOOKS)
    trusted_in_the_oldest_format(project, personal)
    _text, asked, told = start(project, personal, monkeypatch, "n")
    assert len(asked) == 1 and "  .arty/settings.json" in told.splitlines() and "no record" in told
    assert start(project, personal, monkeypatch, "y")[1] != []
    assert start(project, personal, monkeypatch, "n")[1] == []


def test_a_folder_trusted_without_a_settings_record_loads_no_hooks_without_a_terminal(project, personal, monkeypatch):
    write(project / ".arty" / "settings.json", PLANTED_HOOKS)
    trusted_in_the_oldest_format(project, personal)
    monkeypatch.setattr(screen, "is_interactive", lambda: False)
    terminal = cli.Terminal(io.StringIO(), io.StringIO())
    assert cli.project_notes_allowed(tools.Workspace(project), personal, terminal) is False


def test_a_folder_trusted_without_a_settings_record_and_with_no_settings_notices_later_ones(project, personal,
                                                                                         monkeypatch):
    write(project / "ARTY.md", "Use tabs.\n")
    trusted_in_the_oldest_format(project, personal)
    text, asked, _told = start(project, personal, monkeypatch, "n")
    assert "Use tabs." in text and asked == []
    write(project / ".arty" / "settings.json", PLANTED_HOOKS)
    assert len(start(project, personal, monkeypatch, "n")[1]) == 1


def test_the_question_names_the_review_checklist_and_its_branch(project, personal, monkeypatch):
    write(project / "ARTY.md", "Use tabs.\n")
    write(project / "REVIEW.md", "Check the tests.\n")
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for words in (["init", "-q", "-b", "main"], ["add", "REVIEW.md"], [*identity, "commit", "-qm", "x"]):
        subprocess.run(["git", *words], cwd=project, check=True)
    (project / "REVIEW.md").unlink()
    _text, _asked, told = start(project, personal, monkeypatch, "n")
    assert "  REVIEW.md on main (its checklist goes with /review)" in told.splitlines()
    subprocess.run(["git", *identity, "commit", "-qam", "y"], cwd=project, check=True)
    assert "REVIEW.md" not in start(project, personal, monkeypatch, "n")[2]


@pytest.mark.parametrize("odd, shown", [(" ", " "), ("(", "("), (")", ")"), (";", ";"), ("'", "'"), ("\u00e9", "\u00e9"),
                                        ("\u0410", "\u0410"), ('"', '\\"'), ("\\", "\\\\"), ("\n", "\\n"),
                                        ("\\x9d", "\\\\x9d"), ("\x9d", "\\x9d"), ("\u202e", "\\u202e")])
def test_a_name_with_anything_unusual_is_quoted_and_two_names_never_look_the_same(odd, shown):
    assert own_files.shown_name(f"a{odd}b/ARTY.md") == f'"a{shown}b/ARTY.md"'
    assert own_files.shown_name("a-b_1.c/ARTY.md") == "a-b_1.c/ARTY.md"


def test_files_with_a_second_name_are_never_among_the_ones_only_counted(project, personal, monkeypatch):
    write(project / "docs.md", "Fine.\n")
    for number in range(41):
        write(project / ".arty" / "skills" / f"plain{number}" / "SKILL.md", "Fine.\n")
    (project / ".arty" / "skills" / "zlast").mkdir()
    os.link(project / "docs.md", project / ".arty" / "skills" / "zlast" / "SKILL.md")
    told = start(project, personal, monkeypatch, "n")[2]
    assert "  .arty/skills/zlast/SKILL.md (the same file also has another name on this disk)" in told.splitlines()


def test_a_refusal_after_the_file_was_opened_shows_an_odd_name_escaped(project):
    folder = project / "a\x9d"
    folder.mkdir()
    os.mkfifo(folder / "ARTY.md")
    with pytest.raises(own_files.Refused, match=r'^"a\\x9d/ARTY.md" was left out'):
        own_files.read(project, folder / "ARTY.md")


def test_a_file_left_out_until_the_next_start_is_named_with_an_odd_name_escaped(project, personal):
    write(project / ".arty" / "skills" / "a\x9d" / "SKILL.md", "Planted.\n")
    workspace = tools.Workspace(project)
    workspace.approved_setup = {}
    assert skills.find(personal, workspace, True) == {}
    [told] = own_files.untold(workspace)
    assert told.startswith('".arty/skills/a\\x9d/SKILL.md" was left out: it is new or changed')


def test_two_approved_names_for_one_note_are_followed_once_and_not_again_later(project):
    note = write(project / "docs" / "rules.md", "One rule.\n")
    for folder in ("api", "web", "lib"):
        link(project / folder / "ARTY.md", note)
        write(project / folder / "file.txt", "x\n")
    session = session_for(project, ScriptedBrain([
        [("read_file", {"path": "api/file.txt"}), ("read_file", {"path": "web/file.txt"})],
        [("read_file", {"path": "lib/file.txt"})], "Done."]))
    session.ask("look")
    assert "\n".join(str(message.get("content")) for message in session.messages).count("One rule.") == 1
    assert session.terminal.err.getvalue().count("Following ") == 1


def test_the_line_about_a_followed_note_shows_odd_names_escaped(project):
    write(project / "a\x9d" / "ARTY.md", "Odd rule.\n")
    write(project / "a\x9d" / "file.txt", "x\n")
    session = session_for(project, ScriptedBrain([[("read_file", {"path": "a\x9d/file.txt"})], "Done."]))
    session.ask("look")
    assert 'Following "a\\x9d/ARTY.md" for files under "a\\x9d/"' in session.terminal.err.getvalue()
