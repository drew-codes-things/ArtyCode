import io
import json
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from anthropic import Anthropic as MessagesClient

from arty_cli import brain, cli, local_servers, login_flow, settings
from arty_cli.screen import Terminal
from tests.ticking_clock import TickingClock

REAL_SCAN = local_servers.scan
SDK_PREFIX = MessagesClient.__module__.split(".")[0].upper()

OPENAI_LISTING = {"object": "list", "data": [{"id": "small-model", "object": "model", "context_length": 32768},
                                              {"id": "big-model", "object": "model"}]}
MESSAGES_LISTING = {"data": [{"type": "model", "id": "messages-model", "display_name": "Like"}], "has_more": False,
                    "first_id": "messages-model", "last_id": "messages-model"}


@contextmanager
def serving(status=200, body=None):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *arguments):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.do_GET()

        def do_GET(self):
            seen.append({"path": self.path, "headers": dict(self.headers)})
            data = json.dumps(body if body is not None else OPENAI_LISTING).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1], seen
    finally:
        server.shutdown()
        server.server_close()


def free_port():
    with serving() as (port, _seen):
        pass
    return port


def test_an_openai_style_server_is_found_with_its_models_and_nothing_but_the_listing_is_asked():
    with serving() as (port, seen):
        found = local_servers.probe(port)
    assert found.protocol == brain.OPENAI_PROTOCOL and found.models == ("small-model", "big-model")
    assert [request["path"] for request in seen] == ["/v1/models"]
    assert not {"Authorization", "x-api-key"} & set(seen[0]["headers"])


def test_a_messages_api_server_is_told_apart():
    with serving(body=MESSAGES_LISTING) as (port, _seen):
        assert local_servers.probe(port).protocol == brain.MESSAGES_PROTOCOL


def test_a_server_that_wants_a_key_is_listed_as_needing_one():
    with serving(status=401, body={"error": "no"}) as (port, _seen):
        found = local_servers.probe(port)
    assert found.needs_key and found.models == ()


@pytest.mark.parametrize("status,body", [(404, {}), (200, {"hello": 1}), (200, {"data": "x"}), (200, {"data": [5]})])
def test_other_answers_are_not_model_servers(status, body):
    with serving(status=status, body=body) as (port, _seen):
        assert local_servers.probe(port) is None


def test_a_closed_port_is_not_a_server():
    assert local_servers.probe(free_port(), seconds=0.5) is None


def test_scan_lists_only_what_answers_and_keeps_the_fixed_ports_short():
    with serving() as (port, _seen):
        found = REAL_SCAN((port, free_port()), seconds=0.5)
    assert [server.port for server in found] == [port]
    assert len(local_servers.LOCAL_PORTS) <= 8
    assert all(isinstance(number, int) for number in local_servers.LOCAL_PORTS)


def test_a_server_on_this_computer_may_be_saved_without_a_key_but_a_remote_one_may_not():
    assert settings.RemoteServer("local-1", "http://127.0.0.1:1/v1", "").is_valid()
    assert settings.RemoteServer("local-1", "http://localhost:1/v1", "").is_valid()
    assert not settings.RemoteServer("far", "http://example.com/v1", "").is_valid()


def pick(monkeypatch, answers):
    lines = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(lines))


def test_login_local_saves_the_chosen_server_and_makes_it_the_model(monkeypatch):
    with serving() as (port, _seen):
        server = local_servers.probe(port)
        pick(monkeypatch, ["1"])
        terminal = Terminal(io.StringIO(), io.StringIO())
        assert login_flow.local_server(terminal, [server]) == 0
    config = settings.load()
    assert config.is_ready() and not config.has_arty()
    assert config.model == f"outside/local-{port}/small-model"
    assert config.servers()[0].key == "" and config.servers()[0].protocol == brain.OPENAI_PROTOCOL


def test_login_local_with_nothing_found_says_so_and_saves_nothing(monkeypatch):
    terminal = Terminal(io.StringIO(), io.StringIO())
    assert login_flow.local_server(terminal, []) == login_flow.FAILED
    assert "No model server answered" in terminal.err.getvalue()
    assert not settings.load().is_ready()


def test_declining_the_list_saves_nothing(monkeypatch):
    server = local_servers.LocalServer(1234, brain.OPENAI_PROTOCOL, ("m",))
    pick(monkeypatch, [""])
    assert login_flow.local_server(Terminal(io.StringIO(), io.StringIO()), [server]) == login_flow.FAILED
    assert not settings.load().is_ready()


def test_a_keyless_server_is_listed_and_asked_without_an_authorization_header():
    with serving() as (port, seen):
        listed = brain.outside_listing(f"http://127.0.0.1:{port}/v1", "")
        request = brain.Brain(settings.Settings(remote_servers=(settings.RemoteServer(
            "local", f"http://127.0.0.1:{port}/v1", "", brain.OPENAI_PROTOCOL),), model="outside/local/small-model"))
        built = request.outside_request(request.outside_route(), {"messages": []})
    assert [entry["id"] for entry in listed] == ["small-model", "big-model"]
    assert "Authorization" not in seen[0]["headers"]
    assert not built.has_header("Authorization")


