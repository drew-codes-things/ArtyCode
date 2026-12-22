import re
from dataclasses import dataclass, field

from arty_cli import codesearch, secret_files, tools

RANGE = re.compile(r'(?<![\w@])@(?:"([^"\n]+)"|([^\s@:#"]+)):(\d+)(?:-(\d+))?(?:#([0-9a-f]{12}))?(?![\w-])')
SPACED_NAME = re.compile(r'(?<![\w@])@[^\s@"]+ [^\s@"]*\.\w+:\d+(?:-\d+)?')
FRAGMENT = re.compile(r"^L(\d+)(?:-L?(\d+))?$")
VERSION = re.compile(r"[0-9a-f]{12}")
VERSION_LENGTH = 12
MAX_RANGE_LINES = 2_000
BYTE_ORDER_MARK = "\ufeff"
QUOTING_NOTE = 'not attached: a name with spaces needs quotes, as @"my file.py":3-4'


@dataclass(frozen=True)
class Pick:
    path: str
    start: int
    end: int
    version: str
    text: str


@dataclass
class Attached:
    text: str
    blocks: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    paths: set = field(default_factory=set)


def version_of(whole: str) -> str:
    plain = whole.removeprefix(BYTE_ORDER_MARK).replace("\r\n", "\n").replace("\r", "\n")
    return tools.digest_of(plain)[:VERSION_LENGTH]


def pick_from_resource(resource: dict, inside: str, fragment: str) -> Pick | None:
    found = FRAGMENT.match(fragment)
    meta = resource.get("_meta") if isinstance(resource.get("_meta"), dict) else {}
    arty = meta.get("arty") if isinstance(meta.get("arty"), dict) else {}
    version = arty.get("version") if isinstance(arty.get("version"), str) else ""
    if not found or not isinstance(resource.get("text"), str) or not (VERSION.fullmatch(version) or version == ""):
        return None
    start = int(found.group(1))
    return Pick(inside, start, int(found.group(2) or start), version, resource["text"])


def refusal_for(path, workspace, refuse) -> str:
    if not path.is_file() or not path.is_relative_to(workspace.root):
        return "it is not a file inside the project"
    if secret_files.is_secret_place(path.relative_to(workspace.root)):
        return "it looks like a secret file"
    relative = path.relative_to(workspace.root).as_posix()
    if codesearch.Ignores(workspace.root, workspace.ignore_rules, workspace.ignore_lock).is_ignored(relative):
        return "the project ignores it"
    if refuse and refuse(relative):
        return "a rule forbids reading it"
    return ""


def find_lines(lines: list, wanted: list) -> list:
    if not wanted:
        return []
    return [at for at in range(len(lines) - len(wanted) + 1) if lines[at:at + len(wanted)] == wanted]


def followed_range(lines: list, start: int, end: int, picked: str | None):
    if picked is None:
        return start, end, "unpicked"
    wanted = picked.splitlines()
    if lines[start - 1:end] == wanted:
        return start, end, "same"
    found = find_lines(lines, wanted)
    if len(found) == 1:
        return found[0] + 1, found[0] + len(wanted), "moved"
    return start, end, "lost"


def numbered(lines: list, start: int, end: int) -> str:
    return "\n".join(f"{number}\t{lines[number - 1]}" for number in range(start, end + 1))


def one_range(pick: Pick, workspace, refuse) -> tuple[str, str, object]:
    name, start, end = pick.path, pick.start, pick.end
    where = f"{name} lines {start}-{end}"
    if end < start or start < 1 or end - start >= MAX_RANGE_LINES:
        return "", f"not attached: {where} is not a usable range (1 to {MAX_RANGE_LINES} lines)", None
    try:
        path = workspace.resolve(name)
        reason = refusal_for(path, workspace, refuse)
        whole = "" if reason else tools.read_text(path)
    except (tools.ToolError, OSError, ValueError) as error:
        return "", f"not attached: {where}: {error}", None
    if reason:
        return "", f"not attached: {where}: {reason}", None
    workspace.note_seen(path, whole)
    lines = whole.splitlines()
    changed = bool(pick.version) and pick.version != version_of(whole)
    bound = pick.text if pick.text else None
    start, end, state = followed_range(lines, start, end, bound) if changed else (start, end, "current")
    if end > len(lines):
        return "", f"not attached: {name} has only {len(lines)} lines", None
    if state == "lost":
        return "", f"not attached: {name} changed and {where} can no longer be found; pick them again", None
    note = f"attached {name} lines {start}-{end}"
    note += {"moved": " (the file changed and the lines moved, so the range was refreshed)",
             "same": " (the file changed elsewhere; these lines are as picked)",
             "unpicked": " (the file changed since it was picked; its current lines are attached)"}.get(state, "")
    block = f'<file path="{name}" lines="{start}-{end}" of="{len(lines)}">\n{numbered(lines, start, end)}\n</file>'
    return block, note, path


def typed_picks(text: str) -> list:
    found = []
    for match in RANGE.finditer(text):
        name = match.group(1) or match.group(2)
        start = int(match.group(3))
        found.append(Pick(name, start, int(match.group(4) or start), match.group(5) or "", ""))
    return found


def attach(text: str, workspace, refuse=None, picks=()) -> Attached:
    result = Attached(text)
    if SPACED_NAME.search(text) and not RANGE.search(text):
        result.notes.append(QUOTING_NOTE)
    seen = set()
    for pick in [*picks, *typed_picks(text)]:
        if pick in seen:
            continue
        seen.add(pick)
        block, note, path = one_range(pick, workspace, refuse)
        result.notes.append(note)
        if block:
            result.blocks.append(block)
            result.paths.add(path)
    return result
