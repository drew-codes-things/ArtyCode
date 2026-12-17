import pytest

from arty_cli import codemode
from tests import code_mode_scores
from tests.test_code_mode import call, script_call


def test_the_small_model_tasks_are_well_formed():
    listed = code_mode_scores.tasks()
    assert len(listed) >= 10 and len({task["name"] for task in listed}) == len(listed)
    for task in listed:
        assert task["request"] and task["files"]
        assert task.get("answer_has") or task.get("file_has")


class TaskBrain:
    def __init__(self, scripted_answer: str, direct_paths: list[str], answer: str):
        self.scripted_answer = scripted_answer
        self.direct_paths = direct_paths
        self.answer = answer

    def reply(self, messages, tools, on_text):
        usage = {"prompt_tokens": 100, "completion_tokens": 10}
        if messages[-1]["role"] != "user":
            return {"role": "assistant", "content": self.answer, "tool_calls": [], "usage": usage}
        if codemode.TOOL in [definition["function"]["name"] for definition in tools]:
            calls = [script_call(self.scripted_answer)]
        else:
            calls = [call("read_file", f"r{number}", path=path) for number, path in enumerate(self.direct_paths)]
        return {"role": "assistant", "content": "", "tool_calls": calls, "usage": usage}


def test_the_scorer_runs_a_task_both_ways_and_counts_calls_steps_and_tokens():
    task = next(task for task in code_mode_scores.tasks() if task["name"] == "total lines")
    paths = ["notes/a.txt", "notes/b.txt", "notes/c.txt"]
    script = "return sum([len(read_file(path).splitlines()) for path in " + repr(paths) + "])"
    rows = code_mode_scores.run_all(TaskBrain(script, paths, "There are 19 lines."), ["direct", "code"], [task])
    direct, scripted = rows
    assert direct["done"] and scripted["done"]
    assert (direct["model_calls"], direct["steps"], direct["rounds"]) == (3, 3, 2)
    assert (scripted["model_calls"], scripted["steps"], scripted["rounds"]) == (1, 4, 2)
    assert direct["prompt_tokens"] == 200 and direct["reply_tokens"] == 20
    lines = code_mode_scores.summary_lines(rows)
    assert lines[0].startswith("total lines: direct calls done, 3 steps")
    assert "direct calls: 1 of 1 tasks done, 3 calls from the model, 3 tool steps run" in lines[1]
    assert "code mode: 1 of 1 tasks done, 1 calls from the model, 4 tool steps run" in lines[2]


def test_the_scorer_checks_files_and_words_it_should_not_see(tmp_path):
    task = {"answer_has": ["a.py"], "answer_lacks": ["b.py"], "file_has": {"x.py": "NEW"}, "file_lacks": {"x.py": "OLD"}}
    (tmp_path / "x.py").write_text("NEW\n")
    assert code_mode_scores.succeeded(task, "only a.py", tmp_path)
    assert not code_mode_scores.succeeded(task, "a.py and b.py", tmp_path)
    (tmp_path / "x.py").write_text("NEW OLD\n")
    assert not code_mode_scores.succeeded(task, "only a.py", tmp_path)
    with pytest.raises(SystemExit):
        code_mode_scores.chosen_tasks(["no such task"])
