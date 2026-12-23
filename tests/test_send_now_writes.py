import threading
import time
from contextlib import contextmanager

import pytest

from arty_cli import agent, extras, finish, helpers, permissions, pullrequests, tools, worktrees
from tests.scripted import ScriptedBrain, call_of, project, session_for
from tests.test_agent import Screen, StubHub
from tests.test_send_now import (CTRL_X, git, leave_after, live_interface, pressed_during, talk, wait_to_be_stopped)
from tests.test_tui import ESCAPE, PATIENCE_SECONDS, plain, started, until

assert project and started
HELPER_PROMPT = "You change files."
COMMIT = "git add a.txt && git -c user.name=t -c user.email=t@example.com commit -qm one"
WRITES = [("write_file", {"path": "a.txt", "content": "whole\n"}), ("write_file", {"path": "b.txt", "content": "never\n"})]
SLOW_WRITE_SECONDS = 0.3


class TeamBrain(ScriptedBrain):
    def __init__(self, steps, helper_steps):
        super().__init__(steps)
        self.helper_steps = {task: list(steps) for task, steps in helper_steps.items()}

    def reply(self, messages, tools, on_text):
        if HELPER_PROMPT not in str(messages[0]["content"]):
            return super().reply(messages, tools, on_text)
        waiting = self.helper_steps[messages[1]["content"]]
        return self.reply_for(waiting.pop(0) if waiting else "Done.")


def handed_to_helpers(*tasks, **options):
    return [("helper", {"name": "writer", "task": task, **options}) for task in tasks]


def team_session(folder, brain):
    writer = helpers.Helper("writer", "Changes files", HELPER_PROMPT, ("read_file", "write_file", "run_command"), "yours")
    return session_for(folder, brain, extras=extras.Extras(helpers={"writer": writer}))


def committed_project(folder):
    git(folder, "init", "-q")
    (folder / "a.txt").write_text("alpha\n")
    git(folder, "add", "a.txt")
    git(folder, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "start")
    hook = folder / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch '{folder}/started'\nsleep 1\n")
    hook.chmod(0o755)


def begun_when_exists(path):
    begun = threading.Event()
    threading.Thread(target=lambda: until(path.exists) and begun.set(), daemon=True).start()
    return begun


def sent_during(folder, brain, begun, request="go", make_session=team_session):
    seen = []
    with live_interface(folder) as (interface, typed):
        brain.steps.append(leave_after(interface, "Done."))
        presser = pressed_during(interface, typed, begun, seen)
        session = make_session(folder, brain)
        interface.submit(request)
        talk(session, interface)
        presser.join(PATIENCE_SECONDS)
    assert brain.prompts[-1][-1]["content"] == "next thing"
    return seen[0], session


def slow_writes(monkeypatch, begun):
    real_write = tools.write_text_beneath

    def slow_write(path, text, root=None):
        begun.set()
        time.sleep(SLOW_WRITE_SECONDS)
        real_write(path, text, root)

    monkeypatch.setattr(tools, "write_text_beneath", slow_write)


def test_an_edit_by_one_helper_is_finished_first_and_its_next_one_never_starts(project, monkeypatch):
    begun = threading.Event()
    slow_writes(monkeypatch, begun)
    brain = TeamBrain([handed_to_helpers("one")], {"one": [WRITES]})
    line, _session = sent_during(project, brain, begun)
    assert "finishing the edit, then sending" in line
    assert (project / "a.txt").read_text() == "whole\n" and not (project / "b.txt").exists()


@pytest.mark.parametrize("command", [COMMIT, f"bash -c '{COMMIT}'"])
@pytest.mark.parametrize("options", [{}, {"worktree": True}])
def test_a_commit_by_one_helper_is_finished_first(project, command, options):
    committed_project(project)
    change = ("write_file", {"path": "a.txt", "content": "beta\n", "overwrite": True})
    steps = [[("read_file", {"path": "a.txt"})], [change], [("run_command", {"command": command})]]
    brain = TeamBrain([handed_to_helpers("one", **options)], {"one": steps})
    line, _session = sent_during(project, brain, begun_when_exists(project / "started"))
    assert "finishing the commit, then sending" in line
    place = worktrees.listed(project)[0].path if options else project
    assert git(place, "log", "--format=%s").split() == ["one", "start"]
    assert git(place, "status", "--porcelain", "a.txt") == ""


def test_edits_by_several_helpers_are_all_finished_first_and_no_new_one_starts(project, monkeypatch):
    begun = threading.Event()
    under_way = []
    real_change, real_write = tools.changed_file, tools.write_text_beneath

    def change_together(workspace, name, arguments):
        under_way.append(arguments["path"])
        assert until(lambda: len(under_way) >= 2)
        begun.set()
        return real_change(workspace, name, arguments)

    def write_slowly(path, text, root=None):
        time.sleep(SLOW_WRITE_SECONDS if path.name == "a.txt" else 4 * SLOW_WRITE_SECONDS)
        real_write(path, text, root)

    monkeypatch.setattr(tools, "changed_file", change_together)
    monkeypatch.setattr(tools, "write_text_beneath", write_slowly)
    found = []
    second = [[("write_file", {"path": "c.txt", "content": "whole too\n"})]]
    brain = TeamBrain([handed_to_helpers("one", "two")], {"one": [WRITES], "two": second})
    real_reply = brain.reply_for
    monkeypatch.setattr(brain, "reply_for", lambda step: found.append(sorted(
        path.name for path in project.glob("*.txt"))) or real_reply(step))
    sent_during(project, brain, begun)
    time.sleep(SLOW_WRITE_SECONDS)
    assert found[-1] == ["a.txt", "c.txt"] and not (project / "b.txt").exists()
    assert (project / "c.txt").read_text() == "whole too\n" and sorted(under_way) == ["a.txt", "c.txt"]


