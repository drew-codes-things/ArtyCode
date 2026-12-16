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


def stream_of_chunks(*chunks):
    return [f"data: {json.dumps(chunk)}" for chunk in chunks] + ["data: [DONE]"]


def tool_chunk(*calls):
    return {"choices": [{"delta": {"tool_calls": list(calls)}}]}


ODD_STREAMS = {
    "choices is text": [{"choices": "x"}],
    "choices is an object": [{"choices": {"a": 1}}],
    "choice is null": [{"choices": [None]}],
    "choice is a number": [{"choices": [1]}],
    "index is a list": [tool_chunk({"index": [0], "function": {"name": "a"}})],
    "index is true": [tool_chunk({"index": True, "function": {"name": "a"}})],
    "function is text then more": [tool_chunk({"index": 0, "function": "x"}),
                                   tool_chunk({"index": 0, "function": {"arguments": "{}"}})],
    "name is a number": [tool_chunk({"index": 0, "function": {"name": 5}})],
    "arguments as an object then text": [tool_chunk({"index": 0, "function": {"name": "a", "arguments": {"x": 1}}}),
                                         tool_chunk({"index": 0, "function": {"arguments": "{}"}})],
    "mixed number and text indexes": [tool_chunk({"index": "0", "function": {"name": "a"}}),
                                      tool_chunk({"index": 1, "function": {"name": "b"}})],
}


@pytest.mark.parametrize("label", ODD_STREAMS)
def test_odd_streams_give_a_readable_error(label):
    with pytest.raises(brain.BrainError, match="unreadable"):
        brain.read_reply(iter(stream_of_chunks(*ODD_STREAMS[label])), lambda text: None)


def test_a_tool_call_in_pieces_still_reads():
    lines = stream_of_chunks(tool_chunk({"index": 0, "id": "c1", "function": {"name": "x", "arguments": '{"a"'}}),
                             tool_chunk({"index": 0, "function": {"arguments": ": 1}"}}),
                             tool_chunk({"index": 1, "function": {"name": "y", "arguments": None}}),
                             {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    reply = brain.read_reply(iter(lines), lambda text: None)
    assert [call["function"]["name"] for call in reply["tool_calls"]] == ["x", "y"]
    assert reply["tool_calls"][0]["function"]["arguments"] == '{"a": 1}'


def test_a_whole_tool_call_with_object_arguments_still_reads():
    lines = stream_of_chunks(tool_chunk({"index": 0, "function": {"name": "x", "arguments": {"a": 1}}}))
    reply = brain.read_reply(iter(lines), lambda text: None)
    assert reply["tool_calls"][0]["function"]["arguments"] == {"a": 1}


def test_tool_calls_without_an_index_still_read():
    lines = stream_of_chunks(tool_chunk({"function": {"name": "x", "arguments": "{}"}}),
                             tool_chunk({"function": {"name": "y", "arguments": "{}"}}))
    reply = brain.read_reply(iter(lines), lambda text: None)
    assert [call["function"]["name"] for call in reply["tool_calls"]] == ["x", "y"]


def test_a_call_streamed_with_a_null_index_is_joined_back_together():
    lines = stream_of_chunks(tool_chunk({"index": None, "id": "c1", "function": {"name": "x", "arguments": '{"a"'}}),
                             tool_chunk({"index": None, "function": {"arguments": ": 1}"}}))
    reply = brain.read_reply(iter(lines), lambda text: None)
    assert len(reply["tool_calls"]) == 1
    assert reply["tool_calls"][0]["function"] == {"name": "x", "arguments": '{"a": 1}'}


def test_calls_with_a_null_index_and_their_own_ids_stay_apart():
    lines = stream_of_chunks(tool_chunk({"index": None, "id": "c1", "function": {"name": "x", "arguments": "{}"}}),
                             tool_chunk({"index": None, "id": "c2", "function": {"name": "y", "arguments": "{}"}}))
    reply = brain.read_reply(iter(lines), lambda text: None)
    assert [(call["id"], call["function"]["name"]) for call in reply["tool_calls"]] == [("c1", "x"), ("c2", "y")]
