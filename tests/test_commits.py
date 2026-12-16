import os
import subprocess
import sys

import pytest

from arty_cli import commits, settings, tools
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


def turn_in(folder, edits, root=None):
    root = root or folder
    before = commits.snapshot_before(root)
    checkpoints = []
    for relative, text in edits:
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        was = target.read_text() if target.exists() else None
        target.write_text(text)
        checkpoints.append(tools.Checkpoint(target, was, text))
    merged = commits.merge_changes(root, checkpoints, before, {})
    return commits.commit_changes(root, list(merged.values()), before), checkpoints


def test_an_untracked_file_of_the_users_is_left_out_even_when_git_is_set_to_hide_untracked_files(project):
    repository(project)
    git(project, "config", "status.showUntrackedFiles", "no")
    (project / "secret.env").write_text("TOKEN=mine\n")
    outcome, _ = turn_in(project, [("secret.env", "TOKEN=mine\nX=1\n")])
    assert not outcome.committed
    assert "secret.env" not in git(project, "ls-tree", "-r", "--name-only", "HEAD")


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_files_git_was_told_to_ignore_changes_in_are_never_committed(project, flag):
    repository(project)
    git(project, "update-index", flag, "other.py")
    (project / "other.py").write_text("y = 1\npassword = mine\n")
    outcome, _ = turn_in(project, [("other.py", "y = 1\npassword = mine\nmore = 1\n")])
    assert not outcome.committed
    assert git(project, "show", "HEAD:other.py") == "y = 1\n"


def test_a_repository_that_is_the_home_folder_is_not_committed_to(project, monkeypatch):
    repository(project)
    monkeypatch.setenv("HOME", str(project))
    outcome, _ = turn_in(project, [("app.py", "x = 9\n")])
    assert not outcome.committed and "home folder" in outcome.notes[0]


def test_only_files_inside_the_workspace_folder_are_committed(project):
    repository(project)
    (project / "sub").mkdir()
    (project / "sub" / "a.txt").write_text("a\n")
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "sub")
    outcome, _ = turn_in(project, [("elsewhere.txt", "e\n"), ("sub/a.txt", "a2\n")], root=project / "sub")
    assert outcome.committed
    assert git(project, "show", "--stat", "--format=", "HEAD").split()[0] == "sub/a.txt"


def test_a_staged_rename_counts_both_names_as_the_users(project):
    repository(project)
    git(project, "mv", "app.py", "main.py")
    outcome, _ = turn_in(project, [("app.py", "model\n")])
    assert not outcome.committed
    assert "Left out" in outcome.notes[0]
    assert commits.status_paths("R  main.py\0app.py\0 M other.py\0") == {"main.py", "app.py", "other.py"}


def test_a_file_name_cannot_inject_lines_into_the_message(project):
    repository(project)
    outcome, _ = turn_in(project, [("x\n\nSigned-off-by: Someone <s@example.com>", "z\n")])
    assert outcome.committed
    assert git(project, "log", "-1", "--format=%B").strip().count("\n") == 0
    assert git(project, "log", "-1", "--format=%(trailers)").strip() == ""
    assert "\n" not in outcome.notes[0]


def test_git_folder_files_and_submodule_files_are_left_out_without_failing_the_rest(project):
    repository(project)
    inner = project / "inner"
    inner.mkdir()
    git(inner, "init", "-q")
    (inner / "f.txt").write_text("f\n")
    outcome, _ = turn_in(project, [("app.py", "x = 5\n"), ("inner/f.txt", "g\n")])
    (project / ".git" / "description").write_text("changed\n")
    assert outcome.committed
    assert git(project, "show", "--stat", "--format=", "HEAD").split()[0] == "app.py"


