import ntpath
import subprocess
import sys
from types import SimpleNamespace

import pytest

from arty_cli import safe_git

HOME_ON_C = "file:C:/Users/me/.gitconfig"


@pytest.fixture
def windows_paths(monkeypatch):
    monkeypatch.setattr(safe_git, "os", SimpleNamespace(path=ntpath, name="nt"))


@pytest.mark.parametrize("origin, planted", [
    (HOME_ON_C, False),
    ("file:C:/Program Files/Git/etc/gitconfig", False),
    ("file:D:/code/shop/.git/config", True),
    ("file:d:/CODE/Shop/evil.cfg", True),
    ("file:\\\\?\\D:\\code\\shop\\evil.cfg", True),
    ("file:D:/code/shop-notes/config", False),
    ("command line:", False),
])
def test_settings_on_another_drive_are_compared_without_failing(windows_paths, origin, planted):
    assert safe_git.origin_is_planted(origin, ["D:\\code\\shop"], {}) is planted


@pytest.mark.parametrize("folder", ["D:\\", "\\\\pc\\share\\", "\\\\?\\D:\\"])
def test_a_project_that_is_a_whole_drive_or_share_holds_what_is_in_it(windows_paths, folder):
    inside = "\\\\PC\\share\\evil.cfg" if "pc" in folder else "d:\\evil.cfg"
    assert safe_git.is_under(inside, folder) and not safe_git.is_under("C:\\evil.cfg", folder)


@pytest.mark.skipif(sys.platform != "win32", reason="git's output is UTF-8 whatever the Windows code page")
def test_git_text_is_read_as_utf8(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, capture_output=True)
    (tmp_path / "\u65e5\u00fc.txt").write_text("x")
    listed = safe_git.run(["git"], ["ls-files", "-z", "--others"], cwd=str(tmp_path), capture_output=True, text=True)
    assert listed.stdout == "\u65e5\u00fc.txt\0"
