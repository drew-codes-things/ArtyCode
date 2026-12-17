import argparse
import json
import sys
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from arty_cli import agent, context, extras, permissions, prompts, providers, settings, tools
from arty_cli import screen as screen_module

TASKS = Path(__file__).with_name("code_mode_tasks.json")
ARMS = {"direct": False, "code": True}
ARM_NAMES = {"direct": "direct calls", "code": "code mode"}
BOTH = "both"


@dataclass
class Tally:
    rounds: int = 0
    model_calls: int = 0
    steps: int = 0
    prompt_tokens: int = 0
    reply_tokens: int = 0


class Counting:
    def __init__(self):
        self.tally = Tally()

    def show_text(self, text: str) -> None:
        pass

    def show_activity(self, line: str) -> None:
        pass

    def show_step(self, line: str) -> None:
        self.tally.steps += 1

    def show_tool_call(self, call: dict) -> None:
        self.tally.model_calls += 1

    def count_reply(self, reply: dict) -> None:
        self.tally.rounds += 1
        self.tally.prompt_tokens += context.prompt_tokens_of(reply) or 0
        self.tally.reply_tokens += screen_module.reply_tokens(reply)


def tasks(path: Path = TASKS) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def made_project(root: Path, task: dict) -> None:
    for name, text in task["files"].items():
        place = root / name
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(text, encoding="utf-8")


def file_text(root: Path, name: str) -> str:
    place = root / name
    return place.read_text(encoding="utf-8") if place.is_file() else ""


def succeeded(task: dict, answer: str, root: Path) -> bool:
    said = answer.lower()
    if not all(word.lower() in said for word in task.get("answer_has", [])):
        return False
    if any(word.lower() in said for word in task.get("answer_lacks", [])):
        return False
    if not all(wanted in file_text(root, name) for name, wanted in task.get("file_has", {}).items()):
        return False
    return not any(unwanted in file_text(root, name) for name, unwanted in task.get("file_lacks", {}).items())


def offered(code_mode: bool) -> list[dict]:
    return agent.offered_definitions(extras.NONE, situational=set(), code_mode=code_mode)


def run_task(brain, task: dict, arm: str) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        made_project(root, task)
        workspace = tools.Workspace(root)
        gate = permissions.Gate(workspace, permissions.refuse, mode=permissions.AUTO_EDIT)
        counting = Counting()
        messages = [{"role": "system", "content": prompts.system_prompt(workspace)},
                    {"role": "user", "content": task["request"]}]
        problem = ""
        try:
            answer = agent.run_turn(messages, brain, workspace, gate, counting, offered=offered(ARMS[arm]),
                                    stop_hooks=False)
        except providers.ERRORS as error:
            answer, problem = "", str(error)
        done = not problem and succeeded(task, answer, root)
    return {"task": task["name"], "arm": arm, "done": done, "answer": answer, "problem": problem,
            **asdict(counting.tally)}


def run_all(brain, arms: list[str], chosen: list[dict]) -> list[dict]:
    return [run_task(brain, task, arm) for task in chosen for arm in arms]


def arm_line(arm: str, rows: list[dict]) -> str:
    mine = [row for row in rows if row["arm"] == arm]
    totals = {key: sum(row[key] for row in mine) for key in asdict(Tally())}
    done = sum(1 for row in mine if row["done"])
    return (f"{ARM_NAMES[arm]}: {done} of {len(mine)} tasks done, {totals['model_calls']} calls from the model, "
            f"{totals['steps']} tool steps run, {totals['rounds']} model rounds, {totals['prompt_tokens']} prompt "
            f"tokens, {totals['reply_tokens']} reply tokens")


def task_line(name: str, rows: list[dict]) -> str:
    parts = [f"{ARM_NAMES[row['arm']]} {'done' if row['done'] else 'not done'}, {row['steps']} steps, "
             f"{row['prompt_tokens'] + row['reply_tokens']} tokens" + (f" ({row['problem']})" if row["problem"] else "")
             for row in rows if row["task"] == name]
    return f"{name}: " + "; ".join(parts)


def summary_lines(rows: list[dict]) -> list[str]:
    names = list(dict.fromkeys(row["task"] for row in rows))
    arms = list(dict.fromkeys(row["arm"] for row in rows))
    return [task_line(name, rows) for name in names] + [arm_line(arm, rows) for arm in arms]


def chosen_tasks(names: list[str] | None) -> list[dict]:
    listed = tasks()
    if not names:
        return listed
    unknown = set(names) - {task["name"] for task in listed}
    if unknown:
        raise SystemExit(f"no such task: {', '.join(sorted(unknown))}")
    return [task for task in listed if task["name"] in names]


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Score a model on multi-tool tasks with direct calls and with "
                                                 "code mode (run_tools).")
    parser.add_argument("--model", required=True, help="the model to ask, as /model shows it")
    parser.add_argument("--arm", choices=[*ARMS, BOTH], default=BOTH)
    parser.add_argument("--task", action="append", help="run only this task (repeatable)")
    parser.add_argument("--save", help="also write every row, answers included, to this JSON file")
    chosen = parser.parse_args(arguments)
    picked = chosen_tasks(chosen.task)
    try:
        brain = providers.make(replace(settings.load(), model=chosen.model))
    except (providers.ProviderError, settings.SettingsError) as error:
        print(f"Can't reach the model: {error}", file=sys.stderr)
        return 1
    arms = list(ARMS) if chosen.arm == BOTH else [chosen.arm]
    rows = run_all(brain, arms, picked)
    print("\n".join(summary_lines(rows)))
    if chosen.save:
        Path(chosen.save).write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