def test_a_failed_commit_leaves_the_users_index_as_it_was(project, isolated_git):
    repository(project)
    isolated_git.write_text(isolated_git.read_text() + "[commit]\n\tgpgsign = true\n[user]\n\tsigningkey = nonexistent\n")
    git(project, "add", "-N", ".")
    before = git(project, "diff", "--cached", "--name-status")
    outcome, _ = turn_in(project, [("app.py", "x = 7\n")])
    assert not outcome.committed and "did not go through" in outcome.notes[0]
    assert git(project, "diff", "--cached", "--name-status") == before


def test_changes_that_net_to_nothing_say_nothing(project):
    repository(project)
    before = commits.snapshot_before(project)
    change = commits.Change(project / "app.py", False, "x = 1\n", False)
    outcome = commits.commit_changes(project, [change], before)
    assert outcome.notes == [] and not outcome.committed


def test_a_detached_head_is_not_committed_to_and_the_reason_is_told_once(project):
    repository(project)
    git(project, "checkout", "-q", "--detach")
    session = ask_once(project, edit_app())
    session.workspace.checkpoints = []
    session.ask("again")
    assert git(project, "log", "--oneline").count("\n") == 1
    assert session.terminal.err.getvalue().count("detached HEAD") == 1


class StoppedAfterEditing(ScriptedBrain):
    def reply(self, messages, tools, on_text):
        if self.calls_made >= 2:
            raise KeyboardInterrupt
        return super().reply(messages, tools, on_text)


def test_a_stopped_turns_changes_are_committed_at_the_next_completed_turn_without_blaming_the_user(project):
    repository(project)
    session = session_for(project, StoppedAfterEditing(edit_app()))
    session.workspace.git_commits = True
    session.ask("change it")
    assert git(project, "log", "--oneline").count("\n") == 1
    session.client = ScriptedBrain(["fine"])
    session.ask("carry on")
    assert git(project, "log", "--format=%s", "-1").strip() == "Update app.py"
    assert "Left out" not in session.terminal.err.getvalue()


def test_a_file_with_the_users_own_work_stays_out_after_a_stopped_turn_touched_it(project):
    repository(project)
    (project / "app.py").write_text("x = 1\n# my work in progress\n")
    session = session_for(project, StoppedAfterEditing([[("read_file", {"path": "app.py"})], [("edit_file", {
        "path": "app.py", "old_text": "x = 1", "new_text": "x = 2"})], "done"]))
    session.workspace.git_commits = True
    session.ask("change it")
    session.client = ScriptedBrain([[("write_file", {"path": "bar.py", "content": "b = 1\n"})], "fine"])
    session.ask("and bar")
    assert git(project, "show", "--stat", "--format=", "HEAD").split()[0] == "bar.py"
    assert "my work in progress" not in git(project, "show", "HEAD:app.py")
    assert "Left out" in session.terminal.err.getvalue()


def test_a_carried_file_the_user_changed_since_is_left_out(project):
    repository(project)
    session = session_for(project, StoppedAfterEditing(edit_app()))
    session.workspace.git_commits = True
    session.ask("change it")
    (project / "app.py").write_text("x = 2\n# added by me\n")
    session.client = ScriptedBrain(["fine"])
    session.ask("carry on")
    assert git(project, "log", "--oneline").count("\n") == 1
    assert "uncommitted changes" in session.terminal.err.getvalue()


def test_undo_and_rewind_forget_what_a_stopped_turn_left(project):
    repository(project)
    session = session_for(project, StoppedAfterEditing(edit_app()))
    session.workspace.git_commits = True
    session.ask("change it")
    assert session.unfinished_changes
    session.undo()
    assert session.unfinished_changes == {}


def staged_partly(project):
    (project / "app.py").write_text("x = 1\nstaged = 1\n")
    git(project, "add", "app.py")
    (project / "app.py").write_text("x = 1\nstaged = 1\nunstaged = 1\n")


