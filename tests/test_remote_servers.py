import json

import pytest

from arty_cli import brain, cli, context, login_flow, settings
from tests.fake_messages import GOOD_KEY as MESSAGES_KEY
from tests.fake_messages import MODEL, message_stream, messages_server
from tests.fake_openai import GOOD_KEY as OPENAI_KEY
from tests.fake_openai import outside_server

CONNECTION_VARIABLES = ("ARTY_API_KEY", "ARTY_URL", "ARTY_REMOTE_URL", "ARTY_OUTSIDE_URL", "ARTY_OUTSIDE_KEY",
                        "ARTY_OUTSIDE_PROTOCOL", "ARTY_CLI_MODEL")
OPENAI_MODEL = "Qwen3-14B-Q4_K_M"
DEAD_URL = "http://127.0.0.1:9"


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    for name in CONNECTION_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def servers_of(messages_url, openai_url):
    return (settings.RemoteServer("west", messages_url, MESSAGES_KEY, "messages"),
            settings.RemoteServer("east", openai_url, OPENAI_KEY, ""))


def client_for(servers, model, **more) -> brain.Brain:
    return brain.Brain(settings.Settings(remote_servers=servers, model=model, **more))


def test_models_of_every_server_are_listed_together_with_the_server_in_the_id():
    with messages_server() as (west, _), outside_server() as (east, _):
        listed = client_for(servers_of(west, east), "outside/west/x").available_models()
    assert [name for name, _ in listed] == [f"outside/west/{MODEL}", f"outside/east/{OPENAI_MODEL}",
                                            "outside/east/remote/model"]


def test_a_request_goes_to_the_server_the_model_id_names_with_that_servers_key_and_protocol():
    with messages_server(posts=[(200, message_stream([{"type": "text", "text": "from west"}]))]) as (west, wserver), \
            outside_server() as (east, eserver):
        servers = servers_of(west, east)
        first = client_for(servers, f"outside/west/{MODEL}").reply([{"role": "user", "content": "hi"}], [], lambda t: None)
        second = client_for(servers, f"outside/east/{OPENAI_MODEL}").reply([{"role": "user", "content": "hi"}], [],
                                                                            lambda t: None)
    assert first["content"] == "from west" and second["content"] == "from outside"
    assert [r["path"] for r in wserver.requests if r["method"] == "POST"] == ["/v1/messages"]
    posted = [r for r in eserver.requests if r["body"]][0]
    assert posted["path"] == "/v1/chat/completions" and posted["body"]["model"] == OPENAI_MODEL
    assert posted["headers"]["Authorization"] == f"Bearer {OPENAI_KEY}"


def test_a_model_with_a_slash_in_its_name_still_reaches_its_server():
    target = brain.outside_target(settings.Settings(remote_servers=servers_of("http://w", "http://e")),
                                  "outside/east/remote/model")
    assert (target.server.name, target.model) == ("east", "remote/model")


def test_a_server_that_is_down_is_named_as_unreachable_and_not_pickable_while_the_others_still_list():
    with outside_server() as (east, _):
        servers = (settings.RemoteServer("gone", DEAD_URL, "k", "messages"), servers_of("http://x", east)[1])
        client = client_for(servers, "outside/east/x")
        listed = dict(client.available_models())
    assert list(client.unreachable_servers()) == ["gone"]
    assert not any(model.startswith("outside/gone") for model in listed)
    assert listed[f"outside/east/{OPENAI_MODEL}"].startswith("on ")


def test_a_server_that_refuses_its_key_is_unreachable_for_the_list_but_names_itself_when_asked():
    with outside_server() as (east, _):
        servers = (settings.RemoteServer("east", east, "wrong-key", ""), settings.RemoteServer("gone", DEAD_URL, "k", ""))
        client = client_for(servers, "outside/east/x")
        listed = dict(client.available_models())
        with pytest.raises(brain.SetupProblem) as caught:
            client.reply([{"role": "user", "content": "hi"}], [], lambda t: None)
    assert listed == {} and set(client.unreachable_servers()) == {"east", "gone"}
    assert "(east)" in str(caught.value) and "wrong-key" not in str(caught.value)


def test_an_id_that_names_no_server_says_which_servers_exist():
    client = client_for(servers_of("http://w", "http://e"), "outside/nobody/model")
    with pytest.raises(brain.SetupProblem, match="west, east"):
        client.reply([{"role": "user", "content": "hi"}], [], lambda t: None)


def test_context_windows_are_kept_per_server_and_model():
    windows = {OPENAI_MODEL: {"context_length": 8_192}}
    with messages_server() as (west, _), outside_server(windows=windows) as (east, _):
        servers = servers_of(west, east)
        one = client_for(servers, f"outside/west/{MODEL}")
        two = client_for(servers, f"outside/east/{OPENAI_MODEL}")
        assert (one.context_tokens(), two.context_tokens()) == (200_000, 8_192)
        assert context.window_tokens(two) == 8_192


