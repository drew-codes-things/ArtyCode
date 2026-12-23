HELP_MARK, HELP_COMMAND = "?", "/help"
NOTHING_AFTER_IT = ("",)
ANYTHING_AFTER_IT = ()
SHOWN_AT_ONCE = {
    HELP_COMMAND: NOTHING_AFTER_IT, "/status": NOTHING_AFTER_IT, "/todos": NOTHING_AFTER_IT,
    "/memory": NOTHING_AFTER_IT, "/context": NOTHING_AFTER_IT, "/skills": NOTHING_AFTER_IT,
    "/helpers": NOTHING_AFTER_IT, "/hooks": NOTHING_AFTER_IT, "/permissions": NOTHING_AFTER_IT,
    "/last": NOTHING_AFTER_IT, "/mode": NOTHING_AFTER_IT, "/rules": NOTHING_AFTER_IT, "/learned": NOTHING_AFTER_IT,
    "/rewind": NOTHING_AFTER_IT, "/plan": ("list", "models"), "/transcripts": ANYTHING_AFTER_IT,
}
WAITING = frozenset({
    "/apply", "/clear", "/compact", "/diff", "/discard", "/exit", "/init", "/mcp", "/model", "/pr", "/quit", "/redo",
    "/remote", "/replay", "/resume", "/review", "/undo", "/worktree",
})
TROUBLE = "Couldn't show it while Arty works"


def is_shown_at_once(line: str) -> bool:
    name, _, rest = (HELP_COMMAND if line == HELP_MARK else line).partition(" ")
    forms = SHOWN_AT_ONCE.get(name)
    return forms is not None and (forms == ANYTHING_AFTER_IT or rest.strip() in forms)