def test_a_failed_commit_puts_back_partly_staged_content_exactly(project, isolated_git):
    repository(project)
    staged_partly(project)
    isolated_git.write_text(isolated_git.read_text() + "[commit]\n\tgpgsign = true\n[user]\n\tsigningkey = nonexistent\n")
    before = git(project, "ls-files", "-s")
    outcome = commits.commit_files(project, ["app.py"])
    assert not outcome.committed and "did not go through" in outcome.notes[0]
    assert git(project, "ls-files", "-s") == before
    assert git(project, "diff", "--cached", "--stat").strip() != ""


def test_an_interrupt_while_committing_restores_the_index_and_goes_on_up(project, monkeypatch):
    repository(project)
    before = git(project, "ls-files", "-s")
    real = commits.run_git

    def stop_at_commit(root, *words, **options):
        if words and words[0] == "commit":
            raise KeyboardInterrupt
        return real(root, *words, **options)

    monkeypatch.setattr(commits, "run_git", stop_at_commit)
    (project / "app.py").write_text("x = 4\n")
    with pytest.raises(KeyboardInterrupt):
        commits.commit_files(project, ["app.py"])
    assert git(project, "ls-files", "-s") == before and git(project, "diff", "--cached", "--quiet") == ""


def test_a_file_git_does_not_track_is_committed_only_when_the_model_created_it(project):
    repository(project)
    (project / ".gitignore").write_text("secret.env\n")
    git(project, "add", ".gitignore")
    git(project, "commit", "-q", "-m", "ignore")
    (project / "secret.env").write_text("TOKEN=mine\n")
    outcome, _ = turn_in(project, [(".gitignore", ""), ("secret.env", "TOKEN=mine\nmore\n")])
    assert "secret.env" not in git(project, "ls-tree", "-r", "--name-only", "HEAD")
    assert ".gitignore" in git(project, "ls-tree", "-r", "--name-only", "HEAD")


def test_a_file_created_and_deleted_in_one_turn_does_not_fail_the_rest(project):
    repository(project)
    before = commits.snapshot_before(project)
    (project / "app.py").write_text("x = 8\n")
    gone = project / "gone.py"
    changes = [commits.Change(project / "app.py", False, "x = 8\n", False), commits.Change(gone, True, "g\n", False)]
    outcome = commits.commit_changes(project, changes, before)
    assert outcome.committed and git(project, "show", "--stat", "--format=", "HEAD").split()[0] == "app.py"


def test_a_name_that_is_not_utf8_matches_so_the_users_work_in_it_is_left_out(project):
    repository(project)
    odd = project.joinpath(os.fsdecode(b"caf\xe9.txt"))
    try:
        odd.write_text("mine\n")
    except OSError:
        pytest.skip("this file system refuses non-UTF-8 names")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "odd")
    odd.write_text("mine\nwip\n")
    outcome, _ = turn_in(project, [(odd.name, "mine\nwip\nmodel\n")])
    assert not outcome.committed and "Left out" in outcome.notes[0]


def test_names_are_compared_ignoring_case_where_git_does():
    assert commits.is_dirty("App.py", frozenset({"app.py"}), str.casefold)
    assert not commits.is_dirty("App.py", frozenset({"app.py"}))


