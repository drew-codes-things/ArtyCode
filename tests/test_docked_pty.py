import json
import sys
from pathlib import Path

import pytest

from arty_cli import docked
from tests.test_escape_pty import ENTER, ESCAPE, FakeBrain, Terminal, event_line, send_line, wait_until

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals are POSIX only")

MADE_UP_PASSWORD = "pretend-Pass-5150-zq"
REQUEST = "log me in please"
FINAL_ANSWER = "DONE-AFTER-HANDOVER"
PASSWORD_PROGRAM = ("import getpass\nsecret = getpass.getpass('Password: ')\n"
                    "print('logged in' if secret else 'empty')\ninput('next> ')\n")
KINDS = {"interface": [], "plain": ["--plain"]}


class HandoverBrain(FakeBrain):
    def call(self, name: str, arguments: dict) -> dict:
        return {"tool_calls": [{"index": 0, "id": f"call_{name}", "type": "function",
                                "function": {"name": name, "arguments": json.dumps(arguments)}}]}

    def answer(self, handler, body: dict) -> None:
        if REQUEST not in self.last_user_text(body):
            super().answer(handler, body)
            return
        results = [str(message.get("content")) for message in body.get("messages", []) if message.get("role") == "tool"]
        if not results:
            step = self.call("terminal_start", {"command": f"{sys.executable} pw.py", "until": "Password:"})
        elif len(results) == 1:
            step = self.call("terminal_handover", {"terminal": "1", "reason": "type your password"})
        else:
            handler.wfile.write(event_line({"content": FINAL_ANSWER}))
            handler.wfile.write(event_line({}, "stop"))
            handler.wfile.write(b"data: [DONE]\n\n")
            return
        handler.wfile.write(event_line(step))
        handler.wfile.write(event_line({}, "tool_calls"))


@pytest.fixture(params=list(KINDS))
def handing(request, tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "pw.py").write_text(PASSWORD_PROGRAM)
    brain = HandoverBrain(folder)
    terminal = Terminal(brain, tmp_path, ["--permission-mode", "allow-all", *KINDS[request.param]])
    assert wait_until(terminal, lambda: "Mode" in terminal.shown or "Ask Arty" in terminal.shown), terminal.shown
    yield terminal, brain
    terminal.close()
    brain.stop()


def test_a_real_handover_in_a_real_terminal_keeps_the_password_away_from_the_model_and_every_file(handing, tmp_path):
    terminal, brain = handing
    send_line(terminal, REQUEST)
    assert terminal.sees("you have the keyboard"), terminal.shown[-1500:]
    assert terminal.sees("Password:"), terminal.shown[-1500:]
    terminal.read_for(0.5)
    terminal.type(MADE_UP_PASSWORD.encode() + ENTER)
    assert terminal.sees("next>"), terminal.shown[-1500:]
    terminal.read_for(0.5)
    terminal.type(ESCAPE)
    assert terminal.sees(FINAL_ANSWER), terminal.shown[-1500:]
    sent = json.dumps(brain.requests)
    assert docked.HANDED_BACK_NOTE in sent
    assert MADE_UP_PASSWORD not in sent
    assert MADE_UP_PASSWORD not in terminal.shown
    written = [path for path in Path(tmp_path).rglob("*") if path.is_file()]
    assert any(path.suffix == ".jsonl" for path in written)
    for path in written:
        assert MADE_UP_PASSWORD.encode() not in path.read_bytes(), path
