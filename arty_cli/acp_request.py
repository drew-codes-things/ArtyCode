import json

from arty_cli import docked, permissions, tools
from arty_cli.acp_wire import sendable
from arty_cli.asked_call import AskedCall

COMMAND, EDIT, TOOL = "command", "edit", "tool"
MAX_EXACT_BYTES = 2 * 1024 * 1024
TOO_BIG = "it takes {size} bytes to send, more than the {most} allowed here, so it was left out"
NOT_WORKED_OUT = "it can't be worked out: {error}"
UNSENDABLE = "it holds characters or numbers that can't be sent; each is shown as U+FFFD or as text"


def kind_of(name: str) -> str:
    if name in permissions.CONFINED_TOOLS:
        return COMMAND
    return EDIT if name in tools.CHANGING_TOOLS else TOOL


def command_parts(call: AskedCall) -> dict:
    if call.folder is None:
        raise tools.ToolError(call.folder_problem)
    return {"command": str(call.arguments.get("command") or ""), "cwd": str(call.folder.place),
            "background": call.name == docked.START_TOOL or bool(call.arguments.get("background"))}


def edit_parts(call: AskedCall) -> dict:
    call.shown_change = None
    try:
        call.shown_change = tools.planned_change(call.name, call.arguments, call.workspace)
    except (tools.ToolError, OSError, ValueError, TypeError) as error:
        call.could_not_show(error)
        raise
    target, before, after = call.shown_change
    return {"path": str(target), "oldText": before if target.exists() else None, "newText": after}


def tool_parts(call: AskedCall) -> dict:
    return {"arguments": call.arguments}


PARTS = {COMMAND: command_parts, EDIT: edit_parts, TOOL: tool_parts}


def inexact(shown: dict, reason: str) -> dict:
    return {**shown, "exact": False, "reason": reason}


def exact_request(call: AskedCall) -> dict:
    kind = kind_of(call.name)
    lead = {"type": kind, "tool": call.name}
    try:
        found = {**lead, **PARTS[kind](call)}
    except (tools.ToolError, OSError, ValueError, TypeError) as error:
        return inexact(lead, NOT_WORKED_OUT.format(error=error))
    size = len(json.dumps(found))
    if size > MAX_EXACT_BYTES:
        return inexact(lead, TOO_BIG.format(size=size, most=MAX_EXACT_BYTES))
    sent = sendable(found)
    return {**found, "exact": True} if sent == found else inexact(sent, UNSENDABLE)
