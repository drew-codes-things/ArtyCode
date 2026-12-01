from pathlib import Path

from arty_cli import context, memory, providers, speed

NOT_REPORTED = "not reported"
NOTHING_ASKED = "Last turn: nothing has been asked yet."
NO_RULE_FILES = "Rule files: none active."
OUTSIDE_PROJECT = "a folder outside this project"
SECONDS_FORMAT = "{:.1f} s"


def count_text(number: int | None) -> str:
    return NOT_REPORTED if number is None else f"{number:,}"


def seconds_text(seconds: float | None) -> str:
    return NOT_REPORTED if seconds is None else SECONDS_FORMAT.format(seconds)


def window_line(client) -> str:
    try:
        return f"Context limit: {context.window_tokens(client):,} tokens ({context.window_origin(client)})"
    except providers.ERRORS:
        return f"Context limit: {NOT_REPORTED}"


def reserve_line(client) -> str:
    reserved = context.reported_number(client, "reply_tokens")
    if reserved is None:
        return f"Reply reserve: {NOT_REPORTED} (the sums below assume {context.REPLY_ROOM_TOKENS:,})"
    return f"Reply reserve: {reserved:,} tokens"


def model_lines(client) -> list[str]:
    asking = getattr(client, "facts_for_current", None)
    facts = asking() if callable(asking) else None
    label = f" ({facts.label})" if facts and facts.label else ""
    lines = [f"Model: {client.model}{label}"]
    if facts and facts.tags():
        lines.append(f"Capabilities: {facts.tag_text()}")
    return lines


def split_lines(session) -> list[str]:
    client, messages = session.client, session.messages
    system = [message for message in messages[:1] if message.get("role") == "system"]
    instructions = context.estimated_tokens(system, client)
    conversation = context.estimated_tokens(messages[len(system):], client)
    schemas = context.tool_tokens(session.sent_definitions(), client)
    held = context.estimated_tokens(messages, client)
    return [f"Messages (estimated from characters): about {held:,} of {session.compact_limit():,} before a summary",
            f"  Instructions: about {instructions:,}", f"  Conversation: about {conversation:,}",
            f"Tool schemas: about {schemas:,}, counted outside that limit",
            f"Whole request: about {held + schemas:,} of the {context.window_tokens(client):,} token window, "
            f"with {context.reply_room(client):,} kept free for the reply"]


def turn_lines(report: speed.TurnReport | None) -> list[str]:
    if report is None:
        return [NOTHING_ASKED]
    noun = "request" if report.requests == 1 else "requests"
    return [f"Last turn ({report.requests} {noun} to the brain):",
            f"  Prompt: {count_text(report.prompt_tokens)} tokens, {count_text(report.cached_tokens)} cached, "
            f"{count_text(report.new_tokens)} newly processed",
            f"  Reply: {count_text(report.completion_tokens)} tokens",
            f"  Model load: {seconds_text(report.load_seconds)}",
            f"  Prompt time: {seconds_text(report.prompt_seconds)}",
            f"  Generation time: {seconds_text(report.generation_seconds)}",
            f"  Time to first token: {seconds_text(report.first_token_seconds)}",
            f"  Total: {seconds_text(report.total_seconds)}"]


def rule_lines(session) -> list[str]:
    files = active_rule_files(session)
    if not files:
        return [NO_RULE_FILES]
    return ["Rule files active:"] + [f"  {path} (for {rule_scope(session, path)})" for path in files]


def active_rule_files(session) -> list[Path]:
    root = memory.memory_files(session.workspace, session.personal, session.project_trusted)
    return memory.unique_files(root + list(session.scoped_active))


def rule_scope(session, path: Path) -> str:
    if path in session.scoped_active:
        try:
            return f"files under {Path(path).parent.relative_to(session.workspace.root).as_posix()}/"
        except ValueError:
            return OUTSIDE_PROJECT
    return "all projects" if Path(path).parent == Path(session.personal) else "the whole project"


def size_text(path: Path) -> str:
    try:
        return f"{len(Path(path).read_text(encoding='utf-8', errors='replace'))} characters"
    except OSError as error:
        return f"can't be read: {error.strerror or type(error).__name__}"


def lines(session) -> list[str]:
    return [*model_lines(session.client), window_line(session.client), reserve_line(session.client),
            *split_lines(session), *turn_lines(speed.last_report(session.client)), *rule_lines(session)]
