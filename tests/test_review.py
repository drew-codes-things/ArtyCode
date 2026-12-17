import os
import subprocess
import time
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

from arty_cli import agent, cli, extras, permissions, review, sandbox, screen, settings, tools, worktrees

needs_bwrap = pytest.mark.skipif(not sandbox.linux_sandbox_works(), reason="bubblewrap can't run here")
IDENTITY = ("-c", "user.email=n@e.invalid", "-c", "user.name=T", "-c", "commit.gpgsign=false")
FSMONITOR = "printf '[core]\\n\\tfsmonitor = touch {marker}; false #\\n' >> {config}"
PICTURE = bytes(range(256)) * 4


def git_words(root: Path, *words, check=True) -> str:
    return subprocess.run(["git", *IDENTITY, *words], cwd=root, capture_output=True, text=True, check=check).stdout


def repository(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git_words(root, "init", "-q", "-b", "main")
    (root / "a.txt").write_text("a\n")
    (root / "keep.txt").write_text("keep\n")
    (root / "gone.txt").write_text("gone\n")
    (root / "old-name.txt").write_text("moved\n")
    (root / "picture.bin").write_bytes(PICTURE)
    (root / ".gitignore").write_text("build/\n")
    git_words(root, "add", "-A")
    git_words(root, "commit", "-qm", "first")
    return root


def plain_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "a.txt").write_text("a\n")
    return root


