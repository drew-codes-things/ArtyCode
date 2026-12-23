import ast
import io
import json
import os
import socket
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from arty_cli import acp_sessions, brain, cli, doctor, eyes, login_flow, origins, providers, remote, settings

KEY = "arty_dev_made-up-saved-key"
OWN_KEY = "made-up-key-from-the-person"
SECRET = "made-up-access-secret"
OWN_SECRET = "made-up-secret-from-the-person"
SAVED = "https://saved.example/v1"
ELSEWHERE = "https://elsewhere.example/v1"
VARIABLES = tuple(settings.ENVIRONMENT_NAMES.values()) + ("http_proxy", "HTTP_PROXY", "no_proxy", "NO_PROXY")
POLL_SECONDS = 0.02
PUBLIC, PRIVATE = "93.184.216.34", "192.168.1.16"
LISTING = json.dumps({"data": [{"id": settings.DEFAULT_MODEL}]}).encode()
STREAM = b'data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n'


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)


@contextmanager
def listening(knows_key: str = KEY):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def answered(self, kind: str, data: bytes) -> None:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            nonce = parse_qs(urlsplit(self.path).query).get("nonce")
            proofs = json.dumps({"proofs": [brain.expected_proof(knows_key, nonce[0])]}).encode() if nonce else b""
            self.answered("application/json", proofs or LISTING)

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.path, dict(self.headers)))
            self.answered("text/event-stream", STREAM)

        def log_message(self, *arguments):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(POLL_SECONDS,), daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1", seen
    finally:
        server.shutdown()
        server.server_close()


def secrets_in(seen: list) -> str:
    return " ".join(value for _path, headers in seen for value in headers.values()
                    if any(secret in value for secret in (KEY, OWN_KEY, SECRET, OWN_SECRET)))


def chat(client) -> dict:
    return client.reply([{"role": "user", "content": "hi"}], [], lambda text: None)


def doctor_lines() -> str:
    out = io.StringIO()
    doctor.main([], out, doctor.World(find_browser=lambda: None, sandbox_problem=lambda root: "off"))
    return out.getvalue()


KEY_USES = {
    "chat": chat,
    "model list": lambda client: client.available_models(),
    "coding model": lambda client: client.coding_model(),
    "context size": lambda client: client.context_tokens(),
    "web search": lambda client: client.search_web("x", 1),
    "picture": lambda client: eyes.asked_about_picture(client, b"x", "image/png", "what"),
    "remote control": lambda client: remote.relay_for(client).create({}),
    "doctor": lambda client: doctor_lines(),
    "editor": lambda client: chat(providers.make(acp_sessions.settings.load())),
}


@pytest.mark.parametrize("variable", ["ARTY_URL", "ARTY_REMOTE_URL"])
@pytest.mark.parametrize("use", KEY_USES)
def test_a_saved_key_and_secret_never_go_to_an_address_from_the_environment(use, variable, monkeypatch):
    settings.save(settings.Settings(api_key=KEY, base_url=SAVED, access_client_id="id", access_client_secret=SECRET))
    with listening() as (url, seen):
        settings.remember(base_url="")
        monkeypatch.setenv(variable, url)
        try:
            KEY_USES[use](brain.Brain(settings.load()))
        except (brain.BrainError, remote.RelayError):
            pass
    assert secrets_in(seen) == "" and seen == []


@pytest.mark.parametrize("use", KEY_USES)
def test_each_use_does_send_the_saved_key_to_its_own_address(use):
    with listening() as (url, seen):
        settings.save(settings.Settings(api_key=KEY, base_url=url, remote_url=url, access_client_id="id",
                                        access_client_secret=SECRET))
        try:
            KEY_USES[use](brain.Brain(settings.load()))
        except (brain.BrainError, remote.RelayError):
            pass
    assert KEY in secrets_in(seen)


def test_only_known_modules_read_the_key_or_the_secret():
    readers = set()
    for path in Path(brain.__file__).parent.glob("*.py"):
        read = {node.attr for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                if isinstance(node, ast.Attribute)}
        if read & {"api_key", "access_client_secret"}:
            readers.add(path.name)
    assert readers == {"brain.py", "doctor.py", "eyes.py", "login_flow.py", "remote.py", "settings.py"}


def test_the_refusal_is_one_sentence_that_says_what_to_do(monkeypatch):
    settings.save(settings.Settings(api_key=KEY, remote_url=SAVED))
    monkeypatch.setenv("ARTY_REMOTE_URL", ELSEWHERE)
    with pytest.raises(brain.SetupProblem) as caught:
        chat(brain.Brain(settings.load()))
    said = str(caught.value)
    assert ELSEWHERE in said and "arty-cli login" in said and "ARTY_API_KEY" in said and KEY not in said
    assert said.count(". ") == 0 and said.endswith(".")


