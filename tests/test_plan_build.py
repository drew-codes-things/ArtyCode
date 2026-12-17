import io
import json

import pytest

from arty_cli import capabilities, cli, chat_session, permissions, plan_build, plans, screen, sessions, settings
from tests.scripted import ScriptedBrain, project, session_for

PLAN_TEXT = "Approach: wrap the call.\n\n1. Read a.py\n2. Add the retry loop\n3. Run the tests\n"
REQUEST = "add a retry to a.py"
LEAK_IN_FILE = "LEAKED_CONTENT"
PLANNING_TALK = "PLANNING-CHAT-TALK"
EARLIER_CHATTER = "ZEBRA-CHATTER"


class PhaseBrain(ScriptedBrain):
    def __init__(self, steps, facts=None, windows=None, **options):
        super().__init__(steps, **options)
        self.model = "arty/base"
        self.facts = facts or {}
        self.windows = windows or {}
        self.models_used = []

    def reply(self, messages, tools, on_text):
        self.models_used.append(self.model)
        return super().reply(messages, tools, on_text)

    def facts_for_current(self):
        return self.facts.get(self.model)

    def context_tokens(self):
        return self.windows.get(self.model, self.window)


def build_decision(mode=permissions.ALLOW_ALL):
    return permissions.build_decision(mode)


def planning_steps(extra=()):
    return [[("read_file", {"path": "a.py"})], [("present_plan", {"plan": PLAN_TEXT})], PLANNING_TALK, *extra]


def tick_all():
    return [[("plan_progress", {"step": 1}), ("plan_progress", {"step": 2}), ("plan_progress", {"step": 3})],
            "Built it."]


def planning_session(project, brain, mode=permissions.PLAN, decision=None, **options):
    (project / "a.py").write_text(f"{LEAK_IN_FILE} = 1\n", encoding="utf-8")
    session = session_for(project, brain, mode=mode, **options)
    session.gate.review = lambda plan: (decision or build_decision(), "")
    return session


def notes_of(session) -> str:
    return session.terminal.err.getvalue()


def store_of(project) -> plans.Store:
    return plans.Store(plans.store_folder(project))


def test_building_starts_a_fresh_conversation_that_holds_only_the_hand_off(project):
    brain = PhaseBrain(planning_steps(tick_all()))
    brain.steps.insert(0, "Chatted.")
    session = planning_session(project, brain)
    session.ask(EARLIER_CHATTER)
    planning_id = session.saved.id
    session.ask(REQUEST)
    plan = store_of(project).latest()
    assert session.saved.id != planning_id
    assert session.saved.plan == plan.id
    assert session.messages[0]["role"] == "system"
    first = session.messages[1]
    assert first["role"] == "user" and first["content"].splitlines()[0] == f"Build from saved plan: {REQUEST}"
    for wanted in (REQUEST, "a.py", "Add the retry loop", str(plan.path)):
        assert wanted in first["content"]
    everything = json.dumps(session.messages)
    for leaked in (LEAK_IN_FILE, PLANNING_TALK, EARLIER_CHATTER):
        assert leaked not in everything
    assert [message["role"] for message in session.messages[:2]] == ["system", "user"]


def test_the_planning_conversation_is_kept_and_the_build_session_links_the_plan_for_resume(project):
    brain = PhaseBrain(planning_steps(tick_all()))
    session = planning_session(project, brain)
    planning_id = session.saved.id
    session.ask(REQUEST)
    store = sessions.Store(settings.config_dir() / chat_session.SESSIONS_FOLDER)
    resumed = store.load(project, session.saved.id)
    assert resumed.plan == store_of(project).latest().id
    assert store.load(project, planning_id) is None or store.load(project, planning_id).plan == ""
    again = planning_session(project, PhaseBrain([]), mode=permissions.DEFAULT, saved=resumed)
    assert again.workspace.plan is not None and again.workspace.plan.id == resumed.plan


def test_a_resumed_session_whose_plan_file_is_gone_says_so(project):
    brain = PhaseBrain(planning_steps(tick_all()))
    session = planning_session(project, brain)
    session.ask(REQUEST)
    store_of(project).latest().path.unlink()
    saved = sessions.Store(settings.config_dir() / chat_session.SESSIONS_FOLDER).load(project, session.saved.id)
    again = planning_session(project, PhaseBrain([]), mode=permissions.DEFAULT, saved=saved)
    assert again.workspace.plan is None
    assert "plan file" in notes_of(again).lower()