def test_a_saved_keyless_local_server_alone_makes_arty_code_ready_and_reads_the_window():
    with serving() as (port, _seen):
        config = settings.Settings(remote_servers=(settings.RemoteServer(
            "local", f"http://127.0.0.1:{port}/v1", "", brain.OPENAI_PROTOCOL),), model="outside/local/small-model")
        client = brain.Brain(config)
        choices = client.available_models()
        assert config.is_ready()
        assert [model for model, _ in choices] == ["outside/local/small-model", "outside/local/big-model"]
        assert client.outside_target().model == "small-model"


def test_first_run_with_a_found_server_connects_to_it_without_the_login_menu(monkeypatch, tmp_path):
    found = [local_servers.LocalServer(1234, brain.OPENAI_PROTOCOL, ("m",))]
    monkeypatch.setattr(local_servers, "scan", lambda *arguments, **options: found)
    monkeypatch.setattr(cli.screen, "is_interactive", lambda: True)
    monkeypatch.setattr(cli, "login", lambda terminal: pytest.fail("the login menu should not open"))
    pick(monkeypatch, ["1"])
    config, tried = cli.ready_settings(cli.parse_arguments([]), Terminal(io.StringIO(), io.StringIO()))
    assert tried and config.is_ready() and config.model == "outside/local-1234/m"


def test_first_run_goes_on_to_the_login_menu_when_nothing_answers_or_the_list_is_declined(monkeypatch):
    opened = []
    monkeypatch.setattr(cli.screen, "is_interactive", lambda: True)
    monkeypatch.setattr(cli, "login", lambda terminal: opened.append("login"))
    cli.ready_settings(cli.parse_arguments([]), Terminal(io.StringIO(), io.StringIO()))
    found = [local_servers.LocalServer(1234, brain.OPENAI_PROTOCOL, ("m",))]
    monkeypatch.setattr(local_servers, "scan", lambda *arguments, **options: found)
    pick(monkeypatch, [""])
    cli.ready_settings(cli.parse_arguments([]), Terminal(io.StringIO(), io.StringIO()))
    assert opened == ["login", "login"]


def test_login_local_is_a_command(monkeypatch):
    called = []
    monkeypatch.setattr(cli, "local_server", lambda terminal: called.append(terminal) or 0)
    assert cli.main(["login", "local"]) == 0
    assert called


def test_a_keyless_messages_server_is_listed_without_any_key_even_with_keys_in_the_environment(monkeypatch):
    from arty_cli import messages_api
    monkeypatch.setenv(f"{SDK_PREFIX}_API_KEY", "env-key-must-not-leave")
    monkeypatch.setenv(f"{SDK_PREFIX}_AUTH_TOKEN", "env-token-must-not-leave")
    with serving(body=MESSAGES_LISTING) as (port, seen):
        entries = messages_api.model_entries(messages_api.make_client(f"http://127.0.0.1:{port}/v1", "", 5))
    assert [name for name, _ in entries] == ["messages-model"]
    sent = {name.lower() for request in seen for name in request["headers"]}
    assert not {"authorization", "x-api-key"} & sent
    assert "must-not-leave" not in json.dumps(seen)


def test_a_messages_server_with_a_key_still_gets_it(monkeypatch):
    from arty_cli import messages_api
    with serving(body=MESSAGES_LISTING) as (port, seen):
        messages_api.model_entries(messages_api.make_client(f"http://127.0.0.1:{port}/v1", "real-key", 5))
    assert seen[0]["headers"]["x-api-key"] == "real-key"


def test_requests_to_this_computer_skip_the_proxy(monkeypatch):
    with serving() as (proxy_port, proxied):
        with serving() as (port, direct):
            monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{proxy_port}")
            monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{proxy_port}")
            found = local_servers.probe(port)
            listed = brain.outside_listing(f"http://127.0.0.1:{port}/v1", "")
    assert found is not None and listed
    assert proxied == [] and len(direct) == 2