def test_a_key_the_person_gives_is_used_but_a_saved_secret_does_not_go_with_it(monkeypatch):
    settings.save(settings.Settings(api_key=KEY, remote_url=SAVED, access_client_id="id", access_client_secret=SECRET))
    monkeypatch.setenv("ARTY_API_KEY", OWN_KEY)
    with listening() as (url, seen):
        monkeypatch.setenv("ARTY_REMOTE_URL", url)
        client = brain.Brain(settings.load())
        chat(client)
        chat(client)
    assert OWN_KEY in secrets_in(seen) and SECRET not in secrets_in(seen) and KEY not in secrets_in(seen)
    assert len(client.notices) == 1 and "ARTY_ACCESS_CLIENT_SECRET" in client.notices[0]


def test_a_secret_the_person_gives_is_used(monkeypatch):
    settings.save(settings.Settings(api_key=KEY, remote_url=SAVED, access_client_id="id", access_client_secret=SECRET))
    monkeypatch.setenv("ARTY_API_KEY", OWN_KEY)
    monkeypatch.setenv("ARTY_ACCESS_CLIENT_SECRET", OWN_SECRET)
    with listening() as (url, seen):
        monkeypatch.setenv("ARTY_REMOTE_URL", url)
        chat(brain.Brain(settings.load()))
    assert OWN_SECRET in secrets_in(seen) and SECRET not in secrets_in(seen)


def test_the_saved_address_is_still_used_when_the_environment_adds_another(monkeypatch):
    with listening() as (saved_url, saved), listening() as (given_url, given):
        settings.save(settings.Settings(api_key=KEY, remote_url=saved_url))
        monkeypatch.setenv("ARTY_URL", given_url)
        client = brain.Brain(settings.load())
        chat(client)
    assert given == [] and KEY in secrets_in(saved)
    assert len(client.notices) == 1 and given_url in client.notices[0]


def test_a_project_settings_file_cannot_name_an_address(tmp_path):
    settings.save(settings.Settings(api_key=KEY, remote_url=SAVED))
    (tmp_path / ".arty").mkdir()
    (tmp_path / settings.PROJECT_SETTINGS).write_text(json.dumps({"remote_url": ELSEWHERE, "base_url": ELSEWHERE}))
    found = settings.with_project_profiles(settings.load(), tmp_path, trusted=True)
    assert (found.remote_url, found.base_url, found.key_addresses) == (SAVED, "", (SAVED,))


def test_the_places_are_worked_out_each_time_and_never_read_from_or_written_to_the_file():
    path = settings.save(settings.Settings(api_key=KEY, remote_url=SAVED))
    path.write_text(json.dumps({**json.loads(path.read_text()), "key_addresses": [ELSEWHERE]}))
    assert settings.load().key_addresses == (SAVED,)
    assert "key_addresses" not in json.loads(settings.save(settings.load()).read_text())


@pytest.mark.parametrize("other", [
    "HTTPS://Saved.Example/v1", "https://saved.example:443/v1", "https://saved.example./v1", "https://saved.example/v1//"])
def test_other_spellings_of_the_saved_address_are_the_same(other):
    assert origins.is_same_address(SAVED, other)


@pytest.mark.parametrize("other", [
    "http://saved.example/v1", "https://saved.example:8443/v1", "https://saved.example/other", "https://saved.example",
    "https://saved.example@elsewhere.example/v1", "https://elsewhere.example\\@saved.example/v1",
    "https://user@saved.example/v1", "https://saved.example.elsewhere.example/v1", "https://saved.example/v1?x=1",
    "https://saved.example/v1#x", "https://saved.example/v1/../v2", "https://saved.exam\tple/v1", " https://saved.example/v1",
    "https://saved.example../v1", "https://saved.example:port/v1", "https://[saved.example/v1", "saved.example/v1", ""])
def test_look_alikes_of_the_saved_address_are_other_addresses(other):
    assert not origins.is_same_address(SAVED, other)


@pytest.mark.parametrize("one, other, same", [
    ("http://[FE80::0001]:8081/v1", "http://[fe80::1]:8081/v1", True),
    ("http://[::ffff:192.168.1.16]/v1", "http://192.168.1.16:80/v1", True),
    ("http://[::1]/v1", "http://[::2]/v1", False),
    ("http://127.0.0.1:1/v1", "http://localhost:1/v1", False),
    ("https://bücher.example/v1", "https://xn--bcher-kva.example/v1", True),
])
def test_number_and_foreign_letter_hosts_are_compared_by_what_they_mean(one, other, same):
    assert origins.is_same_address(one, other) is same