class SlowHub(StubHub):
    def __init__(self, begun):
        super().__init__()
        self.begun, self.finished = begun, []

    def run(self, name, arguments):
        self.begun.set()
        time.sleep(1)
        self.finished.append(name)
        return f"{name} ran"


@pytest.mark.parametrize("tool, is_finished", [("mcp__notes__delete", True), ("mcp__notes__find", False)])
def test_only_a_server_tool_that_may_change_something_is_finished_first(project, tool, is_finished):
    begun = threading.Event()
    hub = SlowHub(begun)
    line, _session = sent_during(project, ScriptedBrain([[(tool, {})]]), begun, make_session=lambda folder, brain:
                                 session_for(folder, brain, extras=extras.Extras(hub=hub)))
    assert (hub.finished == [tool]) is is_finished
    assert ("finishing the tool call, then sending" in line) is is_finished


def test_escape_stops_the_edit_of_a_helper_at_once(project, monkeypatch):
    begun, finished = threading.Event(), []

    def stuck_write(path, _text, root=None):
        begun.set()
        time.sleep(PATIENCE_SECONDS)
        finished.append(path)

    monkeypatch.setattr(tools, "write_text_beneath", stuck_write)
    with live_interface(project) as (interface, typed):
        brain = TeamBrain([handed_to_helpers("one")], {"one": [WRITES]})
        session = team_session(project, brain)

        def press():
            assert begun.wait(PATIENCE_SECONDS)
            typed.send_text(ESCAPE)
            assert until(lambda: not interface.busy, PATIENCE_SECONDS / 2)
            interface.leaving = True

        presser = threading.Thread(target=press)
        presser.start()
        interface.submit("go")
        talk(session, interface)
        presser.join(PATIENCE_SECONDS)
    assert finished == [] and not (project / "a.txt").exists()


class Holds:
    def __init__(self):
        self.held = []

    @contextmanager
    def finishing(self, what):
        self.held.append(what)
        try:
            yield
        finally:
            self.held.remove(what)


@pytest.fixture
def watched(tmp_path):
    workspace, holds = tools.Workspace(tmp_path), Holds()
    workspace.finishing = holds.finishing
    return workspace, holds


def result_in(workspace, name, arguments, answer="y", offered=()):
    gate = permissions.Gate(workspace, lambda question, preview="", scope="": answer)
    runner = agent.Helpers(ScriptedBrain([]), workspace, gate, Screen(), extras.NONE)
    runner.offered = [*tools.DEFINITIONS, *offered]
    return agent.result_of(call_of(1, name, arguments), runner, True, [], extras.NONE)


def test_putting_the_edits_back_is_held_as_an_edit(watched, monkeypatch):
    workspace, holds = watched
    during = []
    monkeypatch.setattr(finish, "undo_edits", lambda _workspace: during.extend(holds.held) or "Back.")
    assert result_in(workspace, finish.UNDO_TOOL, {}, offered=[agent.UNDO_DEFINITION]).startswith("Back.")
    assert during == [agent.EDIT] and holds.held == []


def test_a_pull_request_is_held_from_the_yes_and_not_while_it_asks(watched, monkeypatch):
    workspace, holds = watched
    seen = []

    def opened(_workspace, confirm, _arguments):
        seen.append(list(holds.held))
        assert confirm("Publish it?") is None
        seen.append(list(holds.held))
        return "Opened."

    monkeypatch.setattr(pullrequests, "run", opened)
    result_in(workspace, pullrequests.TOOL, {"action": "open"}, offered=[pullrequests.DEFINITION])
    assert seen == [[], [agent.GIT_STEP]] and holds.held == []


def test_a_helpers_worktree_is_held_while_it_is_made_and_put_away_and_not_between(project, monkeypatch):
    committed_project(project)
    workspace, holds, seen = tools.Workspace(project), Holds(), {}
    workspace.finishing = holds.finishing

    def noting(name, real):
        def run(*arguments):
            seen[name] = list(holds.held)
            return real(*arguments)

        return run

    monkeypatch.setattr(worktrees, "helper_worktree", noting("start", worktrees.helper_worktree))
    monkeypatch.setattr(worktrees, "helper_finished", noting("end", worktrees.helper_finished))
    gate = permissions.Gate(workspace, permissions.refuse, mode=permissions.ALLOW_ALL)
    runner = agent.Helpers(ScriptedBrain([]), workspace, gate, Screen(), extras.NONE)
    monkeypatch.setattr(runner, "helped", noting("work", lambda *_arguments: "Done."))
    assert runner.helped_in_worktree("writer", HELPER_PROMPT, "one", []).startswith("Done.")
    assert seen == {"start": [agent.GIT_STEP], "work": [], "end": [agent.GIT_STEP]} and holds.held == []


