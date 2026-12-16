import json
import os
import socket
import stat
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from arty_cli import brain, cli, context, doctor, login_flow, messages_api, remote_model, settings
from tests.fake_messages import GOOD_KEY, MODEL, message_stream, messages_server, model_info
from tests.fake_openai import GOOD_KEY as OPENAI_KEY
from tests.fake_openai import outside_server

CONNECTION_VARIABLES = ("ARTY_API_KEY", "ARTY_URL", "ARTY_REMOTE_URL", "ARTY_ACCESS_CLIENT_ID",
                        "ARTY_ACCESS_CLIENT_SECRET", "ARTY_OUTSIDE_URL", "ARTY_OUTSIDE_KEY", "ARTY_OUTSIDE_PROTOCOL",
                        "ARTY_CLI_MODEL")
PRIVATE = 0o600
KEPT_FIELDS = {"notify": "off", "search_with": "brain", "not_a_setting_yet": {"kept": True}}


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    for name in CONNECTION_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def written(stored: dict):
    path = settings.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(stored, indent=2), encoding="utf-8")
    os.chmod(path, PRIVATE)
    return path


def stored(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def mode_of(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def talk(client):
    return client.reply([{"role": "user", "content": "fix it"}], [], lambda text: None)


def closed_address() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}"


def test_a_legacy_server_without_a_protocol_is_detected_as_messages_saved_and_chats(home, capsys):
    with messages_server(posts=[(200, message_stream([{"type": "text", "text": "hello"}]))]) as (url, _):
        path = written({"outside_url": url, "outside_key": GOOD_KEY, "model": f"outside/{MODEL}", **KEPT_FIELDS})
        reply = talk(brain.Brain(settings.load()))
    assert reply["content"] == "hello"
    after = stored(path)
    assert after == {"outside_url": url, "outside_key": GOOD_KEY, "model": f"outside/{MODEL}",
                     "outside_protocol": "messages", **KEPT_FIELDS}
    if sys.platform != "win32":
        assert mode_of(path) == PRIVATE
    shown = capsys.readouterr()
    assert GOOD_KEY not in shown.out + shown.err


def test_the_protocol_is_detected_only_once(home):
    with messages_server(posts=[(200, message_stream([{"type": "text", "text": "hello"}]))]) as (url, server):
        written({"outside_url": url, "outside_key": GOOD_KEY, "model": f"outside/{MODEL}"})
        client = brain.Brain(settings.load())
        talk(client)
        talk(client)
        brain.Brain(settings.load()).available_models()
    listings = [sent for sent in server.requests if sent["method"] == "GET" and sent["path"].startswith("/v1/models?")]
    assert len(listings) == 2


def test_a_server_entry_without_a_protocol_is_saved_as_openai_compatible_and_listed(home):
    with outside_server() as (url, _):
        path = written({"remote_servers": [{"name": "work", "url": url, "key": OPENAI_KEY},
                                           {"name": "other", "url": "https://other.example", "key": "k2",
                                            "protocol": "messages"}],
                        "model": "outside/work/remote/model", **KEPT_FIELDS})
        client = brain.Brain(settings.load())
        listed = client.server_models(client.with_protocol(settings.load().servers()[0]))
    assert [model for model, _ in listed] == ["outside/work/Qwen3-14B-Q4_K_M", "outside/work/remote/model"]
    assert stored(path) == {"remote_servers": [{"name": "work", "url": url, "key": OPENAI_KEY, "protocol": "openai"},
                                               {"name": "other", "url": "https://other.example", "key": "k2",
                                                "protocol": "messages"}],
                            "model": "outside/work/remote/model", **KEPT_FIELDS}
    assert settings.load().servers()[0].protocol == brain.OPENAI_PROTOCOL


def test_model_lists_every_server_once_its_kind_is_known(home):
    with outside_server() as (url, _):
        written({"remote_servers": [{"name": "work", "url": url, "key": OPENAI_KEY}], "model": "outside/work/remote/model"})
        listed = brain.Brain(settings.load()).available_models()
    assert [model for model, _ in listed] == ["outside/work/Qwen3-14B-Q4_K_M", "outside/work/remote/model"]
    assert settings.load().servers()[0].protocol == "openai"


def test_an_unreachable_server_is_named_clearly_and_nothing_is_saved(home):
    address = closed_address()
    path = written({"outside_url": address, "outside_key": GOOD_KEY, "model": f"outside/{MODEL}", **KEPT_FIELDS})
    before = path.read_bytes()
    client = brain.Brain(settings.load())
    with pytest.raises(brain.BrainError) as caught:
        talk(client)
    message = str(caught.value)
    assert "Couldn't tell whether the server at" in message and "Nothing was saved" in message
    assert "OpenAI-compatible server at" not in message and GOOD_KEY not in message
    assert path.read_bytes() == before
    assert client.context_tokens() is None


def test_a_failed_check_is_not_repeated_for_a_minute(home, monkeypatch):
    path = written({"outside_url": closed_address(), "outside_key": GOOD_KEY, "model": f"outside/{MODEL}"})
    client = brain.Brain(settings.load())
    asked = []
    real = brain.detected_outside
    monkeypatch.setattr(brain, "detected_outside", lambda *given: (asked.append(given), real(*given))[1])
    now = [0.0]
    client.clock = lambda: now[0]
    for _ in range(3):
        with pytest.raises(brain.BrainError):
            talk(client)
    now[0] = brain.SIZE_REFRESH_SECONDS + 1
    with pytest.raises(brain.BrainError):
        talk(client)
    assert len(asked) == 2
    assert "outside_protocol" not in stored(path)


def test_a_server_given_only_by_the_environment_is_detected_but_not_written(home, monkeypatch):
    with messages_server(posts=[(200, message_stream([{"type": "text", "text": "hi"}]))]) as (url, _):
        path = written({"notify": "off"})
        monkeypatch.setenv("ARTY_OUTSIDE_URL", url)
        monkeypatch.setenv("ARTY_OUTSIDE_KEY", GOOD_KEY)
        monkeypatch.setenv("ARTY_CLI_MODEL", f"outside/{MODEL}")
        assert talk(brain.Brain(settings.load()))["content"] == "hi"
    assert stored(path) == {"notify": "off"}


def test_doctor_lists_the_models_of_a_messages_server_saved_without_a_protocol(home):
    with messages_server() as (url, _):
        path = written({"outside_url": url, "outside_key": GOOD_KEY, "model": f"outside/{MODEL}"})
        config = settings.load()
        check = doctor.models_check(brain.Brain(config, path), config)
    assert check.passed and "OpenAI-compatible" not in check.line
    assert stored(path)["outside_protocol"] == "messages"


def test_doctor_gives_the_client_the_settings_file_it_read(tmp_path):
    made = []
    environ = {"XDG_CONFIG_HOME": str(tmp_path / "elsewhere"), "APPDATA": str(tmp_path / "elsewhere")}

    def making(config, config_file=None):
        made.append(config_file)
        raise brain.BrainError("stop here")

    world = doctor.World(environ=environ, make_client=making)
    with pytest.raises(brain.BrainError):
        doctor.brain_checks(world, settings.Settings(outside_url="https://x.example", outside_key="k"))
    assert made == [settings.config_path(environ)]


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs a folder this user can't write")
def test_a_settings_file_that_cannot_be_written_is_reported_once_and_the_kind_is_still_used(home):
    with messages_server(posts=[(200, message_stream([{"type": "text", "text": "hello"}]))]) as (url, _):
        path = written({"outside_url": url, "outside_key": GOOD_KEY, "model": f"outside/{MODEL}"})
        client = brain.Brain(settings.load())
        told = []
        client.on_notice = told.append
        os.chmod(path.parent, 0o500)
        try:
            replies = [talk(client), talk(client)]
        finally:
            os.chmod(path.parent, 0o700)
    assert [reply["content"] for reply in replies] == ["hello", "hello"]
    assert len(told) == 1 and "couldn't save that in the settings file" in told[0] and GOOD_KEY not in told[0]
    assert "outside_protocol" not in stored(path)


def test_the_server_list_says_when_a_kind_is_not_checked_yet(home, capsys):
    written({"remote_servers": [{"name": "work", "url": "https://work.example/v1", "key": "k"}]})
    assert cli.main(["login", "outside", "list"]) == 0
    shown = capsys.readouterr()
    assert "work: https://work.example/v1 (kind checked when first used)" in shown.out + shown.err


class Scripted(BaseHTTPRequestHandler):
    answers = None

    def log_message(self, *args):
        pass

    def respond(self):
        self.server.seen.append((self.command, self.path))
        status, body, kind = self.server.answer(self.command, self.path, len(self.server.seen))
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.respond()

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.respond()


@contextmanager
def scripted(answer):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Scripted)
    server.answer, server.seen = answer, []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1", server.seen
    finally:
        server.shutdown()
        server.server_close()


