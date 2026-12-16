import io

from arty_cli import chat_session, cli, permissions, sessions, tools
from tests.scripted import ScriptedBrain, project, with_auto_sandbox

assert project


def session_in(folder, mode, answer="y", err=None):
    workspace = tools.Workspace(folder)
    err = err if err is not None else io.StringIO()
    terminal = cli.Terminal(io.StringIO(), err)
    asked = []

    def ask(question, preview="", scope=""):
        asked.append(question)
        return answer

    gate = permissions.Gate(workspace, ask, mode=mode)
    saved = sessions.Store(folder.parent / "sessions").start(folder)
    session = cli.Session(ScriptedBrain([]), workspace, gate, terminal, saved)
    return session, asked, err


def changed_then_undone(session, folder):
    path = folder / "a.py"
    path.write_text("x = 1\n")
    tools.read_file(session.workspace, "a.py")
    tools.edit_file(session.workspace, "a.py", "x = 1", "x = 2")
    session.undo()
    assert path.read_text() == "x = 1\n"
    return path


def test_redo_puts_the_undone_change_back(project):
    session, asked, err = session_in(project, permissions.ALLOW_ALL)
    path = changed_then_undone(session, project)
    session.redo()
    assert path.read_text() == "x = 2\n"
    assert "Redid" in err.getvalue()


def test_redo_can_be_undone_again(project):
    session, _asked, _err = session_in(project, permissions.ALLOW_ALL)
    path = changed_then_undone(session, project)
    session.redo()
    session.undo()
    assert path.read_text() == "x = 1\n"


def test_redo_recreates_a_file_that_undo_removed(project):
    session, _asked, _err = session_in(project, permissions.ALLOW_ALL)
    tools.write_file(session.workspace, "new.py", "y = 1\n")
    session.undo()
    assert not (project / "new.py").exists()
    session.redo()
    assert (project / "new.py").read_text() == "y = 1\n"


def test_nothing_to_redo_says_so(project):
    session, _asked, err = session_in(project, permissions.ALLOW_ALL)
    session.redo()
    assert tools.NOTHING_TO_REDO in err.getvalue()


def test_a_new_change_clears_the_redo_history(project):
    session, _asked, err = session_in(project, permissions.ALLOW_ALL)
    path = changed_then_undone(session, project)
    tools.read_file(session.workspace, "a.py")
    tools.edit_file(session.workspace, "a.py", "x = 1", "x = 3")
    session.redo()
    assert path.read_text() == "x = 3\n"
    assert tools.NOTHING_TO_REDO in err.getvalue()


def test_redo_is_refused_when_the_file_changed_since_the_undo(project):
    session, _asked, err = session_in(project, permissions.ALLOW_ALL)
    path = changed_then_undone(session, project)
    path.write_text("x = 99\n")
    session.redo()
    assert path.read_text() == "x = 99\n"
    assert "changed again" in err.getvalue()


def test_redo_is_refused_in_plan_mode(project):
    session, _asked, err = session_in(project, permissions.ALLOW_ALL)
    path = changed_then_undone(session, project)
    session.gate.mode = permissions.PLAN
    session.redo()
    assert path.read_text() == "x = 1\n"
    assert "Plan mode" in err.getvalue()


def test_redo_asks_in_the_default_mode_and_respects_a_no(project):
    session, asked, _err = session_in(project, permissions.DEFAULT, answer="n")
    path = changed_then_undone(session, project)
    session.redo()
    assert asked and path.read_text() == "x = 1\n"


def test_redo_in_default_mode_goes_ahead_on_a_yes(project):
    session, asked, _err = session_in(project, permissions.DEFAULT, answer="y")
    path = changed_then_undone(session, project)
    session.redo()
    assert asked and path.read_text() == "x = 2\n"


def test_redo_in_auto_never_asks(project):
    session, asked, _err = session_in(project, permissions.AUTO)
    with_auto_sandbox(session.workspace)
    path = changed_then_undone(session, project)
    session.redo()
    assert not asked and path.read_text() == "x = 2\n"


def test_redo_in_auto_leaves_alone_what_auto_may_not_write(project):
    session, asked, err = session_in(project, permissions.AUTO)
    with_auto_sandbox(session.workspace)
    hook = project / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True)
    hook.write_text("old\n")
    tools.read_file(session.workspace, ".git/hooks/pre-commit")
    tools.edit_file(session.workspace, ".git/hooks/pre-commit", "old", "new")
    session.undo()
    session.redo()
    assert not asked and hook.read_text() == "old\n"
    assert permissions.AUTO_LEFT_ALONE_LEAD in err.getvalue()


def test_redo_is_listed_in_the_help():
    names = [name for _heading, rows in chat_session.HELP_GROUPS for name in rows]
    assert "/redo" in names


def test_the_slash_command_is_dispatched(project):
    session, _asked, err = session_in(project, permissions.ALLOW_ALL)
    assert session.command("/redo")
    assert tools.NOTHING_TO_REDO in err.getvalue()


def test_rewinding_files_clears_the_redo_history(project):
    session, _asked, _err = session_in(project, permissions.ALLOW_ALL)
    (project / "a.py").write_text("x = 1\n")
    tools.read_file(session.workspace, "a.py")
    tools.edit_file(session.workspace, "a.py", "x = 1", "x = 2")
    session.files_back_to(0)
    assert session.workspace.next_redo() is None
