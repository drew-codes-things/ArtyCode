import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from arty_cli import settings, tools

SESSIONS_FOLDER = "sessions"
PROJECT_KEY_CHARS = 16
FIRST_REQUEST_CHARS = 70
STAMP_FORMAT = "%Y%m%d-%H%M%S-%f"
ONE_TICK = timedelta(microseconds=1)
MAX_SAVED_CHECKPOINTS = 20
MAX_KEPT_GROUPS = 10
MAX_KEPT_CHARS = 1_000_000


def first_request_of(messages: list[dict]) -> str:
    for message in messages:
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            text = content if isinstance(content, str) else " ".join(
                part["text"] for part in content or [] if isinstance(part, dict) and isinstance(part.get("text"), str)
            ) if isinstance(content, list) else ""
            return text.strip().splitlines()[0][:FIRST_REQUEST_CHARS] if text.strip() else ""
    return ""


def stored_checkpoint(checkpoint: tools.Checkpoint) -> dict:
    return {"path": str(checkpoint.path), "before": checkpoint.before, "after": checkpoint.after}


def checkpoint_from(stored) -> tools.Checkpoint | None:
    if not isinstance(stored, dict) or not isinstance(stored.get("path"), str) or not isinstance(stored.get("after"), str):
        return None
    before = stored.get("before")
    return tools.Checkpoint(Path(stored["path"]), before if isinstance(before, str) else None, stored["after"])


def group_size(group: list) -> int:
    return sum(len(change.after) + len(change.before or "") for change in group)


def kept_groups(groups: list, always_newest: bool = True) -> list:
    kept, total = [], 0
    for group in reversed(groups[-MAX_KEPT_GROUPS:]):
        total += group_size(group)
        if total > MAX_KEPT_CHARS and not (always_newest and not kept):
            break
        kept.append(group)
    return list(reversed(kept))


def put_backs_from(stored) -> list[list]:
    if not isinstance(stored, list):
        return []
    groups = [[checkpoint_from(kept) for kept in group] for group in stored if isinstance(group, list)]
    cleaned = [[kept for kept in group if kept is not None] for group in groups]
    return [group for group in cleaned if group]


def todos_from(stored) -> list[dict]:
    if not isinstance(stored, list):
        return []
    return [item for item in stored if isinstance(item, dict) and item.get("status") in tools.TODO_MARKS]


def scoped_loads_from(stored) -> list[dict]:
    if not isinstance(stored, list):
        return []
    return [item for item in stored if isinstance(item, dict) and isinstance(item.get("digest"), str)
            and isinstance(item.get("files"), list) and all(isinstance(path, str) for path in item["files"])]


def plan_from(stored) -> str:
    return stored if isinstance(stored, str) and stored and Path(stored).name == stored else ""


def boundaries_from(stored) -> int | None:
    return stored if isinstance(stored, int) and not isinstance(stored, bool) and stored >= 0 else None


@dataclass
class Saved:
    id: str
    path: Path
    messages: list = field(default_factory=list)
    model: str = ""
    todos: list = field(default_factory=list)
    checkpoints: list = field(default_factory=list)
    scoped_loads: list = field(default_factory=list)
    boundaries: int | None = None
    cleared_changes: list = field(default_factory=list)
    put_backs: list = field(default_factory=list)
    plan: str = ""

    @property
    def first_request(self) -> str:
        return first_request_of(self.messages)

    def save(self, messages: list[dict], model: str, todos=None, checkpoints=None, scoped_loads=None,
             boundaries: int | None = None, cleared_changes=None, put_backs=None) -> None:
        self.messages, self.model, self.boundaries = messages, model, boundaries
        self.cleared_changes = list(cleared_changes or [])[-MAX_SAVED_CHECKPOINTS:]
        self.scoped_loads = list(scoped_loads or [])
        self.put_backs = kept_groups([list(group) for group in put_backs or []], always_newest=False)
        self.todos, self.checkpoints = list(todos or []), list(checkpoints or [])[-MAX_SAVED_CHECKPOINTS:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stored = {"model": model, "messages": messages, "todos": self.todos, "scoped_loads": self.scoped_loads,
                  "checkpoints": [stored_checkpoint(kept) for kept in self.checkpoints],
                  "cleared_changes": [stored_checkpoint(kept) for kept in self.cleared_changes],
                  "put_backs": [[stored_checkpoint(kept) for kept in group] for group in self.put_backs]}
        if boundaries is not None:
            stored["boundaries"] = boundaries
        if self.plan:
            stored["plan"] = self.plan
        settings.write_private_json(self.path, stored)


class Store:
    def __init__(self, folder: Path):
        self.root = Path(folder)
        self.last_started: datetime | None = None

    def folder(self, project: Path) -> Path:
        key = hashlib.sha256(str(Path(project).resolve()).encode()).hexdigest()[:PROJECT_KEY_CHARS]
        return self.root / key

    def start(self, project: Path) -> Saved:
        folder = self.folder(project)
        moment = datetime.now()
        if self.last_started is not None:
            moment = max(moment, self.last_started + ONE_TICK)
        while (folder / f"{moment.strftime(STAMP_FORMAT)}.json").exists():
            moment += ONE_TICK
        self.last_started = moment
        stamp = moment.strftime(STAMP_FORMAT)
        return Saved(stamp, folder / f"{stamp}.json")

    def read(self, path: Path) -> Saved | None:
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(stored, dict) or not isinstance(stored.get("messages"), list):
            return None
        checkpoints = stored.get("checkpoints")
        found = [checkpoint_from(kept) for kept in checkpoints] if isinstance(checkpoints, list) else []
        messages = [kept for kept in stored["messages"] if isinstance(kept, dict)]
        cleared = stored.get("cleared_changes")
        cleared_found = [checkpoint_from(kept) for kept in cleared] if isinstance(cleared, list) else []
        return Saved(path.stem, path, messages, str(stored.get("model") or ""), todos_from(stored.get("todos")),
                     [kept for kept in found if kept is not None], scoped_loads_from(stored.get("scoped_loads")),
                     boundaries_from(stored.get("boundaries")), [kept for kept in cleared_found if kept is not None],
                     put_backs_from(stored.get("put_backs")), plan_from(stored.get("plan")))

    def listed(self, project: Path) -> list[Saved]:
        folder = self.folder(project)
        if not folder.is_dir():
            return []
        found = (self.read(path) for path in sorted(folder.glob("*.json"), reverse=True))
        return [saved for saved in found if saved]

    def latest(self, project: Path) -> Saved | None:
        listed = self.listed(project)
        return listed[0] if listed else None

    def load(self, project: Path, session_id: str) -> Saved | None:
        return self.read(self.folder(project) / f"{Path(session_id).name}.json")
