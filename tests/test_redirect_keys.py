import json
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from arty_cli import authorise, brain, doctor, eyes, mcp, messages_api, origins, remote, settings
from tests.fake_messages import model_info

KEY = "sk-redirect-0123456789"
LISTED = json.dumps({"object": "list", "data": [{"id": "stand-in", "object": "model"}],
                     "has_more": False}).encode()
MESSAGES_LISTED = json.dumps({"data": [model_info("stand-in")], "has_more": False}).encode()
SAME_PLACE = "/moved"
STAYING = "/staying"


class Recording(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self.server.seen.append({"method": self.command, "path": self.path, "headers": dict(self.headers)})
        status, headers, body = self.server.reply(self.command, self.path)
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_DELETE = answer


@contextmanager
def recording(reply):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Recording)
    server.reply, server.seen = reply, []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1], server.seen
    finally:
        server.shutdown()
        server.server_close()


def listing_everywhere(method, path):
    return 200, {}, MESSAGES_LISTED if path.startswith("/v1/models?") else LISTED


@contextmanager
def redirected(status=307):
    with recording(listing_everywhere) as (other_port, reached):
        def move(method, path):
            if path.startswith(SAME_PLACE):
                return listing_everywhere(method, path.removeprefix(SAME_PLACE))
            if path.startswith(STAYING):
                return status, {"Location": SAME_PLACE + path.removeprefix(STAYING)}, b"{}"
            return status, {"Location": f"http://localhost:{other_port}{path}"}, b"{}"

        with recording(move) as (port, _):
            yield f"http://127.0.0.1:{port}", reached


def keys_seen(reached) -> list[str]:
    return [value for entry in reached for name, value in entry["headers"].items()
            if name.lower() in ("authorization", "x-api-key", "cf-access-client-secret") and KEY in value]


def keyed_request(url: str, data: bytes | None = None) -> urllib.request.Request:
    return urllib.request.Request(url, data=data, headers={"Authorization": f"Bearer {KEY}"},
                                  method="POST" if data else "GET")


def test_an_openai_compatible_model_list_moved_to_another_host_never_gets_the_key():
    with redirected() as (url, reached):
        with pytest.raises(brain.BrainError, match="different address"):
            brain.outside_listing(f"{url}/v1", KEY, 5)
    assert keys_seen(reached) == [] and reached == []


def test_a_messages_api_model_list_moved_to_another_host_never_gets_the_key():
    with redirected() as (url, reached):
        with pytest.raises(messages_api.MessagesProblem) as caught:
            messages_api.model_ids(messages_api.make_client(url, KEY, 5))
    assert caught.value.kind == messages_api.CONNECTION and caught.value.detail.startswith("http://127.0.0.1:")
    assert "different address" in caught.value.detail
    assert keys_seen(reached) == [] and reached == []


def test_checking_an_unchecked_server_moved_to_another_host_never_sends_the_key(monkeypatch, tmp_path):
    for name in ("ARTY_OUTSIDE_URL", "ARTY_OUTSIDE_KEY", "ARTY_OUTSIDE_PROTOCOL", "ARTY_CLI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with redirected() as (url, reached):
        path = settings.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"outside_url": f"{url}/v1", "outside_key": KEY, "model": "outside/stand-in"}))
        with pytest.raises(brain.BrainError):
            brain.Brain(settings.load()).available_models()
    assert keys_seen(reached) == []


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_chat_moved_to_another_host_never_gets_the_key(status):
    with redirected(status) as (url, reached):
        server = settings.RemoteServer(name="outside", url=f"{url}/v1", key=KEY, protocol=brain.OPENAI_PROTOCOL)
        client = brain.Brain(settings.Settings(outside_url=server.url, outside_key=KEY,
                                               outside_protocol=brain.OPENAI_PROTOCOL, model="outside/stand-in"))
        with pytest.raises(brain.BrainError):
            client.reply([{"role": "user", "content": "hello"}], [], lambda text: None)
    assert keys_seen(reached) == []


@pytest.mark.parametrize("status", [302, 307])
@pytest.mark.parametrize("call", ["model list", "tool", "picture", "remote control", "doctor"])
def test_arty_brain_requests_moved_to_another_host_never_get_the_key(call, status):
    with redirected(status) as (url, reached):
        client = brain.Brain(settings.Settings(base_url=url, api_key=KEY))
        attempts = {
            "model list": lambda: client.model_entries("/v1/models"),
            "tool": lambda: client.brain_tool("web_search", {"query": "x"}),
            "picture": lambda: eyes.vision_answer(keyed_request(f"{url}/chat/completions", b"{}")),
            "remote control": lambda: remote.Relay(url, {"Authorization": f"Bearer {KEY}"}).call("GET", "/sessions"),
            "doctor": lambda: doctor.World().open_url(keyed_request(f"{url}/v1/models"), timeout=5),
        }
        with pytest.raises((brain.BrainError, remote.RelayError, urllib.error.URLError)):
            attempts[call]()
    assert keys_seen(reached) == [] and reached == []


def test_a_move_on_the_same_host_is_still_followed():
    with redirected() as (url, reached):
        listed = brain.outside_listing(f"{url}{STAYING}/v1", KEY, 5)
    assert [entry["id"] for entry in listed] == ["stand-in"] and reached == []


@pytest.mark.parametrize("status", [302, 307])
def test_an_arty_sign_in_request_moved_to_another_host_never_gets_the_access_secret(status):
    with redirected(status) as (url, reached):
        with pytest.raises(authorise.AuthoriseError, match="different address"):
            authorise.post(f"{url}/device", {"name": "laptop"}, {"CF-Access-Client-Secret": KEY})
    assert keys_seen(reached) == [] and reached == []


@pytest.mark.parametrize("status", [302, 307])
def test_a_web_mcp_server_moved_to_another_host_never_gets_its_headers(status):
    with redirected(status) as (url, reached):
        config = mcp.ServerConfig("tools", "", [], {}, "settings", url=f"{url}/mcp",
                                  headers={"Authorization": f"Bearer {KEY}"})
        with pytest.raises(mcp.McpError, match="different address"):
            mcp.WebServer(config, follows_redirects=True).start()
    assert keys_seen(reached) == [] and reached == []


def test_a_unicode_host_and_its_punycode_spelling_are_the_same_place():
    origins.checked_move("http://bücher.example/v1", "http://xn--bcher-kva.example/v1/models")
    origins.checked_move("https://BÜCHER.example/v1", "https://xn--bcher-kva.example:443/v1/models")
    with pytest.raises(origins.MovedElsewhere):
        origins.checked_move("http://bücher.example/v1", "http://xn--bcher-kvb.example/v1/models")
