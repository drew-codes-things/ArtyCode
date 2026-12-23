import contextlib
import io
import threading

from arty_cli import agent, asked_call, docked, permissions, tools, view, wrap
from arty_cli.acp_request import exact_request
from arty_cli.acp_wire import ClientGone
from arty_cli.screen import ERROR_MARK, Terminal

ALLOW_ONCE, REJECT_ONCE = "allow_once", "reject_once"
ALLOW_OPTION_ID, REJECT_OPTION_ID = "allow", "reject"
KEEP_OPTION_ID, PUT_BACK_OPTION_ID = "keep", "put_back"
ASK_OPTIONS = ({"optionId": ALLOW_OPTION_ID, "name": "Allow", "kind": ALLOW_ONCE},
               {"optionId": REJECT_OPTION_ID, "name": "Reject", "kind": REJECT_ONCE})
KEEP_OPTIONS = ({"optionId": KEEP_OPTION_ID, "name": "Keep it", "kind": ALLOW_ONCE},
                {"optionId": PUT_BACK_OPTION_ID, "name": "Put it back", "kind": REJECT_ONCE})
PLAN_OPTIONS = ({"optionId": ALLOW_OPTION_ID, "name": "Approve the plan and keep asking before each change",
                 "kind": ALLOW_ONCE},
                {"optionId": REJECT_OPTION_ID, "name": "Keep planning", "kind": REJECT_ONCE})
AGREEING_OPTION_IDS = {ALLOW_OPTION_ID: permissions.YES, KEEP_OPTION_ID: permissions.YES}
PLAN_IN_PLAN_MODE = ("This session was started in plan mode, so a plan can't be approved here. Start `arty-cli acp` with "
                     "a wider --permission-mode to let a plan lead to changes.")
KINDS = {"read_file": "read", "list_files": "read", "search": "search", "search_code": "search", "impact": "search", "search_transcripts": "search", "web_search": "search", "web_fetch": "fetch",
         "write_file": "edit", "edit_file": "edit", "multi_edit": "edit", "notebook_edit": "edit",
         "run_command": "execute", permissions.PLAN_TOOL: "switch_mode",
         docked.START_TOOL: "execute", docked.SEND_TOOL: "execute", docked.STOP_TOOL: "execute",
         docked.READ_TOOL: "read"}
PLAN_STATUSES = {"pending": "pending", "in_progress": "in_progress", "done": "completed"}
MAX_DIFF_CHARS = 400_000
MAX_RESULT_CHARS = 20_000
PLAN_PRIORITY = "medium"


class Discard(io.TextIOBase):
    def write(self, text: str) -> int:
        return len(text)


def shown(text: str) -> str:
    return view.concealed(text)