def test_the_old_single_server_settings_load_as_one_server_named_outside_and_keep_the_old_model_form():
    with outside_server() as (url, _):
        legacy = settings.Settings(outside_url=url, outside_key=OPENAI_KEY, model=f"outside/{OPENAI_MODEL}")
        assert legacy.servers() == (settings.RemoteServer("outside", url, OPENAI_KEY, ""),)
        listed = brain.Brain(legacy).available_models()
        assert [name for name, _ in listed] == [f"outside/{OPENAI_MODEL}", "outside/remote/model"]
        assert brain.Brain(legacy).reply([{"role": "user", "content": "hi"}], [], lambda t: None)["content"] == "from outside"


def test_the_legacy_server_is_not_written_back_until_servers_change(home):
    settings.remember(outside_url="https://old.example/v1", outside_key="k")
    assert "remote_servers" not in json.loads(settings.config_path().read_text())
    assert settings.load().servers()[0].name == "outside"


def test_adding_a_server_moves_the_legacy_one_into_the_list_and_updating_by_name_replaces_it(home, monkeypatch):
    settings.remember(outside_url="https://old.example/v1", outside_key="old-key")
    with outside_server() as (east, _), messages_server() as (west, _):
        for name, url, key in (("east", east, OPENAI_KEY), ("west", west, MESSAGES_KEY), ("east", east, OPENAI_KEY)):
            answers = [name, url]
            monkeypatch.setattr("builtins.input", lambda prompt="", answers=answers: answers.pop(0))
            monkeypatch.setattr(login_flow.getpass, "getpass", lambda prompt="", key=key: key)
            assert cli.main(["login", "outside"]) == 0
    saved = settings.load()
    assert [server.name for server in saved.remote_servers] == ["outside", "west", "east"]
    assert (saved.outside_url, saved.outside_key) == ("", "")


def test_servers_can_be_listed_and_removed_and_keys_are_never_shown(home, capsys):
    settings.remember(remote_servers=(settings.RemoteServer("west", "https://w.example", "secret-west", "messages"),
                                      settings.RemoteServer("east", "https://e.example", "secret-east", "")))
    assert cli.main(["login", "outside", "list"]) == 0
    shown = capsys.readouterr()
    assert "west: https://w.example (Messages API)" in shown.err + shown.out
    assert "secret-west" not in shown.err + shown.out and "secret-east" not in shown.err + shown.out
    assert cli.main(["login", "outside", "remove", "west"]) == 0
    assert [server.name for server in settings.load().remote_servers] == ["east"]
    assert "secret" not in "".join(capsys.readouterr())
    assert cli.main(["login", "outside", "remove", "west"]) == cli.FAILED


def test_a_bad_server_name_saves_nothing(home, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt="": "bad name!")
    assert cli.main(["login", "outside"]) == cli.FAILED
    assert not settings.config_path().exists() and "letters, digits" in capsys.readouterr().err


def test_a_stored_server_list_that_is_malformed_is_reported_with_its_file(home):
    settings.config_path().parent.mkdir(parents=True)
    settings.config_path().write_text(json.dumps({"remote_servers": [{"name": "bad name", "url": "u", "key": "k"}]}))
    with pytest.raises(settings.SettingsError, match="bad name"):
        settings.load()


SAVED_OUTSIDE = settings.RemoteServer("outside", "https://saved.example/v1", "saved-key", "messages")
SAVED_WEST = settings.RemoteServer("west", "https://w.example", "secret-west", "messages")


def loaded_over_saved(monkeypatch, **variables) -> tuple[settings.RemoteServer, ...]:
    settings.remember(remote_servers=(SAVED_OUTSIDE, SAVED_WEST), model="outside/outside/m")
    before = settings.config_path().read_bytes()
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    try:
        return settings.load().servers()
    finally:
        assert settings.config_path().read_bytes() == before


def test_the_environment_wins_over_a_saved_server_named_outside(home, monkeypatch):
    found = loaded_over_saved(monkeypatch, ARTY_OUTSIDE_URL="https://given.example/v1", ARTY_OUTSIDE_KEY="given-key",
                              ARTY_OUTSIDE_PROTOCOL="openai")
    assert found == (settings.RemoteServer("outside", "https://given.example/v1", "given-key", "openai"), SAVED_WEST)
    assert settings.stored_servers() == (SAVED_OUTSIDE, SAVED_WEST)
    monkeypatch.delenv("ARTY_OUTSIDE_URL")
    monkeypatch.delenv("ARTY_OUTSIDE_KEY")
    monkeypatch.delenv("ARTY_OUTSIDE_PROTOCOL")
    assert settings.load().servers() == (SAVED_OUTSIDE, SAVED_WEST)


