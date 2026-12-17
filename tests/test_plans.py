import json

import pytest

from arty_cli import capabilities, permissions, plans, settings, tools

REQUEST = "add a retry to the fetcher"
BODY = "Approach: wrap the call.\n\n1. Read fetcher.py\n2. Add the retry loop\n3. Run the tests\n"


def made_plan(tmp_path, body=BODY, files=("fetcher.py",), plan_model="", request=REQUEST):
    store = plans.Store(plans.store_folder(tmp_path / "proj"))
    return store, store.save(request, files, body, plan_model)


class SizedClient:
    def __init__(self, facts=None, windows=None, refuses_tools=False):
        self.model = "arty/current"
        self.facts = facts or {}
        self.windows = windows or {}
        self.refuses_tools = refuses_tools

    def facts_for_current(self):
        return self.facts.get(self.model)

    def context_tokens(self):
        return self.windows.get(self.model)

    def tools_refused(self):
        return self.refuses_tools


def test_a_saved_plan_lives_in_the_state_folder_and_not_in_the_project(tmp_path):
    store, plan = made_plan(tmp_path)
    assert plan.path.is_file()
    assert settings.state_dir() in plan.path.parents
    assert not (tmp_path / "proj").exists()


def test_a_saved_plan_loads_back_the_same(tmp_path):
    store, plan = made_plan(tmp_path, plan_model="arty/big")
    loaded = store.load(plan.id)
    assert (loaded.request, loaded.files, loaded.body.strip(), loaded.plan_model) == (
        REQUEST, ("fetcher.py",), BODY.strip(), "arty/big")
    assert [step.text for step in loaded.steps] == ["Read fetcher.py", "Add the retry loop", "Run the tests"]
    assert not any(step.done for step in loaded.steps)


def test_the_plan_file_reads_as_plain_markdown_with_a_checklist(tmp_path):
    _store, plan = made_plan(tmp_path)
    text = plan.path.read_text(encoding="utf-8")
    assert "## Request\nadd a retry to the fetcher" in text
    assert "- [ ] 1. Read fetcher.py\n- [ ] 2. Add the retry loop\n- [ ] 3. Run the tests" in text


def test_ticking_a_step_changes_only_that_line_and_keeps_the_users_edits(tmp_path):
    store, plan = made_plan(tmp_path)
    text = plan.path.read_text(encoding="utf-8").replace("Approach: wrap the call.", "Approach: wrap the call twice.")
    plan.path.write_text(text, encoding="utf-8")
    outcome = store.load(plan.id).tick(2)
    after = plan.path.read_text(encoding="utf-8")
    assert "Approach: wrap the call twice." in after
    assert "- [x] 2. Add the retry loop" in after and "- [ ] 1. Read fetcher.py" in after
    assert "step 2" in outcome.lower()
    assert [step.done for step in store.load(plan.id).steps] == [False, True, False]


def test_a_step_the_user_added_by_hand_is_part_of_the_checklist(tmp_path):
    store, plan = made_plan(tmp_path)
    plan.path.write_text(plan.path.read_text(encoding="utf-8").rstrip("\n") + "\n- [ ] 4. Update the changelog\n",
                         encoding="utf-8")
    loaded = store.load(plan.id)
    assert [step.text for step in loaded.steps][-1] == "Update the changelog"
    assert "step 4" in loaded.tick(4).lower()


def test_ticking_a_step_that_does_not_exist_or_is_done_says_so_and_changes_nothing(tmp_path):
    store, plan = made_plan(tmp_path)
    before = plan.path.read_text(encoding="utf-8")
    assert "no step 9" in plan.tick(9).lower()
    assert "no step 0" in plan.tick(0).lower()
    assert plan.path.read_text(encoding="utf-8") == before
    plan.tick(1)
    assert "already" in store.load(plan.id).tick(1).lower()


def test_headings_inside_the_plan_text_do_not_break_reading_the_file(tmp_path):
    body = "## Steps\nsomething\n\n## Files\n\n1. Do a\n2. Do b\n"
    store, plan = made_plan(tmp_path, body=body, request="line\n## Plan\nmore")
    loaded = store.load(plan.id)
    assert loaded.request == "line\n## Plan\nmore"
    assert loaded.body.strip() == body.strip()
    assert [step.text for step in loaded.steps] == ["Do a", "Do b"]
    loaded.tick(2)
    assert [step.done for step in store.load(plan.id).steps] == [False, True]


