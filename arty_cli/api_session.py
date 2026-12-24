import argparse
import json
import os
import queue
import secrets
import sys
import threading
from pathlib import Path

from arty_cli import cli, permissions, remote, screen
from arty_cli.acp_wire import interrupts_held
from arty_cli.serve import SESSION_MARK, is_within

POLL_SECONDS = 0.2
REQUEST_ID_BYTES = 6
MAX_LINE_BYTES = 1_048_576
ANSWERED_BY = "the API"
PLAN_KIND, KEEP_KIND, PERMISSION_KIND = "plan", "keep", "permission"
PLAN_BEYOND_CEILING = ("The plan wasn't approved: approving it would leave plan mode, and this server lets sessions "
                       "go no further than {ceiling}.")
UNREADABLE = "A line from the server wasn't a JSON object, so it was left out."


def kind_of(answers: dict) -> str:
    if permissions.AUTO_ANSWER in answers.values():
        return PLAN_KIND
    if permissions.ALWAYS not in answers.values() and answers != screen.EACH_TIME_ANSWERS:
        return KEEP_KIND
    return PERMISSION_KIND


class Channel:
    def __init__(self, out, incoming, ceiling: str, waker=None):
        self.out = out
        self.incoming = incoming
        self.ceiling = ceiling
        self.waker = waker or remote.Waker()
        self.writing = threading.Lock()
        self.prompts = queue.Queue()
        self.answers = {}
        self.open_requests = set()
        self.answered = threading.Condition()
        self.ended = False
        self.stopped_by = ""
        self.told_mode = ""
        self.reader = None

    def start(self) -> None:
        self.waker.install()
        self.reader = threading.Thread(target=self.listen, daemon=True, name="arty-api-incoming")
        self.reader.start()

    def emit(self, event: dict) -> None:
        with self.writing, interrupts_held():
            self.out.write(json.dumps(event, ensure_ascii=False) + "\n")
            self.out.flush()

    def write(self, event: dict) -> None:
        self.emit(event)

    def send(self, event: dict) -> None:
        self.emit(event)

    def tell_mode(self, mode: str) -> None:
        if mode != self.told_mode:
            self.told_mode = mode
            self.emit({"type": "status", "mode": mode, "text": f"Mode: {mode}"})

    def stop_reason(self) -> str:
        by, self.stopped_by = self.stopped_by, ""
        return f"Stopped by {by}." if by else ""

    def take_notices(self) -> list[str]:
        return []

    def next_message(self):
        return None

    def stop(self) -> None:
        self.end()

    def listen(self) -> None:
        while True:
            line = self.incoming.readline(MAX_LINE_BYTES)
            if not line:
                self.end()
                return
            try:
                item = json.loads(line)
            except ValueError:
                item = None
            if isinstance(item, dict):
                self.take(item)
            else:
                self.emit({"type": "error", "text": UNREADABLE})

    def end(self) -> None:
        with self.answered:
            self.ended = True
            self.answered.notify_all()
        self.drop_queued_prompts()
        self.prompts.put(None)

    def drop_queued_prompts(self) -> None:
        while True:
            try:
                self.prompts.get_nowait()
            except queue.Empty:
                return

    def end_now(self) -> None:
        self.end()
        self.stopped_by = ANSWERED_BY
        if not self.waker.stop_turn():
            self.stopped_by = ""

    def take(self, item: dict) -> None:
        kind = item.get("type")
        if kind == "message" and isinstance(item.get("text"), str) and item["text"].strip():
            self.prompts.put(item["text"])
        elif kind == "answer" and isinstance(item.get("request_id"), str) and isinstance(item.get("allow"), bool):
            with self.answered:
                if item["request_id"] in self.open_requests:
                    self.answers[item["request_id"]] = item["allow"]
                    self.answered.notify_all()
        elif kind == "end":
            self.end_now()
        elif kind == "interrupt":
            self.stopped_by = ANSWERED_BY
            if not self.waker.stop_turn():
                self.stopped_by = ""
                self.emit({"type": "status", "text": remote.NOTHING_TO_STOP})

    def next_prompt(self) -> str | None:
        while not self.ended:
            try:
                return self.prompts.get(timeout=POLL_SECONDS)
            except queue.Empty:
                continue
            except KeyboardInterrupt:
                continue
        return None

    def answer(self, prompt: str, answers: dict, question: str, details: str = "") -> tuple[str, str]:
        request_id = secrets.token_hex(REQUEST_ID_BYTES)
        kind = kind_of(answers)
        with self.answered:
            self.open_requests.add(request_id)
        self.emit({"type": "permission", "request_id": request_id, "kind": kind, "question": question,
                   "details": details, "text": f"{question}\n{details}" if details else question})
        try:
            allowed = self.waited(request_id)
        except BaseException:
            self.close_request(request_id)
            self.emit({"type": "permission_answered", "request_id": request_id, "allow": False,
                       "by": self.stopped_by or ANSWERED_BY})
            raise
        self.close_request(request_id)
        choice = self.choice_for(kind, allowed)
        self.emit({"type": "permission_answered", "request_id": request_id, "allow": choice != permissions.NO,
                   "by": ANSWERED_BY})
        return choice, ANSWERED_BY

    def waited(self, request_id: str) -> bool:
        with self.answered:
            while request_id not in self.answers:
                if self.ended:
                    return False
                self.answered.wait(POLL_SECONDS)
            return self.answers.pop(request_id)

    def close_request(self, request_id: str) -> None:
        with self.answered:
            self.open_requests.discard(request_id)
            self.answers.pop(request_id, None)

    def choice_for(self, kind: str, allowed: bool) -> str:
        if not allowed:
            return permissions.NO
        if kind == PLAN_KIND and not is_within(permissions.DEFAULT, self.ceiling):
            self.emit({"type": "status", "text": PLAN_BEYOND_CEILING.format(ceiling=self.ceiling)})
            return permissions.NO
        return permissions.YES