def resolving_to(monkeypatch, *addresses) -> None:
    found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 80)) for address in addresses]
    monkeypatch.setattr(origins.socket, "getaddrinfo", lambda *given, **options: found)


@pytest.mark.parametrize("addresses, is_home", [
    ((PRIVATE,), True), (("127.0.0.1",), True), ((PUBLIC,), False), ((PRIVATE, PUBLIC), False), ((), False)])
def test_a_home_address_is_one_that_only_leads_to_this_network(addresses, is_home, monkeypatch):
    resolving_to(monkeypatch, *addresses)
    assert origins.is_on_home_network("http://brain.lan:8081/v1") is is_home


@pytest.mark.parametrize("ours, theirs, is_home", [
    ("2a00:23c7:1:2:aaaa::1", ("2a00:23c7:1:2:bbbb::9",), True),
    ("2a00:23c7:1:2:aaaa::1", (PRIVATE, "2a00:23c7:1:2:bbbb::9"), True),
    ("2a00:23c7:1:2:aaaa::1", (PRIVATE, "2a00:23c7:1:3:bbbb::9"), False),
    ("2a00:23c7:1:2:aaaa::1", ("2a00:23c7:1:2:bbbb::9", "2606:4700::1"), False),
    ("fe80::1%wlan0", (PRIVATE, "2606:4700::1"), False),
    (None, (PRIVATE, "2606:4700::1"), False)])
def test_a_public_looking_address_in_our_own_network_is_home(ours, theirs, is_home, monkeypatch):
    def towards(address: str) -> str:
        if ours is None:
            raise OSError("no way there")
        return ours

    resolving_to(monkeypatch, *theirs)
    monkeypatch.setattr(origins, "own_address_towards", towards)
    assert origins.is_on_home_network("http://brain.lan:8081/v1") is is_home
    assert login_flow.reaches_the_internet("http://brain.lan:8081/v1") is not is_home


@pytest.mark.parametrize("address", [PUBLIC, "::ffff:8.8.8.8", "64:ff9b::808:808", "64:ff9b:1::808:808", "2002:808:808::1",
                                     "2001:0:808:808::1", "::808:808", "198.18.0.1",
                                     "0.0.0.1", "0.1.2.3", "224.0.0.1", "ff02::1"])
def test_no_other_way_to_write_an_outside_address_counts_as_home(address, monkeypatch):
    monkeypatch.setattr(origins, "own_address_towards", lambda address: address)
    assert origins.leaves_home(address)


@pytest.mark.parametrize("address", [PRIVATE, f"::ffff:{PRIVATE}", "10.0.0.2", "100.64.0.9", "127.0.0.1", "::1", "169.254.3.4",
                                     "fe80::1%wlan0", "fd00::5", "0.0.0.0"])
def test_the_addresses_of_a_home_network_are_home(address, monkeypatch):
    monkeypatch.setattr(origins, "own_address_towards", lambda address: "2a00:23c7:1:2::1")
    assert not origins.leaves_home(address)


def test_our_own_address_is_asked_for_and_not_the_other_one(monkeypatch):
    asked = []

    class Unsent:
        def __init__(self, *kind):
            asked.append(kind)

        def __enter__(self):
            return self

        def __exit__(self, *_ended):
            return False

        def connect(self, place):
            asked.append(place)

        def getsockname(self):
            return "2a00:23c7:1:2::1", 50000, 0, 0

    monkeypatch.setattr(origins.socket, "socket", Unsent)
    assert origins.own_address_towards("2606:4700::1") == "2a00:23c7:1:2::1"
    assert asked == [(socket.AF_INET6, socket.SOCK_DGRAM), ("2606:4700::1", origins.DISCARD_PORT)]


def test_remote_control_stops_when_its_name_starts_to_lead_outside(monkeypatch):
    with listening() as (url, seen):
        settings.save(settings.Settings(api_key=KEY, base_url=url))
        relay = remote.relay_for(brain.Brain(settings.load()))
        before = len(seen)
        monkeypatch.setattr(origins, "is_on_home_network", lambda url: False)
        with pytest.raises(remote.RelayError, match="plain http"):
            relay.inbox("s1")
    assert before and len(seen) == before


