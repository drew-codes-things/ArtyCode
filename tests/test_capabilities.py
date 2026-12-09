import json

import pytest

from arty_cli import brain, capabilities, context, context_view, models, settings
from tests.fake_servers import serving
from tests.scripted import ScriptedBrain, project, session_for

LIVE_STYLE = {"id": "arty/qwen3.8-27b-q2:latest", "label": "Qwen3.8 27B UD-Q2_K_XL (MTP 2)",
              "description": "27.3B · thinks when needed · all tools · sees images", "context_tokens": 32768,
              "reply_tokens": 8192, "coding": True}
PLAIN = {"id": "arty/qwen3:14b", "label": "Qwen3 14B", "description": "14.8B · chat only, no tools",
         "context_tokens": 24576, "coding": True}
STRUCTURED = {"id": "arty/seer", "tools": True, "vision": True, "audio": False, "thinking": False,
              "context_length": 131072, "description": "7B"}


def listed_by(*entries):
    listing = json.dumps({"object": "list", "data": list(entries)})
    offered = json.dumps({"object": "list", "data": [{"id": "Arty"}]})
    return serving([(200, listing), (200, offered)], "application/json")


def test_the_flags_come_from_the_structured_fields_when_the_brain_sends_them():
    facts = capabilities.facts_of(STRUCTURED)
    assert (facts.tools, facts.vision, facts.audio, facts.thinking) == (True, True, False, False)
    assert facts.tags() == ["vision", "tools", "128K"]


def test_the_flags_come_from_the_brain_s_own_description_words_otherwise():
    facts = capabilities.facts_of(LIVE_STYLE)
    assert facts.tags() == ["vision", "tools", "thinking", "32K"]
    assert capabilities.facts_of(PLAIN).tags() == ["no tools", "24K"]


def test_a_stated_flag_beats_the_description():
    facts = capabilities.facts_of({"description": "all tools", "tools": False})
    assert facts.tools is False


def test_nothing_known_means_no_tags():
    assert capabilities.facts_of({"id": "arty/x"}).tags() == []
    assert capabilities.facts_of({"id": "arty/x", "context_tokens": True}).tags() == []


@pytest.mark.parametrize("tokens, tag", [(32768, "32K"), (12288, "12K"), (40000, "40K"), (128000, "128K"),
                                         (256000, "256K"), (2500, "2K"), (None, ""), (0, "")])
def test_a_window_is_shown_in_thousands(tokens, tag):
    assert capabilities.window_tag(tokens) == tag


def test_the_capability_words_are_taken_out_of_the_description_when_they_become_tags():
    about = "Qwen3.8 27B, 27.3B · thinks when needed · all tools · sees images"
    assert capabilities.without_capability_words(about) == "Qwen3.8 27B, 27.3B"
    assert capabilities.without_capability_words("all tools (offline)") == "all tools (offline)"
    assert capabilities.without_capability_words("a · all tools · b") == "a · b"
    assert capabilities.without_capability_words("chat only, no tools") == ""


def test_words_inside_a_sentence_are_kept_and_only_whole_capability_parts_go():
    about = "Helper that calls all tools quickly · sees images of charts"
    assert capabilities.without_capability_words(about) == about
    assert capabilities.without_capability_words("Helper · sees images · all tools") == "Helper"


def test_the_brain_keeps_the_structured_facts_of_each_model_it_lists():
    with listed_by(LIVE_STYLE, PLAIN) as (url, _recorder):
        client = brain.Brain(settings.Settings(remote_url=url, api_key="k"))
        client.available_models()
    found = client.listed_model_facts()
    assert found[LIVE_STYLE["id"]].tags() == ["vision", "tools", "thinking", "32K"]
    assert found[LIVE_STYLE["id"]].label == "Qwen3.8 27B UD-Q2_K_XL (MTP 2)"
    assert found[PLAIN["id"]].tools is False


def test_the_model_list_shows_small_tags_after_each_model():
    with listed_by(LIVE_STYLE, PLAIN) as (url, _recorder):
        client = brain.Brain(settings.Settings(remote_url=url, api_key="k", model=PLAIN["id"]))
        found = models.Choices(models.listed_for(client, client.model))
    lines = found.lines(client.model)
    assert lines[0].endswith("[vision · tools · thinking · 32K]")
    assert "all tools" not in lines[0] and "sees images" not in lines[0]
    assert lines[1].endswith("[no tools · 24K]")
    picked = models.picker_text(found.listed[0], client.model)
    assert "[vision · tools · thinking · 32K]" in picked
    assert "vision · tools · thinking · 32K" in models.menu_meanings(found, client.model)[LIVE_STYLE["id"]]


def test_a_model_list_from_a_client_without_facts_is_shown_as_before():
    class Plain:
        def available_models(self):
            return [("arty/a", "14B, tools")]

    found = models.Choices(models.listed_for(Plain()))
    assert found.lines("arty/a") == ["● 1. arty/a  14B, tools"]


def test_the_context_view_names_the_model_label_and_its_tags(project):
    with listed_by(LIVE_STYLE, PLAIN) as (url, _recorder):
        client = brain.Brain(settings.Settings(remote_url=url, api_key="k", model=LIVE_STYLE["id"]))
        session = session_for(project, client)
        shown = context_view.lines(session)
    assert f"Model: {LIVE_STYLE['id']} (Qwen3.8 27B UD-Q2_K_XL (MTP 2))" in shown
    assert "Capabilities: vision · tools · thinking · 32K" in shown
    assert "Context limit: 32,768 tokens (reported by Arty's brain)" in shown
    assert "Reply reserve: 8,192 tokens" in shown


def test_the_context_limit_says_when_it_is_only_a_guess(project):
    class Silent(ScriptedBrain):
        def context_tokens(self):
            return None

    session = session_for(project, Silent([]))
    assert f"Context limit: {context.DEFAULT_WINDOW_TOKENS:,} tokens (a guess, because nothing reported it)" \
        in context_view.lines(session)


def test_a_limit_set_in_settings_is_named_as_such(project):
    with listed_by(LIVE_STYLE) as (url, _recorder):
        client = brain.Brain(settings.Settings(remote_url=url, api_key="k", model=LIVE_STYLE["id"],
                                               context_tokens=16000))
        session = session_for(project, client)
        assert "Context limit: 16,000 tokens (set in your settings)" in context_view.lines(session)


def test_a_window_the_engine_reports_below_the_brain_s_is_the_tag_and_never_above_it():
    entry = {"id": "arty/x", "context_tokens": 24576, "context_length": 20480, "context_origin": "auto"}
    assert capabilities.facts_of(entry).context_tokens == 20480
    assert capabilities.facts_of({**entry, "context_length": 30208}).context_tokens == 24576
    assert capabilities.facts_of({**entry, "context_origin": "guess"}).context_tokens == 24576
    assert capabilities.engine_origin_of(entry) == "auto" and capabilities.engine_origin_of({"context_length": 4096}) == ""
    assert capabilities.engine_window_is_the_limit(entry) and not capabilities.engine_window_is_the_limit({**entry, "context_length": 30208})


def test_a_token_count_has_an_upper_bound():
    assert capabilities.is_token_count(capabilities.MOST_WINDOW_TOKENS)
    assert not capabilities.is_token_count(capabilities.MOST_WINDOW_TOKENS + 1) and not capabilities.is_token_count(True)
