import json

import pytest

from arty_cli import brain, sessions

ODD_SESSIONS = {
    "messages hold a string": {"messages": ["hello"]},
    "messages hold null": {"messages": [None]},
    "content is a number": {"messages": [{"role": "user", "content": 5}]},
    "content part text is null": {"messages": [{"role": "user", "content": [{"text": None}]}]},
    "content parts hold strings": {"messages": [{"role": "user", "content": ["a", "b"]}]},
    "checkpoints is a number": {"messages": [], "checkpoints": 5},
    "checkpoints is a dict": {"messages": [], "checkpoints": {"a": 1}},
}


@pytest.mark.parametrize("label", ODD_SESSIONS)
def test_odd_saved_sessions_load_without_raising(tmp_path, label):
    store = sessions.Store(tmp_path / "sessions")
    project = tmp_path / "proj"
    project.mkdir()
    folder = store.folder(project)
    folder.mkdir(parents=True)
    (folder / "20260101-000000-000000.json").write_text(json.dumps(ODD_SESSIONS[label]))
    assert [saved.first_request for saved in store.listed(project)] == [""]


def test_a_valid_session_still_loads(tmp_path):
    store = sessions.Store(tmp_path / "sessions")
    project = tmp_path / "proj"
    project.mkdir()
    folder = store.folder(project)
    folder.mkdir(parents=True)
    messages = [None, {"role": "user", "content": [{"type": "text", "text": "fix the bug"}]}]
    (folder / "20260101-000000-000000.json").write_text(json.dumps({"messages": messages}))
    assert store.listed(project)[0].first_request == "fix the bug"


def stream_of(delta):
    return [f"data: {json.dumps({'choices': [{'delta': delta}]})}", "data: [DONE]"]


@pytest.mark.parametrize("delta", ["x", {"content": 5}, {"tool_calls": "x"}, {"tool_calls": ["x"]}, {"content": ["a"]}])
def test_malformed_stream_chunks_give_a_readable_error(delta):
    with pytest.raises(brain.BrainError, match="unreadable"):
        brain.read_reply(iter(stream_of(delta)), lambda text: None)


def test_a_valid_stream_still_reads():
    lines = stream_of({"content": "hi"}) + []
    reply = brain.read_reply(iter(lines), lambda text: None)
    assert reply["content"] == "hi"


def test_a_valid_tool_call_chunk_still_reads():
    delta = {"tool_calls": [{"index": 0, "function": {"name": "x", "arguments": "{}"}}]}
    reply = brain.read_reply(iter(stream_of(delta)), lambda text: None)
    assert reply["tool_calls"][0]["function"]["name"] == "x"
