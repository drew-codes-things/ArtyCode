import os
import subprocess
import sys

import pytest

from arty_cli import link_safety, private_windows, serve

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="makes the key file with a Windows access list")
EVERYONE = "*S-1-1-0"
KEY = "made-up-key-0123456789abcdefghijklmnopqrstuvwxyz"


def test_the_api_key_is_not_read_through_a_link_without_the_flag(monkeypatch, tmp_path):
    monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
    real, link = tmp_path / "real.key", tmp_path / "serve.key"
    assert serve.made_key(real) if sys.platform == "win32" else real.write_text(KEY)
    real.chmod(0o600)
    link.symlink_to(real)
    with pytest.raises(serve.ServeError, match="is a link or not a plain file"):
        serve.read_key(link)


@on_windows
def test_the_api_key_is_private_even_in_a_folder_everyone_may_read(tmp_path):
    subprocess.run(["icacls", str(tmp_path), "/grant", f"{EVERYONE}:(OI)(CI)R"], check=True, capture_output=True)
    assert serve.made_key(tmp_path / "serve.key")
    assert len(serve.read_key(tmp_path / "serve.key")) >= serve.MIN_KEY_CHARS


@on_windows
def test_an_api_key_others_can_read_is_refused(tmp_path):
    place = tmp_path / "serve.key"
    assert serve.made_key(place)
    subprocess.run(["icacls", str(place), "/grant", f"{EVERYONE}:R"], check=True, capture_output=True)
    with pytest.raises(serve.ServeError, match="icacls"):
        serve.read_key(place)


@on_windows
def test_a_new_api_key_is_not_made_through_a_link_that_leads_nowhere(tmp_path):
    (tmp_path / "serve.key").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(FileExistsError):
        private_windows.created(tmp_path / "serve.key")
    assert not (tmp_path / "elsewhere").exists() and link_safety.is_link(tmp_path / "serve.key")


@pytest.mark.parametrize("entry, expected", [
    ((0, 0, 0x1F01FF, "me"), False), ((0, 0, 0x120089, "S-1-1-0"), True), ((1, 0, 0x120089, "S-1-1-0"), False),
    ((0, 8, 0x120089, "S-1-1-0"), False), ((0, 0, 0, "S-1-1-0"), False), ((9, 0, 0x120089, ""), True)])
def test_which_access_entries_let_others_in(entry, expected):
    assert private_windows.lets_others_in(entry, {"me"}) is expected
