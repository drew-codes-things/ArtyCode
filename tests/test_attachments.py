import pytest

from arty_cli import acp_server, attachments, mentions, permissions, screen, tools
from tests.scripted import ScriptedBrain, project, session_for

SOURCE = "".join(f"line {number}\n" for number in range(1, 21))


def workspace_with(folder, name="app.py", text=SOURCE):
    (folder / name).write_text(text)
    return tools.Workspace(folder)


def test_a_request_without_picked_text_is_passed_on_exactly_as_typed(project):
    typed = "build it with care \n"
    assert mentions.expand(typed, tools.Workspace(project)) == typed


def test_a_file_and_line_range_is_attached_with_its_own_line_numbers(project):
    workspace = workspace_with(project)
    content, notes, paths = mentions.expand_noting("explain @app.py:3-5", workspace)
    assert '<file path="app.py" lines="3-5" of="20">\n3\tline 3\n4\tline 4\n5\tline 5\n</file>' in content
    assert "line 6" not in content and "line 2" not in content
    assert notes == ["attached app.py lines 3-5"]
    assert paths == {(project / "app.py").resolve()}


def test_a_single_line_form_attaches_that_line(project):
    content = mentions.expand("what is @app.py:7", workspace_with(project))
    assert '<file path="app.py" lines="7-7" of="20">\n7\tline 7\n</file>' in content


def test_a_range_past_the_end_or_backwards_is_not_attached_and_says_so(project):
    workspace = workspace_with(project)
    _content, notes, _paths = mentions.expand_noting("@app.py:30-40 and @app.py:9-4", workspace)
    assert notes == ["not attached: app.py has only 20 lines", "not attached: app.py lines 9-4 is not a usable range (1 to 2000 lines)"]


def test_a_file_that_is_unchanged_since_it_was_picked_is_attached_as_picked(project):
    workspace = workspace_with(project)
    version = attachments.version_of(SOURCE)
    mention = attachments.range_mention("app.py", 3, 4, version)
    _content, notes, _paths = mentions.expand_noting(f"look {mention}\n\n{attachments.picked_block('app.py', 3, 4, 'line 3' + chr(10) + 'line 4')}", workspace)
    assert notes == ["attached app.py lines 3-4"]


def picked_after_edit(project, new_text):
    version = attachments.version_of(SOURCE)
    workspace = workspace_with(project, text=new_text)
    prompt = attachments.range_mention("app.py", 3, 4, version) + "\n\n" + attachments.picked_block("app.py", 3, 4, "line 3\nline 4")
    return mentions.expand_noting(f"explain {prompt}", workspace)


def test_when_the_picked_lines_moved_the_range_follows_them_and_says_so(project):
    content, notes, _paths = picked_after_edit(project, "new top\nnew top two\n" + SOURCE)
    assert '<file path="app.py" lines="5-6" of="22">\n5\tline 3\n6\tline 4\n</file>' in content
    assert notes == ["attached app.py lines 5-6 (the file changed and the lines moved, so the range was refreshed)"]


def test_when_the_file_changed_elsewhere_the_same_lines_stay(project):
    _content, notes, _paths = picked_after_edit(project, SOURCE + "tail\n")
    assert notes == ["attached app.py lines 3-4 (the file changed elsewhere; these lines are as picked)"]


def test_when_the_picked_text_is_gone_nothing_is_attached_and_the_user_is_asked_to_pick_again(project):
    content, notes, _paths = picked_after_edit(project, SOURCE.replace("line 3", "other").replace("line 4", "else"))
    assert "<file " not in content
    assert notes == ["not attached: app.py changed and app.py lines 3-4 can no longer be found; pick them again"]


def test_when_the_picked_text_now_appears_twice_the_range_is_not_guessed(project):
    _content, notes, _paths = picked_after_edit(project, "top\n" + SOURCE + SOURCE)
    assert notes[0].startswith("not attached: app.py changed")


def test_a_changed_file_with_no_picked_text_attaches_the_current_lines_and_says_so(project):
    workspace = workspace_with(project, text="x\n" + SOURCE)
    _content, notes, _paths = mentions.expand_noting(f"@app.py:3-4#{attachments.version_of(SOURCE)}", workspace)
    assert notes == ["attached app.py lines 3-4 (the file changed since it was picked; its current lines are attached)"]