def test_a_kept_route_loses_the_saved_secret_when_its_name_leads_outside(monkeypatch):
    monkeypatch.setenv("ARTY_API_KEY", OWN_KEY)
    with listening() as (url, seen):
        settings.save(settings.Settings(remote_url=url, access_client_id="id", access_client_secret=SECRET))
        client = brain.Brain(settings.load())
        chat(client)
        assert SECRET in secrets_in(seen)
        seen.clear()
        monkeypatch.setattr(origins, "is_on_home_network", lambda url: False)
        chat(client)
    assert OWN_KEY in secrets_in(seen) and SECRET not in secrets_in(seen)


def test_a_name_that_starts_to_lead_outside_during_a_chat_gets_no_key(monkeypatch):
    with listening() as (url, seen):
        settings.save(settings.Settings(api_key=KEY, base_url=url))
        client = brain.Brain(settings.load())
        chat(client)
        before = len(seen)
        monkeypatch.setattr(origins, "is_on_home_network", lambda url: False)
        with pytest.raises(brain.SetupProblem, match="plain http"):
            chat(client)
    assert before and len(seen) == before


def test_a_name_that_leads_nowhere_is_not_home(monkeypatch):
    def lost(*given, **options):
        raise socket.gaierror("unknown name")

    monkeypatch.setattr(origins.socket, "getaddrinfo", lost)
    assert not origins.is_on_home_network("http://brain.lan:8081/v1")


@pytest.mark.parametrize("other", ["http://saved.example/v1", "https://saved.example:444/v1", "https://saved.example/v2"])
def test_another_scheme_port_or_path_is_another_address(other):
    assert not origins.is_same_address(SAVED, other)


def test_the_saved_secret_does_not_go_to_the_home_address():
    with listening() as (url, seen):
        settings.save(settings.Settings(api_key=KEY, base_url=url, remote_url=SAVED, access_client_id="id",
                                        access_client_secret=SECRET))
        chat(brain.Brain(settings.load()))
    assert KEY in secrets_in(seen) and SECRET not in secrets_in(seen)


def test_login_checks_both_addresses(monkeypatch, capsys):
    monkeypatch.setenv("ARTY_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("ARTY_REMOTE_URL", f"http://{PUBLIC}/v1")
    found, asked = logged_in(monkeypatch)
    assert found == cli.FAILED and "Arty API key: " not in asked
    assert "home network" in capsys.readouterr().err


@pytest.mark.parametrize("field", ["base_url", "remote_url"])
def test_a_saved_key_is_not_sent_over_plain_http_to_the_internet(field, monkeypatch):
    with listening() as (url, seen):
        settings.save(settings.Settings(api_key=KEY, **{field: url}))
        monkeypatch.setattr(origins, "is_on_home_network", lambda url: False)
        with pytest.raises(brain.SetupProblem, match="plain http.*https"):
            chat(brain.Brain(settings.load()))
    assert seen == []


def test_a_saved_secret_is_not_sent_over_plain_http_to_the_internet(monkeypatch):
    monkeypatch.setenv("ARTY_API_KEY", OWN_KEY)
    with listening() as (url, seen):
        settings.save(settings.Settings(remote_url=url, access_client_id="id", access_client_secret=SECRET))
        monkeypatch.setattr(origins, "is_on_home_network", lambda url: False)
        chat(brain.Brain(settings.load()))
    assert OWN_KEY in secrets_in(seen) and SECRET not in secrets_in(seen)


def test_a_saved_key_for_the_home_network_does_not_pass_through_a_proxy_from_the_environment(monkeypatch):
    with listening() as (url, seen):
        monkeypatch.setenv("http_proxy", url.removesuffix("/v1"))
        monkeypatch.setattr(origins, "is_on_home_network", lambda url: True)
        monkeypatch.setattr(brain, "is_reachable", lambda url: True)
        settings.save(settings.Settings(api_key=KEY, remote_url="http://brain.invalid/v1"))
        with pytest.raises(brain.BrainError):
            chat(brain.Brain(settings.load()))
        with pytest.raises(brain.BrainError):
            brain.Brain(settings.load()).model_entries("/models")
    assert seen == []


def test_the_home_address_must_still_prove_itself_when_it_is_the_saved_one():
    with listening(knows_key="another key") as (url, seen):
        settings.save(settings.Settings(api_key=KEY, base_url=url))
        with pytest.raises(brain.BrainError, match="couldn't prove"):
            chat(brain.Brain(settings.load()))
    assert len(seen) == 1 and secrets_in(seen) == ""


def test_a_refusal_after_a_lost_connection_keeps_its_own_words(monkeypatch):
    with listening() as (url, _seen):
        settings.save(settings.Settings(api_key=KEY, remote_url=url))
        client = brain.Brain(settings.load())
        chat(client)
        client.route = None
        monkeypatch.setattr(origins, "is_on_home_network", lambda url: False)
        with pytest.raises(brain.SetupProblem, match="plain http"):
            chat(client)


def test_a_notice_from_before_the_chat_opened_is_shown(monkeypatch, tmp_path, capsys):
    with listening() as (saved_url, _saved), listening() as (given_url, _given):
        settings.save(settings.Settings(api_key=KEY, remote_url=saved_url))
        monkeypatch.setenv("ARTY_URL", given_url)
        monkeypatch.chdir(tmp_path)
        assert cli.main(["-p", "hello"]) == 0
    assert capsys.readouterr().err.count("Your saved Arty key wasn't saved for") == 1


def logged_in(monkeypatch, *answers, key: str = KEY) -> tuple[int, list]:
    asked, waiting = [], ["1", *answers]
    monkeypatch.setattr("builtins.input", lambda prompt="": (asked.append(prompt), waiting.pop(0))[1])
    monkeypatch.setattr(login_flow.getpass, "getpass", lambda prompt="": (asked.append(prompt), key)[1])
    return cli.main(["login"]), asked


def saved_file() -> dict:
    return json.loads(settings.config_path().read_text())


def test_login_saves_the_address_with_the_key_and_names_it(monkeypatch, capsys):
    monkeypatch.setenv("ARTY_REMOTE_URL", SAVED)
    assert logged_in(monkeypatch)[0] == 0
    assert (saved_file()["api_key"], saved_file()["remote_url"]) == (KEY, SAVED)
    assert SAVED in capsys.readouterr().err
    monkeypatch.setenv("ARTY_REMOTE_URL", ELSEWHERE)
    with pytest.raises(brain.SetupProblem, match="elsewhere.example"):
        brain.Brain(settings.load()).pick_route()


def test_someone_logged_in_before_with_a_saved_address_goes_on_as_before():
    with listening() as (url, seen):
        path = settings.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"api_key": KEY, "base_url": url}))
        client = brain.Brain(settings.load())
        assert chat(client)["content"] == "ok"
    assert KEY in secrets_in(seen) and client.notices == []