def concealed_value(value):
    if isinstance(value, str):
        return shown(value)
    if isinstance(value, dict):
        return {key: concealed_value(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [concealed_value(inner) for inner in value]
    return value


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def text_content(text: str) -> dict:
    return {"type": "content", "content": text_block(text)}


def clipped(text: str) -> str:
    return shown(text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + "\n... (cut)")


def diff_content(workspace, name: str, arguments: dict) -> list[dict]:
    if workspace is None or name not in tools.CHANGING_TOOLS:
        return []
    try:
        target, before, after = tools.planned_text(name, arguments, workspace)
        existed = target.exists()
    except (tools.ToolError, OSError, ValueError):
        return []
    if len(before) + len(after) > MAX_DIFF_CHARS:
        return []
    return [{"type": "diff", "path": str(target), "oldText": view.marked_exactly(before) if existed else None,
             "newText": view.marked_exactly(after)}]


def locations_of(workspace, arguments: dict) -> list[dict]:
    path = arguments.get("path")
    if workspace is None or not isinstance(path, str) or not path:
        return []
    try:
        return [{"path": str(workspace.resolve(path))}]
    except (tools.ToolError, OSError, ValueError):
        return []


def details_of(workspace, name: str, arguments: dict) -> dict:
    found = {"kind": KINDS.get(name, "other"), "rawInput": concealed_value(arguments),
             "locations": locations_of(workspace, arguments)}
    content = diff_content(workspace, name, arguments)
    return {**found, "content": content} if content else found


class AcpTerminal(Terminal):
    def __init__(self, session_id: str, send_update, request_permission, err=None, workspace=None):
        super().__init__(Discard(), err)
        self.session_id = session_id
        self.send_update = send_update
        self.request_permission = request_permission
        self.workspace = workspace
        self.can_leave_plan = True
        self.lock = threading.Lock()
        self.announced: list[str] = []
        self.calls: dict[str, dict] = {}
        self.current: str | None = None
        self.declined: set[str] = set()
        self.sent_mode: str | None = None
        self.asked_count = 0
        self.turn_gate = None
        self.asking = 0

    def tell(self, update: dict) -> None:
        try:
            self.send_update(self.session_id, update)
        except ClientGone:
            return

    def message(self, text: str, kind: str = "agent_message_chunk") -> None:
        if text:
            self.tell({"sessionUpdate": kind, "content": text_block(view.readable(text))})

    def show_text(self, text: str) -> None:
        self.streamed_chars += len(text)
        self.message(text)

    def count_thinking(self, text: str) -> None:
        super().count_thinking(text)
        self.message(text, "agent_thought_chunk")

    def note(self, line: str, colour: str = "dim") -> None:
        text = view.readable(line)
        self.err.write(text + "\n")
        self.err.flush()
        if colour == "error":
            self.message(f"{text}\n\n")

    def note_rows(self, rows: list[str], colour: str = "dim") -> None:
        self.note("\n".join(f"{wrap.ROW_INDENT}{row}" for row in rows), colour)

    def end_line(self) -> None:
        return

    def finish_turn(self) -> None:
        return

    def show_activity(self, line: str) -> None:
        self.err.write(f"  {view.concealed(line)}\n")
        self.err.flush()

    def show_outcome(self, line: str, is_problem: bool) -> None:
        return

    def show_output(self, text: str) -> None:
        self.err.write(text)

    def instead(self) -> str:
        return ""

    @contextlib.contextmanager
    def interruptible(self):
        if self.turn_gate is None:
            yield
            return
        self.turn_gate.enter()
        try:
            yield
        finally:
            self.turn_gate.leave()

    def show_todos(self, items: list[dict]) -> None:
        entries = [{"content": view.readable(str(item.get("text", ""))), "priority": PLAN_PRIORITY,
                    "status": PLAN_STATUSES.get(item.get("status"), "pending")} for item in items]
        self.tell({"sessionUpdate": "plan", "entries": entries})

    def tool_call_record(self, call: dict) -> dict:
        name, arguments, _problem = agent.call_parts(call)
        arguments = arguments or {}
        return {"toolCallId": call.get("id") or f"call-{len(self.calls) + 1}", "title": shown(agent.step_line(name, arguments)),
                "status": "pending", **details_of(self.workspace, name, arguments)}

    def show_tool_call(self, call: dict) -> None:
        record = self.tool_call_record(call)
        with self.lock:
            self.calls[record["toolCallId"]] = record
            self.announced.append(record["toolCallId"])
        self.tell({"sessionUpdate": "tool_call", **record})

    def show_step(self, line: str) -> None:
        self.steps += 1
        with self.lock:
            waiting = [found for found in self.announced if self.calls[found]["status"] == "pending"]
            self.current = waiting[0] if waiting else self.current
            if self.current is None:
                return
            self.calls[self.current]["status"] = "in_progress"
            identifier = self.current
        self.tell({"sessionUpdate": "tool_call_update", "toolCallId": identifier, "status": "in_progress"})

    def show_tool_result(self, call: dict, result: str) -> None:
        identifier = call.get("id") or ""
        failed = result.startswith((ERROR_MARK, permissions.REFUSED_LEAD)) or identifier in self.declined
        with self.lock:
            if identifier in self.calls:
                self.calls[identifier]["status"] = "failed" if failed else "completed"
            if self.current == identifier:
                self.current = None
        self.tell({"sessionUpdate": "tool_call_update", "toolCallId": identifier,
                   "status": "failed" if failed else "completed", "rawOutput": shown(result),
                   "content": [text_content(clipped(result))]})

    def tool_call_for(self, question: str, preview: str, asked: asked_call.AskedCall | None) -> dict:
        with self.lock:
            record = self.calls.get(self.current or "")
            self.asked_count += 1
            fallback = f"ask-{self.asked_count}"
        found = {"toolCallId": record["toolCallId"] if record else fallback, "title": shown(question),
                 "status": "pending"}
        details = details_of(asked.workspace, asked.name, asked.arguments) if asked else record or {}
        found.update({key: details[key] for key in ("kind", "locations", "rawInput") if key in details})
        content = list(details.get("content") or [])
        if preview and not any(item.get("type") == "diff" for item in content):
            content.append(text_content(clipped(preview)))
        if content:
            found["content"] = content
        if asked:
            found["_meta"] = {"arty": {"request": exact_request(asked)}}
        return found

    def is_asking(self) -> bool:
        return self.asking > 0

    def chosen_option(self, tool_call: dict, options: tuple) -> str | None:
        self.asking += 1
        try:
            return self.request_permission(self.session_id, tool_call, list(options))
        except ClientGone:
            return None
        finally:
            self.asking -= 1

    def ask(self, question: str, preview: str = "", scope: str = "") -> str:
        keeps = scope == permissions.KEEP_OR_PUT_BACK
        asked = None if keeps else asked_call.current()
        chosen = self.chosen_option(self.tool_call_for(question, preview, asked), KEEP_OPTIONS if keeps else ASK_OPTIONS)
        answer = AGREEING_OPTION_IDS.get(chosen or "", permissions.NO)
        if answer == permissions.NO and self.current:
            self.declined.add(self.current)
        return answer

    def review_plan(self, plan: str) -> tuple[str, str]:
        if not self.can_leave_plan:
            return permissions.NO, PLAN_IN_PLAN_MODE
        call = {"toolCallId": self.current or "plan-approval", "title": "Approve the plan?", "kind": "switch_mode",
                "status": "pending", "content": [text_content(clipped(plan))]}
        chosen = self.chosen_option(call, PLAN_OPTIONS)
        return (permissions.YES if chosen == ALLOW_OPTION_ID else permissions.NO), ""

    def tell_mode_entered(self, mode: str, warning: str) -> None:
        if warning:
            self.note(warning, "error")
        if mode != self.sent_mode:
            self.sent_mode = mode
            self.tell({"sessionUpdate": "current_mode_update", "currentModeId": mode})
