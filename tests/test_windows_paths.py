from urllib.parse import urlparse

import pytest

from arty_cli import acp_server, admin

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
