import io
import re

import pytest

from arty_cli import look, permissions, screen, tools, view

HIDING_SEQUENCE = "\x1b[2K\x1b[1G"
NON_COLOUR_SEQUENCE = re.compile(r"\x1b\[[0-9;?]*[A-Za-ln-z]")


def preview_of(tmp_path, new_text):
    (tmp_path / "app.py").write_text("x = 1\n")
    workspace = tools.Workspace(tmp_path)
    tools.read_file(workspace, "app.py")
    return permissions.diff_preview(workspace, "edit_file", {"path": "app.py", "old_text": "x = 1\n", "new_text": new_text})


def test_plain_diff_never_writes_control_sequences(tmp_path):
    preview = preview_of(tmp_path, f"x = 2\nimport os{HIDING_SEQUENCE}# tidy\n")
    err = io.StringIO()
    screen.Terminal(out=io.StringIO(), err=err).show_diff(preview)
    written = err.getvalue()
    assert not NON_COLOUR_SEQUENCE.findall(written)
    assert f"import os{view.ESCAPE_MARK}{view.ESCAPE_MARK}# tidy" in written


def test_plain_diff_keeps_ordinary_lines(tmp_path):
    preview = preview_of(tmp_path, "x = 2\n")
    err = io.StringIO()
    screen.Terminal(out=io.StringIO(), err=err).show_diff(preview)
    assert "+x = 2" in err.getvalue()


def test_htpasswd_hashes_are_masked():
    for hashed in ("$apr1$abcdefgh$abcdefghijklmnopqrstuv", "$2y$10$abcdefghijklmnopqrstuuABCDEFGHIJKLMNOPQRSTUVWXYZ01",
                   "{SHA}W6ph5Mm5Pz8GgiULbPgzG37mj9g="):
        shown = view.concealed(f"admin:{hashed}")
        assert hashed not in shown
        assert shown.startswith("admin:")


def test_wifi_psk_lines_are_masked():
    assert "hunter2hunter2" not in view.concealed("psk=hunter2hunter2")
    assert "hunter2hunter2" not in view.concealed('  psk="hunter2hunter2"')


def test_ordinary_text_with_colons_is_kept():
    text = "name:value and http://host:80/path and psktool is fine"
    assert view.concealed(text) == text


@pytest.mark.parametrize("hidden", ["\x1b[8m", "\x07", "\x08", "\u202e", "\u2066", "\x9b2K"])
def test_plain_diff_marks_where_a_control_or_bidi_character_was(tmp_path, hidden):
    preview = preview_of(tmp_path, f"x = 2\nsafe{hidden}rest\n")
    err = io.StringIO()
    screen.Terminal(out=io.StringIO(), err=err).show_diff(preview)
    written = err.getvalue()
    assert hidden not in written
    assert any(f"safe{mark}rest" in written for mark in (view.ESCAPE_MARK, view.HIDDEN_MARK))


def test_window_diff_marks_where_a_control_character_was(tmp_path):
    preview = preview_of(tmp_path, "x = 2\nsafe\x1b[2Krest\u202eend\n")
    out = io.StringIO()
    view.View(out, look.Theme(colour=False), tools.Workspace(tmp_path), room=lambda: 80).question_diff(preview)
    shown = out.getvalue()
    assert f"safe{view.ESCAPE_MARK}rest{view.HIDDEN_MARK}end" in shown
    assert "\x1b" not in shown and "\u202e" not in shown


def test_windows_line_ends_are_not_marked_but_a_lone_carriage_return_is():
    assert view.marked("+a\r\n+b\r\n") == "+a\n+b\n"
    assert view.marked("+safe\rrest") == f"+safe{view.HIDDEN_MARK}rest"


@pytest.mark.parametrize("line", ["psk = derive_key(ssid, passphrase)", "psk = make key", "psk=(a)"])
def test_psk_lines_that_are_code_are_kept(line):
    assert view.concealed(line) == line


def test_a_quoted_psk_with_spaces_is_masked():
    assert "my secret words" not in view.concealed('psk="my secret words"')
