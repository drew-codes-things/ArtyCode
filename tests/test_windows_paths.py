import os
from urllib.parse import urlparse

import pytest

from arty_cli import acp_server, admin, tools

HOME = "C:\\Users\\me\\1st"


@pytest.mark.parametrize("uri, named", [
    ("file:///D:/code/my%20shop/a.py", "D:/code/my shop/a.py"),
    ("file:///d%3A/code/x%23y.py#L4", "d:/code/x#y.py"),
    ("file://localhost/D:/code/a.py", "D:/code/a.py"),
    ("file://pc/share/a.py", None),
    ("file://pc/D:/code/a.py", None),
    ("file:////pc/share/a.py", None),
    ("file:///%5C%5Cpc/share/a.py", None),
    ("file:///code/a.py", None),
])
def test_an_editor_link_on_windows_names_a_file_on_a_drive_of_this_computer(monkeypatch, uri, named):
    monkeypatch.setattr(acp_server.sys, "platform", "win32")
    assert acp_server.path_in_link(urlparse(uri)) == named


def test_an_editor_link_elsewhere_names_the_same_path_as_before(monkeypatch):
    monkeypatch.setattr(acp_server.sys, "platform", "linux")
    assert acp_server.path_in_link(urlparse("file:///code/my%20shop/a.py")) == "/code/my shop/a.py"


def test_an_editor_link_to_a_project_file_is_found(tmp_path):
    root = tmp_path.resolve()
    (root / "my file.py").write_text("x")
    assert acp_server.file_in_project((root / "my file.py").as_uri(), root) == "my file.py"


def test_a_home_folder_with_backslashes_replaces_the_tilde_as_it_is():
    assert admin.with_variables("source ~/x.sh", {"HOME": HOME}) == f"source {HOME}/x.sh"


@pytest.mark.parametrize("quote", ["'", "\u2018", "\u2019", "\u201a", "\u201b"])
def test_no_quote_in_a_folder_name_ends_the_name_early(quote, monkeypatch, tmp_path):
    monkeypatch.setattr(tools.sys, "platform", "win32")
    held = tools.HeldFolder(f"docs{quote}; calc; {quote}", tmp_path, os.stat(tmp_path))
    assert tools.in_folder("dir", held) == (f"Set-Location -LiteralPath 'docs{quote * 2}; calc; {quote * 2}' "
                                            "-ErrorAction Stop; dir")


@pytest.mark.skipif(not hasattr(os, "O_PATH") or not os.getuid(), reason="needs a folder this user may enter but not list")
def test_a_command_runs_in_a_folder_that_may_be_entered_but_not_listed(tmp_path):
    folder = tmp_path / "entered"
    folder.mkdir()
    folder.chmod(0o100)
    try:
        with tools.held_folder(tools.Workspace(tmp_path), "entered") as held:
            assert held.place == folder.resolve()
    finally:
        folder.chmod(0o700)
