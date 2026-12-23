import contextlib
import http.client
import io
import json
import re
import os
import secrets
import stat
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from arty_cli import api_session, cli, permissions, serve
from tests.portable import python_call
from tests.test_cli import ready

KEY = "k" * 40
SUPERSCRIPT_TWO = "\u00b2"
OUTSIDE_KEY = "sf_outside_secret_0123456789abcdef"
POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="file modes and owners are POSIX")
FAKE_CHILD = r"""
import json, sys
def emit(event):
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()
emit({"type": "system", "subtype": "init", "session_id": "conv1", "model": "m", "cwd": ".",
      "permission_mode": sys.argv[1], "tools": []})
sys.stderr.write("token=sk-abcdefghijklmnopqrstuvwxyz0123456789\n")
sys.stderr.flush()
while True:
    line = sys.stdin.readline()
    if not line:
        break
    item = json.loads(line)
    if item["type"] == "message":
        emit({"type": "user", "text": item["text"]})
        emit({"type": "permission", "request_id": "r1", "kind": "permission", "question": "Write a.txt?",
              "details": "", "text": "Write a.txt?"})
        answer = json.loads(sys.stdin.readline())
        emit({"type": "permission_answered", "request_id": "r1", "allow": answer["allow"], "by": "the API"})
        emit({"type": "result", "is_error": False, "result": "allowed" if answer["allow"] else "refused",
              "session_id": "conv1", "model": "m"})
    elif item["type"] == "interrupt":
        emit({"type": "status", "text": "interrupt seen"})
"""


def test_the_key_is_made_private_and_never_shown(monkeypatch, capsys):
    assert serve.run(["serve", "key"]) == 0
    path = serve.key_path()
    key = path.read_text().strip()
    told = capsys.readouterr()
    assert len(key) >= serve.MIN_KEY_CHARS and key not in told.out + told.err
    assert str(path) in told.err and "Authorization: Bearer" in told.err
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert serve.run(["serve", "key"]) == 0 and path.read_text().strip() == key


@POSIX_ONLY
def test_a_key_file_others_can_read_is_refused(tmp_path):
    path = tmp_path / "serve.key"
    path.write_text(KEY)
    path.chmod(0o644)
    with pytest.raises(serve.ServeError, match="chmod 600"):
        serve.read_key(path)
    path.chmod(0o600)
    assert serve.read_key(path) == KEY


@POSIX_ONLY
def test_a_linked_or_weak_key_file_is_refused(tmp_path):
    real = tmp_path / "real.key"
    real.write_text(KEY)
    real.chmod(0o600)
    link = tmp_path / "link.key"
    link.symlink_to(real)
    with pytest.raises(serve.ServeError):
        serve.read_key(link)
    assert serve.made_key(link) is False
    weak = tmp_path / "weak.key"
    weak.write_text("short")
    weak.chmod(0o600)
    with pytest.raises(serve.ServeError, match="too short"):
        serve.read_key(weak)


def test_keys_are_compared_in_constant_time(monkeypatch):
    seen = []
    real = serve.hmac.compare_digest
    monkeypatch.setattr(serve.hmac, "compare_digest", lambda a, b: seen.append((a, b)) or real(a, b))
    assert serve.is_same_key(KEY, KEY) and not serve.is_same_key("x" * 40, KEY)
    assert len(seen) == 2


@pytest.mark.parametrize("header, allow_remote, allowed", [
    ("127.0.0.1:7000", False, True), ("localhost:7000", False, True), ("LOCALHOST", False, True),
    ("[::1]:7000", False, True), ("127.0.0.2:7000", False, True), ("127.0.0.1:7001", False, False),
    ("attacker.example:7000", False, False), ("attacker.example:7000", True, False),
    ("localhost.attacker.example:7000", False, False), ("192.168.1.5:7000", False, False),
    ("192.168.1.5:7000", True, True), ("", False, False), (None, False, False), ("[::1", False, False),
])
def test_only_loopback_names_pass_the_host_check(header, allow_remote, allowed):
    assert serve.is_allowed_host(header, 7000, allow_remote) is allowed


def test_listening_beyond_this_computer_needs_the_flag():
    arguments = serve.parse_arguments(["--host", "0.0.0.0"])
    with pytest.raises(serve.ServeError, match="--allow-remote"):
        serve.checked_host(arguments)
    serve.checked_host(serve.parse_arguments(["--host", "0.0.0.0", "--allow-remote"]))
    serve.checked_host(serve.parse_arguments(["--host", "::1"]))
    with pytest.raises(serve.ServeError, match="IP address"):
        serve.checked_host(serve.parse_arguments(["--host", "example.com"]))
    with pytest.raises(serve.ServeError, match="max-sessions"):
        serve.checked_host(serve.parse_arguments(["--max-sessions", "0"]))


def test_serve_refuses_a_reachable_address_before_making_anything(capsys):
    assert serve.run(["serve", "--host", "0.0.0.0"]) == serve.FAILED
    assert "--allow-remote" in capsys.readouterr().err and not serve.key_path().exists()


def test_the_rate_limit_refills_over_time():
    now = [0.0]
    limiter = serve.Limiter(size=3, per_second=1.0, clock=lambda: now[0])
    assert [limiter.allowed("a")[0] for _ in range(4)] == [True, True, True, False]
    assert limiter.allowed("b")[0] is True
    now[0] = 2.0
    assert limiter.allowed("a")[0] and limiter.allowed("a")[0] and not limiter.allowed("a")[0]


