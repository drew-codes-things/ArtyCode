import json

from arty_cli import docked, permissions, tools
from arty_cli.acp_wire import without_lone_surrogates
from arty_cli.asked_call import AskedCall

COMMAND, EDIT, TOOL = "command", "edit", "tool"
MAX_EXACT_BYTES = 2 * 1024 * 1024
TOO_BIG = "it takes {size} bytes to send, more than the {most} allowed here, so it was left out"
NOT_WORKED_OUT = "it can't be worked out: {error}"
UNSENDABLE = "it holds characters that can't be sent; each is shown as U+FFFD"


def kind_of(name: str) -> str:
    if name in permissions.CONFINED_TOOLS:
        return COMMAND
    return EDIT if name in tools.CHANGING_TOOLS else TOOL


def command_parts(workspace, name: str, arguments: dict) -> dict:
    cwd = str(arguments.get("cwd") or "")
    folder = workspace.resolve(cwd) if cwd else workspace.root
    return {"command": str(arguments.get("command") or ""), "cwd": str(folder),
            "background": name == docked.START_TOOL or bool(arguments.get("background"))}


def edit_parts(workspace, name: str, arguments: dict) -> dict:
    target, before, after = tools.planned_change(name, arguments, workspace)
    return {"path": str(target), "oldText": before if target.exists() else None, "newText": after}


def tool_parts(_workspace, _name: str, arguments: dict) -> dict:
    return {"arguments": arguments}


PARTS = {COMMAND: command_parts, EDIT: edit_parts, TOOL: tool_parts}


def inexact(shown: dict, reason: str) -> dict:
    return {**shown, "exact": False, "reason": reason}


def exact_request(call: AskedCall) -> dict:
    kind = kind_of(call.name)
    lead = {"type": kind, "tool": call.name}
    try:
        found = {**lead, **PARTS[kind](call.workspace, call.name, call.arguments)}
    except (tools.ToolError, OSError, ValueError, TypeError) as error:
        return inexact(lead, NOT_WORKED_OUT.format(error=error))
    size = len(json.dumps(found))
    if size > MAX_EXACT_BYTES:
        return inexact(lead, TOO_BIG.format(size=size, most=MAX_EXACT_BYTES))
    sendable = without_lone_surrogates(found)
    return {**found, "exact": True} if sendable == found else inexact(sendable, UNSENDABLE)