def test_a_stopped_helper_starts_nothing_more_from_the_same_reply(watched):
    workspace, holds = watched
    gate = permissions.Gate(workspace, permissions.refuse, mode=permissions.ALLOW_ALL)
    runner = agent.Helpers(ScriptedBrain([]), workspace, gate, Screen(), extras.NONE, threading.Event())
    runner.offered = tools.DEFINITIONS
    runner.stopped.set()
    with pytest.raises(agent.HelperStopped):
        agent.result_of(call_of(1, *WRITES[0]), runner, False, [], extras.NONE)
    assert not (workspace.root / "a.txt").exists() and holds.held == []


def test_your_own_commit_is_finished_shown_and_told_like_any_other(project):
    committed_project(project)
    (project / "a.txt").write_text("beta\n")
    line, session = sent_during(project, ScriptedBrain([]), begun_when_exists(project / "started"),
                                f"!{COMMIT} && echo landed", session_for)
    assert "finishing the commit, then sending" in line and "landed\n\n[exit code 0]" in session.terminal.out.getvalue()
    assert "Stopped." not in session.terminal.err.getvalue()
    told = [str(message["content"]) for message in session.messages]
    assert any("landed\n\n[exit code 0]" in content for content in told)
    assert git(project, "log", "--format=%s").split() == ["one", "start"]


def test_your_own_plain_command_is_stopped(project):
    _line, session = sent_during(project, ScriptedBrain([]), begun_when_exists(project / "started"),
                                 "!touch started; sleep 3; touch finished", session_for)
    assert "Stopped." in session.terminal.err.getvalue()
    time.sleep(3)
    assert not (project / "finished").exists()


def test_a_summary_you_asked_for_is_stopped(project, monkeypatch):
    begun = threading.Event()

    def slow_summary(*_arguments, **_options):
        begun.set()
        wait_to_be_stopped()

    def session_with_slow_summary(folder, brain):
        session = session_for(folder, brain)
        monkeypatch.setattr(session, "hand_off", slow_summary)
        return session

    _line, session = sent_during(project, ScriptedBrain([]), begun, "/compact", session_with_slow_summary)
    assert "Stopped." in session.terminal.err.getvalue()


class LockWithALateInterrupt:
    def __init__(self, lock):
        self.lock, self.left = lock, 1

    def __enter__(self):
        if self.left:
            self.left -= 1
            raise KeyboardInterrupt
        return self.lock.__enter__()

    def __exit__(self, *details):
        return self.lock.__exit__(*details)


def interrupted_late(interface):
    interface.lock = LockWithALateInterrupt(interface.lock)


def without_an_interrupt(action):
    try:
        action()
    except KeyboardInterrupt:
        pytest.fail("the late interrupt got out")


def test_a_cut_that_lands_just_after_the_step_ended_is_not_felt(started):
    interface, _typed = started
    interface.can_cut = interface.cut_sent = True
    interrupted_late(interface)
    without_an_interrupt(interface.close_to_cuts)
    assert not interface.can_cut and not interface.cut_sent


def test_an_escape_that_lands_just_after_the_step_ended_still_stops(started):
    interface, _typed = started
    interface.can_cut = True
    interrupted_late(interface)
    with pytest.raises(KeyboardInterrupt):
        interface.close_to_cuts()
    assert not interface.can_cut


def test_an_interrupt_that_lands_as_the_work_ends_leaves_arty_ready(started):
    interface, _typed = started
    interface.busy = True
    interrupted_late(interface)
    without_an_interrupt(interface.finish_work)
    assert not interface.busy and interface.lock.left == 0


def test_a_local_send_stops_the_run_of_requests_from_another_device(project, monkeypatch):
    session, asked = session_for(project, ScriptedBrain([])), []

    class Message:
        by, text = "phone", "from the phone"

    class Bridge:
        ended = False

        def take_notices(self):
            return []

        def next_message(self):
            return Message() if len(asked) < 2 else None

    class Console:
        def sends_first(self):
            return bool(asked)

    monkeypatch.setattr(session, "ask", asked.append)
    session.remote, session.terminal.console = Bridge(), Console()
    session.run_remote_requests()
    assert asked == ["from the phone"]


def test_a_write_begun_while_a_send_waits_is_told_on_the_line_and_waited_for(started):
    interface, typed = started
    with interface.working(), interface.interruptible():
        with interface.finishing(agent.EDIT):
            with interface.finishing(agent.COMMIT):
                typed.send_text(f"first{CTRL_X}")
                assert until(lambda: "finishing the edit and the commit, then sending" in plain(interface.queued_text()))
            assert "finishing the edit, then sending" in plain(interface.queued_text())
            with interface.finishing(agent.COMMIT):
                pass
            assert interface.interrupted == []
        assert interface.interrupted == [True]