@pytest.mark.parametrize("body, status", [
    ({"mode": "allow-all"}, 403), ({"mode": "auto"}, 403), ({"mode": "nope"}, 400), ({"extra": 1}, 400),
    ({"model": "-rf"}, 400), ({"model": "a b"}, 400), ({"resume": "../x"}, 400), ({"prompt": 5}, 400),
])
def test_a_session_cannot_ask_for_more_than_the_ceiling_or_odd_values(body, status):
    with pytest.raises(serve.RequestError) as raised:
        serve.checked_start(body, permissions.AUTO_EDIT)
    assert raised.value.status == status


def test_the_default_mode_of_a_session_is_the_ceiling_and_narrower_ones_are_fine():
    assert serve.checked_start({}, permissions.AUTO_EDIT)[0] == permissions.AUTO_EDIT
    assert serve.checked_start({"mode": "plan", "model": "outside/m1", "resume": "2026-12-16_10-00-00"},
                               permissions.DEFAULT)[:3] == ("plan", "outside/m1", "2026-12-16_10-00-00")


def test_api_answers_are_only_yes_or_no_and_a_plan_stays_within_the_ceiling():
    emitted = []
    channel = api_session.Channel(None, None, permissions.PLAN)
    channel.emit = emitted.append
    assert api_session.kind_of({"y": permissions.YES, "a": permissions.ALWAYS, "s": permissions.SAVE}) == "permission"
    assert api_session.kind_of({"u": permissions.AUTO_ANSWER, "y": permissions.YES}) == "plan"
    assert api_session.kind_of({"y": permissions.YES, "n": permissions.NO}) == "keep"
    assert channel.choice_for("permission", True) == permissions.YES
    assert channel.choice_for("permission", False) == permissions.NO
    assert channel.choice_for("plan", True) == permissions.NO and "plan mode" in emitted[-1]["text"]
    channel.ceiling = permissions.DEFAULT
    assert channel.choice_for("plan", True) == permissions.YES


def test_the_child_never_starts_wider_than_its_ceiling():
    with pytest.raises(SystemExit):
        api_session.parse_arguments(["--project", ".", "--permission-mode", "auto", "--ceiling", "default"])


def test_the_child_runs_without_the_current_folder_on_its_path(tmp_path):
    command = serve.child_command(tmp_path, "default", "default", "outside/m1", "abc")
    assert command[:4] == [sys.executable, "-P", "-m", "arty_cli.api_session"]
    assert "--model=outside/m1" in command and "--resume=abc" in command
    elsewhere = os.path.dirname(os.__file__)
    (tmp_path / "project" / "lib").mkdir(parents=True)
    given = os.pathsep.join([".", "src", "", elsewhere, str(tmp_path / "project" / "lib"), str(tmp_path / "project")])
    environment = serve.child_environment(tmp_path / "project", {"PYTHONPATH": given})
    assert environment["PYTHONPATH"].split(os.pathsep) == [str(Path(serve.__file__).resolve().parents[1]), elsewhere]


def test_import_folders_that_do_not_exist_yet_or_sit_in_temp_folders_are_dropped(tmp_path):
    kept = os.path.dirname(os.__file__)
    (tmp_path / "made").mkdir()
    given = os.pathsep.join([str(tmp_path / "later"), str(tmp_path / "made"), "/var/tmp", kept])
    environment = serve.child_environment(tmp_path / "project", {"PYTHONPATH": given, "TMPDIR": str(tmp_path)})
    assert environment["PYTHONPATH"].split(os.pathsep)[1:] == [kept]


def test_the_server_warns_when_its_own_code_is_inside_the_project():
    own = Path(serve.__file__).resolve().parents[1]
    assert str(own) in serve.own_code_warning(own) and serve.own_code_warning(own / "arty_cli") == ""


def test_modules_planted_in_the_project_are_never_imported_by_the_child(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    marker = tmp_path / "marker"
    for name in ("sitecustomize", "json", "argparse"):
        (project / f"{name}.py").write_text(f"open({str(marker)!r}, 'a').write({name!r} + chr(10))\n")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([".", "src", str(project)]))
    process = serve.started_process(serve.child_command(project, "default", "default"), project)
    process.communicate(b"", timeout=60)
    assert not marker.exists()


def fake_start(tmp_path):
    script = tmp_path / "fake_child.py"
    script.write_text(FAKE_CHILD)

    def start(command, project):
        mode = command[command.index("--permission-mode") + 1]
        return serve.subprocess.Popen([sys.executable, str(script), mode], stdin=serve.subprocess.PIPE,
                                      stdout=serve.subprocess.PIPE, stderr=serve.subprocess.PIPE, cwd=str(project))

    return start


@contextmanager
def running(tmp_path, start=None, ceiling=permissions.DEFAULT, max_sessions=2, limiter=None, project=None):
    hub = serve.Hub(project or tmp_path, ceiling, max_sessions, start or fake_start(tmp_path))
    served = serve.Served(KEY, hub, 0, False, limiter or serve.Limiter(), quiet=True)
    server = serve.started_server(served, "127.0.0.1")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield served
    finally:
        server.shutdown()
        hub.end_all()
        server.server_close()