def test_steps_come_from_a_numbered_list_then_from_bullets_and_skip_nested_items():
    assert plans.steps_in("Intro\n1. one\n   - nested\n2) two\n- bullet\n") == ["one", "two"]
    assert plans.steps_in("- a\n* [ ] b\n- [x] c\n") == ["a", "b", "c"]
    assert plans.steps_in("just prose") == []


def test_there_are_at_most_so_many_steps():
    body = "\n".join(f"{number}. step {number}" for number in range(1, plans.MAX_STEPS + 20))
    assert len(plans.steps_in(body)) == plans.MAX_STEPS


def test_plans_are_listed_newest_first_and_the_latest_is_found(tmp_path):
    store, first = made_plan(tmp_path, request="first")
    second = store.save("second", (), "1. x", "")
    assert [plan.request for plan in store.listed()] == ["second", "first"]
    assert store.latest().id == second.id
    assert store.load("../etc/passwd") is None
    assert plans.Store(plans.store_folder(tmp_path / "other")).latest() is None


def test_the_hand_off_has_the_request_the_plan_the_files_and_the_numbered_steps(tmp_path):
    store, plan = made_plan(tmp_path, files=("fetcher.py", "tests/test_fetcher.py"))
    plan.tick(1)
    message = plans.handoff_message(store.load(plan.id))
    assert message.splitlines()[0] == f"Build from saved plan: {REQUEST}"
    for wanted in (REQUEST, str(plan.path), "- fetcher.py", "- tests/test_fetcher.py", "Approach: wrap the call.",
                   "1. [x] Read fetcher.py", "2. [ ] Add the retry loop", plans.PROGRESS_TOOL):
        assert wanted in message


def test_phase_models_start_empty_and_are_set_one_at_a_time():
    models = plans.PhaseModels()
    assert (models.plan, models.build) == ("", "")
    assert models.with_phase(plans.BUILD, "arty/b").build == "arty/b"
    assert models.with_phase(plans.PLAN, "arty/p").plan == "arty/p"


def test_a_model_that_cannot_use_tools_is_refused_for_either_phase():
    client = SizedClient(facts={"arty/chat": capabilities.ModelFacts(tools=False)})
    for phase in (plans.PLAN, plans.BUILD):
        problem = plans.model_problem(client, "arty/chat", phase, 0)
        assert "arty/chat" in problem and "tools" in problem and phase in problem
    assert client.model == "arty/current"


def test_an_outside_model_that_refuses_tools_is_refused_too():
    assert "tools" in plans.model_problem(SizedClient(refuses_tools=True), "outside/x", plans.BUILD, 0)


def test_a_model_whose_window_cannot_hold_the_hand_off_is_refused():
    client = SizedClient(windows={"arty/tiny": 2_000})
    problem = plans.model_problem(client, "arty/tiny", plans.BUILD, 3_000)
    assert "arty/tiny" in problem and "2,000" in problem
    assert plans.model_problem(SizedClient(windows={"arty/ok": 32_768}), "arty/ok", plans.BUILD, 3_000) == ""


def test_a_model_nothing_is_known_about_is_accepted():
    assert plans.model_problem(SizedClient(), "arty/unknown", plans.PLAN, 0) == ""


