import json
import os
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from arty_cli import settings, tools

STARTED, COMPLETED, FAILED, SETTLED = "started", "completed", "failed", "settled"
ENDED_STEPS = (COMPLETED, FAILED, SETTLED)
RECEIPT_SUFFIX = ".receipts.jsonl"
RECEIPT_ID_CHARS = 12
SUMMARY_CHARS = 200
COMMAND_CHARS = 300
HIDDEN = "[hidden]"
UNREADABLE = "unreadable"
COMMAND_TOOL = "run_command"
DID_HAPPEN, DID_NOT_HAPPEN, UNCERTAIN = "did happen", "did not happen", "uncertain"
KEYED_SECRET = re.compile(r"\b([\w-]*(?:token|secret|password|passwd|api[_-]?key|authorization)[\w-]*[\"']?\s*[:=]\s*"
                          r"[\"']?(?:(?:bearer|basic)\s+)?)[^\s\"',;]+", re.I)
BEARER_SECRET = re.compile(r"\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}", re.I)
KNOWN_TOKEN = re.compile(r"\b(?:sk|pk|ghp|gho|ghu|ghs|github_pat|glpat|xox[abprs]|AKIA)[-_A-Za-z0-9]{12,}")
OPAQUE_RUN = re.compile(r"\b[A-Za-z0-9_-]{32,}\b")
MODEL_LEAD = ("[ArtyCode found actions that were started before it stopped and never confirmed. Treat every action "
              "marked uncertain as not known to have happened or not happened: never tell the user it finished. Do "
              "not run a command or a server call again unless the user says so; ask them first.]")
FILE_HAPPENED = ("This change to {target} did happen: the file matches the result of the change. ArtyCode stopped "
                 "before saving it.")
FILE_NOT_HAPPENED = ("This change to {target} did not happen: the file is exactly as it was before. If the change "
                     "is still wanted, read the file and make it again.")
FILE_UNSURE = ("This change to {target} may or may not have happened. The file now matches neither what it was "
               "before nor what the change would have made.")
COMMAND_UNSURE = ("The command {target} was running when ArtyCode stopped. It may or may not have run, or "
                  "finished. ArtyCode does not run it again by itself.")
SERVER_UNSURE = ("The call to {target} on a connected server was running when ArtyCode stopped. It may or may not "
                 "have gone through. ArtyCode does not make it again by itself.")


@dataclass(frozen=True)
class Finding:
    verdict: str
    text: str


def scrubbed(text: str) -> str:
    text = KEYED_SECRET.sub(lambda found: found.group(1) + HIDDEN, text)
    text = BEARER_SECRET.sub(lambda found: f"{found.group(1)} {HIDDEN}", text)
    return OPAQUE_RUN.sub(HIDDEN, KNOWN_TOKEN.sub(HIDDEN, text))


def summarised(text: str, limit: int) -> str:
    return tools.clipped(scrubbed(" ".join(str(text).split())), limit)


def digest_on_disk(path: Path) -> str | None:
    if not path.exists():
        return None
    try:
        return tools.digest_of(tools.read_text(path))
    except (tools.ToolError, OSError):
        return UNREADABLE


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.Lock()

    @classmethod
    def beside(cls, saved) -> "Journal | None":
        path = getattr(saved, "path", None)
        return cls(Path(path).with_name(f"{Path(path).stem}{RECEIPT_SUFFIX}")) if path else None

    def append(self, record: dict) -> None:
        line = (json.dumps({**record, "at": datetime.now().isoformat(timespec="seconds")}) + "\n").encode("utf-8")
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, settings.PRIVATE_FILE_MODE)
            try:
                os.write(descriptor, line)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)

    def records(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        found = []
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and isinstance(record.get("id"), str):
                found.append(record)
        return found

    def start(self, record: dict) -> str:
        number = uuid.uuid4().hex[:RECEIPT_ID_CHARS]
        self.append({**record, "id": number, "step": STARTED})
        return number

    def end(self, number: str, result: str) -> None:
        step = FAILED if result.startswith("Error") else COMPLETED
        self.append({"id": number, "step": step, "summary": summarised(result, SUMMARY_CHARS)})

    def settle(self, number: str, verdict: str) -> None:
        self.append({"id": number, "step": SETTLED, "verdict": verdict})

    def unfinished(self) -> list[dict]:
        records = self.records()
        ended = {record["id"] for record in records if record.get("step") in ENDED_STEPS}
        return [record for record in records if record.get("step") == STARTED and record["id"] not in ended]


def file_record(workspace, name: str, arguments: dict) -> dict | None:
    try:
        target, _before, after = tools.planned_change(name, arguments, workspace)
    except (tools.ToolError, OSError, ValueError, TypeError):
        return None
    return {"tool": name, "target": workspace.shown(target), "path": str(target), "before": digest_on_disk(target),
            "after": tools.digest_of(after)}


def planned_record(workspace, name: str, arguments: dict) -> dict | None:
    if name in tools.CHANGING_TOOLS:
        return file_record(workspace, name, arguments)
    detail = arguments.get("command") if name == COMMAND_TOOL else json.dumps(arguments, default=str)
    return {"tool": name, "target": summarised(detail or name, COMMAND_CHARS)}


def around(workspace, changes: bool, name: str, arguments: dict, run) -> str:
    journal = getattr(workspace, "receipts", None)
    record = planned_record(workspace, name, arguments) if journal is not None and changes else None
    if record is None:
        return run()
    number = journal.start(record)
    result = run()
    journal.end(number, result)
    return result


def finding_for(record: dict) -> Finding:
    target = record.get("target", "")
    if record.get("tool") not in tools.CHANGING_TOOLS:
        template = COMMAND_UNSURE if record.get("tool") == COMMAND_TOOL else SERVER_UNSURE
        return Finding(UNCERTAIN, template.format(target=target))
    current = digest_on_disk(Path(record.get("path", "")))
    if current == record.get("after"):
        return Finding(DID_HAPPEN, FILE_HAPPENED.format(target=target))
    if current == record.get("before"):
        return Finding(DID_NOT_HAPPEN, FILE_NOT_HAPPENED.format(target=target))
    return Finding(UNCERTAIN, FILE_UNSURE.format(target=target))


def settle_unfinished(journal: Journal) -> list[Finding]:
    findings = []
    for record in journal.unfinished():
        found = finding_for(record)
        journal.settle(record["id"], found.verdict)
        findings.append(found)
    return findings


def note_for_model(findings: list[Finding]) -> str:
    lines = [f"- ({found.verdict}) {found.text}" for found in findings]
    return "\n".join([MODEL_LEAD, *lines])