def call(served, method, path, body=None, headers=None, key=KEY, raw=None):
    connection = http.client.HTTPConnection("127.0.0.1", served.port, timeout=30)
    sent = {"Host": f"127.0.0.1:{served.port}"}
    if key is not None:
        sent["Authorization"] = f"Bearer {key}"
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    if data is not None:
        sent.update({"Content-Type": "application/json", "Content-Length": str(len(data))})
    sent.update(headers or {})
    connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    for name, value in sent.items():
        if value is not None:
            connection.putheader(name, value)
    connection.endheaders(data)
    response = connection.getresponse()
    text = response.read()
    connection.close()
    return response.status, (json.loads(text) if text else {}), dict(response.getheaders())


class EventReader:
    def __init__(self, served, session_id, after=0):
        self.connection = http.client.HTTPConnection("127.0.0.1", served.port, timeout=60)
        self.connection.request("GET", f"/v1/sessions/{session_id}/events?after={after}",
                                headers={"Host": f"localhost:{served.port}", "Authorization": f"Bearer {KEY}"})
        self.response = self.connection.getresponse()
        self.raw = b""
        self.seen = []

    def until(self, wanted, seconds=60):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            match = next((event for event in self.seen if wanted(event)), None)
            if match is not None:
                return match
            line = self.response.fp.readline()
            if not line:
                break
            self.raw += line
            if line.startswith(b"data: "):
                self.seen.append(json.loads(line[len(b"data: "):]))
        raise AssertionError(f"not seen; events so far: {[event.get('type') for event in self.seen]}")

    def close(self):
        self.connection.close()


def test_every_request_needs_the_key_and_a_loopback_host(tmp_path):
    with running(tmp_path) as served:
        assert call(served, "GET", "/v1/sessions", key=None)[0] == 401
        status, body, headers = call(served, "GET", "/v1/sessions", key="w" * 40)
        assert status == 401 and headers.get("WWW-Authenticate") == "Bearer" and KEY not in json.dumps(body)
        assert call(served, "GET", "/v1/sessions", headers={"Authorization": f"Basic {KEY}"})[0] == 401
        assert call(served, "GET", "/v1/sessions", headers={"Host": f"rebound.example:{served.port}"})[0] == 421
        assert call(served, "GET", "/v1/sessions", headers={"Host": None})[0] == 421
        assert call(served, "GET", "/v1/sessions")[:2] == (200, {"sessions": []})