JSON = "application/json"
NOT_FOUND = (404, json.dumps({"error": {"message": "no such route"}}), JSON)


def chat_only(method, path, count):
    if method == "POST" and path == "/v1/chat/completions":
        return 200, lines_of("from the proxy"), "text/event-stream"
    return NOT_FOUND


def lines_of(text):
    return "\n".join(["data: " + json.dumps({"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}),
                      "data: [DONE]", ""])


def model_listings(seen):
    return [path for method, path in seen if method == "GET" and path.startswith("/v1/models")]


def test_an_openai_compatible_proxy_without_a_model_list_still_chats_and_nothing_is_saved(home):
    with scripted(chat_only) as (url, seen):
        path = written({"outside_url": url, "outside_key": "k", "model": "outside/x"})
        client = brain.Brain(settings.load())
        replies = [talk(client)["content"], talk(client)["content"]]
    assert replies == ["from the proxy"] * 2
    assert "outside_protocol" not in stored(path)
    assert len([listed for listed in model_listings(seen) if "limit=" in listed]) == 1


@pytest.mark.parametrize("entry, pin", [
    ({"outside_url": "{url}", "outside_key": "k", "model": "outside/x"}, ['"outside_protocol"', "ARTY_OUTSIDE_PROTOCOL"]),
    ({"remote_servers": [{"name": "work", "url": "{url}", "key": "k"}], "model": "outside/work/x"},
     ['"protocol"', "remote_servers"]),
])
def test_a_server_that_cannot_be_checked_says_how_to_set_its_kind(home, entry, pin):
    written(json.loads(json.dumps(entry).replace("{url}", closed_address())))
    with pytest.raises(brain.BrainError) as caught:
        talk(brain.Brain(settings.load()))
    assert all(words in str(caught.value) for words in pin), str(caught.value)


def messages_error(status, kind):
    return status, json.dumps({"type": "error", "error": {"type": kind, "message": "slow down"}}), JSON


def busy_then_messages(status, kind):
    def answer(method, path, count):
        if method == "GET" and path.startswith("/v1/models?") and count == 1:
            return messages_error(status, kind)
        if method == "GET" and path.startswith("/v1/models"):
            return 200, json.dumps({"data": [model_info(MODEL)], "has_more": False}), JSON
        return NOT_FOUND
    return answer


@pytest.mark.parametrize("status, kind", [(429, "rate_limit_error"), (529, "overloaded_error"), (500, "api_error")])
def test_a_busy_or_failing_messages_listing_is_not_taken_for_openai(home, status, kind):
    with scripted(busy_then_messages(status, kind)) as (url, _):
        path = written({"outside_url": url, "outside_key": "k", "model": f"outside/{MODEL}"})
        client = brain.Brain(settings.load())
        now = [0.0]
        client.clock = lambda: now[0]
        with pytest.raises(brain.BrainError, match="Nothing was saved"):
            client.available_models()
        assert "outside_protocol" not in stored(path)
        now[0] = brain.SIZE_REFRESH_SECONDS + 1
        client.available_models()
    assert stored(path)["outside_protocol"] == "messages"


def listings(messages_list, openai_list):
    def answer(method, path, count):
        if method == "GET" and path.startswith("/v1/models") and count == 1:
            return 200, json.dumps(messages_list), JSON
        if method == "GET" and path.startswith("/v1/models"):
            return 200, json.dumps(openai_list), JSON
        return chat_only(method, path, count)
    return answer


@pytest.mark.parametrize("openai_list", [
    {"object": "list", "data": []},
    {"data": [{"type": "model", "id": "looks-like-messages"}]},
])
def test_an_empty_or_messages_shaped_openai_list_is_never_saved_as_openai(home, openai_list):
    with scripted(listings({"data": [], "has_more": False}, openai_list)) as (url, _):
        path = written({"outside_url": url, "outside_key": "k", "model": "outside/x"})
        assert talk(brain.Brain(settings.load()))["content"] == "from the proxy"
    assert "outside_protocol" not in stored(path)


def test_login_to_a_busy_messages_server_saves_nothing(home, monkeypatch):
    with scripted(busy_then_messages(429, "rate_limit_error")) as (url, _):
        answers = ["work", url]
        monkeypatch.setattr("builtins.input", lambda prompt="": answers.pop(0))
        monkeypatch.setattr(login_flow.getpass, "getpass", lambda prompt="": "k")
        assert cli.main(["login", "outside"]) != 0
    assert not settings.config_path().exists() or "remote_servers" not in stored(settings.config_path())


def test_the_quick_checks_behind_the_header_wait_five_seconds_and_do_not_block_a_chat(home, monkeypatch):
    with messages_server(posts=[(200, message_stream([{"type": "text", "text": "hello"}]))]) as (url, _):
        written({"outside_url": url, "outside_key": GOOD_KEY, "model": f"outside/{MODEL}"})
        client = brain.Brain(settings.load())
        waits = []
        real = brain.detected_outside

        def detecting(address, key, seconds=brain.LIST_SECONDS):
            waits.append(seconds)
            if seconds == brain.QUICK_LIST_SECONDS:
                raise brain.SetupProblem("did not list its models in time")
            return real(address, key, seconds)

        monkeypatch.setattr(brain, "detected_outside", detecting)
        assert client.context_tokens() is None and client.model_features() == ""
        assert talk(client)["content"] == "hello"
    assert waits == [brain.QUICK_LIST_SECONDS, brain.LIST_SECONDS]


def echoing(method, path, count):
    return 400, json.dumps({"error": {"message": f"bad request for key {ECHOED_KEY}: nope"}}), JSON


ECHOED_KEY = "sk-echoed-0123456789"


def test_a_server_that_echoes_the_key_in_its_errors_never_shows_it(home):
    with scripted(echoing) as (url, _):
        written({"outside_url": url, "outside_key": ECHOED_KEY, "model": "outside/x"})
        client = brain.Brain(settings.load())
        said = []
        for call in (client.available_models, lambda: talk(client)):
            with pytest.raises(brain.BrainError) as caught:
                call()
            said.append(str(caught.value))
    assert all(ECHOED_KEY not in text and "***" in text for text in said), said


@pytest.mark.skipif(sys.platform == "win32", reason="needs links")
@pytest.mark.parametrize("change", ["detected", "remembered", "remembered_only"])
def test_a_linked_settings_file_stays_a_link_and_its_target_gets_the_change(home, tmp_path, change):
    real = tmp_path / "dotfiles" / "arty.json"
    real.parent.mkdir()
    with messages_server() as (url, _):
        real.write_text(json.dumps({"outside_url": url, "outside_key": GOOD_KEY, "model": f"outside/{MODEL}"}))
        link = settings.config_path()
        link.parent.mkdir(parents=True)
        link.symlink_to(real)
        if change == "detected":
            brain.Brain(settings.load()).available_models()
        elif change == "remembered":
            settings.remember(notify="off")
        else:
            settings.remember_only(link, notify="off")
    assert link.is_symlink()
    written_now = stored(real)
    assert written_now.get("outside_protocol") == "messages" or written_now.get("notify") == "off"


PORTAL = (200, "<html>sign in to the network</html>", "text/html")


def portal_listing(method, path, count):
    if method == "POST" and path == "/v1/chat/completions":
        return 200, lines_of("past the portal"), "text/event-stream"
    return PORTAL


def test_a_web_page_instead_of_a_messages_model_list_is_a_readable_problem(home):
    with scripted(lambda method, path, count: PORTAL) as (url, _):
        with pytest.raises(messages_api.MessagesProblem) as caught:
            messages_api.model_entries(messages_api.make_client(url, "k", 5))
    assert caught.value.kind == messages_api.UNREADABLE


def test_a_server_answering_web_pages_to_both_model_lists_still_chats_unsaved_and_the_header_does_not_crash(home):
    with scripted(portal_listing) as (url, _):
        path = written({"outside_url": url, "outside_key": "k", "model": "outside/x"})
        client = brain.Brain(settings.load())
        assert context.window_tokens(client) == context.window_tokens(brain.Brain(settings.Settings()))
        assert client.outside_route().url == url
        assert talk(client)["content"] == "past the portal"
    assert "outside_protocol" not in stored(path)


def test_a_web_page_instead_of_an_openai_model_list_is_not_a_list(home):
    with scripted(lambda method, path, count: PORTAL) as (url, _):
        with pytest.raises(brain.NoListing, match="not a model list"):
            brain.outside_listing(url, "k", 5)


DEEPLY_NESTED = (200, "[" * 100000 + "]" * 100000, "application/json")


def test_a_deeply_nested_model_list_is_unreadable_not_a_crash(home):
    with scripted(lambda method, path, count: DEEPLY_NESTED) as (url, _):
        with pytest.raises(messages_api.MessagesProblem) as caught:
            messages_api.model_entries(messages_api.make_client(url, "k", 5))
        with pytest.raises(brain.NoListing, match="not a model list"):
            brain.outside_listing(url, "k", 5)
        assert messages_api.retrieved_model(messages_api.make_client(url, "k", 5), "x") == remote_model.RemoteModel()
        written({"outside_url": url, "outside_key": "k", "model": "outside/x"})
        assert brain.detected_outside(url, "k", 5) == ("", [])
    assert caught.value.kind == messages_api.UNREADABLE