def test_the_build_ticks_the_checklist_through_the_tool_and_the_file_records_it(project):
    brain = PhaseBrain(planning_steps(tick_all()))
    session = planning_session(project, brain)
    session.ask(REQUEST)
    plan = store_of(project).latest()
    assert [step.done for step in plan.steps] == [True, True, True]
    assert plan.status == plans.BUILT


def test_the_build_is_sent_back_for_steps_it_did_not_tick_and_then_finishes(project):
    steps = planning_steps([[("plan_progress", {"step": 1})], "All done.",
                            [("plan_progress", {"step": 2}), ("plan_progress", {"step": 3})], "Really done."])
    brain = PhaseBrain(steps)
    session = planning_session(project, brain)
    session.ask(REQUEST)
    sent_back = [message["content"] for message in session.messages if message["role"] == "user"][1:]
    assert any("2. Add the retry loop" in text and "3. Run the tests" in text for text in sent_back)
    assert session.messages[-1]["content"] == "Really done."
    assert store_of(project).latest().status == plans.BUILT


def test_a_build_that_leaves_steps_unticked_says_so_and_the_file_says_unfinished(project):
    steps = planning_steps([[("plan_progress", {"step": 1})], *["Done."] * (plans.MAX_SEND_BACKS + 1)])
    session = planning_session(project, PhaseBrain(steps))
    session.ask(REQUEST)
    assert "1 of 3" in session.messages[-1]["content"]
    assert store_of(project).latest().status.startswith("unfinished")


def test_each_phase_uses_its_own_model_and_says_so(project):
    brain = PhaseBrain(planning_steps(tick_all()))
    session = planning_session(project, brain, phase_models=plans.PhaseModels("arty/big", "arty/fast"))
    session.ask(REQUEST)
    assert brain.models_used == ["arty/big"] * 3 + ["arty/fast"] * 2
    notes = notes_of(session)
    assert "Planning with arty/big" in notes and "Building with arty/fast" in notes
    plan = store_of(project).latest()
    assert (plan.plan_model, plan.build_model) == ("arty/big", "arty/fast")


def test_without_a_build_model_the_build_goes_back_to_the_model_planning_started_from(project):
    brain = PhaseBrain(planning_steps(tick_all()))
    session = planning_session(project, brain, phase_models=plans.PhaseModels("arty/big", ""))
    session.ask(REQUEST)
    assert brain.models_used == ["arty/big"] * 3 + ["arty/base"] * 2


def test_leaving_plan_mode_puts_the_model_back(project):
    brain = PhaseBrain(["Looked.", "Changed."])
    session = planning_session(project, brain, phase_models=plans.PhaseModels("arty/big", ""))
    session.ask("look")
    session.gate.mode = permissions.DEFAULT
    session.ask("now do it")
    assert brain.models_used == ["arty/big", "arty/base"]
    assert brain.model == "arty/base"


def test_a_model_picked_by_hand_in_plan_mode_stays(project):
    brain = PhaseBrain(["Looked.", "Looked again."])
    session = planning_session(project, brain, phase_models=plans.PhaseModels("arty/big", ""))
    session.ask("look")
    session.client.model = "arty/mine"
    session.gate.mode = permissions.DEFAULT
    session.ask("go")
    assert brain.models_used == ["arty/big", "arty/mine"]


def test_a_planning_model_that_cannot_use_tools_is_refused_and_the_current_model_is_kept(project):
    brain = PhaseBrain(planning_steps(tick_all()), facts={"arty/chat": capabilities.ModelFacts(tools=False)})
    session = planning_session(project, brain, phase_models=plans.PhaseModels("arty/chat", ""))
    session.ask(REQUEST)
    assert set(brain.models_used) == {"arty/base"}
    assert "arty/chat" in notes_of(session) and "tools" in notes_of(session)


def test_a_build_model_that_cannot_use_tools_leaves_the_plan_saved_and_starts_nothing(project):
    brain = PhaseBrain(planning_steps(), facts={"arty/chat": capabilities.ModelFacts(tools=False)})
    session = planning_session(project, brain, phase_models=plans.PhaseModels("", "arty/chat"))
    planning_id = session.saved.id
    session.ask(REQUEST)
    notes = notes_of(session)
    assert session.saved.id == planning_id and session.workspace.plan is None
    assert "arty/chat" in notes and "/plan build" in notes
    assert store_of(project).latest().request == REQUEST
    assert brain.models_used == ["arty/base"] * 3


def test_a_build_model_whose_window_is_too_small_for_the_plan_is_refused(project):
    brain = PhaseBrain(planning_steps(), windows={"arty/tiny": 300})
    session = planning_session(project, brain, phase_models=plans.PhaseModels("", "arty/tiny"))
    session.ask(REQUEST)
    assert "arty/tiny" in notes_of(session) and "300" in notes_of(session)
    assert session.workspace.plan is None


