import contextlib
import os

import pytest

from arty_cli import cli, settings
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