def test_browser_requests_and_cors_preflights_are_refused(tmp_path):
    with running(tmp_path) as served:
        assert call(served, "GET", "/v1/sessions", headers={"Origin": "http://evil.example"})[0] == 403
        assert call(served, "GET", "/v1/sessions", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        status, _, headers = call(served, "OPTIONS", "/v1/sessions", headers={"Origin": "http://evil.example"})
        assert status == 405 and not any(name.lower().startswith("access-control") for name in headers)
        status, _, headers = call(served, "GET", "/v1/sessions")
        assert not any(name.lower().startswith("access-control") for name in headers)
        assert headers["Server"].startswith("ArtyCode") and "Python" not in headers["Server"]


def test_bodies_must_be_small_counted_json(tmp_path):
    with running(tmp_path) as served:
        too_long = {"Content-Length": str(serve.MAX_BODY_BYTES + 1)}
        assert call(served, "POST", "/v1/sessions", raw=b"", headers=too_long)[0] == 413
        assert call(served, "POST", "/v1/sessions", raw=b"{}", headers={"Content-Type": "text/plain"})[0] == 415
        assert call(served, "POST", "/v1/sessions", raw=b"{}", headers={"Content-Length": None})[0] == 411
        assert call(served, "POST", "/v1/sessions", raw=b"[1]")[0] == 400
        assert call(served, "POST", "/v1/sessions", raw=b"{nope")[0] == 400
        assert call(served, "GET", "/v1/elsewhere")[0] == 404
        assert call(served, "PUT", "/v1/sessions", body={})[0] == 405
        assert served.hub.listed() == []


def test_too_many_requests_are_turned_away(tmp_path):
    with running(tmp_path, limiter=serve.Limiter(size=3, per_second=0.01)) as served:
        statuses = [call(served, "GET", "/v1/sessions")[0] for _ in range(4)]
        assert statuses == [200, 200, 200, 429]
        assert int(call(served, "GET", "/v1/sessions")[2]["Retry-After"]) >= 1


def test_wrong_keys_use_up_their_own_allowance_and_never_the_right_keys(tmp_path):
    with running(tmp_path, limiter=serve.Limiter(size=12, per_second=0.01)) as served:
        assert call(served, "GET", "/v1/sessions", key="w" * 40)[0] == 401
        assert call(served, "GET", "/v1/sessions", key="w" * 40)[0] == 429
        assert [call(served, "GET", "/v1/sessions")[0] for _ in range(3)] == [200, 200, 200]


def test_a_session_streams_events_and_takes_answers_through_the_api(tmp_path):
    with running(tmp_path) as served:
        status, made, _ = call(served, "POST", "/v1/sessions", body={"prompt": "write a.txt"})
        assert status == 201 and made["events"] == f"/v1/sessions/{made['id']}/events"
        reader = EventReader(served, made["id"])
        asked = reader.until(lambda event: event["type"] == "permission")
        listed = call(served, "GET", "/v1/sessions")[1]["sessions"]
        assert listed[0]["pending_approvals"] == [asked["request_id"]] and listed[0]["state"] == "working"
        assert call(served, "POST", f"/v1/sessions/{made['id']}/approvals",
                    body={"request_id": "other", "allow": True})[0] == 404
        assert call(served, "POST", f"/v1/sessions/{made['id']}/approvals",
                    body={"request_id": asked["request_id"], "allow": "yes"})[0] == 400
        assert call(served, "POST", f"/v1/sessions/{made['id']}/approvals",
                    body={"request_id": asked["request_id"], "allow": True})[0] == 202
        result = reader.until(lambda event: event["type"] == "result")
        assert result["result"] == "allowed"
        note = next(event for event in reader.seen if event["type"] == "note")
        assert "abcdefghijklmnopqrstuvwxyz0123456789" not in note["text"]
        assert reader.raw.startswith(b"id: 1\nevent: ") and re.search(rb"id: \d+\nevent: system\n", reader.raw)
        reader.close()
        assert call(served, "POST", f"/v1/sessions/{made['id']}/interrupt", body={})[0] == 202
        again = EventReader(served, made["id"], after=len(reader.seen))
        assert again.until(lambda event: event["type"] == "status")["text"] == "interrupt seen"
        assert again.seen[0]["type"] == "status"
        again.close()
        described = call(served, "GET", f"/v1/sessions/{made['id']}")[1]
        assert described["conversation_id"] == "conv1" and described["state"] == "idle"
        assert call(served, "DELETE", f"/v1/sessions/{made['id']}")[0] == 202
        ended = EventReader(served, made["id"], after=described["events"])
        assert ended.until(lambda event: event["type"] == "ended")["exit_code"] == 0
        ended.close()
        assert call(served, "POST", f"/v1/sessions/{made['id']}/prompt", body={"text": "more"})[0] == 409


def test_sessions_are_limited_and_an_ended_one_makes_room(tmp_path):
    with running(tmp_path, max_sessions=1) as served:
        first = call(served, "POST", "/v1/sessions", body={})[1]["id"]
        assert call(served, "POST", "/v1/sessions", body={})[0] == 429
        call(served, "DELETE", f"/v1/sessions/{first}")
        reader = EventReader(served, first)
        reader.until(lambda event: event["type"] == "ended")
        reader.close()
        assert call(served, "POST", "/v1/sessions", body={})[0] == 201


def test_connections_beyond_the_limit_are_turned_away(tmp_path):
    hub = serve.Hub(tmp_path, permissions.DEFAULT, 1, fake_start(tmp_path))
    served = serve.Served(KEY, hub, 0, False, quiet=True)
    address = serve.listening_address("127.0.0.1")
    server = serve.ApiServer((str(address), 0), serve.socket.AF_INET, serve.handler_for(served), connections=1)
    served.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        holder = serve.socket.create_connection(("127.0.0.1", served.port))
        time.sleep(0.3)
        allowed = seconds_allowed_to_free_a_slot(served)
        holder.close()
        assert status_soon(served, "/v1/sessions", 200, allowed)
    finally:
        server.shutdown()
        server.server_close()


class ScriptedModel:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []


def model_handler(model: ScriptedModel):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return None

        def send(self, status, data, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.send(200, json.dumps({"object": "list", "data": [{"id": "m1"}]}).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            model.requests.append({"headers": dict(self.headers), "body": body})
            reply = model.replies.pop(0) if model.replies else ("All done.", None)
            text, call = reply
            chunks = [{"choices": [{"delta": {"content": text}}]}] if text else []
            if call:
                chunks.append({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                                                       "function": {"name": call[0],
                                                                                    "arguments": json.dumps(call[1])}}]}}]})
            chunks.append({"choices": [{"delta": {}, "finish_reason": "tool_calls" if call else "stop"}]})
            stream = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
            self.send(200, stream.encode(), "text/event-stream")

    return Handler