def test_the_progress_tool_ticks_the_step_named_and_tolerates_text_numbers(tmp_path):
    store, plan = made_plan(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.plan = plan
    assert plans.record_progress(workspace, {"step": "2"}).startswith("Ticked")
    assert [step.done for step in store.load(plan.id).steps] == [False, True, False]
    assert "number" in plans.record_progress(workspace, {"step": "two"}).lower()
    assert plans.record_progress(workspace, {}).startswith("Error")


def test_the_progress_tool_without_a_plan_says_there_is_none(tmp_path):
    assert "no plan" in plans.record_progress(tools.Workspace(tmp_path), {"step": 1}).lower()


def test_the_progress_tool_is_offered_only_while_a_plan_with_steps_is_being_built(tmp_path):
    workspace = tools.Workspace(tmp_path)
    assert plans.definitions_for(workspace) == []
    _store, plan = made_plan(tmp_path)
    workspace.plan = plan
    assert [item["function"]["name"] for item in plans.definitions_for(workspace)] == [plans.PROGRESS_TOOL]
    _store, bare = made_plan(tmp_path, body="just prose")
    workspace.plan = bare
    assert plans.definitions_for(workspace) == []


class Shown:
    def __init__(self):
        self.lines = []

    def show_activity(self, line):
        self.lines.append(line)


def building(tmp_path):
    store, plan = made_plan(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.plan = plan
    plans.begin_building(workspace)
    return store, plan, workspace


def test_a_final_answer_with_unticked_steps_is_sent_back_naming_them(tmp_path):
    _store, plan, workspace = building(tmp_path)
    plan.tick(1)
    messages, shown = [], Shown()
    assert plans.sent_back(workspace, False, messages, "All done.", shown)
    assert messages[-1]["role"] == "user"
    assert "2. Add the retry loop" in messages[-1]["content"] and "1. Read" not in messages[-1]["content"]
    assert shown.lines


def test_it_is_sent_back_only_so_often_in_one_request(tmp_path):
    _store, _plan, workspace = building(tmp_path)
    messages = []
    sent = [plans.sent_back(workspace, False, messages, "Done.", None) for _ in range(plans.MAX_SEND_BACKS + 2)]
    assert sent == [True] * plans.MAX_SEND_BACKS + [False] * 2
    plans.start_request(workspace)
    assert plans.sent_back(workspace, False, messages, "Done.", None)


@pytest.mark.parametrize("answer", ["Outcome: PARTIAL\nstopped", "Outcome: BLOCKED", "Outcome: UNVERIFIED"])
def test_an_honest_report_is_not_sent_back(tmp_path, answer):
    _store, _plan, workspace = building(tmp_path)
    assert not plans.sent_back(workspace, False, [], answer, None)


def test_nothing_is_sent_back_while_planning_or_with_all_steps_ticked_or_without_a_plan(tmp_path):
    _store, plan, workspace = building(tmp_path)
    assert not plans.sent_back(workspace, True, [], "Done.", None)
    for number in (1, 2, 3):
        plan.tick(number)
    assert not plans.sent_back(workspace, False, [], "Done.", None)
    assert not plans.sent_back(tools.Workspace(tmp_path), False, [], "Done.", None)


def test_the_statement_names_the_unticked_steps_once_and_the_file_records_the_outcome(tmp_path):
    store, plan, workspace = building(tmp_path)
    plan.tick(1)
    statement = plans.statement(workspace, False, "Done.")
    assert "2" in statement and "3" in statement and "1 of 3" in statement
    assert store.load(plan.id).status.startswith("unfinished")
    assert plans.statement(workspace, False, "Done.") == ""


def test_a_fully_ticked_plan_is_recorded_as_built(tmp_path):
    store, plan, workspace = building(tmp_path)
    for number in (1, 2, 3):
        plan.tick(number)
    assert plans.statement(workspace, False, "Done.") == ""
    assert store.load(plan.id).status == plans.BUILT


def test_the_summary_for_scripts_counts_the_ticked_steps(tmp_path):
    _store, plan, workspace = building(tmp_path)
    plan.tick(3)
    assert plans.summary(workspace) == {"id": plan.id, "path": str(plan.path), "steps_done": 1, "steps_total": 3,
                                        "status": plans.BUILDING}
    assert plans.summary(tools.Workspace(tmp_path)) is None
    json.dumps(plans.summary(workspace))


def test_a_decision_to_build_carries_the_mode_to_build_in():
    decision = permissions.build_decision(permissions.AUTO_EDIT)
    assert permissions.is_build_decision(decision)
    assert permissions.build_mode_of(decision) == permissions.AUTO_EDIT
    assert permissions.build_mode_of(permissions.build_decision(permissions.PLAN)) == permissions.DEFAULT
    assert permissions.build_mode_of("build:nonsense") == permissions.DEFAULT
    assert not permissions.is_build_decision(permissions.YES)


def test_the_two_phase_models_load_from_the_settings_file_and_the_environment(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"plan_model": "arty/big", "build_model": "arty/fast"}))
    config = settings.load(path, environ={})
    assert (config.plan_model, config.build_model) == ("arty/big", "arty/fast")
    config = settings.load(path, environ={"ARTY_CLI_PLAN_MODEL": "arty/other"})
    assert (config.plan_model, config.build_model) == ("arty/other", "arty/fast")
    saved = settings.save(settings.Settings(), tmp_path / "plain.json")
    assert "plan_model" not in json.loads(saved.read_text())


@pytest.mark.parametrize("mode", [permissions.DEFAULT, permissions.AUTO_EDIT, permissions.ALLOW_ALL,
                                  permissions.AUTO])