@pytest.mark.parametrize("name", [".env", "id_rsa", "prod.secret"])
def test_a_secret_file_is_never_attached(project, name):
    workspace = workspace_with(project, name, "TOKEN=abc\n")
    content, notes, _paths = mentions.expand_noting(f"@{name}:1-1", workspace)
    assert "TOKEN" not in content
    assert notes == [f"not attached: {name} lines 1-1: it looks like a secret file"]


def test_a_file_the_project_ignores_is_never_attached(project):
    (project / ".gitignore").write_text("build/\n")
    (project / "build").mkdir()
    workspace = workspace_with(project, "build/out.txt", "generated\n")
    content, notes, _paths = mentions.expand_noting("@build/out.txt:1-1", workspace)
    assert "generated" not in content and "the project ignores it" in notes[0]


def test_a_file_outside_the_project_is_never_attached(project, tmp_path):
    (tmp_path / "outside.txt").write_text("hidden\n")
    content, notes, _paths = mentions.expand_noting("@../outside.txt:1-1", tools.Workspace(project))
    assert "hidden" not in content and "not a file inside the project" in notes[0]


def test_a_read_rule_that_forbids_the_file_stops_the_attachment(project):
    workspace = workspace_with(project)
    content, notes, _paths = mentions.expand_noting("@app.py:1-2", workspace, lambda relative: relative == "app.py")
    assert "<file " not in content and "a rule forbids reading it" in notes[0]


def test_an_editor_resource_with_a_line_fragment_becomes_a_range_and_its_picked_text(project):
    resource = {"uri": (project / "app.py").resolve().as_uri() + "#L3-4", "text": "line 3\nline 4", "_meta": {"arty": {"version": "0123456789ab"}}}
    text = acp_server.picked_range_text(resource, project.resolve())
    assert text == "@app.py:3-4#0123456789ab\n\n" + attachments.picked_block("app.py", 3, 4, "line 3\nline 4")


def test_an_editor_resource_with_a_bad_version_or_outside_the_project_stays_plain_text(project, tmp_path):
    inside = (project / "app.py").resolve().as_uri() + "#L1-2"
    assert acp_server.picked_range_text({"uri": inside, "text": "x", "_meta": {"arty": {"version": "nonsense"}}}, project.resolve()) == ""
    assert acp_server.picked_range_text({"uri": (tmp_path / "o.py").as_uri() + "#L1-2", "text": "x"}, project.resolve()) == ""


def test_prompt_text_carries_the_attachment_through_the_agent_protocol(project):
    blocks = [{"type": "text", "text": "explain this"},
              {"type": "resource", "resource": {"uri": (project / "app.py").resolve().as_uri() + "#L3-4", "text": "line 3\nline 4"}}]
    text = acp_server.prompt_text(blocks, project.resolve())
    assert text.startswith("explain this\n\n@app.py:3-4\n\n<picked")


def test_the_session_shows_what_it_attached_before_the_model_is_asked_and_counts_the_file_as_touched(project):
    (project / "app.py").write_text(SOURCE)
    brain = ScriptedBrain(["It prints lines."])
    session = session_for(project, brain)
    session.ask("explain @app.py:2-3")
    shown = session.terminal.err.getvalue()
    assert "attached app.py lines 2-3" in shown
    assert "2\tline 2\n3\tline 3" in str(brain.prompts[0][-1]["content"])
    assert (project / "app.py").resolve() in session.touched


def test_change_it_goes_through_the_normal_approval_and_a_no_leaves_the_file_alone(project, monkeypatch):
    (project / "app.py").write_text(SOURCE)
    edit = ("edit_file", {"path": "app.py", "old_string": "line 3", "new_string": "changed 3"})
    brain = ScriptedBrain([[edit], "Not changed."])
    session = session_for(project, brain, mode=permissions.DEFAULT)
    asked = []
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    session.terminal.asked = lambda prompt: asked.append(prompt) or "n"
    session.ask("change @app.py:3-3 to say changed 3")
    assert asked and (project / "app.py").read_text() == SOURCE


def test_change_it_when_approved_edits_the_attached_file_once(project, monkeypatch):
    (project / "app.py").write_text(SOURCE)
    edit = ("edit_file", {"path": "app.py", "old_string": "line 3", "new_string": "changed 3"})
    session = session_for(project, ScriptedBrain([[edit], "Changed."]), mode=permissions.DEFAULT)
    asked = []
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    session.terminal.asked = lambda prompt: asked.append(prompt) or "y"
    session.ask("change @app.py:3-3 to say changed 3")
    assert asked and "changed 3" in (project / "app.py").read_text()
