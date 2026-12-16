import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from arty_cli import context, prune, receipts, settings, tools

TRANSCRIPTS_FOLDER = "transcripts"
TRANSCRIPT_TOOL = tools.TRANSCRIPT_TOOL
TRANSCRIPT_FORMAT, TRANSCRIPT_VERSION = "arty-transcript", 1
PRIVATE_FOLDER_MODE = 0o700
KEPT_RECENT_TOKENS = 6_000
KEPT_RECENT_SHARE = 0.25
FALLBACK_CALLS = 10
MAX_FACT_CALLS = 40
MAX_LISTED_FILES = 60
MAX_GOAL_CHARS = 1_000
MAX_CALL_CHARS = 240
EXCERPT_CHARS = 200
MAX_HITS = 8
COMPACTED_MARK = "Compacted the conversation"
SECTIONS = ("Goal", "Decisions made", "Current state of the files touched", "What is next", "Open questions",
            "Commands that verify the work")
REQUEST = ("Write a handoff note for yourself so the work can carry on from only this note and the most recent "
           "messages. Use these headings, in this order: " + "; ".join(SECTIONS) + ". Say only what the "
           "conversation and the records you were given show: name files from the list of files changed, results "
           "from the tool results, and write 'not known' where neither says. Be specific with file paths and exact "
           "commands. Plain text, no tools.")
FACTS_LEAD = "Records from this session, taken from its own log. Use them for which files changed and what ran:"
FILES_HEADING = "Files changed:"
CALLS_HEADING = "Latest tool results:"
NONE_RECORDED = "none recorded"
MECHANICAL_LEAD = "(The model did not write a note, so this one was made from the session's own records.)"
MECHANICAL_NOTICE = "The note was made from the session's records instead."
GOAL_LABEL = "Goal:"
POINTER_LEAD = "The full conversation up to here is saved"
TRANSCRIPT_POINTER = (f"{POINTER_LEAD} as a transcript of this project. Search it for details you no longer have "
                      f"with {TRANSCRIPT_TOOL}.")
MAX_FIXED_SHARE = 0.6
MIN_GROWTH_SHARE = 0.15
LAND_SHARE = 0.7
NOTE_SHARE = 0.15
DECLINED_NOTE = ("The conversation is near its limit, but a handoff would free almost nothing (the instructions "
                 "alone fill most of it, or the last handoff has not been outgrown), so it carries on as it is. "
                 "/compact still hands it off, and /context can widen the window.")
STOPPED_NOTE = "Stopped the handoff; carrying on with the conversation as it is."
WORKING_NOTE = "The conversation is long, so it is being handed off first (Esc stops it)."
NO_TRANSCRIPTS = "No transcripts have been saved for this project yet."
NO_STORE = "this session is not stored"
EMPTY_QUERY = "give some text to look for"


@dataclass(frozen=True)
class Facts:
    files: tuple[str, ...]
    calls: tuple[str, ...]

    def rendered(self, calls: int, when_empty: str = "") -> str:
        shown = self.calls[-calls:]
        parts = []
        if self.files:
            parts.append(f"{FILES_HEADING}\n" + "\n".join(f"- {name}" for name in self.files[:MAX_LISTED_FILES]))
        elif when_empty:
            parts.append(f"{FILES_HEADING} {when_empty}")
        if shown:
            parts.append(f"{CALLS_HEADING}\n" + "\n".join(f"- {line}" for line in shown))
        elif when_empty:
            parts.append(f"{CALLS_HEADING} {when_empty}")
        return "\n\n".join(parts)


def one_line(text: str, limit: int = MAX_CALL_CHARS) -> str:
    return tools.clipped(" ".join(str(text).split()), limit)


