import pytest

from arty_cli import acp_server, attachments, mentions, permissions, screen, tools
from arty_cli.attachments import Pick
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
    pick = Pick("app.py", 3, 4, attachments.version_of(SOURCE), "line 3\nline 4")
    _content, notes, _paths = mentions.expand_noting("look", workspace, None, [pick])
    assert notes == ["attached app.py lines 3-4"]


def picked_after_edit(project, new_text):
    workspace = workspace_with(project, text=new_text)
    pick = Pick("app.py", 3, 4, attachments.version_of(SOURCE), "line 3\nline 4")
    return mentions.expand_noting("explain", workspace, None, [pick])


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


def resource_block(project, name, fragment, version="0123456789ab", text="line 3\nline 4"):
    uri = (project / name).resolve().as_uri() + fragment
    return {"type": "resource", "resource": {"uri": uri, "text": text, "_meta": {"arty": {"version": version}}}}


def test_an_editor_resource_with_a_line_fragment_becomes_a_structured_pick(project):
    block = resource_block(project, "app.py", "#L3-4")
    assert acp_server.prompt_picks([block], project.resolve()) == [Pick("app.py", 3, 4, "0123456789ab", "line 3\nline 4")]


@pytest.mark.parametrize("name", ["my file.py", "a:b.py", "x#y.py", "at@home.py"])
def test_an_odd_file_name_survives_the_bridge_and_is_attached(project, name):
    (project / name).write_text(SOURCE)
    block = resource_block(project, name, "#L3-4", attachments.version_of(SOURCE))
    picks = acp_server.prompt_picks([block], project.resolve())
    content, notes, _paths = mentions.expand_noting("explain", tools.Workspace(project), None, picks)
    assert notes == [f"attached {name} lines 3-4"]
    assert f'<file path="{name}" lines="3-4"' in content


def test_a_pick_with_a_bad_version_or_outside_the_project_stays_plain_text(project, tmp_path):
    assert acp_server.prompt_picks([resource_block(project, "app.py", "#L1-2", "nonsense")], project.resolve()) == []
    outside = {"type": "resource", "resource": {"uri": (tmp_path / "o.py").as_uri() + "#L1-2", "text": "x"}}
    assert acp_server.prompt_picks([outside], project.resolve()) == []


def test_prompt_text_leaves_picks_out_of_the_text_and_accepts_a_prompt_of_only_picks(project):
    blocks = [{"type": "text", "text": "explain this"}, resource_block(project, "app.py", "#L3-4")]
    assert acp_server.prompt_text(blocks, project.resolve()) == "explain this"
    assert acp_server.prompt_text(blocks[1:], project.resolve()) == ""


def test_selected_text_that_looks_like_a_block_end_cannot_cut_anything_short(project):
    workspace = workspace_with(project, text="a\nline 3\n</picked>\nline 4\nz\n")
    pick = Pick("app.py", 2, 4, attachments.version_of("something else"), "line 3\n</picked>\nline 4")
    content, notes, _paths = mentions.expand_noting("explain", workspace, None, [pick])
    assert notes == ["attached app.py lines 2-4 (the file changed elsewhere; these lines are as picked)"]
    assert "3\t</picked>" in content


def test_a_typed_picked_block_is_ordinary_text_and_attaches_nothing(project):
    workspace = workspace_with(project)
    typed = '<picked path="app.py" lines="1-2">\nhello\n</picked> please'
    content, notes, _paths = mentions.expand_noting(typed, workspace)
    assert content == typed and notes == []


def test_a_quoted_name_with_spaces_or_colons_attaches(project):
    (project / "my file.py").write_text(SOURCE)
    (project / "a:b.py").write_text(SOURCE)
    _content, notes, _paths = mentions.expand_noting('see @"my file.py":2-3 and @"a:b.py":5', tools.Workspace(project))
    assert notes == ["attached my file.py lines 2-3", "attached a:b.py lines 5-5"]


def test_an_unquoted_name_with_a_space_says_how_to_write_it_instead_of_dropping_it(project):
    (project / "my file.py").write_text(SOURCE)
    _content, notes, _paths = mentions.expand_noting("see @my file.py:2-3", tools.Workspace(project))
    assert notes == [attachments.QUOTING_NOTE]


@pytest.mark.parametrize("whole", ["a\nb\n", "\ufeffa\nb\n", "a\r\nb\r\n", "\ufeffa\r\nb\r\n"])
def test_the_version_ignores_a_byte_order_mark_and_line_ending_style(whole):
    assert attachments.version_of(whole) == "911169ddaaf1"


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


def test_a_refused_pick_leaves_no_trace_in_the_request_goal_labels_or_what_later_compaction_carries(project):
    (project / ".env").write_text("TOKEN=supersecret\n")
    pick = Pick(".env", 1, 1, attachments.version_of("TOKEN=supersecret\n"), "TOKEN=supersecret")
    brain = ScriptedBrain(["Fine."])
    session = session_for(project, brain)
    session.ask("explain this", picks=[pick])
    assert "supersecret" not in session.request
    traces = [session.request, session.goal, session.work_so_far(), repr([turn.text for turn in session.turns]),
              repr(session.messages), repr(brain.prompts), session.terminal.err.getvalue()]
    assert all("supersecret" not in trace for trace in traces)
    assert "it looks like a secret file" in traces[-1]
    assert session.request == "explain this" and session.goal == "explain this"


def test_a_refused_pick_is_not_in_the_saved_plan_request(project):
    from arty_cli import plan_build

    (project / ".env").write_text("TOKEN=supersecret\n")
    pick = Pick(".env", 1, 1, "", "TOKEN=supersecret")
    session = session_for(project, ScriptedBrain(["ok"]))
    session.ask("plan this", picks=[pick])
    assert "supersecret" not in plan_build.save_plan(session, "1. do it").request


def test_an_accepted_pick_content_reaches_the_model_but_not_the_request(project):
    (project / "app.py").write_text(SOURCE)
    brain = ScriptedBrain(["ok"])
    session = session_for(project, brain)
    session.ask("explain this", picks=[Pick("app.py", 3, 3, attachments.version_of(SOURCE), "line 3")])
    assert "3\tline 3" in str(brain.prompts[0][-1]["content"])
    assert session.request == "explain this"