def test_a_server_that_drips_its_answer_cannot_hold_the_scan_up(monkeypatch):
    import time
    from http.server import BaseHTTPRequestHandler

    sent_everything = threading.Event()
    probe_seconds, total_seconds, clock_step = 1, 2, 0.125
    clock = TickingClock(clock_step)
    scan_threads, join_timeouts, socket_timeouts = [], [], []
    real_open = local_servers.origins.open_at_origin

    class RecordedThread(threading.Thread):
        def __init__(self, *arguments, **options):
            super().__init__(*arguments, **options)
            scan_threads.append(self)

        def join(self, timeout=None):
            join_timeouts.append(timeout)
            super().join(timeout)

    def opened(request, timeout):
        socket_timeouts.append(timeout)
        return real_open(request, timeout=timeout)

    class Drip(BaseHTTPRequestHandler):
        def log_message(self, *arguments):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data": [{"id": "m"}] ')
            self.wfile.flush()
            for _ in range(600):
                time.sleep(0.05)
                try:
                    self.wfile.write(b" ")
                    self.wfile.flush()
                except OSError:
                    return
            sent_everything.set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Drip)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(local_servers, "time", SimpleNamespace(monotonic=clock.monotonic))
    monkeypatch.setattr(local_servers, "threading", SimpleNamespace(Thread=RecordedThread))
    monkeypatch.setattr(local_servers.origins, "open_at_origin", opened)
    found = REAL_SCAN((server.server_address[1],), seconds=probe_seconds, total_seconds=total_seconds)
    asked_of_the_scan = list(join_timeouts)
    [probing] = scan_threads
    threading.Thread.join(probing, 60)
    server.shutdown()
    assert found == [] and not probing.is_alive() and not sent_everything.is_set()
    assert asked_of_the_scan and None not in asked_of_the_scan and max(asked_of_the_scan) <= total_seconds
    assert socket_timeouts == [probe_seconds]
    assert clock.read_up_to(probing) == clock_step + probe_seconds


def test_model_names_with_control_characters_are_dropped_and_the_list_is_capped():
    entries = [{"id": "\x1b]0;pwned\x07evil"}, {"id": "fine"}] + [{"id": f"m{number}"} for number in range(900)]
    found = local_servers.listing_from(1234, json.dumps({"data": entries}).encode())
    assert found.models[0] == "fine" and len(found.models) == local_servers.MAX_MODELS_KEPT


def test_login_local_does_not_replace_a_saved_server_that_has_a_key(monkeypatch):
    settings.remember_servers((settings.RemoteServer("local-1234", "http://127.0.0.1:1234/v1", "secret-key"),))
    server = local_servers.LocalServer(1234, brain.OPENAI_PROTOCOL, ("m",))
    pick(monkeypatch, ["1"])
    assert login_flow.local_server(Terminal(io.StringIO(), io.StringIO()), [server]) == 0
    saved = {each.name: each.key for each in settings.stored_servers()}
    assert saved == {"local-1234": "secret-key", "local-1234-2": ""}


def test_only_the_first_models_are_printed_with_a_count_of_the_rest(monkeypatch):
    names = tuple(f"model-{number}" for number in range(50))
    pick(monkeypatch, ["1"])
    terminal = Terminal(io.StringIO(), io.StringIO())
    login_flow.local_server(terminal, [local_servers.LocalServer(1234, brain.OPENAI_PROTOCOL, names)])
    shown = terminal.err.getvalue()
    assert "model-19" in shown and "model-20" not in shown and "and 30 more" in shown


def exercise_every_call(client):
    attempts = [lambda: client.models.list(limit=5), lambda: client.models.retrieve("m"),
                lambda: client.messages.create(model="m", max_tokens=8, messages=[{"role": "user", "content": "hi"}]),
                lambda: client.messages.count_tokens(model="m", messages=[{"role": "user", "content": "hi"}])]
    for attempt in attempts:
        try:
            attempt()
        except Exception:
            pass
    try:
        with client.messages.stream(model="m", max_tokens=8, messages=[{"role": "user", "content": "hi"}]) as stream:
            for _ in stream:
                pass
    except Exception:
        pass


@pytest.mark.parametrize("host", ["127.0.0.1", pytest.param("0.0.0.0", marks=pytest.mark.skipif(
    sys.platform == "win32", reason="Windows cannot connect to 0.0.0.0"))])
@pytest.mark.parametrize("key", ["", "keyed-secret"])
def test_no_messages_api_call_to_this_computer_goes_through_a_proxy(monkeypatch, key, host):
    from arty_cli import messages_api
    with serving() as (proxy_port, proxied):
        with serving() as (port, direct):
            for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
                monkeypatch.setenv(name, f"http://127.0.0.1:{proxy_port}")
            exercise_every_call(messages_api.make_client(f"http://{host}:{port}/v1", key, 2))
    assert proxied == [] and len(direct) >= 4


def test_headers_from_the_environment_are_never_added_to_messages_api_calls(monkeypatch):
    from arty_cli import messages_api
    monkeypatch.setenv(f"{SDK_PREFIX}_CUSTOM_HEADERS", "X-From-Environment: leaked")
    with serving(body=MESSAGES_LISTING) as (port, seen):
        messages_api.model_entries(messages_api.make_client(f"http://127.0.0.1:{port}/v1", "", 5))
        messages_api.model_entries(messages_api.make_client(f"http://127.0.0.1:{port}/v1", "k", 5))
    assert all("X-From-Environment" not in request["headers"] for request in seen)
    import os
    assert os.environ[f"{SDK_PREFIX}_CUSTOM_HEADERS"] == "X-From-Environment: leaked"