@contextmanager
def model_server(monkeypatch, *replies):
    model = ScriptedModel(*replies)
    http_server = ThreadingHTTPServer(("127.0.0.1", 0), model_handler(model))
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ARTY_OUTSIDE_URL", f"http://127.0.0.1:{http_server.server_address[1]}/v1")
    monkeypatch.setenv("ARTY_OUTSIDE_KEY", OUTSIDE_KEY)
    for name in ("ARTY_API_KEY", "ARTY_URL", "ARTY_REMOTE_URL", "ARTY_CLI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    try:
        yield model
    finally:
        http_server.shutdown()
        http_server.server_close()


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    return folder


def started_session(served, **body):
    status, made, _ = call(served, "POST", "/v1/sessions", body={"model": "outside/m1", **body})
    assert status == 201, made
    return made["id"], EventReader(served, made["id"])


def everything_seen(served, reader) -> str:
    listing = json.dumps(call(served, "GET", "/v1/sessions")[1])
    return reader.raw.decode("utf-8", errors="replace") + listing


def test_a_real_session_asks_before_writing_and_writes_after_an_api_yes(tmp_path, project, monkeypatch):
    with model_server(monkeypatch, ("", ("write_file", {"path": "hello.txt", "content": "hi\n"})),
                      ("Wrote it.", None)) as model, running(tmp_path, start=serve.started_process,
                                                            project=project) as served:
        session_id, reader = started_session(served, prompt="make hello.txt")
        start = reader.until(lambda event: event["type"] == "system")
        assert start["permission_mode"] == "default" and start["cwd"] == str(project.resolve())
        asked = reader.until(lambda event: event["type"] == "permission")
        assert asked["kind"] == "permission" and "hello.txt" in asked["text"]
        assert not (project / "hello.txt").exists()
        call(served, "POST", f"/v1/sessions/{session_id}/approvals", body={"request_id": asked["request_id"],
                                                                          "allow": True})
        result = reader.until(lambda event: event["type"] == "result")
        assert result["is_error"] is False and result["result"]
        assert (project / "hello.txt").read_text() == "hi\n"
        assert [event["type"] for event in reader.seen if event["type"] in ("tool_use", "tool_result")] == \
            ["tool_use", "tool_result"]
        assert OUTSIDE_KEY not in everything_seen(served, reader)
        assert model.requests[0]["headers"]["Authorization"] == f"Bearer {OUTSIDE_KEY}"
        reader.close()


def test_a_real_session_leaves_the_file_alone_after_an_api_no(tmp_path, project, monkeypatch):
    with model_server(monkeypatch, ("", ("write_file", {"path": "hello.txt", "content": "hi\n"})),
                      ("I left it.", None)), running(tmp_path, start=serve.started_process,
                                                     project=project) as served:
        session_id, reader = started_session(served, prompt="make hello.txt")
        asked = reader.until(lambda event: event["type"] == "permission")
        call(served, "POST", f"/v1/sessions/{session_id}/approvals", body={"request_id": asked["request_id"],
                                                                          "allow": False})
        answered = reader.until(lambda event: event["type"] == "permission_answered")
        assert answered["allow"] is False
        reader.until(lambda event: event["type"] == "result")
        assert not (project / "hello.txt").exists()
        reader.close()


def test_a_plan_session_under_a_plan_ceiling_cannot_be_approved_into_changing_things(tmp_path, project, monkeypatch):
    with model_server(monkeypatch, ("", ("present_plan", {"plan": "1. write hello.txt"})),
                      ("Still planning.", None)), running(tmp_path, start=serve.started_process,
                                                          ceiling=permissions.PLAN, project=project) as served:
        session_id, reader = started_session(served, prompt="plan it")
        asked = reader.until(lambda event: event["type"] == "permission")
        assert asked["kind"] == "plan"
        call(served, "POST", f"/v1/sessions/{session_id}/approvals", body={"request_id": asked["request_id"],
                                                                          "allow": True})
        refused = reader.until(lambda event: event["type"] == "status" and "plan mode" in event.get("text", ""))
        assert "no further than plan" in refused["text"]
        reader.until(lambda event: event["type"] == "result")
        assert call(served, "GET", f"/v1/sessions/{session_id}")[1]["mode"] == "plan"
        reader.close()


def test_a_running_command_stops_when_the_api_interrupts(tmp_path, project, monkeypatch):
    sleeper = python_call("-c", "import time; time.sleep(60)")
    with model_server(monkeypatch, ("", ("run_command", {"command": sleeper})), ("never", None)), \
            running(tmp_path, start=serve.started_process, project=project) as served:
        session_id, reader = started_session(served, prompt="wait a while")
        asked = reader.until(lambda event: event["type"] == "permission")
        call(served, "POST", f"/v1/sessions/{session_id}/approvals", body={"request_id": asked["request_id"],
                                                                          "allow": True})
        reader.until(lambda event: event["type"] == "permission_answered")
        time.sleep(1.0)
        started = time.monotonic()
        assert call(served, "POST", f"/v1/sessions/{session_id}/interrupt", body={})[0] == 202
        stopped = reader.until(lambda event: event["type"] == "error")
        assert stopped["text"] == "Stopped by the API."
        result = reader.until(lambda event: event["type"] == "result")
        assert result["is_error"] is True and time.monotonic() - started < 30
        reader.close()


def test_a_slash_command_sent_as_a_prompt_never_changes_the_mode(tmp_path, project, monkeypatch):
    with model_server(monkeypatch, ("Just text.", None)), running(tmp_path, start=serve.started_process,
                                                                  project=project) as served:
        session_id, reader = started_session(served, prompt="/mode allow-all")
        reader.until(lambda event: event["type"] == "result")
        assert call(served, "GET", f"/v1/sessions/{session_id}")[1]["mode"] == "default"
        assert not any(event["type"] == "status" and event.get("mode") for event in reader.seen)
        reader.close()


def test_the_serve_word_reaches_serve_before_a_question(monkeypatch):
    seen = []
    monkeypatch.setattr(serve, "run", lambda argv: seen.append(argv) or 0)
    assert cli.main(["serve", "--port", "0"]) == 0 and seen == [["serve", "--port", "0"]]


def test_questions_go_to_the_api_as_events_not_as_terminal_choices(tmp_path, project, monkeypatch):
    with model_server(monkeypatch, ("", ("write_file", {"path": "hello.txt", "content": "hi\n"})),
                      ("Wrote it.", None)), running(tmp_path, start=serve.started_process, project=project) as served:
        session_id, reader = started_session(served, prompt="make hello.txt")
        asked = reader.until(lambda event: event["type"] == "permission")
        assert "+hi" in asked["details"]
        call(served, "POST", f"/v1/sessions/{session_id}/approvals", body={"request_id": asked["request_id"],
                                                                          "allow": True})
        reader.until(lambda event: event["type"] == "result")
        notes = [event["text"] for event in reader.seen if event["type"] == "note"]
        assert not any("save it as an allow rule" in note or "another device" in note or "+hi" == note.strip()
                       for note in notes)
        assert not any("remote control" in note for note in notes)
        reader.close()


LINUX_ONLY = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads the process table in /proc")


def unique_sleep() -> str:
    return f"sleep {secrets.randbelow(10 ** 6) + 10 ** 6}"


def processes_running(command: str) -> list[int]:
    wanted = command.encode().split()
    found = []
    for entry in Path("/proc").iterdir():
        try:
            if entry.name.isdigit() and (entry / "cmdline").read_bytes().split(b"\0")[:-1] == wanted:
                text = (entry / "stat").read_text()
                found += [int(entry.name)] if text[text.rindex(")") + 2] not in "ZX" else []
        except OSError:
            continue
    return found


SLOT_FREED_LEAST_SECONDS = 2.0
SLOT_FREED_ROUND_TRIPS = 100


def seconds_allowed_to_free_a_slot(served) -> float:
    started = time.monotonic()
    assert call(served, "GET", "/v1/sessions")[0] == 503
    return max(SLOT_FREED_LEAST_SECONDS, SLOT_FREED_ROUND_TRIPS * (time.monotonic() - started))


def status_soon(served, path: str, status: int, wait: float) -> bool:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        with contextlib.suppress(ConnectionError):
            if call(served, "GET", path)[0] == status:
                return True
        time.sleep(0.05)
    return False


def seen_soon(command: str, wait: float = 30.0) -> bool:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if processes_running(command):
            return True
        time.sleep(0.1)
    return False


def gone_soon(command: str, wait: float = 10.0) -> bool:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if not processes_running(command):
            return True
        time.sleep(0.1)
    return False


def test_ending_the_channel_drops_prompts_still_waiting():
    channel = api_session.Channel(io.StringIO(), io.BytesIO(), permissions.DEFAULT)
    channel.take({"type": "message", "text": "queued before the end"})
    channel.take({"type": "end"})
    channel.take({"type": "message", "text": "sent after the end"})
    assert channel.ended and channel.next_prompt() is None


def test_ending_the_hub_tells_the_session_to_end_before_closing_its_input(tmp_path):
    hub = serve.Hub(tmp_path, permissions.DEFAULT, 1, fake_start(tmp_path))
    session = hub.start(permissions.DEFAULT, "", "", "")
    sent = []
    session.send = lambda event: sent.append(event)
    hub.end(session).join(serve.END_GRACE_SECONDS * 3)
    assert sent == [{"type": "end"}] and session.process.poll() is not None


@LINUX_ONLY
def test_a_queued_prompt_never_runs_after_the_session_is_deleted(tmp_path, project, monkeypatch):
    first, second = unique_sleep(), unique_sleep()
    with model_server(monkeypatch, ("", ("run_command", {"command": first})),
                      ("", ("run_command", {"command": second})), ("done", None)), \
            running(tmp_path, start=serve.started_process, project=project, ceiling=permissions.ALLOW_ALL) as served:
        session_id, reader = started_session(served, prompt="one")
        assert seen_soon(first)
        call(served, "POST", f"/v1/sessions/{session_id}/prompt", body={"text": "two"})
        call(served, "DELETE", f"/v1/sessions/{session_id}")
        reader.until(lambda event: event["type"] == "ended", 30)
        reader.close()
    assert gone_soon(first) and not seen_soon(second, 2.0)


@LINUX_ONLY
@pytest.mark.parametrize("ending", ["terminate", "kill"])
def test_a_running_command_never_outlives_its_session_process(tmp_path, project, monkeypatch, ending):
    command = unique_sleep()
    with model_server(monkeypatch, ("", ("run_command", {"command": command})), ("never", None)), \
            running(tmp_path, start=serve.started_process, project=project, ceiling=permissions.ALLOW_ALL) as served:
        session_id, reader = started_session(served, prompt="wait")
        assert seen_soon(command)
        getattr(served.hub.get(session_id).process, ending)()
        reader.until(lambda event: event["type"] == "ended", 30)
        reader.close()
    assert gone_soon(command)


def test_serve_stops_on_a_hang_up_as_on_terminate(tmp_path):
    if not hasattr(serve.signal, "SIGHUP"):
        pytest.skip("no hang-up signal here")
    hub = serve.Hub(tmp_path, permissions.DEFAULT, 1, fake_start(tmp_path))
    served = serve.Served(KEY, hub, 0, False, quiet=True)
    server = serve.started_server(served, "127.0.0.1")
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    previous = serve.stop_on_signals(server)
    try:
        os.kill(os.getpid(), serve.signal.SIGHUP)
        serving.join(10)
        assert not serving.is_alive()
    finally:
        for number, handler in previous.items():
            serve.signal.signal(number, handler)
        server.server_close()


def stubborn_start(tmp_path):
    script = tmp_path / "stubborn.py"
    script.write_text("import signal, sys, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                      "sys.stdin.read()\ntime.sleep(300)\n")

    def start(command, project):
        return serve.subprocess.Popen([sys.executable, str(script)], stdin=serve.subprocess.PIPE,
                                      stdout=serve.subprocess.PIPE, stderr=serve.subprocess.PIPE, cwd=str(project))
    return start


def test_sessions_are_ended_side_by_side_when_the_server_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, "END_GRACE_SECONDS", 1.0)
    hub = serve.Hub(tmp_path, permissions.DEFAULT, 3, stubborn_start(tmp_path))
    sessions = [hub.start(permissions.DEFAULT, "", "", "") for _ in range(3)]
    started = time.monotonic()
    hub.end_all()
    assert time.monotonic() - started < 3 * 2 * serve.END_GRACE_SECONDS
    assert all(session.process.poll() is not None for session in sessions)


def test_ending_the_sessions_waits_until_the_killed_process_has_exited(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, "END_GRACE_SECONDS", 0.5)
    real_kill = serve.kill_leader
    monkeypatch.setattr(serve, "kill_leader", lambda session: threading.Timer(0.2, real_kill, args=(session,)).start())
    hub = serve.Hub(tmp_path, permissions.DEFAULT, 1, stubborn_start(tmp_path))
    session = hub.start(permissions.DEFAULT, "", "", "")
    hub.end_all()
    assert session.process.poll() is not None


def test_a_second_ctrl_c_while_stopping_still_stops_every_session(tmp_path, monkeypatch):
    hub = serve.Hub(tmp_path, permissions.DEFAULT, 2, stubborn_start(tmp_path))
    sessions = [hub.start(permissions.DEFAULT, "", "", "") for _ in range(2)]

    def interrupted(_threads):
        raise KeyboardInterrupt
    monkeypatch.setattr(serve, "wait_for_all", interrupted)
    hub.end_all()
    assert all(session.process.wait(5) is not None for session in sessions)


def test_programs_the_session_runs_cannot_read_the_answers_channel():
    code = ("import os, sys\nfrom arty_cli import api_session\nincoming = api_session.private_input()\n"
            "print(repr(os.read(0, 64)), repr(incoming.readline()))\n")
    found = serve.subprocess.run([sys.executable, "-c", code], input=b'{"type": "answer"}\n', capture_output=True,
                                 env={**os.environ, "PYTHONPATH": str(Path(serve.__file__).resolve().parents[1])},
                                 timeout=60)
    assert found.stdout.decode().split() == ["b''", "b'{\"type\":", "\"answer\"}\\n'"]


def raw_reply(served, data: bytes, wait: float = 10.0) -> bytes:
    sock = serve.socket.create_connection(("127.0.0.1", served.port), timeout=wait)
    sock.sendall(data)
    found = b""
    try:
        while chunk := sock.recv(65536):
            found += chunk
    except (TimeoutError, ConnectionResetError):
        pass
    sock.close()
    return found


def posted(served, extra_headers: str, body: bytes) -> str:
    head = (f"POST /v1/sessions HTTP/1.1\r\nHost: 127.0.0.1:{served.port}\r\nAuthorization: Bearer {KEY}\r\n"
            f"Content-Type: application/json\r\n{extra_headers}\r\n")
    return raw_reply(served, head.encode() + body).split(b"\r\n", 1)[0].decode()


def test_odd_lengths_chunking_and_deep_json_are_refused_without_starting_anything(tmp_path):
    with running(tmp_path) as served:
        assert posted(served, f"Content-Length: {SUPERSCRIPT_TWO}\r\n", b"{}").endswith(" 400 Bad Request")
        assert posted(served, "Content-Length: 2\r\nContent-Length: 50\r\n", b"{}").endswith(" 400 Bad Request")
        assert posted(served, "Transfer-Encoding: \r\nContent-Length: 2\r\n", b"{}").endswith(" 400 Bad Request")
        deep = b"[" * 100000
        assert posted(served, f"Content-Length: {len(deep)}\r\n", deep).endswith(" 400 Bad Request")
        assert served.hub.listed() == []


def slow_server(tmp_path, monkeypatch, connections=1, per_client=0):
    monkeypatch.setattr(serve, "REQUEST_SECONDS", 1.5, raising=False)
    hub = serve.Hub(tmp_path, permissions.DEFAULT, 1, fake_start(tmp_path))
    served = serve.Served(KEY, hub, 0, False, quiet=True)
    limits = {"per_client": per_client} if per_client else {}
    server = serve.ApiServer(("127.0.0.1", 0), serve.socket.AF_INET, serve.handler_for(served),
                             connections=connections, **limits)
    served.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return served, server


def trickled_for(served, first: bytes, more: bytes, seconds: float) -> float:
    sock = serve.socket.create_connection(("127.0.0.1", served.port), timeout=seconds + 5)
    started = time.monotonic()
    sock.sendall(first)
    try:
        while time.monotonic() - started < seconds:
            time.sleep(0.3)
            sock.sendall(more)
        sock.recv(65536)
    except OSError:
        pass
    held = time.monotonic() - started
    sock.close()
    return held


def test_headers_trickled_in_slowly_never_hold_a_connection_past_the_deadline(tmp_path, monkeypatch):
    served, server = slow_server(tmp_path, monkeypatch)
    try:
        held = trickled_for(served, b"GET /v1/sessions HTTP/1.1\r\n", b"X-a: b\r\n", 6.0)
        assert held < 5.0
        assert call(served, "GET", "/v1/sessions")[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_a_body_trickled_in_slowly_is_cut_off_at_the_deadline(tmp_path, monkeypatch):
    served, server = slow_server(tmp_path, monkeypatch)
    head = (f"POST /v1/sessions HTTP/1.1\r\nHost: 127.0.0.1:{served.port}\r\nAuthorization: Bearer {KEY}\r\n"
            "Content-Type: application/json\r\nContent-Length: 1000\r\n\r\n{").encode()
    try:
        assert trickled_for(served, head, b" ", 6.0) < 5.0
        assert served.hub.listed() == [] and call(served, "GET", "/v1/sessions")[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_one_client_cannot_take_every_connection(tmp_path, monkeypatch):
    served, server = slow_server(tmp_path, monkeypatch, connections=4, per_client=1)
    try:
        holder = serve.socket.create_connection(("127.0.0.1", served.port))
        time.sleep(0.3)
        allowed = seconds_allowed_to_free_a_slot(served)
        holder.close()
        assert status_soon(served, "/v1/sessions", 200, allowed)
    finally:
        server.shutdown()
        server.server_close()


def held_from(served, source: str):
    sock = serve.socket.socket()
    sock.bind((source, 0))
    sock.connect(("127.0.0.1", served.port))
    return sock


def can_bind(address: str) -> bool:
    with serve.socket.socket() as probe:
        try:
            probe.bind((address, 0))
        except OSError:
            return False
    return True


@pytest.mark.skipif(not can_bind("127.0.0.2"), reason="this machine does not answer on other loopback addresses")
def test_other_loopback_addresses_count_as_the_same_client(tmp_path, monkeypatch):
    served, server = slow_server(tmp_path, monkeypatch, connections=4, per_client=1)
    try:
        holder = held_from(served, "127.0.0.2")
        time.sleep(0.3)
        second = held_from(served, "127.0.0.3")
        second.settimeout(5)
        assert second.recv(200).split(b"\r\n")[0] == b"HTTP/1.0 503 Service Unavailable"
        second.close()
        holder.close()
    finally:
        server.shutdown()
        server.server_close()


THIS_COMPUTER_ADDRESSES = ("127.0.0.1", "127.4.5.6", "::1", "::ffff:127.0.0.9")
OTHER_ADDRESSES = ("192.168.1.20", "not an address")


@pytest.mark.parametrize("address", THIS_COMPUTER_ADDRESSES)
def test_every_address_on_this_computer_is_one_client(address):
    assert serve.client_key(address) == serve.client_key("127.0.0.1")


@pytest.mark.parametrize("address", OTHER_ADDRESSES)
def test_other_clients_are_told_apart_by_address(address):
    assert serve.client_key(address) == address


@pytest.mark.skipif(sys.platform == "win32", reason="process groups and pidfds are POSIX")
def test_stopping_an_ended_session_sends_no_signal_to_its_old_pid(tmp_path, monkeypatch):
    hub = serve.Hub(tmp_path, permissions.DEFAULT, 1, fake_start(tmp_path))
    session = hub.start(permissions.DEFAULT, "", "", "")
    hub.end(session).join(15)
    sent = []
    monkeypatch.setattr(serve, "signal_group", sent.append)
    monkeypatch.setattr(serve.os, "kill", lambda pid, number: sent.append(pid))
    serve.stop_now(session)
    assert session.process.returncode is not None and session.process.pid not in sent


@pytest.mark.skipif(not hasattr(serve.os, "pidfd_open"), reason="pidfds are Linux only")
def test_a_running_session_is_stopped_through_its_pidfd(tmp_path, monkeypatch):
    hub = serve.Hub(tmp_path, permissions.DEFAULT, 1, stubborn_start(tmp_path))
    session = hub.start(permissions.DEFAULT, "", "", "")
    assert session.pidfd is not None
    through = []
    real = serve.signal.pidfd_send_signal
    monkeypatch.setattr(serve.signal, "pidfd_send_signal",
                        lambda fd, number: through.append(number) or real(fd, number))
    serve.stop_now(session)
    assert session.process.wait(10) is not None and serve.signal.SIGKILL in through


def test_a_client_gone_before_its_refusal_is_written_is_only_logged(tmp_path, monkeypatch, capsys):
    def gone(*_words, **_options):
        raise BrokenPipeError(32, "Broken pipe")
    with running(tmp_path) as served:
        served.quiet = False
        monkeypatch.setattr(serve.BaseHTTPRequestHandler, "send_response", gone)
        raw_reply(served, b"GET /v1/sessions HTTP/1.1\r\nHost: evil.example\r\n\r\n", wait=3)
        time.sleep(0.3)
    told = capsys.readouterr().err
    assert "the client went away" in told and "Traceback" not in told


def test_only_a_key_that_cannot_be_made_is_reported_as_such(ready, monkeypatch, capsys, tmp_path):
    def broken(*_words, **_options):
        raise OSError(5, "Input/output error")
    real = serve.made_key
    monkeypatch.setattr(serve, "made_key", broken)
    assert serve.run(["serve", "--project", str(tmp_path)]) == serve.FAILED
    assert "The API key couldn't be made" in capsys.readouterr().err
    monkeypatch.setattr(serve, "made_key", real)
    monkeypatch.setattr(serve, "serve_until_stopped", broken)
    monkeypatch.setattr(serve, "started_server", lambda served, host: None)
    assert serve.run(["serve", "--project", str(tmp_path)]) == serve.FAILED
    told = capsys.readouterr().err
    assert "Input/output error" in told and "couldn't be made" not in told