class ApiTerminal(screen.Terminal):
    def show_choices(self, question: str, choices: tuple) -> str:
        return ""

    def show_diff(self, preview: str) -> None:
        return None

    def show_plan(self, plan: str) -> None:
        return None

    def answered(self, prompt: str, answers: dict, question: str, details: str = "") -> tuple[str, str]:
        return self.remote.answer(prompt, answers, question, details)


def init_event(session) -> dict:
    offered = [definition["function"]["name"] for definition in session.offered()]
    return {"type": "system", "subtype": "init", "session_id": session.saved.id, "model": session.client.model,
            "cwd": str(session.workspace.root), "permission_mode": session.gate.mode, "tools": offered}


def served(session, channel: Channel) -> int:
    session.remote = session.terminal.remote = session.terminal.events = channel
    channel.told_mode = session.gate.mode
    cli.tell_sandbox_state(session.workspace, session.terminal)
    channel.emit(init_event(session))
    while True:
        text = channel.next_prompt()
        if text is None or channel.ended:
            return 0
        channel.emit({"type": "user", "text": text})
        answered = asked(session, text)
        channel.emit(cli.result_event(session, answered))


def asked(session, text: str) -> bool:
    try:
        finished = session.ask(text)
    except KeyboardInterrupt:
        return False
    return bool(finished) and bool(session.messages) and session.messages[-1].get("role") == "assistant"


def parse_arguments(argv):
    parser = argparse.ArgumentParser(prog="arty-cli-api-session", add_help=False)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--permission-mode", choices=permissions.MODES, required=True)
    parser.add_argument("--ceiling", choices=permissions.MODES, required=True)
    parser.add_argument("--model", default=None)
    parser.add_argument("--resume", default=None)
    parser.add_argument("--mark", default="")
    found = parser.parse_args(argv)
    if not is_within(found.permission_mode, found.ceiling):
        parser.error("the permission mode is wider than the ceiling")
    return found


def session_words(found) -> list[str]:
    words = ["--project", str(found.project), "--permission-mode", found.permission_mode]
    if found.model:
        words.append(f"--model={found.model}")
    if found.resume:
        words.append(f"--resume={found.resume}")
    return words


def event_stream():
    events = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    sys.stdout.flush()
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    return events


def private_input():
    incoming = os.fdopen(os.dup(sys.stdin.fileno()), "rb")
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, sys.stdin.fileno())
    os.close(nothing)
    return incoming


def main(argv=None) -> int:
    found = parse_arguments(sys.argv[1:] if argv is None else argv)
    if found.mark:
        os.environ[SESSION_MARK] = found.mark
    channel = Channel(event_stream(), private_input(), found.ceiling)
    arguments = cli.parse_arguments(session_words(found))
    arguments.served = lambda session: served(session, channel)
    channel.start()
    terminal = ApiTerminal(out=open(os.devnull, "w", encoding="utf-8"), err=sys.stderr)
    with cli.signals_end_cleanly():
        return cli.main_session(arguments, terminal)


if __name__ == "__main__":
    sys.exit(main())
