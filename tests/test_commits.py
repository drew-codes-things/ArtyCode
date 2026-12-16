import subprocess

import pytest

from arty_cli import commits, settings
from tests.scripted import ScriptedBrain, project, session_for

assert project

OWN_NAME = "Test Person"
OWN_EMAIL = "person@example.com"


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    configuration = tmp_path / "gitconfig"
    configuration.write_text(f"[user]\n\tname = {OWN_NAME}\n\temail = {OWN_EMAIL}\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(configuration))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    return configuration


def git(folder, *words):
    return subprocess.run(["git", "-C", str(folder), *words], check=True, capture_output=True, text=True).stdout


def repository(folder):
    git(folder, "init", "-q")
    (folder / "app.py").write_text("x = 1\n")
    (folder / "other.py").write_text("y = 1\n")
    git(folder, "add", ".")
    git(folder, "commit", "-q", "-m", "first")
    return folder


def edit_app(text="x = 2\n"):
    return [[("read_file", {"path": "app.py"})],
            [("edit_file", {"path": "app.py", "old_text": "x = 1", "new_text": text.strip()})], "done"]


def ask_once(folder, steps, enabled=True):
    session = session_for(folder, ScriptedBrain(steps))
    session.workspace.git_commits = enabled
    session.ask("change it")
    return session


def log_of(folder):
    return git(folder, "log", "--format=%an|%ae|%s%n%b").strip().splitlines()


def test_it_is_off_by_default():
    assert settings.is_enabled(settings.Settings(), "git_commits") is False
    assert settings.is_enabled(settings.Settings(git_commits="on"), "git_commits") is True
    assert settings.is_enabled(settings.Settings(git_commits="off"), "git_commits") is False
    with pytest.raises(settings.SettingsError):
        settings.is_enabled(settings.Settings(git_commits="sometimes"), "git_commits")


def test_nothing_is_committed_while_it_is_off(project):
    repository(project)
    ask_once(project, edit_app(), enabled=False)
    assert git(project, "log", "--oneline").count("\n") == 1
    assert "app.py" in git(project, "status", "--porcelain")


def test_a_file_changing_turn_commits_only_the_changed_file_under_the_users_name(project):
    repository(project)
    (project / "other.py").write_text("y = 2\n")
    ask_once(project, edit_app())
    assert log_of(project)[0] == f"{OWN_NAME}|{OWN_EMAIL}|Update app.py"
    assert git(project, "show", "--stat", "--format=", "HEAD").split()[0] == "app.py"
    assert git(project, "status", "--porcelain").strip() == "M other.py"


def test_the_message_has_no_attribution_and_nothing_is_pushed(project):
    repository(project)
    ask_once(project, edit_app())
    message = git(project, "log", "-1", "--format=%B")
    assert message.strip() == "Update app.py"
    assert git(project, "remote").strip() == ""


def test_staged_work_of_the_user_stays_staged(project):
    repository(project)
    (project / "other.py").write_text("y = 2\n")
    git(project, "add", "other.py")
    ask_once(project, edit_app())
    assert git(project, "status", "--porcelain").strip() == "M  other.py"


def test_a_file_the_user_had_changed_is_left_out_and_said_so(project):
    repository(project)
    (project / "app.py").write_text("x = 1\n# mine\n")
    session = ask_once(project, [[("read_file", {"path": "app.py"})],
                                 [("edit_file", {"path": "app.py", "old_text": "x = 1", "new_text": "x = 3"})], "done"])
    assert git(project, "log", "--oneline").count("\n") == 1
    assert "Left out of the commit" in session.terminal.err.getvalue()


@pytest.mark.parametrize("marker", ["MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge"])
def test_nothing_is_committed_during_a_merge_or_rebase(project, marker):
    repository(project)
    head = git(project, "rev-parse", "HEAD").strip()
    target = project / ".git" / marker
    target.mkdir() if marker == "rebase-merge" else target.write_text(head + "\n")
    session = ask_once(project, edit_app())
    assert git(project, "log", "--oneline", "-1").count("\n") == 1
    assert "in progress" in session.terminal.err.getvalue()


def test_no_identity_means_no_commit(project, isolated_git, monkeypatch):
    repository(project)
    isolated_git.write_text("")
    session = ask_once(project, edit_app())
    assert git(project, "log", "--oneline").count("\n") == 1
    assert "no user.name" in session.terminal.err.getvalue()


def test_a_folder_that_is_not_a_repository_is_left_alone(project):
    (project / "app.py").write_text("x = 1\n")
    session = ask_once(project, edit_app())
    assert (project / "app.py").read_text() == "x = 2\n"
    assert "commit" not in session.terminal.err.getvalue().lower()


def test_ignored_files_are_not_committed(project):
    repository(project)
    (project / ".gitignore").write_text("secret.txt\n")
    git(project, "add", ".gitignore")
    git(project, "commit", "-q", "-m", "ignore")
    session = ask_once(project, [[("write_file", {"path": "secret.txt", "content": "k\n"})], "done"])
    assert git(project, "log", "--format=%s", "-1").strip() == "ignore"
    assert "did not go through" not in session.terminal.err.getvalue()


def test_a_new_file_is_committed(project):
    repository(project)
    ask_once(project, [[("write_file", {"path": "new.py", "content": "z = 1\n"})], "done"])
    assert git(project, "log", "--format=%s", "-1").strip() == "Update new.py"


def test_a_turn_that_changes_nothing_makes_no_commit(project):
    repository(project)
    ask_once(project, [[("read_file", {"path": "app.py"})], "done"])
    assert git(project, "log", "--oneline").count("\n") == 1


def test_the_message_names_a_few_files_and_counts_the_rest():
    assert commits.commit_message(["a/one.py", "two.py"]) == "Update one.py, two.py"
    assert commits.commit_message(["a", "b", "c", "d", "e"]) == "Update a, b and 3 more files"


def test_a_projects_own_hooks_do_not_run_when_committing(project):
    repository(project)
    hook = project / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {project}/hook-ran\nexit 1\n")
    hook.chmod(0o755)
    ask_once(project, edit_app())
    assert not (project / "hook-ran").exists()
    assert log_of(project)[0].endswith("Update app.py")


def test_the_command_switches_it_and_remembers(project):
    session = session_for(project, ScriptedBrain([]))
    session.command("/commits on")
    assert session.workspace.git_commits is True
    assert settings.load().git_commits == "on"
    session.command("/commits off")
    assert session.workspace.git_commits is False
    assert settings.load().git_commits == "off"


def test_the_command_without_words_says_the_state_and_a_bad_word_is_refused(project):
    session = session_for(project, ScriptedBrain([]))
    session.command("/commits")
    session.command("/commits maybe")
    shown = session.terminal.err.getvalue()
    assert "Commits: off" in shown
    assert "Use /commits on or /commits off" in shown
    assert session.workspace.git_commits is False
