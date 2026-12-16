import threading
import time

import pytest

from arty_cli import line_matcher, tools

NESTED_REPEATS = "(x+x+)+y"


@pytest.fixture
def workspace(tmp_path):
    return tools.Workspace(tmp_path)


def test_a_backtracking_pattern_is_stopped_with_a_clear_error(tmp_path, workspace, monkeypatch):
    (tmp_path / "slow.txt").write_text("x" * 60 + "\n")
    monkeypatch.setattr(tools, "SEARCH_SECONDS", 1)
    started = time.monotonic()
    result = tools.run("search", {"pattern": NESTED_REPEATS}, workspace)
    assert time.monotonic() - started < 5
    assert result.startswith("Error: the search stopped after 1 s")
    assert "simpler pattern" in result


def test_the_stopped_matcher_does_not_linger(tmp_path, workspace, monkeypatch):
    (tmp_path / "slow.txt").write_text("x" * 60 + "\n")
    monkeypatch.setattr(tools, "SEARCH_SECONDS", 1)
    started = []
    real = tools.start_matcher
    monkeypatch.setattr(tools, "start_matcher", lambda *arguments: started.append(real(*arguments)) or started[-1])
    tools.run("search", {"pattern": NESTED_REPEATS}, workspace)
    assert started[0].poll() is not None


def test_stopping_with_the_stop_key_ends_the_matcher(tmp_path, workspace, monkeypatch):
    (tmp_path / "slow.txt").write_text("x" * 60 + "\n")
    started = []
    real = tools.start_matcher
    monkeypatch.setattr(tools, "start_matcher", lambda *arguments: started.append(real(*arguments)) or started[-1])
    import _thread
    threading.Timer(0.5, _thread.interrupt_main).start()
    with pytest.raises(KeyboardInterrupt):
        tools.run("search", {"pattern": NESTED_REPEATS}, workspace)
    assert started[0].poll() is not None


def test_ordinary_searches_still_find_lines_in_several_files(tmp_path, workspace):
    (tmp_path / "a.txt").write_text("one\ntwo\n")
    (tmp_path / "b.txt").write_text("two\n")
    assert tools.run("search", {"pattern": "two"}, workspace) == "a.txt:2:two\nb.txt:1:two"


def test_a_very_long_line_is_matched_only_up_to_a_cap_and_shown_shorter(tmp_path, workspace):
    (tmp_path / "long.txt").write_text("a" * (line_matcher.MATCHED_LINE_CHARS + 10) + "needle\n")
    assert tools.run("search", {"pattern": "needle"}, workspace).startswith("No matches")
    (tmp_path / "long.txt").write_text("needle" + "a" * 9000 + "\n")
    shown = tools.run("search", {"pattern": "needle"}, workspace)
    assert len(shown) < 2100


@pytest.mark.parametrize("glob", [5, ["*.py"], {"a": 1}])
def test_a_wrongly_typed_glob_is_a_tool_error(tmp_path, workspace, glob):
    (tmp_path / "a.py").write_text("x\n")
    result = tools.run("search", {"pattern": "x", "glob": glob}, workspace)
    assert result.startswith("Error")
    assert "glob" in result


def test_a_wrongly_typed_glob_straight_to_search_is_a_tool_error(workspace):
    with pytest.raises(tools.ToolError):
        tools.search(workspace, "x", glob=["*.py"])
