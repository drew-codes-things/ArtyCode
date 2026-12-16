from types import SimpleNamespace

from arty_cli import brain, chat_session, models, settings
from tests.fake_openai import outside_server

SECRET = "sk-very-secret-key-123"


class TwoServerBrain:
    model = "outside/east/m"

    def available_models(self):
        return [("outside/east/m", "on east")]

    def unreachable_servers(self):
        return {"west": "the Messages API server at http://w.invalid (west) refused the key"}


def listed():
    return models.Choices(models.listed_for(TwoServerBrain(), TwoServerBrain.model))


def test_an_unreachable_server_is_a_visible_line_that_is_not_numbered_or_pickable():
    choices = listed()
    lines = choices.lines("outside/east/m")
    assert [choice.model for choice in choices.listed] == ["outside/east/m"]
    assert lines[-1] == "  outside/west: unreachable (the Messages API server at http://w.invalid (west) refused the key)"
    assert choices.pick("2") is None and choices.pick("1").model == "outside/east/m"
    assert "outside/west" not in models.menu_meanings(choices, "outside/east/m")


def test_the_picker_names_the_unreachable_server_in_its_question_and_offers_only_real_models():
    asked = {}
    console = SimpleNamespace(choose=lambda text, offered, searchable, start: (asked.update(text=text, offered=offered),
                                                                              "1")[1])
    session = SimpleNamespace(terminal=SimpleNamespace(console=console), client=SimpleNamespace(model="outside/east/m"),
                              switch_to=lambda choice: asked.update(switched=choice.model))
    chat_session.Session.pick_model(session, listed())
    assert "outside/west: unreachable (" in asked["text"]
    assert [key for key, _ in asked["offered"]] == ["1"] and asked["switched"] == "outside/east/m"


def test_the_plain_list_shows_the_unreachable_server_and_a_picker_is_skipped_when_nothing_is_reachable():
    notes = []
    session = SimpleNamespace(terminal=SimpleNamespace(console=object(), note=lambda text, style="": notes.append(text)),
                              client=SimpleNamespace(model="outside/east/m"))
    down_only = models.Choices([models.Choice("outside/west", "gone", unreachable=True)])
    session.loaded_models = lambda: down_only
    chat_session.Session.show_models(session)
    assert any("outside/west: unreachable (gone)" in note for note in notes)


def test_a_real_server_that_refuses_its_key_is_listed_unreachable_without_the_key():
    with outside_server() as (east, _):
        servers = (settings.RemoteServer("east", east, SECRET, ""), settings.RemoteServer("gone", "http://127.0.0.1:9", SECRET, ""))
        client = brain.Brain(settings.Settings(remote_servers=servers, model="outside/east/x"))
        choices = models.Choices(models.listed_for(client, client.model))
    shown = "\n".join(choices.lines(client.model))
    assert {choice.model for choice in choices.unreachable} == {"outside/east", "outside/gone"}
    assert "unreachable (" in shown and SECRET not in shown
    assert len(max(choices.unreachable, key=lambda choice: len(choice.about)).about) <= brain.UNREACHABLE_CHARS


def test_with_every_server_down_the_plain_list_prints_the_lines_and_asks_nothing(monkeypatch):
    notes = []
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "1")
    monkeypatch.setattr(chat_session.screen, "is_interactive", lambda: True)
    session = SimpleNamespace(terminal=SimpleNamespace(console=None, note=lambda text, style="": notes.append(text)),
                              client=SimpleNamespace(model="outside/east/m"))
    session.loaded_models = lambda: models.Choices([models.Choice("outside/west", "gone", unreachable=True)])
    chat_session.Session.show_models(session)
    assert asked == [] and notes == ["  outside/west: unreachable (gone)"]