def call_line(name: str, arguments: dict, content: str) -> str:
    if prune.is_stub(content):
        return one_line(content)
    target = next((str(arguments[key]) for key in prune.TARGET_KEYS if arguments.get(key)), "")
    outcome = prune.outcome_of(name, content)
    step = one_line(f"{name} {target}".strip())
    return f"{step}: {one_line(outcome)}" if outcome else step


def facts_from(messages: list[dict], files: list[str]) -> Facts:
    calls = [call_line(step.name, step.arguments, str(messages[step.index].get("content") or ""))
             for step in prune.steps_of(messages)]
    return Facts(tuple(files), tuple(calls[-MAX_FACT_CALLS:]))


def facts_message(facts: Facts) -> str:
    return f"{FACTS_LEAD}\n{facts.rendered(MAX_FACT_CALLS, NONE_RECORDED)}"


def note_chars(limit: int) -> int:
    return int(limit * NOTE_SHARE * context.CHARS_PER_TOKEN)


def note_with_facts(written: str, facts: Facts, max_chars: int) -> str:
    recorded = tools.clipped(facts.rendered(FALLBACK_CALLS), max_chars // 3)
    shown = tools.clipped(written.strip(), max_chars - len(recorded))
    return f"{shown}\n\n{recorded}" if recorded else shown


def mechanical_note(goal: str, facts: Facts, max_chars: int) -> str:
    recorded = tools.clipped(facts.rendered(FALLBACK_CALLS, NONE_RECORDED), max_chars // 2)
    shown = tools.clipped(goal, min(MAX_GOAL_CHARS, max_chars // 3))
    return f"{MECHANICAL_LEAD}\n{GOAL_LABEL} {shown}\n\n{recorded}"


def tail_budget(limit: int, fixed_tokens: int, reserved_tokens: int) -> int:
    room = int(limit * LAND_SHARE) - fixed_tokens - reserved_tokens
    return max(min(kept_budget(limit), room), 0)


def unit_starts(messages: list[dict], first: int) -> list[int]:
    starts, index = [], first
    while index < len(messages):
        starts.append(index)
        wants_results = bool(messages[index].get("tool_calls"))
        index += 1
        while wants_results and index < len(messages) and messages[index].get("role") == "tool":
            index += 1
    return starts


def kept_budget(limit: int) -> int:
    return min(KEPT_RECENT_TOKENS, int(limit * KEPT_RECENT_SHARE))


def tail_start(messages: list[dict], budget: int, client) -> int:
    if budget <= 0:
        return len(messages)
    first = 1 if messages and messages[0].get("role") == "system" else 0
    chosen = len(messages)
    for start in reversed(unit_starts(messages, first)[1:]):
        if context.estimated_tokens(messages[start:], client) > budget:
            break
        chosen = start
    return chosen


def compacted_line(freed: int, now: int, limit: int, saved: Path | None, why_not: str) -> str:
    where = (f"the full transcript is saved at {saved}; search it with {TRANSCRIPT_TOOL} or /transcripts" if saved
             else f"the transcript was not saved ({why_not})")
    return f"{COMPACTED_MARK}: freed about {max(freed, 0):,} tokens ({now:,} of {limit:,} in use now); {where}."


def hidden(text: str) -> str:
    return receipts.scrubbed(text, keep_git_hashes=True, limit=max(len(text), 1))


def hidden_content(content):
    if isinstance(content, str):
        return hidden(content)
    if isinstance(content, list):
        return [{**part, "text": hidden(part["text"])} if isinstance(part, dict) and isinstance(part.get("text"), str)
                else part for part in content]
    return content


def hidden_call(call: dict) -> dict:
    function = call.get("function")
    if not isinstance(function, dict) or not isinstance(function.get("arguments"), str):
        return call
    return {**call, "function": {**function, "arguments": hidden(function["arguments"])}}


def redacted(message: dict) -> dict:
    found = dict(message)
    if "content" in found:
        found["content"] = hidden_content(found["content"])
    if isinstance(found.get("tool_calls"), list):
        found["tool_calls"] = [hidden_call(call) if isinstance(call, dict) else call for call in found["tool_calls"]]
    return found


def entries_of(messages: list[dict]) -> list[dict]:
    names, entries, turn = {}, [], 0
    for message in messages:
        if message.get("role") == "system":
            continue
        for call in message.get("tool_calls") or []:
            names[call.get("id")] = (call.get("function") or {}).get("name", "")
        turn += message.get("role") == "user"
        entry = {"turn": turn, "message": redacted(message)}
        if message.get("role") == "tool" and names.get(message.get("tool_call_id")):
            entry["tool"] = names[message["tool_call_id"]]
        entries.append(entry)
    return entries


def text_of(message: dict) -> str:
    content = message.get("content")
    parts = [content] if isinstance(content, str) else [
        part["text"] for part in content or [] if isinstance(part, dict) and isinstance(part.get("text"), str)
    ] if isinstance(content, list) else []
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        parts.append(f"{function.get('name', '')} {function.get('arguments', '')}")
    return "\n".join(parts)


def excerpt_of(text: str, terms: list[str]) -> str:
    flat = " ".join(text.split())
    at = max(flat.lower().find(terms[0]), 0)
    start = max(at - EXCERPT_CHARS // 4, 0)
    end = min(start + EXCERPT_CHARS, len(flat))
    return f"{'...' if start else ''}{flat[start:end]}{'...' if end < len(flat) else ''}"


class Transcripts:
    def __init__(self, folder: Path, session_id: str):
        self.folder = Path(folder)
        self.session_id = session_id

    @classmethod
    def beside(cls, saved) -> "Transcripts | None":
        path = getattr(saved, "path", None)
        return cls(Path(path).parent / TRANSCRIPTS_FOLDER, str(saved.id)) if path else None

    def files(self) -> list[Path]:
        return sorted(self.folder.glob("*.json")) if self.folder.is_dir() else []

    def has_any(self) -> bool:
        return bool(self.files())

    def save(self, messages: list[dict]) -> Path:
        self.folder.mkdir(mode=PRIVATE_FOLDER_MODE, parents=True, exist_ok=True)
        os.chmod(self.folder, PRIVATE_FOLDER_MODE)
        number = len(list(self.folder.glob(f"{self.session_id}-*.json"))) + 1
        target = self.folder / f"{self.session_id}-{number:03d}.json"
        settings.write_private_json(target, {"format": TRANSCRIPT_FORMAT, "version": TRANSCRIPT_VERSION,
                                             "session": self.session_id, "saved_at": datetime.now().isoformat(),
                                             "messages": entries_of(messages)})
        return target

    def stored_entries(self, file: Path) -> list[dict]:
        try:
            stored = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        found = stored.get("messages") if isinstance(stored, dict) else None
        return [entry for entry in found or [] if isinstance(entry, dict) and isinstance(entry.get("message"), dict)]

    def search(self, query: str, limit: int = MAX_HITS) -> str:
        terms = query.lower().split()
        if not terms:
            raise tools.ToolError(EMPTY_QUERY)
        files = self.files()
        if not files:
            return NO_TRANSCRIPTS
        hits, seen = [], set()
        for file in files:
            for entry in self.stored_entries(file):
                text = text_of(entry["message"])
                key = (entry["message"].get("role"), text)
                if POINTER_LEAD in text or key in seen or not all(term in text.lower() for term in terms):
                    continue
                seen.add(key)
                label = " ".join(part for part in (str(entry["message"].get("role")), entry.get("tool", "")) if part)
                hits.append(f"- {file.stem} turn {entry.get('turn', 0)} ({label}): {excerpt_of(text, terms)}")
        if not hits:
            return f"No matches for {query!r} in the saved transcripts"
        more = f"\n... {len(hits) - limit} more matches; narrow the search" if len(hits) > limit else ""
        return "\n".join(hits[:limit]) + more
