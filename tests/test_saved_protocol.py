import json
import os
import socket
import stat
import sys

import pytest

from arty_cli import brain, cli, doctor, settings
from tests.fake_messages import GOOD_KEY, MODEL, message_stream, messages_server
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
        os.chmod(path.parent, 0o500)
        try:
            with pytest.raises(brain.BrainError, match="couldn't save that in the settings file") as caught:
                talk(client)
            reply = talk(client)
        finally:
            os.chmod(path.parent, 0o700)
    assert reply["content"] == "hello" and GOOD_KEY not in str(caught.value)
    assert "outside_protocol" not in stored(path)


def test_the_server_list_says_when_a_kind_is_not_checked_yet(home, capsys):
    written({"remote_servers": [{"name": "work", "url": "https://work.example/v1", "key": "k"}]})
    assert cli.main(["login", "outside", "list"]) == 0
    shown = capsys.readouterr()
    assert "work: https://work.example/v1 (kind checked when first used)" in shown.out + shown.err