def test_a_name_with_wildcard_characters_is_taken_literally(project):
    repository(project)
    (project / "a.txt").write_text("a\n")
    (project / "[ab].txt").write_text("ab\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "files")
    (project / "a.txt").write_text("a\nwip\n")
    outcome, _ = turn_in(project, [("[ab].txt", "ab\nmodel\n")])
    assert outcome.committed
    assert git(project, "status", "--porcelain").strip() == "M a.txt"


def test_a_home_folder_repository_is_not_scanned_and_says_so(project, monkeypatch):
    repository(project)
    monkeypatch.setenv("HOME", str(project))
    monkeypatch.setattr(commits, "dirty_entries", lambda top: pytest.fail("scanned the home folder"))
    assert "home folder" in commits.snapshot_before(project).problem


def test_a_status_that_fails_means_no_commit_and_one_line_saying_so(project, monkeypatch):
    repository(project)
    monkeypatch.setattr(commits, "dirty_entries", lambda top: None)
    session = ask_once(project, edit_app())
    session.workspace.checkpoints = []
    session.ask("again")
    assert git(project, "log", "--oneline").count("\n") == 1
    assert session.terminal.err.getvalue().count("would not say which files") == 1


def test_git_errors_while_listing_leave_paths_out_instead_of_in(project, monkeypatch):
    repository(project)
    real = commits.run_git

    def broken(root, *words, **options):
        if words and words[0] in ("ls-files", "check-ignore"):
            return commits.subprocess.CompletedProcess([], 128, "", "boom")
        return real(root, *words, **options)

    monkeypatch.setattr(commits, "run_git", broken)
    outcome, _ = turn_in(project, [("app.py", "x = 3\n")])
    assert not outcome.committed


def test_a_carried_file_the_user_edited_between_turns_stays_out_even_if_the_model_edits_it_again(project):
    repository(project)
    session = session_for(project, StoppedAfterEditing(edit_app()))
    session.workspace.git_commits = True
    session.ask("change it")
    (project / "app.py").write_text("x = 2\n# added by me\n")
    session.client = ScriptedBrain([[("read_file", {"path": "app.py"})], [("edit_file", {
        "path": "app.py", "old_text": "x = 2", "new_text": "x = 3"})], "done"])
    session.ask("again")
    assert git(project, "log", "--oneline").count("\n") == 1
    assert "added by me" not in git(project, "log", "-p", "--format=")


def test_a_tracked_file_that_is_now_missing_is_not_committed_as_a_deletion(project):
    repository(project)
    before = commits.snapshot_before(project)
    (project / "other.py").unlink()
    changes = [commits.Change(project / "other.py", False, "y = 1\n", False)]
    outcome = commits.commit_changes(project, changes, before)
    assert not outcome.committed and "no longer there" in outcome.notes[0]
    assert "other.py" in git(project, "ls-tree", "--name-only", "HEAD")


def test_a_name_with_accents_is_committed_even_when_the_local_code_page_is_ascii(project):
    repository(project)
    script = project / "child.py"
    script.write_text(
        "import os, sys, subprocess\nsys.path.insert(0, %r)\nfrom pathlib import Path\nfrom arty_cli import commits, tools\n"
        "root = Path(sys.argv[1])\nbefore = commits.snapshot_before(root)\ntarget = root / os.fsdecode(bytes.fromhex(sys.argv[2]))\n"
        "open(target, 'w', encoding='utf-8').write('x\\n')\nmerged = commits.merge_changes(root, [tools.Checkpoint(target, None, 'x\\n')], before, {})\n"
        "outcome = commits.commit_changes(root, list(merged.values()), before)\nprint(outcome.committed, outcome.notes)\n"
        % str(__import__('pathlib').Path(commits.__file__).resolve().parents[1]))
    environment = {**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0", "PYTHONIOENCODING": "utf-8"}
    finished = subprocess.run([sys.executable, str(script), str(project), "café.txt".encode().hex()], env=environment, capture_output=True, text=True)
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.startswith("True")


def test_a_commit_problem_never_ends_the_session(project, monkeypatch):
    repository(project)
    monkeypatch.setattr(commits, "commit_changes", lambda *arguments: (_ for _ in ()).throw(UnicodeEncodeError(
        "ascii", "\u00e9", 0, 1, "ordinal not in range")))
    session = ask_once(project, edit_app())
    assert (project / "app.py").read_text() == "x = 2\n"
    assert "gave trouble" in session.terminal.err.getvalue()


def test_an_interrupt_after_the_commit_went_through_says_committed_and_keeps_it(project, monkeypatch):
    repository(project)
    real = commits.run_git
    state = {"after_commit": False}

    def stop_after_commit(root, *words, **options):
        found = real(root, *words, **options)
        if words and words[0] == "commit":
            state["after_commit"] = True
        elif state["after_commit"] and words and words[0] == "rev-parse" and "--short" not in words:
            raise KeyboardInterrupt
        return found

    monkeypatch.setattr(commits, "run_git", stop_after_commit)
    (project / "app.py").write_text("x = 4\n")
    outcome = commits.commit_files(project, ["app.py"])
    assert outcome.committed and git(project, "log", "--format=%s", "-1").strip() == "Update app.py"


def test_an_intent_to_add_entry_is_put_back_as_intent_to_add(project, isolated_git):
    repository(project)
    (project / "new.py").write_text("n = 1\n")
    git(project, "add", "-N", "new.py")
    isolated_git.write_text(isolated_git.read_text() + "[commit]\n\tgpgsign = true\n[user]\n\tsigningkey = nonexistent\n")
    outcome = commits.commit_files(project, ["new.py"])
    assert not outcome.committed
    assert git(project, "status", "--porcelain").strip() == "A new.py"
    assert git(project, "diff", "--cached", "--name-only").strip() == ""


def test_a_failed_index_restore_says_so(project, monkeypatch, isolated_git):
    repository(project)
    isolated_git.write_text(isolated_git.read_text() + "[commit]\n\tgpgsign = true\n[user]\n\tsigningkey = nonexistent\n")
    real = commits.run_git
    monkeypatch.setattr(commits, "run_git", lambda root, *words, **options: commits.subprocess.CompletedProcess(
        [], 1, "", "no") if words and words[0] == "update-index" else real(root, *words, **options))
    (project / "app.py").write_text("x = 6\n")
    assert commits.RESTORE_FAILED_NOTE in commits.commit_files(project, ["app.py"]).notes


def test_a_file_with_unresolved_merge_entries_is_never_committed(project):
    repository(project)
    git(project, "checkout", "-q", "-b", "side")
    (project / "app.py").write_text("side\n")
    git(project, "commit", "-qam", "side")
    git(project, "checkout", "-q", "main")
    (project / "app.py").write_text("main\n")
    git(project, "commit", "-qam", "main")
    subprocess.run(["git", "-C", str(project), "merge", "side"], capture_output=True)
    (project / ".git" / "MERGE_HEAD").unlink()
    before = commits.snapshot_before(project)
    change = commits.Change(project / "app.py", False, "resolved\n", False)
    (project / "app.py").write_text("resolved\n")
    outcome = commits.commit_changes(project, [change], before)
    assert not outcome.committed and "unresolved merge" in outcome.notes[0]


def test_a_name_starting_with_a_colon_is_checked_literally_and_a_failed_check_is_told(project, monkeypatch):
    repository(project)
    outcome, _ = turn_in(project, [(":(top)odd.txt", "z\n")])
    assert outcome.committed
    real = commits.run_git
    monkeypatch.setattr(commits, "run_git", lambda root, *words, **options: commits.subprocess.CompletedProcess(
        [], 128, "", "boom") if words and words[0] == "check-ignore" else real(root, *words, **options))
    outcome, _ = turn_in(project, [("app.py", "x = 11\n")])
    assert not outcome.committed and "could not say whether they are ignored" in outcome.notes[0]


def test_a_path_that_became_a_folder_counts_as_changed(tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    assert commits.differs_from_written(commits.Change(folder, False, "x\n", False))


def test_the_turn_boundary_is_found_by_identity_not_by_equal_values(project):
    session = session_for(project, ScriptedBrain([]))
    first = tools.Checkpoint(project / "a.py", "x", "y")
    middle = tools.Checkpoint(project / "b.py", "x", "y")
    last = tools.Checkpoint(project / "a.py", "x", "y")
    session.workspace.checkpoints = [first, middle, last]
    session.last_checkpoint = last
    assert session.changes_this_request() == []
    session.last_checkpoint = first
    assert [kept.path.name for kept in session.changes_this_request()] == ["b.py", "a.py"]
