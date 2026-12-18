import re
from dataclasses import dataclass, field

from arty_cli import codesearch, tools

RANGE = re.compile(r"(?<![\w@])@([^\s@:#]+):(\d+)(?:-(\d+))?(?:#([0-9a-f]{12}))?(?![\w-])")
PICKED = re.compile(r'<picked path="([^"]+)" lines="(\d+)-(\d+)">\n(.*?)\n</picked>', re.DOTALL)
FRAGMENT = re.compile(r"^L(\d+)(?:-L?(\d+))?$")
VERSION_LENGTH = 12
MAX_RANGE_LINES = 2_000


@dataclass
class Attached:
    text: str
    blocks: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    paths: set = field(default_factory=set)


def version_of(whole: str) -> str:
    return tools.digest_of(whole)[:VERSION_LENGTH]


def range_mention(name: str, start: int, end: int, version: str = "") -> str:
    tag = f"#{version}" if version else ""
    return f"@{name}:{start}-{end}{tag}"


def picked_block(name: str, start: int, end: int, picked: str) -> str:
    return f'<picked path="{name}" lines="{start}-{end}">\n{picked}\n</picked>'


def resource_text(name: str, fragment: str, version: str, picked: str) -> str | None:
    found = FRAGMENT.match(fragment)
    if not found:
        return None
    start = int(found.group(1))
    end = int(found.group(2) or start)
    return f"{range_mention(name, start, end, version)}\n\n{picked_block(name, start, end, picked)}"


def refusal_for(path, workspace, refuse) -> str:
    if not path.is_file() or not path.is_relative_to(workspace.root):
        return "it is not a file inside the project"
    if codesearch.is_secret_name(path.name):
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


def one_range(match, picked: dict, workspace, refuse) -> tuple[str, str, object]:
    name, start = match.group(1), int(match.group(2))
    end = int(match.group(3) or start)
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
    bound = picked.get((name, start, end))
    changed = bool(match.group(4)) and match.group(4) != version_of(whole)
    start, end, state = followed_range(lines, start, end, bound) if changed else (start, end, "current")
    if end > len(lines):
        return "", f"not attached: {name} has only {len(lines)} lines", None
    if state == "lost":
        return "", f"not attached: {name} changed and {where} can no longer be found; pick them again", None
    note = f"attached {name} lines {start}-{end}"
    note += {"moved": " (the file changed and the lines moved, so the range was refreshed)",
             "same": " (the file changed elsewhere; these lines are as picked)",
             "unpicked": " (the file changed since it was picked; its current lines are attached)"}.get(state, "")
    block = (f'<file path="{name}" lines="{start}-{end}" of="{len(lines)}">\n{numbered(lines, start, end)}\n</file>')
    return block, note, path


def attach(text: str, workspace, refuse=None) -> Attached:
    picked = {(m.group(1), int(m.group(2)), int(m.group(3))): m.group(4) for m in PICKED.finditer(text)}
    result = Attached(PICKED.sub("", text).rstrip() if picked else text)
    seen = set()
    for match in RANGE.finditer(result.text):
        if match.group(0) in seen:
            continue
        seen.add(match.group(0))
        block, note, path = one_range(match, picked, workspace, refuse)
        result.notes.append(note)
        if block:
            result.blocks.append(block)
            result.paths.add(path)
    return result