def test_someone_logged_in_before_without_a_saved_address_logs_in_once_more(monkeypatch):
    with listening() as (url, seen):
        settings.save(settings.Settings(api_key=KEY))
        monkeypatch.setenv("ARTY_URL", url)
        with pytest.raises(brain.SetupProblem, match="arty-cli login"):
            chat(brain.Brain(settings.load()))
        assert seen == []
        assert logged_in(monkeypatch)[0] == 0
        assert chat(brain.Brain(settings.load()))["content"] == "ok"
    assert KEY in secrets_in(seen)


@pytest.mark.parametrize("answer, code", [("y", 0), ("", cli.FAILED), ("n", cli.FAILED)])
def test_login_to_a_new_address_asks_before_the_saved_secret_goes_there(answer, code, monkeypatch, capsys):
    settings.save(settings.Settings(api_key=KEY, remote_url=SAVED, access_client_id="id", access_client_secret=SECRET))
    before = saved_file()
    monkeypatch.setenv("ARTY_REMOTE_URL", ELSEWHERE)
    found, asked = logged_in(monkeypatch, answer, key=OWN_KEY)
    assert found == code and any("Cloudflare Access secret" in prompt and ELSEWHERE in prompt for prompt in asked)
    if code:
        assert saved_file() == before and "Nothing was saved" in capsys.readouterr().err
    else:
        assert (saved_file()["remote_url"], saved_file()["api_key"]) == (ELSEWHERE, OWN_KEY)


@pytest.mark.parametrize("url", ["https://user:pass@elsewhere.example/v1", f"http://{PUBLIC}/v1", "elsewhere.example"])
def test_login_refuses_an_address_a_saved_key_could_not_be_sent_to(url, monkeypatch, capsys):
    monkeypatch.setenv("ARTY_REMOTE_URL", url)
    found, asked = logged_in(monkeypatch)
    assert found == cli.FAILED and "Arty API key: " not in asked and not settings.config_path().exists()
    assert "Nothing was saved" in capsys.readouterr().err


def test_a_saved_key_is_never_put_in_the_environment_of_other_programs(monkeypatch):
    settings.save(settings.Settings(api_key=KEY, remote_url=SAVED, access_client_id="id", access_client_secret=SECRET))
    providers.make(settings.load())
    assert not any(KEY in value or SECRET in value for value in os.environ.values())