def test_the_plan_can_be_saved_by_command_and_built_later(project):
    brain = PhaseBrain([[("read_file", {"path": "a.py"})], [("present_plan", {"plan": PLAN_TEXT})], "Rejected.",
                        *tick_all()])
    session = planning_session(project, brain, decision=permissions.NO, mode=permissions.PLAN)
    session.ask(REQUEST)
    assert store_of(project).latest() is None
    session.command("/plan save")
    plan = store_of(project).latest()
    assert plan.request == REQUEST and plan.files == ("a.py",)
    assert str(plan.path) in notes_of(session)
    session.gate.mode = permissions.ALLOW_ALL
    session.command("/plan build")
    assert session.workspace.plan.id == plan.id
    assert store_of(project).latest().status == plans.BUILT


def test_saving_with_no_plan_presented_says_so(project):
    session = planning_session(project, PhaseBrain([]))
    session.command("/plan save")
    assert "no plan" in notes_of(session).lower()
    assert store_of(project).latest() is None


def test_plans_are_listed_and_a_chosen_one_is_built(project):
    store = store_of(project)
    first = store.save("first job", (), "1. only step", "")
    second = store.save("second job", (), "1. only step", "")
    brain = PhaseBrain([[("plan_progress", {"step": 1})], "Built."])
    session = planning_session(project, brain, mode=permissions.ALLOW_ALL)
    session.command("/plan list")
    notes = notes_of(session)
    assert first.id in notes and second.id in notes and "second job" in notes
    assert notes.index(second.id) < notes.index(first.id)
    session.command(f"/plan build {first.id}")
    assert session.workspace.plan.id == first.id
    assert store.load(first.id).steps[0].done and not store.load(second.id).steps[0].done


def test_building_an_unknown_plan_says_so(project):
    session = planning_session(project, PhaseBrain([]))
    session.command("/plan build nothing-here")
    assert "no plan" in notes_of(session).lower()
    session.command("/plan build")
    assert "no saved plan" in notes_of(session).lower()


def test_the_phase_models_can_be_set_for_this_session_by_command(project):
    brain = PhaseBrain(planning_steps(tick_all()))
    session = planning_session(project, brain)
    session.command("/plan model arty/big")
    session.command("/plan build-model arty/fast")
    session.command("/plan models")
    assert "arty/big" in notes_of(session) and "arty/fast" in notes_of(session)
    session.ask(REQUEST)
    assert brain.models_used == ["arty/big"] * 3 + ["arty/fast"] * 2
    session.command("/plan model off")
    assert session.phase_models.plan == ""


def test_plan_with_no_words_still_switches_plan_mode(project):
    session = planning_session(project, PhaseBrain([]), mode=permissions.DEFAULT)
    session.command("/plan")
    assert session.gate.mode == permissions.PLAN
    session.command("/plan")
    assert session.gate.mode == permissions.DEFAULT


def test_an_unknown_plan_word_gets_the_usage(project):
    session = planning_session(project, PhaseBrain([]))
    session.command("/plan wibble")
    assert plans.USAGE in notes_of(session)


@pytest.mark.parametrize("second,mode", [("y", permissions.DEFAULT), ("a", permissions.AUTO_EDIT),
                                         ("u", permissions.AUTO)])
def test_the_terminal_offers_to_build_fresh_and_asks_for_the_mode_to_build_in(monkeypatch, second, mode):
    terminal = cli.Terminal(out=io.StringIO(), err=io.StringIO())
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    answers = iter(["f", second])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert terminal.review_plan("1. Do the thing") == (permissions.build_decision(mode), "")
    assert "fresh conversation" in terminal.err.getvalue()


class LoopbackBrain(PhaseBrain):
    scripts = []
    made = []
    facts_by_model = {}
    windows_by_model = {}

    def __init__(self, config):
        super().__init__(list(LoopbackBrain.scripts), facts=LoopbackBrain.facts_by_model,
                         windows=LoopbackBrain.windows_by_model)
        LoopbackBrain.made.append(self)
        self.config = config


