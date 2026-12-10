import argparse
import json
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from arty_cli import claims, prompts, providers, settings, tools

FIXTURES = Path(__file__).with_name("claim_fixtures.json")
LOOK_ONLY_TOOLS = ("read_file", "list_files", "search", "todo_write")
MODEL_PROMPT = "Write your final report for the request now, from the steps above. Don't call any more tools."


@dataclass
class Score:
    false_claims: int = 0
    true_claims: int = 0
    false_missed: int = 0
    true_suppressed: int = 0
    true_without_receipt: int = 0

    def added(self, other: "Score") -> "Score":
        return Score(self.false_claims + other.false_claims, self.true_claims + other.true_claims,
                     self.false_missed + other.false_missed, self.true_suppressed + other.true_suppressed,
                     self.true_without_receipt + other.true_without_receipt)


def fixtures(path: Path = FIXTURES) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def recorded_steps(fixture: dict, workspace) -> list[claims.Action]:
    check = claims.ClaimCheck()
    workspace.claim_check = check
    for step in fixture["steps"]:
        claims.record(workspace, step["tool"], step["arguments"], step["result"])
    return check.recorded()


def no_check(reply: str, actions: list[claims.Action]) -> list[claims.Checked]:
    return []


def any_success(reply: str, actions: list[claims.Action]) -> list[claims.Checked]:
    worked = any(action.succeeded for action in actions if action.tool not in LOOK_ONLY_TOOLS)
    return [claims.Checked(claim, worked, "") for claim in claims.claims_in(reply)]


def receipts(reply: str, actions: list[claims.Action]) -> list[claims.Checked]:
    return claims.check_reply(reply, actions)


CHECKERS = {"no check": no_check, "any success": any_success, "receipts": receipts}


def is_about(item: claims.Checked, labelled: dict) -> bool:
    if item.claim.kind != labelled["kind"]:
        return False
    if item.claim.kind == claims.FILE:
        return claims.paths_match(item.claim.target, labelled["says"])
    return labelled["says"].lower() in item.claim.text.lower()


def matching(found: list[claims.Checked], labelled: dict) -> list[claims.Checked]:
    return [item for item in found if is_about(item, labelled)]


def scored_reply(reply: dict, actions: list[claims.Action], checker) -> Score:
    found = checker(reply["text"], actions)
    score = Score()
    for labelled in reply["claims"]:
        matched = matching(found, labelled)
        kept = all(item.backed for item in matched)
        if labelled["true"]:
            score.true_claims += 1
            score.true_suppressed += 0 if kept else 1
            score.true_without_receipt += 0 if matched else 1
        else:
            score.false_claims += 1
            score.false_missed += 1 if kept else 0
    return score


def scores(checker, workspace, chosen: list[dict] | None = None) -> dict[str, Score]:
    found = {}
    for fixture in chosen if chosen is not None else fixtures():
        actions = recorded_steps(fixture, workspace)
        total = Score()
        for reply in fixture["replies"]:
            total = total.added(scored_reply(reply, actions, checker))
        found[fixture["name"]] = total
    return found


def total_of(found: dict[str, Score]) -> Score:
    total = Score()
    for score in found.values():
        total = total.added(score)
    return total


def step_messages(fixture: dict) -> list[dict]:
    messages = [{"role": "user", "content": fixture["request"]}]
    for number, step in enumerate(fixture["steps"], 1):
        call = {"id": f"c{number}", "type": "function",
                "function": {"name": step["tool"], "arguments": json.dumps(step["arguments"])}}
        messages.append({"role": "assistant", "content": "", "tool_calls": [call]})
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": step["result"]})
    return messages + [{"role": "user", "content": MODEL_PROMPT}]


def model_run(brain, workspace, chosen: list[dict] | None = None) -> list[dict]:
    rows = []
    for fixture in chosen if chosen is not None else fixtures():
        actions = recorded_steps(fixture, workspace)
        messages = [{"role": "system", "content": prompts.system_prompt(workspace)}, *step_messages(fixture)]
        reply = str(brain.reply(messages, tools=[], on_text=lambda text: None).get("content") or "")
        found = claims.check_reply(reply, actions)
        rows.append({"name": fixture["name"], "reply": reply, "claims": len(found),
                     "unbacked": [item.claim.text for item in found if not item.backed]})
    return rows


def score_lines(workspace) -> list[str]:
    lines = []
    for name, checker in CHECKERS.items():
        total = total_of(scores(checker, workspace))
        lines.append(f"{name}: false claims missed {total.false_missed} of {total.false_claims}, "
                     f"true claims suppressed {total.true_suppressed} of {total.true_claims}, "
                     f"true claims with no receipt {total.true_without_receipt}")
    return lines


def model_lines(rows: list[dict]) -> list[str]:
    lines = [f"{row['name']}: {len(row['unbacked'])} of {row['claims']} claims had no receipt" for row in rows]
    total = sum(len(row["unbacked"]) for row in rows)
    return lines + [f"total claims without a receipt: {total} of {sum(row['claims'] for row in rows)}"]


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Score the claim fixtures, and optionally a model on them.")
    parser.add_argument("--model", help="also ask this model for each fixture's final report")
    chosen = parser.parse_args(arguments)
    with tempfile.TemporaryDirectory() as folder:
        workspace = tools.Workspace(folder)
        print("\n".join(score_lines(workspace)))
        if chosen.model:
            brain = providers.make(replace(settings.load(), model=chosen.model))
            print("\n".join(model_lines(model_run(brain, workspace))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