def test_the_file_tools_cannot_rewrite_the_plan_file(tmp_path, mode):
    _store, plan = made_plan(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.plan = plan
    gate = permissions.Gate(workspace, permissions.refuse, mode=mode)
    for name in ("write_file", "edit_file", "multi_edit"):
        refusal = gate.check(name, {"path": str(plan.path), "content": "x", "old_text": "a", "new_text": "b"})
        assert refusal == plans.PLAN_FILE_REFUSAL
    assert gate.check("read_file", {"path": str(plan.path)}) != plans.PLAN_FILE_REFUSAL


def test_a_plan_file_without_a_steps_heading_is_unreadable_not_a_crash(tmp_path):
    store, plan = made_plan(tmp_path)
    text = plan.path.read_text(encoding="utf-8")
    plan.path.write_text(text.replace("## Steps", "## Todo"), encoding="utf-8")
    assert store.load(plan.id) is None
    assert store.listed() == []
    workspace = tools.Workspace(tmp_path)
    workspace.plan = plan
    plans.begin_building(workspace)
    assert not plans.sent_back(workspace, False, [], "Done.", None)
    assert plan.path.name in plans.statement(workspace, False, "Done.")


def test_a_plan_file_with_its_header_lines_removed_still_takes_a_status(tmp_path):
    store, plan = made_plan(tmp_path)
    text = plan.path.read_text(encoding="utf-8")
    plan.path.write_text("# Plan x\n\n" + text[text.index("## Request"):], encoding="utf-8")
    assert plan.set_header(plans.STATUS_KEY, plans.BUILDING) == ""
    assert store.load(plan.id).status == plans.BUILDING


def test_a_plan_file_deleted_during_a_build_is_reported_and_nothing_raises(tmp_path):
    _store, plan, workspace = building(tmp_path)
    plan.path.unlink()
    shown = Shown()
    assert not plans.sent_back(workspace, False, [], "Done.", shown)
    assert shown.lines
    assert "can't be read" in plans.statement(workspace, False, "Done.")
    assert "can't be read" in plan.tick(1)
    assert "can't be read" in plan.set_header(plans.STATUS_KEY, plans.BUILT)
    assert plans.summary(workspace)["steps_total"] == 3


@pytest.mark.parametrize("step", ["²", "٣", "１", "1" * 5000, "-", "1.5"])
def test_a_step_that_is_not_plain_digits_is_refused_without_raising(tmp_path, step):
    _store, plan = made_plan(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.plan = plan
    assert plans.record_progress(workspace, {"step": step}).startswith("Error")


def test_file_names_with_line_breaks_or_control_characters_are_left_out_of_the_plan(tmp_path):
    names = ("ok.py", "a\n## Plan\nINJECTED", "b c.py", "d\x85e.py", "f\x1b[0m.py")
    store, plan = made_plan(tmp_path, files=names)
    loaded = store.load(plan.id)
    assert loaded.files == ("ok.py",)
    assert loaded.body.strip() == BODY.strip()
    assert "INJECTED" not in plans.handoff_message(loaded)


def test_the_progress_tool_is_offered_only_while_steps_remain_and_not_while_planning(tmp_path):
    store, plan = made_plan(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.plan = plan
    assert plans.definitions_for(workspace, planning=True) == []
    for number in (1, 2, 3):
        plan.tick(number)
    assert plans.definitions_for(workspace) == []


def test_ticking_the_last_step_of_an_unfinished_plan_makes_it_built(tmp_path):
    store, plan, workspace = building(tmp_path)
    plan.tick(1)
    plans.statement(workspace, False, "Done.")
    assert store.load(plan.id).status.startswith("unfinished")
    plan.tick(2)
    assert store.load(plan.id).status.startswith("unfinished")
    plan.tick(3)
    assert store.load(plan.id).status == plans.BUILT


def test_ticking_and_status_changes_take_the_file_lock_and_the_write_is_synced(tmp_path, monkeypatch):
    from arty_cli import file_lock
    taken, synced = [], []
    real = file_lock.held

    def recording(path, *rest, **more):
        taken.append(path)
        return real(path, *rest, **more)

    monkeypatch.setattr(file_lock, "held", recording)
    monkeypatch.setattr(plans.os, "fsync", lambda descriptor: synced.append(descriptor))
    _store, plan = made_plan(tmp_path)
    plan.tick(1)
    plan.set_header(plans.STATUS_KEY, plans.BUILDING)
    assert len(taken) == 2 and all(path.parent == plan.path.parent for path in taken)
    assert len(synced) >= 3


def test_the_plans_folders_are_private_to_the_user(tmp_path):
    store, plan = made_plan(tmp_path)
    for folder in (store.folder, store.folder.parent):
        assert folder.stat().st_mode & 0o777 == 0o700


def test_the_file_tools_cannot_rewrite_any_projects_plan_file_even_with_no_plan_attached(tmp_path):
    other = plans.Store(plans.store_folder(tmp_path / "elsewhere")).save("x", (), "1. a", "")
    workspace = tools.Workspace(tmp_path)
    gate = permissions.Gate(workspace, permissions.refuse, mode=permissions.ALLOW_ALL)
    assert gate.check("write_file", {"path": str(other.path), "content": "x"}) == plans.PLAN_FILE_REFUSAL


@pytest.mark.parametrize("attached", [False, True])
@pytest.mark.parametrize("mode", [permissions.DEFAULT, permissions.AUTO_EDIT, permissions.PLAN, permissions.ALLOW_ALL])
def test_a_path_naming_a_user_that_does_not_exist_is_not_a_plan_file_and_does_not_raise(tmp_path, attached, mode):
    store, plan = made_plan(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.plan = plan if attached else None
    gate = permissions.Gate(workspace, permissions.refuse, mode=mode)
    for name in ("write_file", "edit_file", "multi_edit", "notebook_edit"):
        assert gate.check(name, {"path": "~nosuchuser/x"}) != plans.PLAN_FILE_REFUSAL


def test_a_plan_file_is_refused_by_any_spelling_of_its_path(tmp_path, monkeypatch):
    import os
    store, plan = made_plan(tmp_path)
    root = tmp_path / "project"
    (root / "sub").mkdir(parents=True)
    workspace = tools.Workspace(root)
    gate = permissions.Gate(workspace, permissions.refuse, mode=permissions.ALLOW_ALL)
    home = settings.state_dir().parent
    monkeypatch.setenv("HOME", str(home))
    spellings = [str(plan.path), os.path.relpath(plan.path, root), f"~/{plan.path.relative_to(home)}",
                 str(root / "sub" / ".." / os.path.relpath(plan.path, root)),
                 str(plan.path.parent / ".." / plan.path.parent.name / plan.path.name)]
    for spelling in spellings:
        assert gate.check("write_file", {"path": spelling, "content": "x"}) == plans.PLAN_FILE_REFUSAL, spelling


def test_a_plan_file_reached_through_a_link_with_dot_dot_is_refused_like_the_tools_resolve_it(tmp_path):
    store, plan = made_plan(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "link").symlink_to(plan.path.parent)
    workspace = tools.Workspace(root)
    gate = permissions.Gate(workspace, permissions.refuse, mode=permissions.ALLOW_ALL)
    assert gate.check("write_file", {"path": f"link/{plan.path.name}", "content": "x"}) == plans.PLAN_FILE_REFUSAL


def test_code_scripts_are_not_offered_the_plan_progress_tool():
    from arty_cli import agent
    assert plans.PROGRESS_TOOL in agent.NOT_FROM_SCRIPTS


def test_a_plan_file_that_is_not_a_regular_file_or_is_huge_is_unreadable_not_a_hang(tmp_path):
    import os
    store, plan = made_plan(tmp_path)
    fifo = plan.path.parent / "20200101-000000-000000.md"
    os.mkfifo(fifo)
    assert plans.read_plan(fifo) is None
    huge = plan.path.parent / "20200102-000000-000000.md"
    huge.write_text(plan.path.read_text(encoding="utf-8") + "x" * (plans.MAX_PLAN_FILE_BYTES + 1), encoding="utf-8")
    assert plans.read_plan(huge) is None
    link = plan.path.parent / "20200103-000000-000000.md"
    link.symlink_to("/dev/zero")
    assert plans.read_plan(link) is None
    assert [found.id for found in store.listed()] == [plan.id]


def test_ticking_in_a_plans_folder_that_was_deleted_makes_it_private_again(tmp_path):
    import shutil
    store, plan = made_plan(tmp_path)
    shutil.rmtree(store.folder.parent)
    assert "can't be read" in plan.tick(1)
    assert store.folder.stat().st_mode & 0o777 == 0o700
    assert store.folder.parent.stat().st_mode & 0o777 == 0o700


def test_a_parent_folder_that_already_exists_is_left_as_it_was(tmp_path):
    folder = plans.store_folder(tmp_path / "proj")
    folder.parent.mkdir(parents=True)
    folder.parent.chmod(0o755)
    plans.Store(folder).save("x", (), "1. a", "")
    assert folder.parent.stat().st_mode & 0o777 == 0o755
    assert folder.stat().st_mode & 0o777 == 0o700