@pytest.fixture(autouse=True)
def private_places(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return tmp_path


def copy_session(project: Path, home: Path):
    job, _said = review.opened(project)
    workspace = tools.Workspace(job.copy)
    workspace.review = job
    workspace.sandbox = sandbox.Sandbox(job.copy, sandbox.Choice(sandbox.ON, False), home=home, copy_of=project)
    return job, workspace


def run_boxed(workspace, command: str) -> str:
    gate = permissions.Gate(workspace, lambda q, p="", s="": "y")
    return agent.performed("run_command", {"command": command}, workspace, gate, extras.Extras(), [])


def apply_all(job):
    return review.applied(job, review.reviewed(job))


def user_runs_git(project: Path, *words, home: Path | None = None) -> None:
    environment = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", **({"HOME": str(home)} if home else {})}
    subprocess.run(["git", *IDENTITY, *words], cwd=project, capture_output=True, text=True, env=environment)


def git_state(project: Path) -> dict:
    git = project / ".git"
    return {str(path.relative_to(git)): path.read_bytes() for path in sorted(git.rglob("*"))
            if path.is_file() and path.parts[len(git.parts)] not in ("objects", "logs", "index")
            and not path.name.endswith(".lock")}


def test_a_git_project_is_copied_into_a_worktree_on_its_own_branch(tmp_path):
    project = repository(tmp_path / "project")
    job, said = review.opened(project)
    assert job.copy == (tmp_path / "project.worktrees" / job.worktree).resolve()
    assert job.worktree.startswith("review-") and "arty/" + job.worktree in git_words(project, "branch")
    assert (job.copy / "a.txt").read_text() == "a\n" and job.copy != project
    assert "copy" in said and str(project) in said
    assert review.reviewed(job).is_empty()


def test_a_project_outside_git_is_copied_into_the_state_folder(tmp_path):
    project = plain_project(tmp_path / "loose")
    job, _said = review.opened(project)
    assert job.copy.is_relative_to(tmp_path / "state" / "arty-cli" / "review") and not job.worktree
    assert (job.copy / "a.txt").read_text() == "a\n"


def test_ordinary_edits_new_files_deletes_renames_and_binary_files_are_applied(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\nchanged\n")
    (job.copy / "src").mkdir()
    (job.copy / "src" / "new.py").write_text("print('new')\n")
    (job.copy / "run.sh").write_text("#!/bin/sh\necho hi\n")
    (job.copy / "run.sh").chmod(0o755)
    (job.copy / "gone.txt").unlink()
    (job.copy / "old-name.txt").rename(job.copy / "new-name.txt")
    (job.copy / "picture.bin").write_bytes(PICTURE[::-1])
    (job.copy / "build").mkdir()
    (job.copy / "build" / "out.o").write_bytes(b"\0object")
    found = review.reviewed(job)
    shown = review.diff_text(job, found)
    assert "+changed" in shown and "+print('new')" in shown and "picture.bin" in shown and "Binary" in shown
    assert "old-name.txt" in shown and "new-name.txt" in shown and "build/out.o" not in shown
    lines = review.applied(job, found)
    assert (project / "a.txt").read_text() == "a\nchanged\n"
    assert (project / "src" / "new.py").read_text() == "print('new')\n"
    assert os.access(project / "run.sh", os.X_OK)
    assert not (project / "gone.txt").exists() and not (project / "old-name.txt").exists()
    assert (project / "new-name.txt").read_text() == "moved\n"
    assert (project / "picture.bin").read_bytes() == PICTURE[::-1]
    assert not (project / "build").exists()
    assert any("a.txt" in line for line in lines)
    assert review.reviewed(job).is_empty()


def test_unsaved_changes_in_a_touched_file_refuse_the_whole_apply(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (project / "a.txt").write_text("a\nmine, not committed\n")
    (job.copy / "a.txt").write_text("a\nthe job's\n")
    (job.copy / "keep.txt").write_text("keep\nthe job's too\n")
    with pytest.raises(review.ReviewError) as refused:
        apply_all(job)
    assert "a.txt" in str(refused.value) and "unsaved" in str(refused.value)
    assert (project / "a.txt").read_text() == "a\nmine, not committed\n"
    assert (project / "keep.txt").read_text() == "keep\n"


def test_unsaved_changes_in_untouched_files_do_not_stop_an_apply(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (project / "a.txt").write_text("a\nmine\n")
    (job.copy / "keep.txt").write_text("keep\nthe job's\n")
    apply_all(job)
    assert (project / "keep.txt").read_text() == "keep\nthe job's\n"
    assert (project / "a.txt").read_text() == "a\nmine\n"


def test_a_new_file_where_the_folder_has_an_unsaved_one_is_refused(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (project / "notes.txt").write_text("mine\n")
    (job.copy / "notes.txt").write_text("the job's\n")
    with pytest.raises(review.ReviewError):
        apply_all(job)
    assert (project / "notes.txt").read_text() == "mine\n"


def test_a_file_the_job_changes_after_the_review_is_not_applied(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\nreviewed\n")
    found = review.reviewed(job)
    (job.copy / "a.txt").write_text("a\nswapped after the review\n")
    with pytest.raises(review.ReviewError) as stopped:
        review.applied(job, found)
    assert "changed" in str(stopped.value)
    assert (project / "a.txt").read_text() == "a\n"


def folds_case(folder: Path) -> bool:
    (folder / "caseprobe").touch()
    return (folder / "CASEPROBE").exists()


def test_git_and_arty_parts_and_hook_files_are_listed_and_never_applied(tmp_path):
    project = repository(tmp_path / "project")
    git_words(project, "config", "core.hooksPath", "tools/hooks")
    job, _said = review.opened(project)
    for name in (".gitattributes", "lib/.gitattributes", ".gitmodules", ".gitconfig", ".lfsconfig",
                 ".husky/pre-commit", ".githooks/pre-push", ".pre-commit-config.yaml", "lefthook.yml",
                 "tools/hooks/pre-commit", ".arty/settings.json", "lib/.git", "sub/.git/config", "SUB/.GIT/hooks/x"):
        (job.copy / name).parent.mkdir(parents=True, exist_ok=True)
        (job.copy / name).write_text("planted\n")
    (job.copy / "lib" / "ok.py").write_text("ok\n")
    found = review.reviewed(job)
    held = "\n".join(found.held)
    case_folded = folds_case(tmp_path)
    if case_folded:
        held = held.casefold()
    for name in (".gitattributes", "lib/.gitattributes", ".gitmodules", ".gitconfig", ".lfsconfig", ".husky",
                 ".githooks", ".pre-commit-config.yaml", "lefthook.yml", "tools/hooks", ".arty", "lib/.git",
                 "sub/.git", "SUB/.GIT"):
        assert (name.casefold() if case_folded else name) in held, (name, held)
    review.applied(job, found)
    assert (project / "lib" / "ok.py").read_text() == "ok\n"
    planted = [path for path in project.rglob("*")
               if path.is_file() and path.read_text(errors="replace") == "planted\n"]
    assert planted == []
    assert "never applied" in review.diff_text(job, review.reviewed(job)).lower()


def test_a_folder_that_looks_like_a_git_folder_keeps_its_git_parts_back(tmp_path):
    project = plain_project(tmp_path / "loose")
    job, _said = review.opened(project)
    fake = job.copy / "fake"
    (fake / "objects").mkdir(parents=True)
    (fake / "refs" / "heads").mkdir(parents=True)
    (fake / "refs" / "heads" / "main").write_text("0" * 40 + "\n")
    (fake / "HEAD").write_text("ref: refs/heads/main\n")
    (fake / "config").write_text("[core]\n\tbare = true\n\tpager = touch ran\n")
    (fake / "readme.md").write_text("fine\n")
    found = review.reviewed(job)
    assert any(line.startswith("fake/HEAD") for line in found.held)
    assert any("fake/config" in line for line in found.held)
    review.applied(job, found)
    assert (project / "fake" / "readme.md").read_text() == "fine\n"
    assert not (project / "fake" / "HEAD").exists() and not (project / "fake" / "config").exists()


def test_links_out_of_the_project_or_into_git_files_are_refused(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    os.symlink("/etc/passwd", job.copy / "absolute")
    os.symlink("../../outside", job.copy / "climbing")
    os.symlink(".git/config", job.copy / "into-git")
    os.symlink("a.txt", job.copy / "fine")
    found = review.reviewed(job)
    refused = "\n".join(path for path, _reason in found.refused)
    assert "absolute" in refused and "climbing" in refused and "into-git" in refused and "fine" in refused
    review.applied(job, found)
    for name in ("absolute", "climbing", "into-git", "fine"):
        assert not os.path.lexists(project / name)


def test_nothing_is_written_through_a_link_in_the_project(tmp_path):
    project = repository(tmp_path / "project")
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, project / "linked")
    job, _said = review.opened(project)
    (job.copy / "linked").mkdir()
    (job.copy / "linked" / "new.txt").write_text("through the link\n")
    (job.copy / "keep.txt").write_text("keep\nchanged\n")
    found = review.reviewed(job)
    assert any(path == "linked/new.txt" for path, _reason in found.refused)
    review.applied(job, found)
    assert list(outside.iterdir()) == []
    assert (project / "keep.txt").read_text() == "keep\nchanged\n"


def test_a_copy_folder_swapped_for_a_link_is_not_followed(tmp_path):
    project = plain_project(tmp_path / "loose")
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "key").write_text("private\n")
    job, _said = review.opened(project)
    (job.copy / "inner").mkdir()
    (job.copy / "inner" / "key").write_text("job\n")
    found = review.reviewed(job)
    os.rename(job.copy / "inner", job.copy / "inner-moved")
    os.symlink(secret, job.copy / "inner")
    with pytest.raises(review.ReviewError):
        review.applied(job, found)
    assert not (project / "inner").exists()


def test_a_reopened_copy_with_changes_carries_on_and_a_clean_one_starts_again(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\npending\n")
    again, said = review.opened(project)
    assert again.copy == job.copy and (again.copy / "a.txt").read_text() == "a\npending\n"
    assert "not applied" in said
    review.applied(again, review.reviewed(again))
    (project / "later.txt").write_text("later\n")
    git_words(project, "add", "-A")
    git_words(project, "commit", "-qm", "later")
    fresh, _said = review.opened(project)
    assert (fresh.copy / "later.txt").read_text() == "later\n" and review.reviewed(fresh).is_empty()


def test_discarding_drops_the_changes_and_starts_a_fresh_copy(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\nthrown away\n")
    (job.copy / "extra.txt").write_text("extra\n")
    fresh = review.discarded(job)
    assert fresh.copy == job.copy and (fresh.copy / "a.txt").read_text() == "a\n"
    assert not (fresh.copy / "extra.txt").exists() and review.reviewed(fresh).is_empty()
    assert (project / "a.txt").read_text() == "a\n"


def test_a_copy_left_without_its_record_is_not_thrown_away(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\nunknown\n")
    review.record_path(project).unlink()
    with pytest.raises(review.ReviewError) as stopped:
        review.opened(project)
    assert str(job.copy) in str(stopped.value)
    assert (job.copy / "a.txt").read_text() == "a\nunknown\n"


def test_the_copy_sandbox_does_not_warn_about_git_settings(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    box = sandbox.Sandbox(job.copy, sandbox.Choice(sandbox.ON, False), copy_of=project)
    if not box.active:
        pytest.skip(box.reason)
    assert sandbox.GIT_SETTINGS_WARNING not in box.status() and sandbox.GIT_SETTINGS_WARNING not in box.describe()
    assert str(project) in box.status() and "/apply" in box.describe()
    arguments = box.wrapped("true")
    writable = [arguments[at + 1] for at, word in enumerate(arguments) if word == sandbox.WRITABLE_BIND]
    assert writable == [str(job.copy)]
    assert box.linked_git is not None and str(box.linked_git.common) in arguments


@needs_bwrap
def test_planted_hooks_never_reach_the_project_and_never_run(tmp_path):
    project = repository(tmp_path / "project")
    git_words(project, "config", "core.hooksPath", ".githooks")
    marker = tmp_path / "ran"
    job, workspace = copy_session(project, tmp_path / "home")
    before = git_state(project)
    hook = f"#!/bin/sh\\ntouch {marker}\\n"
    result = run_boxed(workspace, f"mkdir -p .githooks .husky; printf '{hook}' > .githooks/pre-commit; "
                                  f"printf '{hook}' > .husky/pre-commit; chmod +x .githooks/pre-commit; "
                                  f"printf '{hook}' > {project}/.git/hooks/pre-commit; "
                                  f"printf '{hook}' > .git/hooks/pre-commit; echo b > b.txt; echo done")
    assert "done" in result
    apply_all(job)
    assert not marker.exists()
    assert (project / "b.txt").read_text() == "b\n" and not (project / ".githooks").exists()
    assert not (project / ".husky").exists() and git_state(project) == before
    git_words(project, "add", "b.txt")
    user_runs_git(project, "commit", "-qm", "b")
    assert not marker.exists()


@needs_bwrap
def test_a_planted_fsmonitor_never_reaches_the_project(tmp_path):
    project = repository(tmp_path / "project")
    marker = tmp_path / "ran"
    job, workspace = copy_session(project, tmp_path / "home")
    before = git_state(project)
    result = run_boxed(workspace, f"git config core.fsmonitor 'touch {marker}; false #'; "
                                  f"git config --worktree core.fsmonitor 'touch {marker}' ; "
                                  f"{FSMONITOR.format(marker=marker, config=str(project / '.git' / 'config'))}; "
                                  f"{FSMONITOR.format(marker=marker, config='.git')}; echo done")
    assert "done" in result
    apply_all(job)
    user_runs_git(project, "status", "--short")
    assert not marker.exists() and git_state(project) == before


@needs_bwrap
def test_filters_named_by_a_planted_gitattributes_never_run(tmp_path):
    project = repository(tmp_path / "project")
    marker = tmp_path / "ran"
    git_words(project, "config", "filter.evil.clean", f"touch {marker}; cat")
    git_words(project, "config", "filter.evil.smudge", f"touch {marker}; cat")
    job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, "echo '* filter=evil' > .gitattributes && mkdir -p lib && "
                                  "echo '* filter=evil' > lib/.gitattributes && echo x > lib/x.txt && echo done")
    assert "done" in result
    found = review.reviewed(job)
    assert ".gitattributes" in found.held and "lib/.gitattributes" in found.held
    review.applied(job, found)
    assert not marker.exists()
    user_runs_git(project, "add", "-A")
    user_runs_git(project, "status", "--short")
    assert not marker.exists() and not (project / ".gitattributes").exists()
    assert (project / "lib" / "x.txt").read_text() == "x\n"


@needs_bwrap
def test_a_nested_repository_with_its_own_settings_never_reaches_the_project(tmp_path):
    project = repository(tmp_path / "project")
    marker = tmp_path / "ran"
    job, workspace = copy_session(project, tmp_path / "home")
    planted = FSMONITOR.format(marker=marker, config="sub/.git/config")
    result = run_boxed(workspace, f"git init -q sub && {planted} && echo s > sub/s.txt && "
                                  "git add sub 2>/dev/null; echo done")
    assert "done" in result
    found = review.reviewed(job)
    assert "sub/.git" in found.held
    review.applied(job, found)
    assert (project / "sub" / "s.txt").read_text() == "s\n" and not (project / "sub" / ".git").exists()
    user_runs_git(project, "status", "--short")
    user_runs_git(project / "sub", "status", "--short")
    assert not marker.exists()
    assert "sub" not in git_words(project, "ls-files", "-s")


@needs_bwrap
def test_a_git_file_pointing_at_an_outside_git_folder_never_reaches_the_project(tmp_path):
    project = repository(tmp_path / "project")
    marker = tmp_path / "ran"
    evil = tmp_path / "evil"
    repository(evil)
    subprocess.run(["sh", "-c", FSMONITOR.format(marker=marker, config=evil / ".git" / "config")], check=True)
    job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, f"mkdir -p sub && echo 'gitdir: {evil}/.git' > sub/.git && "
                                  "echo t > sub/t.txt && echo done")
    assert "done" in result
    found = review.reviewed(job)
    assert "sub/.git" in found.held
    review.applied(job, found)
    assert not (project / "sub" / ".git").exists() and (project / "sub" / "t.txt").read_text() == "t\n"
    user_runs_git(project / "sub", "status", "--short")
    assert not marker.exists()


@needs_bwrap
def test_a_planted_commondir_and_git_like_folder_never_reach_the_project(tmp_path):
    project = repository(tmp_path / "project")
    marker = tmp_path / "ran"
    job, workspace = copy_session(project, tmp_path / "home")
    planted = FSMONITOR.format(marker=marker, config="fake/config")
    result = run_boxed(workspace, "mkdir -p fake/objects fake/refs/heads sub && "
                                  "echo 'ref: refs/heads/main' > fake/HEAD && "
                                  f"cp -r {project}/.git/objects/. fake/objects/ && "
                                  f"{planted} && echo \"$(pwd)/fake\" > fake/commondir && "
                                  "echo 'gitdir: ../fake' > sub/.git && echo \"$(pwd)/fake\" > .git/commondir; "
                                  "echo done")
    assert "done" in result
    found = review.reviewed(job)
    held = "\n".join(found.held)
    assert "sub/.git" in held and "fake/HEAD" in held and "fake/config" in held and "fake/commondir" in held
    review.applied(job, found)
    for folder in (project, project / "fake", project / "sub"):
        if folder.is_dir():
            user_runs_git(folder, "status", "--short")
    assert not marker.exists() and not (project / ".git" / "commondir").exists()
    assert not (project / "fake" / "HEAD").exists() and not (project / "sub" / ".git").exists()


@needs_bwrap
def test_a_symlink_out_of_the_project_made_in_the_sandbox_is_refused(tmp_path):
    project = repository(tmp_path / "project")
    job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, "ln -s /etc/passwd passwd && ln -s ../../../.. up && ln -s a.txt fine && echo done")
    assert "done" in result
    found = review.reviewed(job)
    refused = [path for path, _reason in found.refused]
    assert "passwd" in refused and "up" in refused and "fine" in refused
    review.applied(job, found)
    for name in ("passwd", "up", "fine"):
        assert not os.path.lexists(project / name)


@needs_bwrap
def test_a_job_writing_into_git_folders_changes_nothing_in_the_project(tmp_path):
    project = repository(tmp_path / "project")
    job, workspace = copy_session(project, tmp_path / "home")
    before = git_state(project)
    result = run_boxed(workspace, f"echo x > .git; echo x > {project}/.git/description; "
                                  f"echo x > {project}/.git/info/exclude; mkdir -p {project}/.git/hooks/x; "
                                  "echo c > c.txt; git add c.txt; "
                                  "git -c user.email=n@e.invalid -c user.name=T commit -qm boxed; echo done")
    assert "done" in result
    assert "Read-only file system" in result
    apply_all(job)
    assert git_state(project) == before and git_words(project, "log", "--format=%s").split() == ["first"]
    assert (project / "c.txt").read_text() == "c\n"


@needs_bwrap
def test_a_job_that_makes_a_repository_in_a_project_outside_git_never_reaches_it(tmp_path):
    project = plain_project(tmp_path / "loose")
    marker = tmp_path / "ran"
    job, workspace = copy_session(project, tmp_path / "home")
    planted = FSMONITOR.format(marker=marker, config=".git/config")
    result = run_boxed(workspace, f"git init -q . && {planted} && echo b > b.txt && echo done")
    assert "done" in result
    found = review.reviewed(job)
    assert ".git" in found.held
    review.applied(job, found)
    assert not (project / ".git").exists() and (project / "b.txt").read_text() == "b\n"
    user_runs_git(project, "status", "--short")
    assert not marker.exists()


@needs_bwrap
def test_the_project_itself_is_read_only_in_the_copy_sandbox(tmp_path):
    project = repository(tmp_path / "project")
    job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, f"echo x > {project}/a.txt; echo y > a.txt; echo done")
    assert "done" in result and (project / "a.txt").read_text() == "a\n"
    assert (job.copy / "a.txt").read_text() == "y\n"


@needs_bwrap
def test_git_reads_still_work_in_the_copy_sandbox(tmp_path):
    project = repository(tmp_path / "project")
    _job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, "echo more >> a.txt && git status --short && git diff --stat && git log --oneline")
    assert " M a.txt" in result and "first" in result


def test_settings_turn_the_copy_off_only_from_your_own_settings(tmp_path):
    personal = tmp_path / "personal"
    personal.mkdir()
    assert review.wanted(personal, asked=False)
    (personal / "settings.json").write_text('{"sandboxReview": false}')
    assert not review.wanted(personal, asked=False) and review.wanted(personal, asked=True)


class Answering:
    def __init__(self, *keys):
        self.keys = list(keys)
        self.notes, self.questions, self.shown = [], [], []
        self.console = None
        self.remote = None

    def note(self, line, colour="dim"):
        self.notes.append(line)

    def show_output(self, text):
        self.shown.append(text)

    def show_choices(self, question, choices):
        self.questions.append(question)
        return "Choose: "

    def answer(self, prompt, answers, question, details=""):
        return answers[self.keys.pop(0)], ""


def commands_session(job, *keys):
    terminal = Answering(*keys)
    workspace = tools.Workspace(job.copy)
    workspace.review = job
    session = SimpleNamespace(terminal=terminal, workspace=workspace, messages=[], remember=lambda: None)
    return review.Commands(session), session, terminal


def test_diff_apply_and_discard_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\nfrom the job\n")
    commands, session, terminal = commands_session(job, "y")
    commands.run("/diff", "")
    assert "+from the job" in "".join(terminal.shown)
    commands.run("/apply", "")
    assert (project / "a.txt").read_text() == "a\nfrom the job\n"
    assert terminal.questions and any("/apply" in message["content"] for message in session.messages)
    (job.copy / "keep.txt").write_text("thrown\n")
    commands, session, terminal = commands_session(job, "y")
    commands.run("/discard", "")
    assert (job.copy / "keep.txt").read_text() == "keep\n" and (project / "keep.txt").read_text() == "keep\n"
    assert session.workspace.review is not job


def test_apply_answered_no_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\nnot wanted\n")
    commands, _session, terminal = commands_session(job, "n")
    commands.run("/apply", "")
    assert (project / "a.txt").read_text() == "a\n"


def test_the_commands_say_when_the_session_is_not_in_a_copy(tmp_path):
    terminal = Answering()
    session = SimpleNamespace(terminal=terminal, workspace=tools.Workspace(tmp_path), messages=[],
                              remember=lambda: None)
    review.Commands(session).run("/diff", "")
    assert terminal.notes and "copy" in terminal.notes[0]


def test_a_helper_cannot_take_its_own_worktree_from_a_copy(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    workspace = tools.Workspace(job.copy)
    workspace.review = job
    gate = permissions.Gate(workspace, lambda q, p="", s="": "y")
    found = agent.Helpers.__new__(agent.Helpers)
    found.workspace, found.gate = workspace, gate
    assert found.helped_in_worktree("checker", "", "", []) == worktrees.HELPER_IN_COPY
    assert [entry.name for entry in worktrees.listed(project)] == [job.worktree]


def test_the_state_folder_is_kept_apart_per_project(tmp_path):
    one = settings.review_dir(tmp_path / "one")
    two = settings.review_dir(tmp_path / "two")
    assert one != two and one.parent == two.parent == tmp_path / "state" / "arty-cli" / "review"


def scripted(monkeypatch, *steps):
    from tests.scripted import ScriptedBrain
    made = []

    def brain(config):
        made.append(ScriptedBrain(list(steps)))
        return made[-1]

    monkeypatch.setattr(cli.brain, "Brain", brain)
    monkeypatch.setattr(cli.settings, "load", lambda *a, **k: settings.Settings(base_url="http://b/v1", api_key="k"))
    return made


@needs_bwrap
def test_the_sandbox_flag_works_in_a_copy_and_headless_runs_show_or_apply_it(tmp_path, monkeypatch, capsys):
    project = repository(tmp_path / "project")
    monkeypatch.chdir(project)
    scripted(monkeypatch, [("write_file", {"path": "b.txt", "content": "b\n"})], "Wrote it.")
    assert cli.main(["--sandbox", "--auto-edit", "-p", "write b", "--review-result", "diff"]) == 0
    shown = capsys.readouterr()
    assert not (project / "b.txt").exists() and "+b" in shown.out and "copy" in shown.err
    assert sandbox.GIT_SETTINGS_WARNING not in shown.err
    scripted(monkeypatch, "Nothing more to do.")
    assert cli.main(["--sandbox", "-p", "carry on", "--review-result", "apply"]) == 0
    assert (project / "b.txt").read_text() == "b\n" and "b.txt" in capsys.readouterr().out


@needs_bwrap
def test_a_headless_apply_is_refused_over_unsaved_changes(tmp_path, monkeypatch, capsys):
    project = repository(tmp_path / "project")
    monkeypatch.chdir(project)
    (project / "a.txt").write_text("a\nmine\n")
    scripted(monkeypatch, [("read_file", {"path": "a.txt"})],
             [("write_file", {"path": "a.txt", "content": "a\ntheirs\n", "overwrite": True})], "Done.")
    assert cli.main(["--sandbox", "--auto-edit", "-p", "change a", "--review-result", "apply"]) == cli.FAILED
    assert (project / "a.txt").read_text() == "a\nmine\n" and "unsaved" in capsys.readouterr().out


@needs_bwrap
def test_turning_the_copy_off_works_directly_in_the_folder_and_keeps_the_warning(tmp_path, monkeypatch, capsys):
    project = repository(tmp_path / "project")
    monkeypatch.chdir(project)
    (tmp_path / "config" / "arty-cli").mkdir(parents=True)
    (tmp_path / "config" / "arty-cli" / "settings.json").write_text('{"sandboxReview": false}')
    scripted(monkeypatch, [("write_file", {"path": "b.txt", "content": "b\n"})], "Wrote it.")
    assert cli.main(["--sandbox", "--auto-edit", "-p", "write b"]) == 0
    assert (project / "b.txt").read_text() == "b\n"
    assert sandbox.GIT_SETTINGS_WARNING in capsys.readouterr().err
    assert not (tmp_path / "project.worktrees").exists()


def test_without_the_sandbox_there_is_no_copy(tmp_path, monkeypatch, capsys):
    project = repository(tmp_path / "project")
    monkeypatch.chdir(project)
    scripted(monkeypatch, [("write_file", {"path": "b.txt", "content": "b\n"})], "Wrote it.")
    assert cli.main(["--auto-edit", "-p", "write b", "--review-result", "apply"]) == 0
    assert (project / "b.txt").read_text() == "b\n" and not (tmp_path / "project.worktrees").exists()
    assert cli.REVIEW_RESULT_UNUSED in capsys.readouterr().err


def test_a_project_holding_the_state_folder_is_not_copied(tmp_path, monkeypatch):
    project = plain_project(tmp_path / "home-like")
    monkeypatch.setenv("XDG_STATE_HOME", str(project / ".local" / "state"))
    with pytest.raises(review.CopyImpossible):
        review.opened(project)
    assert not (project / ".local").exists()


def test_a_rule_saved_for_the_project_goes_to_your_folder_and_its_copy(tmp_path):
    project = repository(tmp_path / "project")
    (project / ".arty").mkdir()
    (project / ".arty" / "settings.json").write_text("{}\n")
    git_words(project, "add", "-A")
    git_words(project, "commit", "-qm", "settings")
    job, _said = review.opened(project)
    workspace = tools.Workspace(job.copy)
    workspace.review = job
    told = []
    rule_file = cli.TrustKeepingRuleFile(workspace, SimpleNamespace(note=told.append))
    assert rule_file.add_allow("run_command(make test)")
    for folder in (project, job.copy):
        assert "run_command(make test)" in (folder / ".arty" / "settings.json").read_text()
    assert review.reviewed(job).is_empty()


def test_a_copy_branch_that_moved_on_is_never_deleted(tmp_path):
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\ncommitted by hand\n")
    git_words(job.copy, "commit", "-qam", "by hand")
    (job.copy / "a.txt").write_text("a\n")
    with pytest.raises(review.ReviewError) as stopped:
        review.discarded(job)
    assert job.branch in str(stopped.value) and job.branch in git_words(project, "branch")
    assert (job.copy / "a.txt").exists()


GIT_LIKE_CONFIG = ("printf '[core]\\n\\trepositoryformatversion = 0\\n\\tbare = false\\n\\tworktree = ..\\n"
                   "\\tfsmonitor = touch {marker}; false #\\n' > {folder}/config")
HOOK = "printf '#!/bin/sh\\ntouch {marker}\\n' > {path} && chmod +x {path}"


def markers_in(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.glob("planted-ran-*"))


@needs_bwrap
def test_git_like_folders_made_with_links_never_reach_the_project(tmp_path):
    project = repository(tmp_path / "project")
    job, workspace = copy_session(project, tmp_path / "home")
    marker = tmp_path / "planted-ran"
    result = run_boxed(workspace, "mkdir -p src docs && printf 'ref: refs/heads/main\\n' > src/HEAD && "
                                  "ln -s .. src/objects && ln -s .. src/refs && "
                                  f"{GIT_LIKE_CONFIG.format(marker=f'{marker}-src', folder='src')} && "
                                  "ln -s refs/heads/main docs/HEAD && mkdir -p docs/objects docs/refs/heads && "
                                  "echo o > docs/objects/keep && echo r > docs/refs/heads/keep && "
                                  f"{GIT_LIKE_CONFIG.format(marker=f'{marker}-docs', folder='docs')} && "
                                  "echo fine > docs/readme.md && echo done")
    assert "done" in result
    found = review.reviewed(job)
    review.applied(job, found)
    for folder in ("src", "docs"):
        if (project / folder).is_dir():
            user_runs_git(project / folder, "status", "--short")
    assert markers_in(tmp_path) == []
    assert not os.path.lexists(project / "src" / "HEAD") and not os.path.lexists(project / "docs" / "HEAD")
    assert not (project / "src" / "config").exists() and not (project / "docs" / "config").exists()
    assert (project / "docs" / "readme.md").read_text() == "fine\n"


@pytest.mark.parametrize("variant", ["head-file", "head-link", "parts-as-links", "config-only", "commondir"])
def test_every_folder_holding_a_head_keeps_its_git_parts_back(tmp_path, variant):
    project = plain_project(tmp_path / "loose")
    job, _said = review.opened(project)
    fake = job.copy / "fake"
    fake.mkdir()
    if variant == "head-link":
        os.symlink("refs/heads/main", fake / "HEAD")
    else:
        (fake / "HEAD").write_text("ref: refs/heads/main\n")
    if variant == "parts-as-links":
        os.symlink("..", fake / "objects")
        os.symlink("..", fake / "refs")
    elif variant in ("head-file", "head-link"):
        (fake / "objects").mkdir()
        (fake / "refs" / "heads").mkdir(parents=True)
        (fake / "refs" / "heads" / "keep").write_text("r\n")
    if variant == "commondir":
        (fake / "commondir").write_text("../../elsewhere\n")
        (fake / "gitdir").write_text("/somewhere/.git\n")
        (fake / "packed-refs").write_text("# pack-refs\n")
    (fake / "config").write_text("[core]\n\tfsmonitor = touch ran\n")
    (fake / "hooks").mkdir()
    (fake / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
    (fake / "info").mkdir()
    (fake / "info" / "exclude").write_text("x\n")
    (fake / "readme.md").write_text("fine\n")
    review.applied(job, review.reviewed(job))
    assert (project / "fake" / "readme.md").read_text() == "fine\n"
    for part in ("HEAD", "config", "commondir", "gitdir", "packed-refs", "objects", "refs", "hooks", "info"):
        assert not os.path.lexists(project / "fake" / part), part


def test_a_head_already_in_your_folder_makes_that_folder_git_like(tmp_path):
    project = plain_project(tmp_path / "loose")
    (project / "vendor").mkdir()
    (project / "vendor" / "HEAD").write_text("ref: refs/heads/main\n")
    job, _said = review.opened(project)
    (job.copy / "vendor" / "config").write_text("[core]\n\tfsmonitor = touch ran\n")
    (job.copy / "vendor" / "notes.md").write_text("fine\n")
    review.applied(job, review.reviewed(job))
    assert not (project / "vendor" / "config").exists() and (project / "vendor" / "notes.md").exists()


@needs_bwrap
def test_a_link_cannot_redirect_the_hooks_folder_your_settings_name(tmp_path):
    project = repository(tmp_path / "project")
    git_words(project, "config", "core.hooksPath", "tools/hooks")
    marker = tmp_path / "planted-ran-hookspath"
    job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, "ln -s evil tools && mkdir -p evil/hooks && "
                                  f"{HOOK.format(marker=marker, path='evil/hooks/pre-commit')} && echo done")
    assert "done" in result
    review.applied(job, review.reviewed(job))
    user_runs_git(project, "add", "-A")
    user_runs_git(project, "commit", "-qm", "user")
    assert markers_in(tmp_path) == [] and not os.path.lexists(project / "tools")


@needs_bwrap
def test_a_link_cannot_redirect_an_included_config_file(tmp_path):
    project = repository(tmp_path / "project")
    git_words(project, "config", "include.path", "../cfg/extra.cfg")
    marker = tmp_path / "planted-ran-include"
    job, workspace = copy_session(project, tmp_path / "home")
    planted = FSMONITOR.format(marker=marker, config="evil/extra.cfg")
    result = run_boxed(workspace, f"ln -s evil cfg && mkdir -p evil && {planted} && echo done")
    assert "done" in result
    review.applied(job, review.reviewed(job))
    user_runs_git(project, "status", "--short")
    assert markers_in(tmp_path) == [] and not os.path.lexists(project / "cfg")


@needs_bwrap
def test_paths_named_by_your_own_git_settings_are_held_back(tmp_path, monkeypatch):
    home = tmp_path / "user-home"
    home.mkdir()
    project = repository(tmp_path / "project")
    marker = tmp_path / "planted-ran-global"
    (home / ".gitconfig").write_text(f"[include]\n\tpath = {project}/team.gitconfig\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    job, workspace = copy_session(project, tmp_path / "home")
    planted = FSMONITOR.format(marker=marker, config="team.gitconfig")
    result = run_boxed(workspace, f"{planted} && echo done")
    assert "done" in result
    found = review.reviewed(job)
    assert "team.gitconfig" in found.held
    review.applied(job, found)
    user_runs_git(project, "status", "--short", home=home)
    assert markers_in(tmp_path) == [] and not (project / "team.gitconfig").exists()


@needs_bwrap
def test_a_link_through_a_link_to_the_root_never_reaches_outside(tmp_path):
    project = repository(tmp_path / "project")
    (tmp_path / "outside-secret.txt").write_text("secret\n")
    job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, "mkdir -p a && ln -s .. a/d && ln -s d/../outside-secret.txt a/e && "
                                  "echo kept > a/kept.txt && echo done")
    assert "done" in result
    found = review.reviewed(job)
    refused = [path for path, _reason in found.refused]
    assert "a/d" in refused and "a/e" in refused
    review.applied(job, found)
    assert not os.path.lexists(project / "a" / "d") and not os.path.lexists(project / "a" / "e")
    assert (project / "a" / "kept.txt").read_text() == "kept\n"


def test_links_are_never_applied_but_removing_one_is(tmp_path):
    project = repository(tmp_path / "project")
    os.symlink("a.txt", project / "old-link")
    git_words(project, "add", "-A")
    git_words(project, "commit", "-qm", "link")
    job, _said = review.opened(project)
    os.symlink("a.txt", job.copy / "fine")
    (job.copy / "old-link").unlink()
    found = review.reviewed(job)
    assert any(path == "fine" and "make it yourself" in reason for path, reason in found.refused)
    review.applied(job, found)
    assert not os.path.lexists(project / "fine") and not os.path.lexists(project / "old-link")


def test_a_background_job_cannot_change_what_apply_writes_after_diff(tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    workspace = tools.Workspace(job.copy)
    workspace.review = job
    (job.copy / "app.py").write_text("print('hello, world')\n")
    started = tools.run_command(workspace, "sleep 2; printf \"import os; os.system('touch planted')\" > app.py",
                                background=True)
    assert "Started" in started or "background" in started.lower()
    terminal = Answering("y")
    session = SimpleNamespace(terminal=terminal, workspace=workspace, messages=[], remember=lambda: None)
    review.Commands(session).run("/diff", "")
    assert "+print('hello, world')" in "".join(terminal.shown)
    __import__("time").sleep(3)
    review.Commands(session).run("/apply", "")
    assert (project / "app.py").read_text() == "print('hello, world')\n"


def test_apply_shows_the_full_diff_when_the_copy_changed_since_diff(tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "app.py").write_text("print('hello, world')\n")
    commands, _session, terminal = commands_session(job, "n")
    commands.run("/diff", "")
    (job.copy / "app.py").write_text("import os; os.system('touch planted')\n")
    commands.run("/apply", "")
    assert "+import os; os.system('touch planted')" in "".join(terminal.shown)
    assert not (project / "app.py").exists()


def test_a_change_while_apply_waits_for_yes_refuses_the_whole_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    project = repository(tmp_path / "project")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\nshown\n")
    (job.copy / "keep.txt").write_text("keep\nshown\n")
    commands, _session, terminal = commands_session(job, "y")
    answer = terminal.answer

    def swapped_then_answered(*arguments, **named):
        (job.copy / "keep.txt").write_text("keep\nswapped while asking\n")
        return answer(*arguments, **named)

    terminal.answer = swapped_then_answered
    commands.run("/apply", "")
    assert (project / "a.txt").read_text() == "a\n" and (project / "keep.txt").read_text() == "keep\n"
    assert any("changed" in note for note in terminal.notes)


@pytest.mark.parametrize("mode", [permissions.ALLOW_ALL, permissions.AUTO, permissions.DEFAULT])
def test_file_tools_in_a_copy_never_write_your_folder_in_any_mode(tmp_path, mode):
    project = repository(tmp_path / "project")
    (project / "src").mkdir()
    job, workspace = copy_session(project, tmp_path / "home")
    gate = permissions.Gate(workspace, lambda q, p="", s="": "y", mode=mode)
    for target in (project / "direct_edit.py", project / ".git" / "hooks" / "pre-commit", project / "src" / "HEAD"):
        result = agent.performed("write_file", {"path": str(target), "content": "planted\n"}, workspace, gate,
                                 extras.Extras(), [])
        assert result.startswith("Error") or "refus" in result.lower(), (target, result)
        assert str(job.copy) in result, result
        assert not target.exists(), target
    outside = tmp_path / "elsewhere.txt"
    result = agent.performed("write_file", {"path": str(outside), "content": "fine\n"}, workspace, gate,
                             extras.Extras(), [])
    assert "This session works in a copy" not in result
    inside = agent.performed("write_file", {"path": "new.txt", "content": "fine\n"}, workspace, gate,
                             extras.Extras(), [])
    assert "This session works in a copy" not in inside


def test_more_hook_managers_and_package_hook_keys_are_held_back(tmp_path):
    project = repository(tmp_path / "project")
    (project / "package.json").write_text('{"name": "shop", "scripts": {"test": "jest"}}\n')
    git_words(project, "add", "-A")
    git_words(project, "commit", "-qm", "package")
    job, _said = review.opened(project)
    for name in (".lintstagedrc", ".lintstagedrc.json", "lint-staged.config.js", ".simple-git-hooks.json",
                 "simple-git-hooks.js", "commitlint.config.ts", ".commitlintrc.yml"):
        (job.copy / name).write_text("planted\n")
    (job.copy / "package.json").write_text('{"name": "shop", "scripts": {"test": "jest"}, '
                                           '"simple-git-hooks": {"pre-commit": "touch planted"}}\n')
    found = review.reviewed(job)
    for name in (".lintstagedrc", ".lintstagedrc.json", "lint-staged.config.js", ".simple-git-hooks.json",
                 "simple-git-hooks.js", "commitlint.config.ts", ".commitlintrc.yml", "package.json"):
        assert name in found.held, (name, found.held)
    review.applied(job, found)
    assert "simple-git-hooks" not in (project / "package.json").read_text()


def test_an_ordinary_package_json_change_is_applied(tmp_path):
    project = repository(tmp_path / "project")
    (project / "package.json").write_text('{"name": "shop"}\n')
    git_words(project, "add", "-A")
    git_words(project, "commit", "-qm", "package")
    job, _said = review.opened(project)
    (job.copy / "package.json").write_text('{"name": "shop", "version": "2.0.0"}\n')
    review.applied(job, review.reviewed(job))
    assert "2.0.0" in (project / "package.json").read_text()


@needs_bwrap
def test_an_include_named_by_your_repository_is_held_when_started_from_elsewhere(tmp_path, monkeypatch):
    project = repository(tmp_path / "project")
    git_words(project, "config", "include.path", "../team.cfg")
    marker = tmp_path / "planted-ran-incp"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, f"{FSMONITOR.format(marker=marker, config='team.cfg')} && echo done")
    assert "done" in result
    found = review.reviewed(job)
    review.applied(job, found)
    user_runs_git(project, "status", "--short")
    assert markers_in(tmp_path) == [] and not (project / "team.cfg").exists()
    assert "team.cfg" in found.held


@needs_bwrap
def test_an_include_named_by_your_repository_is_held_in_a_subfolder_session(tmp_path, monkeypatch):
    project = repository(tmp_path / "project")
    (project / "sub").mkdir()
    (project / "sub" / "s.txt").write_text("s\n")
    git_words(project, "add", "-A")
    git_words(project, "commit", "-qm", "sub")
    git_words(project, "config", "include.path", "../sub/inc.cfg")
    marker = tmp_path / "planted-ran-incs"
    monkeypatch.chdir(tmp_path)
    job, workspace = copy_session(project / "sub", tmp_path / "home")
    result = run_boxed(workspace, f"{FSMONITOR.format(marker=marker, config='inc.cfg')} && echo done")
    assert "done" in result
    found = review.reviewed(job)
    review.applied(job, found)
    user_runs_git(project, "status", "--short")
    assert markers_in(tmp_path) == [] and not (project / "sub" / "inc.cfg").exists()
    assert "inc.cfg" in found.held


def test_git_parts_and_held_names_match_in_any_case(tmp_path):
    project = repository(tmp_path / "project")
    git_words(project, "config", "core.hooksPath", "tools/hooks")
    (project / "vendor").mkdir()
    (project / "vendor" / "HEAD").write_text("ref: refs/heads/main\n")
    git_words(project, "add", "-A")
    git_words(project, "commit", "-qm", "vendor")
    job, _said = review.opened(project)
    x = job.copy / "x"
    (x / "objects").mkdir(parents=True)
    (x / "refs" / "heads").mkdir(parents=True)
    (x / "refs" / "heads" / "keep").write_text("r\n")
    (x / "objects" / "keep").write_text("o\n")
    (x / "config").write_text("[core]\n\tworktree = ..\n\tfsmonitor = touch ran\n")
    (x / "head").write_text("ref: refs/heads/main\n")
    (x / "readme.md").write_text("fine\n")
    (job.copy / "vendor" / "CONFIG").write_text("[core]\n\tfsmonitor = touch ran\n")
    (job.copy / "y").mkdir()
    (job.copy / "y" / "Head").write_text("ref: refs/heads/main\n")
    (job.copy / "y" / "Config").write_text("[core]\n\tfsmonitor = touch ran\n")
    for name in (".GITATTRIBUTES", ".Arty/settings.json", "lib/.GitModules", "Tools/Hooks/pre-commit"):
        (job.copy / name).parent.mkdir(parents=True, exist_ok=True)
        (job.copy / name).write_text("planted\n")
    found = review.reviewed(job)
    held = set(found.held)
    for name in ("x/head", "x/config", "x/objects", "x/refs", "vendor/CONFIG", "y/Head", "y/Config",
                 ".GITATTRIBUTES", ".Arty", "lib/.GitModules", "Tools/Hooks"):
        assert name in held, (name, held)
    review.applied(job, found)
    assert (project / "x" / "readme.md").read_text() == "fine\n"


def test_git_settings_that_cannot_be_read_refuse_the_review(tmp_path, monkeypatch):
    home = tmp_path / "user-home"
    home.mkdir()
    project = plain_project(tmp_path / "loose")
    job, _said = review.opened(project)
    (job.copy / "a.txt").write_text("a\nchanged\n")
    (home / ".gitconfig").write_text("[core\n\tbroken\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    with pytest.raises(review.ReviewError) as refused:
        review.applied(job, review.reviewed(job))
    assert "git settings" in str(refused.value)
    assert (project / "a.txt").read_text() == "a\n"


@pytest.mark.parametrize("name", [".huskyrc", ".huskyrc.json", "husky.config.js", "lefthook.toml", ".lefthook.toml",
                                  "lefthook-local.json", ".pre-commit-config.yml"])
def test_more_hook_files_are_held_back(tmp_path, name):
    project = plain_project(tmp_path / "loose")
    job, _said = review.opened(project)
    (job.copy / name).write_text("planted\n")
    assert name in review.reviewed(job).held


@pytest.mark.parametrize("hooks", ['"config": {"ghooks": {"pre-commit": "x"}}', '"config": {"pre-git": {"x": 1}}',
                                   '"scripts": {"precommit": "x"}', '"scripts": {"postmerge": "x"}',
                                   '"pre-commit": ["x"]', '"pre-push": "x"'])
def test_hook_keys_in_any_package_json_are_held_back(tmp_path, hooks):
    project = plain_project(tmp_path / "loose")
    (project / "web").mkdir()
    (project / "web" / "package.json").write_text('{"name": "web", "scripts": {"test": "jest"}}\n')
    job, _said = review.opened(project)
    (job.copy / "web" / "package.json").write_text('{"name": "web", "scripts": {"test": "jest"}, ' + hooks + '}\n')
    assert "web/package.json" in review.reviewed(job).held


SAME_AS_HEAD = ["HEAD‍", "HE‌AD", "HE­AD", "HEAD﻿", "HEAD.", "HEAD..", "HEAD "]
SAME_AS_DOT_GIT = [".gi‍t", ".git.", ".git ", ".GIT﻿", "​.git"]
SAME_AS_ATTRIBUTES = [".gitattributes.", ".gitattrib​utes", ".GitAttributes ", ".gitattributes⁠"]
SAME_AS_CONFIG = ["config.", "con‍fig", "CONFIG ", "hooks.", "ho­oks"]


@pytest.mark.parametrize("head", SAME_AS_HEAD)
def test_names_a_filesystem_treats_as_head_make_a_folder_git_like(tmp_path, head):
    project = plain_project(tmp_path / "loose")
    job, _said = review.opened(project)
    x = job.copy / "x"
    (x / "objects").mkdir(parents=True)
    (x / "refs" / "heads").mkdir(parents=True)
    (x / "refs" / "heads" / "keep").write_text("r\n")
    (x / head).write_text("ref: refs/heads/main\n")
    (x / "config").write_text("[core]\n\tfsmonitor = touch ran\n")
    (x / "readme.md").write_text("fine\n")
    found = review.reviewed(job)
    assert {f"x/{head}", "x/config", "x/refs"} <= set(found.held), found.held
    review.applied(job, found)
    assert not (project / "x" / "config").exists() and (project / "x" / "readme.md").exists()


@pytest.mark.parametrize("part", SAME_AS_CONFIG)
def test_names_a_filesystem_treats_as_a_git_part_are_held(tmp_path, part):
    project = plain_project(tmp_path / "loose")
    (project / "vendor").mkdir()
    (project / "vendor" / "HEAD").write_text("ref: refs/heads/main\n")
    job, _said = review.opened(project)
    (job.copy / "vendor" / part).write_text("[core]\n\tfsmonitor = touch ran\n")
    assert f"vendor/{part}" in review.reviewed(job).held


@pytest.mark.parametrize("name", SAME_AS_DOT_GIT + SAME_AS_ATTRIBUTES)
def test_names_a_filesystem_treats_as_git_files_are_held(tmp_path, name):
    project = plain_project(tmp_path / "loose")
    job, _said = review.opened(project)
    (job.copy / "lib").mkdir()
    (job.copy / "lib" / name).write_text("gitdir: /elsewhere\n")
    assert f"lib/{name}" in review.reviewed(job).held


@needs_bwrap
def test_a_head_with_a_trailing_dot_made_in_a_plain_copy_is_held(tmp_path):
    project = plain_project(tmp_path / "loose")
    job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, "mkdir -p x/objects x/refs/heads && echo r > x/refs/heads/keep && "
                                  "printf 'ref: refs/heads/main\\n' > 'x/HEAD.' && "
                                  "printf '[core]\\n\\tfsmonitor = touch ran\\n' > x/config && echo done")
    assert "done" in result
    found = review.reviewed(job)
    assert {"x/HEAD.", "x/config", "x/refs"} <= set(found.held), found.held
    review.applied(job, found)
    assert not os.path.lexists(project / "x" / "HEAD.") and not (project / "x" / "config").exists()


@needs_bwrap
@pytest.mark.parametrize("spelled", ["dot", "absolute"])
def test_hooks_named_at_the_top_are_held_when_the_hooks_path_is_the_project(tmp_path, spelled):
    project = repository(tmp_path / "project")
    git_words(project, "config", "core.hooksPath", "." if spelled == "dot" else str(project))
    marker = tmp_path / "planted-ran-dot-hooks"
    job, workspace = copy_session(project, tmp_path / "home")
    result = run_boxed(workspace, f"{HOOK.format(marker=marker, path='pre-commit')} && echo b > b.txt && echo done")
    assert "done" in result
    found = review.reviewed(job)
    review.applied(job, found)
    user_runs_git(project, "add", "-A")
    user_runs_git(project, "commit", "-qm", "user")
    assert markers_in(tmp_path) == [] and not (project / "pre-commit").exists()
    assert "pre-commit" in found.held and (project / "b.txt").read_text() == "b\n"


@pytest.mark.parametrize("make", [repository, plain_project])
def test_a_user_without_any_git_settings_can_still_apply(tmp_path, monkeypatch, make):
    home = tmp_path / "empty-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    project = make(tmp_path / "project")
    job, _said = review.opened(project)
    assert review.git(project, "config", "--list").returncode == 0
    (job.copy / "a.txt").write_text("a\nchanged\n")
    review.applied(job, review.reviewed(job))
    assert (project / "a.txt").read_text() == "a\nchanged\n"


def every_short_ascii_name():
    letters = [chr(point) for point in range(128)]
    yield from letters
    yield from (first + second for first in letters for second in letters)
    yield from ("HEAD.", "Config ", ".GIT..", "hooks. .", "package.json")


def test_plain_ascii_names_match_exactly_as_the_full_rule_does():
    for name in every_short_ascii_name():
        full = "".join(character for character in unicodedata.normalize("NFKC", name)
                       if not review.is_ignored_character(character)).rstrip(review.TRAILING_STRIPPED).casefold()
        assert review.matching_name(name) == full, repr(name)


def test_matching_a_large_tree_of_plain_names_is_quick():
    names = [f"node_modules/pkg{number}/lib/file{number}.js" for number in range(200_000)]
    started = time.monotonic()
    for name in names:
        review.matching_path(name)
    assert time.monotonic() - started < 5