def test_a_key_from_the_environment_goes_to_the_saved_address(home, monkeypatch):
    found = loaded_over_saved(monkeypatch, ARTY_OUTSIDE_KEY="given-key")
    assert found[0] == settings.RemoteServer("outside", "https://saved.example/v1", "given-key", "messages")


def test_a_saved_key_and_protocol_never_go_to_another_address_from_the_environment(home, monkeypatch):
    with pytest.raises(settings.SettingsError, match="ARTY_OUTSIDE_KEY") as caught:
        loaded_over_saved(monkeypatch, ARTY_OUTSIDE_URL="https://given.example/v1")
    assert "saved-key" not in str(caught.value)
    found = loaded_over_saved(monkeypatch, ARTY_OUTSIDE_URL="http://127.0.0.1:9/v1")
    assert found[0] == settings.RemoteServer("outside", "http://127.0.0.1:9/v1", "", "")


def test_a_key_saved_the_old_way_never_goes_to_another_address_from_the_environment(home, monkeypatch):
    settings.remember(outside_url="https://saved.example/v1", outside_key="saved-key", outside_protocol="messages")
    monkeypatch.setenv("ARTY_OUTSIDE_URL", "https://given.example/v1")
    with pytest.raises(settings.SettingsError, match="ARTY_OUTSIDE_KEY") as caught:
        settings.load()
    assert "saved-key" not in str(caught.value)
    monkeypatch.setenv("ARTY_OUTSIDE_KEY", "given-key")
    assert settings.load().servers() == (settings.RemoteServer("outside", "https://given.example/v1", "given-key", ""),)
    monkeypatch.delenv("ARTY_OUTSIDE_KEY")
    monkeypatch.setenv("ARTY_OUTSIDE_URL", "http://127.0.0.1:9/v1")
    assert settings.load().servers() == (settings.RemoteServer("outside", "http://127.0.0.1:9/v1", "", ""),)


def test_a_key_saved_the_old_way_still_goes_to_its_own_address(home, monkeypatch):
    settings.remember(outside_url="https://saved.example/v1", outside_key="saved-key", outside_protocol="messages")
    monkeypatch.setenv("ARTY_OUTSIDE_URL", "https://saved.example/v1/")
    assert settings.load().servers()[0].key == "saved-key"
    assert settings.load().servers()[0].protocol == "messages"


def test_a_named_server_at_the_environments_address_is_used_beside_an_older_saved_key(home, monkeypatch):
    named = settings.RemoteServer("outside", "https://named.example/v1", "named-key", "")
    settings.remember(remote_servers=(named,), outside_url="https://older.example/v1", outside_key="older-key")
    monkeypatch.setenv("ARTY_OUTSIDE_URL", named.url)
    found = settings.load()
    assert found.servers() == (named,) and found.outside_key == ""


def test_a_key_saved_without_an_address_is_not_sent_to_one_from_the_environment(home, monkeypatch):
    settings.remember(outside_key="saved-key")
    monkeypatch.setenv("ARTY_OUTSIDE_URL", "https://given.example/v1")
    with pytest.raises(settings.SettingsError, match="ARTY_OUTSIDE_KEY"):
        settings.load()


def test_a_request_goes_to_the_environments_server_and_its_kind_is_not_saved(home, monkeypatch):
    with outside_server() as (saved_url, saved), outside_server() as (given_url, given):
        settings.remember(remote_servers=(settings.RemoteServer("outside", saved_url, "saved-key", ""),),
                          model=f"outside/outside/{OPENAI_MODEL}")
        before = settings.config_path().read_bytes()
        monkeypatch.setenv("ARTY_OUTSIDE_URL", given_url)
        monkeypatch.setenv("ARTY_OUTSIDE_KEY", OPENAI_KEY)
        client = brain.Brain(settings.load())
        assert client.reply([{"role": "user", "content": "hi"}], [], lambda t: None)["content"] == "from outside"
    assert saved.requests == [] and given.requests
    assert settings.config_path().read_bytes() == before


def test_an_environment_server_whose_kind_is_unknown_says_which_variable_sets_it(home, monkeypatch):
    loaded_over_saved(monkeypatch, ARTY_OUTSIDE_URL=DEAD_URL, ARTY_OUTSIDE_KEY="given-key")
    with pytest.raises(brain.BrainError, match="ARTY_OUTSIDE_PROTOCOL"):
        brain.Brain(settings.load()).reply([{"role": "user", "content": "hi"}], [], lambda t: None)
