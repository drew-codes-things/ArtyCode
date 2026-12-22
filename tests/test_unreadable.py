import contextlib
import os
from types import SimpleNamespace

import pytest

from arty_cli import cli, memory, own_files, settings
from tests.test_cli import FakeBrain, ready

pytestmark = pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                                reason="needs files this account cannot open")
NO_ACCESS, LIST_ONLY = 0, 0o444


@contextlib.contextmanager
def locked(path, bits=NO_ACCESS):
    before = path.stat().st_mode
    path.chmod(bits)
    try:
        yield path
    finally:
        path.chmod(before)


def made(path, text="x\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def started(capsys):
    code = cli.main(["-p", "hello"])
    return code, capsys.readouterr().err


@pytest.mark.parametrize("target, bits", [("secret.py", NO_ACCESS), ("sub", LIST_ONLY)])
def test_an_unreadable_source_does_not_stop_the_start(ready, capsys, target, bits):
    made(ready / "sub" / "inner.py")
    made(ready / "secret.py")
    with locked(ready / target, bits):
        assert started(capsys)[0] == 0


def test_a_note_that_links_into_a_locked_folder_does_not_stop_the_start(ready, capsys):
    made(ready / "private" / "rules.md")
    (ready / "ARTY.md").symlink_to(ready / "private" / "rules.md")
    with locked(ready / "private"):
        code, shown = started(capsys)
    assert code == 0 and "ARTY.md" in shown


def test_a_personal_note_file_that_cannot_be_read_does_not_stop_the_start(ready, capsys):
    with locked(made(settings.config_dir() / "ARTY.md")):
        assert started(capsys)[0] == 0


def test_adding_a_note_to_an_unreadable_file_is_refused_in_words(tmp_path):
    with locked(made(tmp_path / "ARTY.md")), pytest.raises(own_files.Refused, match="can't be read"):
        memory.add_note(SimpleNamespace(root=tmp_path), "remember this")