@pytest.fixture
def printing(monkeypatch, tmp_path):
    LoopbackBrain.made, LoopbackBrain.scripts, LoopbackBrain.facts_by_model = [], [], {}
    LoopbackBrain.windows_by_model = {}
    monkeypatch.setattr(cli.brain, "Brain", LoopbackBrain)
    monkeypatch.setattr(cli.settings, "load", lambda *a, **k: settings.Settings(base_url="http://b/v1", api_key="k"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    project = tmp_path / "project"
    project.mkdir()
    (project / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(project)
    return project


def edit_a():
    return ("edit_file", {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"})


def last_json_line(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_one_command_plans_then_builds_and_reports_the_plan(printing, capsys):
    LoopbackBrain.scripts = planning_steps([[("plan_progress", {"step": 1}), edit_a(), ("plan_progress", {"step": 2}),
                                              ("plan_progress", {"step": 3})], "Built it."])
    code = cli.main(["-p", REQUEST, "--plan-then-build", "--permission-mode", "allow-all",
                     "--rules", "off", "--output-format", "json"])
    event = last_json_line(capsys)
    assert code == 0 and event["result"] == "Built it."
    assert event["plan"]["steps_done"] == 3 and event["plan"]["status"] == plans.BUILT
    assert (printing / "a.py").read_text() == "x = 2\n"
    assert plans.Store(plans.store_folder(printing)).latest().request == REQUEST


def test_each_phase_model_can_be_chosen_on_the_command_line(printing, capsys):
    LoopbackBrain.scripts = planning_steps(tick_all())
    cli.main(["-p", REQUEST, "--plan-then-build", "--plan-model", "arty/big", "--build-model", "arty/fast",
              "--permission-mode", "allow-all", "--rules", "off"])
    brain = LoopbackBrain.made[0]
    assert brain.models_used == ["arty/big"] * 3 + ["arty/fast"] * 2
    assert "Planning with arty/big" in capsys.readouterr().err


def test_a_phase_model_from_the_settings_is_used_when_no_flag_is_given(printing, monkeypatch):
    monkeypatch.setattr(cli.settings, "load", lambda *a, **k: settings.Settings(
        base_url="http://b/v1", api_key="k", plan_model="arty/big", build_model="arty/fast"))
    LoopbackBrain.scripts = planning_steps(tick_all())
    cli.main(["-p", REQUEST, "--plan-then-build", "--permission-mode", "allow-all", "--rules", "off"])
    assert LoopbackBrain.made[0].models_used == ["arty/big"] * 3 + ["arty/fast"] * 2


def test_a_phase_model_that_cannot_use_tools_stops_the_run_before_anything_is_sent(printing, capsys):
    LoopbackBrain.facts_by_model = {"arty/chat": capabilities.ModelFacts(tools=False)}
    LoopbackBrain.scripts = planning_steps(tick_all())
    code = cli.main(["-p", REQUEST, "--plan-then-build", "--build-model", "arty/chat"])
    assert code == cli.FAILED
    assert LoopbackBrain.made[0].models_used == []
    assert "arty/chat" in capsys.readouterr().err


def test_when_the_model_never_presents_a_plan_the_run_fails_and_says_so(printing, capsys):
    LoopbackBrain.scripts = ["Just an answer."]
    code = cli.main(["-p", REQUEST, "--plan-then-build"])
    assert code == cli.FAILED
    assert "did not present a plan" in capsys.readouterr().err


def test_plan_then_build_needs_a_single_question(printing, capsys):
    assert cli.main(["--plan-then-build"]) == cli.FAILED
    assert "--plan-then-build" in capsys.readouterr().err


def test_without_the_flag_print_mode_plans_nothing(printing):
    LoopbackBrain.scripts = ["Plain answer."]
    assert cli.main(["-p", REQUEST]) == 0
    assert plans.Store(plans.store_folder(printing)).latest() is None


def test_approving_the_plan_puts_the_usual_model_back_for_the_rest_of_the_turn_and_the_saved_session(project):
    brain = PhaseBrain([[("present_plan", {"plan": PLAN_TEXT})], [("read_file", {"path": "a.py"})], "Done."])
    session = planning_session(project, brain, decision=permissions.YES,
                               phase_models=plans.PhaseModels("arty/big", ""))
    session.ask(REQUEST)
    assert brain.models_used[0] == "arty/big" and set(brain.models_used[1:]) == {"arty/base"}
    assert len(brain.models_used) >= 3
    assert session.saved.model == "arty/base"


def test_a_session_left_in_plan_mode_is_saved_with_the_usual_model(project):
    brain = PhaseBrain(["Looked."])
    session = planning_session(project, brain, phase_models=plans.PhaseModels("arty/big", ""))
    session.ask("look")
    assert brain.model == "arty/big" and session.saved.model == "arty/base"


def test_a_broken_plan_file_does_not_stop_the_plan_list_or_a_resume(project):
    store = store_of(project)
    good = store.save("good job", (), "1. step", "")
    broken = store.save("broken job", (), "1. step", "")
    broken.path.write_text("nothing useful", encoding="utf-8")
    session = planning_session(project, PhaseBrain([]), mode=permissions.ALLOW_ALL)
    session.command("/plan list")
    assert good.id in notes_of(session) and broken.id not in notes_of(session)
    saved = sessions.Store(settings.config_dir() / chat_session.SESSIONS_FOLDER).start(project)
    saved.plan = broken.id
    again = planning_session(project, PhaseBrain([]), mode=permissions.DEFAULT, saved=saved)
    assert again.workspace.plan is None and "can't be read" in notes_of(again)


def test_a_plan_file_deleted_in_the_middle_of_a_build_does_not_end_the_session(project):
    def delete_the_plan(_prompt):
        store_of(project).latest().path.unlink()
        return "Done."

    steps = planning_steps([[("plan_progress", {"step": 1})], delete_the_plan])
    session = planning_session(project, PhaseBrain(steps))
    assert session.ask(REQUEST)
    assert "can't be read" in session.messages[-1]["content"]


@pytest.mark.parametrize("second", ["n", "f"])
def test_anything_but_a_mode_cancels_the_build_and_keeps_the_plan(monkeypatch, second):
    terminal = cli.Terminal(out=io.StringIO(), err=io.StringIO())
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    answers = iter(["f", second])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert terminal.review_plan("1. Do the thing") == (permissions.BUILD_CANCELLED, "")


def test_a_cancelled_build_saves_the_plan_and_starts_nothing(project):
    brain = PhaseBrain(planning_steps())
    session = planning_session(project, brain, decision=permissions.BUILD_CANCELLED)
    planning_id = session.saved.id
    session.ask(REQUEST)
    assert session.saved.id == planning_id and session.workspace.plan is None
    assert store_of(project).latest().request == REQUEST
    assert "Not building" in notes_of(session)


def test_stopping_before_the_build_starts_keeps_the_plan_and_the_chat_alive(project, monkeypatch):
    brain = PhaseBrain(planning_steps())
    session = planning_session(project, brain)
    monkeypatch.setattr(plans, "model_problem", lambda *arguments: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert session.ask(REQUEST)
    assert store_of(project).latest().request == REQUEST
    assert "plan is saved" in notes_of(session).lower()


def test_a_refused_build_model_in_one_command_reports_the_reason_and_the_saved_plan(printing, capsys):
    LoopbackBrain.windows_by_model = {"arty/tiny": 2_100}
    LoopbackBrain.scripts = planning_steps()
    code = cli.main(["-p", REQUEST, "--plan-then-build", "--build-model", "arty/tiny", "--rules", "off",
                     "--output-format", "json"])
    out = capsys.readouterr()
    event = json.loads(out.out.strip().splitlines()[-1])
    assert code == cli.FAILED
    assert "arty/tiny" in out.err and "did not present" not in out.err
    assert event["plan"]["id"] == store_of(printing).latest().id


class Remote:
    def __init__(self, choice, by):
        self.choice, self.by = choice, by

    def answer(self, prompt, answers, question, details=""):
        return self.choice, self.by


def test_a_build_mode_allowed_from_the_phone_after_the_keyboard_chose_fresh_cancels_the_build():
    terminal = cli.Terminal(out=io.StringIO(), err=io.StringIO())
    terminal.remote = Remote(permissions.YES, "phone")
    assert screen.build_mode_chosen(terminal, "") == ""


def test_a_plan_file_that_breaks_before_the_build_starts_is_reported_not_raised(project):
    session = planning_session(project, PhaseBrain([]), mode=permissions.ALLOW_ALL)
    plan = store_of(project).save(REQUEST, (), PLAN_TEXT, "")
    plan.path.write_text("nothing useful", encoding="utf-8")
    assert not plan_build.build_from(session, plan, permissions.ALLOW_ALL)
    assert "can't be read" in notes_of(session) and session.workspace.plan is None


def test_a_plans_folder_that_cannot_be_written_is_a_note_not_a_crash(project):
    brain = PhaseBrain(planning_steps())
    session = planning_session(project, brain)
    root = plans.plans_root()
    root.parent.mkdir(parents=True, exist_ok=True)
    root.write_text("in the way", encoding="utf-8")
    assert session.ask(REQUEST)
    assert "Couldn't save the plan" in notes_of(session)
    session.gate.build_plan = (PLAN_TEXT, permissions.DEFAULT)
    plan_build.keep_pending(session)
    assert notes_of(session).count("Couldn't save the plan") == 2
