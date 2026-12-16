import io
import re

from arty_cli import permissions, screen, tools, view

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
    assert "import os# tidy" in written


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
