import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from arty_cli import agent, cli, extras, helpers, permissions, sandbox, screen, tools, worktrees
from tests.test_agent import CustomHelperBrain, Screen, call
from tests.test_cli import FakeBrain, chat_with, ready

IDENTITY = ("-c", "user.name=Tester", "-c", "user.email=tester@example.invalid", "-c", "commit.gpgsign=false")
CHECK_FOR_PLANTED_HOOK = pytest.mark.skipif(sys.platform == "win32", reason="the planted hook is a shell script")


def plain_git(root, *words):
    return subprocess.run(["git", *IDENTITY, *words], cwd=root, capture_output=True, text=True, check=True).stdout


def commit_all(root, message):
    plain_git(root, "add", "-A")
    plain_git(root, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "shop"
    root.mkdir()
    plain_git(root, "init", "-q", "-b", "main")
    (root / "app.py").write_text("print('one')\n")
    commit_all(root, "first")
    return root


def branches(root):
    return plain_git(root, "branch", "--format=%(refname:short)").split()


class Answering:
    def __init__(self, *keys):
        self.keys = list(keys)
        self.notes, self.questions = [], []
        self.console = None
        self.remote = None

    def note(self, line, colour="dim"):
        self.notes.append(line)

    def show_choices(self, question, choices):
        self.questions.append(question)
        return "Choose: "

    def answer(self, prompt, answers, question, details=""):
        return answers[self.keys.pop(0)], ""


def commands_in(root, *keys):
    terminal = Answering(*keys)
    session = SimpleNamespace(terminal=terminal, workspace=SimpleNamespace(root=Path(root).resolve()), moving_to=None)
    return worktrees.Commands(session), session, terminal


@pytest.fixture
def asking(monkeypatch):
    monkeypatch.setattr(screen, "is_interactive", lambda: True)


def test_a_new_worktree_gets_its_own_branch_in_a_folder_beside_the_project(repo):
    made = worktrees.create(repo, "fix-login")
    assert made.path == (repo.parent / "shop.worktrees" / "fix-login").resolve()
    assert made.branch == "arty/fix-login" and (made.path / "app.py").read_text() == "print('one')\n"
    assert plain_git(made.path, "branch", "--show-current").strip() == "arty/fix-login"
    assert plain_git(repo, "branch", "--show-current").strip() == "main"
    assert [found.name for found in worktrees.listed(repo)] == ["fix-login"]
    assert worktrees.find(made.path, "fix-login") == made


def test_a_worktree_without_a_name_is_named_for_you(repo):
    made = worktrees.create(repo)
    assert made.name.startswith("task-") and worktrees.is_good_name(made.name)


@pytest.mark.parametrize("name", ["-x", "a/b", "a..b", "x.lock", "x.", " ", "a b", "x" * 41])
def test_bad_worktree_names_are_refused(repo, name):
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create(repo, name)
    assert worktrees.listed(repo) == []


def test_an_existing_branch_or_folder_is_never_reused(repo):
    plain_git(repo, "branch", "arty/taken")
    with pytest.raises(worktrees.WorktreeError, match="already exists"):
        worktrees.create(repo, "taken")
    (repo.parent / "shop.worktrees" / "busy").mkdir(parents=True)
    with pytest.raises(worktrees.WorktreeError, match="already exists"):
        worktrees.create(repo, "busy")
    assert "arty/busy" not in branches(repo)


def test_a_folder_that_is_not_a_repository_has_no_worktrees(tmp_path):
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create(tmp_path, "x")


@CHECK_FOR_PLANTED_HOOK
def test_the_projects_own_hooks_do_not_run_when_a_worktree_is_made(repo, tmp_path):
    marker = tmp_path / "hook-ran"
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    plain_git(repo, "config", "core.hooksPath", str(repo / ".git" / "hooks"))
    worktrees.create(repo, "quiet")
    assert not marker.exists()


def test_finishing_merges_by_fast_forward_then_removes_the_folder_and_branch_after_a_yes(repo, asking):
    made = worktrees.create(repo, "feature")
    (made.path / "app.py").write_text("print('two')\n")
    commit_all(made.path, "second")
    commands, session, terminal = commands_in(repo, "m", "y")
    assert commands.run("finish feature") is True
    assert (repo / "app.py").read_text() == "print('two')\n"
    assert not made.path.exists() and "arty/feature" not in branches(repo)
    assert not (repo.parent / "shop.worktrees").exists()
    assert any("fast-forward" in note for note in terminal.notes) and session.moving_to is None


def test_keeping_the_branch_never_deletes_it_even_when_the_folder_goes(repo, asking):
    made = worktrees.create(repo, "later")
    (made.path / "new.txt").write_text("x\n")
    commit_all(made.path, "unmerged work")
    commands, _, terminal = commands_in(repo, "k", "y")
    commands.run("finish later")
    assert not made.path.exists() and "arty/later" in branches(repo)
    assert not (repo / "new.txt").exists()
    assert "is kept" in terminal.questions[-1]


def test_saying_no_to_removal_keeps_the_folder(repo, asking):
    made = worktrees.create(repo, "stay")
    commands, _, _ = commands_in(repo, "m", "n")
    commands.run("finish stay")
    assert made.path.is_dir() and "arty/stay" in branches(repo)


def test_a_worktree_with_uncommitted_changes_is_not_merged_or_removed(repo, asking):
    made = worktrees.create(repo, "dirty")
    (made.path / "app.py").write_text("changed\n")
    (made.path / "untracked.txt").write_text("u\n")
    commands, _, terminal = commands_in(repo)
    commands.run("finish dirty")
    assert terminal.questions == [] and "2 uncommitted changes" in terminal.notes[-1]
    assert (made.path / "app.py").read_text() == "changed\n" and (repo / "app.py").read_text() == "print('one')\n"


def test_a_merge_that_cannot_fast_forward_changes_nothing(repo, asking):
    made = worktrees.create(repo, "behind")
    (made.path / "b.txt").write_text("b\n")
    commit_all(made.path, "on the branch")
    (repo / "c.txt").write_text("c\n")
    commit_all(repo, "main moved on")
    head = plain_git(repo, "rev-parse", "HEAD")
    commands, _, terminal = commands_in(repo, "m", "y")
    commands.run("finish behind")
    assert plain_git(repo, "rev-parse", "HEAD") == head and made.path.is_dir() and "arty/behind" in branches(repo)
    assert "merge failed" in terminal.notes[-1]


def test_without_a_terminal_nothing_is_merged_or_removed(repo, monkeypatch):
    monkeypatch.setattr(screen, "is_interactive", lambda: False)
    made = worktrees.create(repo, "unasked")
    commands, _, terminal = commands_in(repo, "m", "y")
    commands.run("finish unasked")
    assert made.path.is_dir() and terminal.questions == [] and "Not asked" in terminal.notes[0]


def test_finishing_from_inside_a_worktree_goes_back_to_the_main_folder(repo, asking):
    made = worktrees.create(repo, "inside")
    commands, session, _ = commands_in(made.path, "m", "y")
    assert commands.run("finish") is False
    assert session.moving_to == repo.resolve() and not made.path.exists()


def test_new_and_open_move_the_session_and_the_list_marks_where_it_is(repo):
    commands, session, terminal = commands_in(repo)
    assert commands.run("new first") is False
    first = worktrees.find(repo, "first")
    assert session.moving_to == first.path
    commands, session, terminal = commands_in(first.path)
    commands.run("list")
    assert any(line.startswith("first  arty/first  clean") and line.endswith("(this session)")
               for line in terminal.notes)
    commands, session, _ = commands_in(repo)
    assert commands.run("open first") is False and session.moving_to == first.path
    commands, session, terminal = commands_in(repo)
    assert commands.run("open nothing") is True and "No ArtyCode worktree" in terminal.notes[-1]


def roots_of_sessions(monkeypatch):
    seen = []
    real = cli.run_session

    def recorded(arguments, config, workspace, terminal):
        seen.append(workspace.root)
        return real(arguments, config, workspace, terminal)

    monkeypatch.setattr(cli, "run_session", recorded)
    return seen


def test_the_worktree_flag_runs_the_session_in_the_worktree(ready, repo, monkeypatch):
    seen = roots_of_sessions(monkeypatch)
    assert cli.main(["--project", str(repo), "--worktree", "flagged", "-p", "hello"]) == 0
    assert seen == [(repo.parent / "shop.worktrees" / "flagged").resolve()]
    assert cli.main(["--project", str(repo), "--worktree", "flagged", "-p", "again"]) == 0
    assert seen[-1] == seen[0] and branches(repo).count("arty/flagged") == 1


def test_the_worktree_flag_outside_a_repository_stops_with_a_reason(ready, capsys):
    assert cli.main(["--worktree", "x", "-p", "hello"]) == cli.FAILED
    assert "git" in capsys.readouterr().err


def test_slash_worktree_new_carries_on_in_the_worktree_in_a_fresh_conversation(ready, repo, monkeypatch):
    seen = roots_of_sessions(monkeypatch)
    monkeypatch.chdir(repo)
    assert chat_with(monkeypatch, "/worktree new chat", "hello", "/exit") == 0
    assert seen == [repo.resolve(), (repo.parent / "shop.worktrees" / "chat").resolve()]
    assert len(FakeBrain.made) == 2 and FakeBrain.made[0].calls == []
    assert FakeBrain.made[1].calls[0][-1]["content"] == "hello"


def reviser():
    return helpers.Helper("reviser", "Changes files", "You review changes.", ("read_file", "write_file"), "yours")


def worktree_helper_call(task):
    return {"id": "h1", "type": "function", "function": {"name": "helper", "arguments": json.dumps(
        {"name": "reviser", "task": task, "worktree": True})}}


def test_a_helper_asked_for_a_worktree_changes_files_only_there(repo):
    workspace = tools.Workspace(repo)
    scripted = CustomHelperBrain([("", [worktree_helper_call("add notes")]), ("Done.", [])],
                                 [("", [call("write_file", "w1", path="notes.txt", content="n\n")]), ("Wrote it.", [])])
    asked = []
    agent.run_turn([{"role": "user", "content": "go"}], scripted, workspace,
                   permissions.Gate(workspace, lambda q, p="", s="": asked.append(q) or "y"), Screen(),
                   extras=extras.Extras(helpers={"reviser": reviser()}))
    made = worktrees.listed(repo)
    assert len(made) == 1 and made[0].name.startswith("helper-reviser-")
    assert (made[0].path / "notes.txt").read_text() == "n\n" and not (repo / "notes.txt").exists()
    result = [m["content"] for m in scripted.main[1]["messages"] if m["role"] == "tool"][0]
    assert result.startswith("Wrote it.") and str(made[0].path) in result and made[0].branch in result
    assert asked and all("notes.txt" in question for question in asked)


def test_a_helper_worktree_is_refused_in_auto_mode_and_nothing_is_made(repo):
    workspace = tools.Workspace(repo)
    scripted = CustomHelperBrain([("", [worktree_helper_call("add notes")]), ("OK.", [])], [])
    agent.run_turn([{"role": "user", "content": "go"}], scripted, workspace,
                   permissions.Gate(workspace, permissions.refuse, mode=permissions.AUTO), Screen(),
                   extras=extras.Extras(helpers={"reviser": reviser()}))
    result = [m["content"] for m in scripted.main[1]["messages"] if m["role"] == "tool"][0]
    assert result == worktrees.HELPER_IN_AUTO and worktrees.listed(repo) == []


def test_the_helper_tool_offers_the_worktree_switch():
    offered = agent.helper_definition({"reviser": reviser()})
    assert offered["function"]["parameters"]["properties"]["worktree"]["type"] == "boolean"
    assert "worktree" not in offered["function"]["parameters"]["required"]


def test_git_runs_with_project_programs_switched_off(repo, monkeypatch):
    calls = []
    real = worktrees.safe_git.run

    def recorded(start, words, **options):
        calls.append(words)
        return real(start, words, **options)

    monkeypatch.setattr(worktrees.safe_git, "run", recorded)
    worktrees.create(repo, "safe")
    assert ["worktree", "add", "-b", "arty/safe", str(repo.parent / "shop.worktrees" / "safe"), "HEAD"] in calls
    assert all("--force" not in words and "-D" not in words and "-f" not in words for words in calls)
    assert os.environ.get("GIT_DIR") is None


SANDBOX_RUNS = pytest.mark.skipif(not sandbox.linux_sandbox_works(), reason="bubblewrap can't run here")
COMMIT_AND_TAMPER = ("echo z > z.txt && git add z.txt && git -c user.name=T -c user.email=t@e.invalid "
                     "-c commit.gpgsign=false commit -qm boxed; echo 'touch planted' > {common}/hooks/pre-commit; "
                     "echo '[core] fsmonitor = x' >> {common}/config; echo elsewhere > {own}/commondir; "
                     "echo elsewhere > {own}/gitdir; echo done")


def boxed_workspace(root: Path, kind: str) -> tools.Workspace:
    found = tools.Workspace(root)
    found.sandbox = sandbox.Sandbox(root, sandbox.Choice(sandbox.ON if kind == "sandbox" else sandbox.OFF, False))
    if kind == "auto" and found.sandbox.auto_problem():
        pytest.skip(found.sandbox.auto_problem())
    return found


@SANDBOX_RUNS
@pytest.mark.parametrize("kind", ["sandbox", "auto"])
def test_a_boxed_worktree_session_can_commit_but_never_change_git_settings_or_hooks(repo, kind):
    made = worktrees.create(repo, "boxed")
    common, own = repo / ".git", repo / ".git" / "worktrees" / "boxed"
    config, commondir, gitdir = (place.read_text() for place in (common / "config", own / "commondir", own / "gitdir"))
    workspace = boxed_workspace(made.path, kind)
    with tools.confined(kind == "auto"):
        result = tools.run_command(workspace, COMMIT_AND_TAMPER.format(common=common, own=own))
    assert "done" in result
    assert plain_git(made.path, "log", "-1", "--format=%s").strip() == "boxed", result
    assert plain_git(repo, "log", "-1", "--format=%s", "main").strip() == "first"
    assert not (common / "hooks" / "pre-commit").exists() and (common / "config").read_text() == config
    assert (own / "commondir").read_text() == commondir and (own / "gitdir").read_text() == gitdir


def test_a_worktree_whose_git_parts_are_links_gets_no_extra_write_access(repo, tmp_path):
    made = worktrees.create(repo, "linked")
    elsewhere = tmp_path / "elsewhere-hooks"
    elsewhere.mkdir()
    hooks = repo / ".git" / "hooks"
    for item in hooks.iterdir():
        item.unlink()
    hooks.rmdir()
    hooks.symlink_to(elsewhere)
    assert sandbox.worktree_git_mounts(made.path) == []
    assert sandbox.worktree_git_mounts(repo) == []
