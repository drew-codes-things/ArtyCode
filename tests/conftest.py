import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def keys_from_typed_lines():
    waiting = []

    def next_key() -> str:
        if not waiting:
            waiting.extend(input() + "\r")
        return waiting.pop(0)

    return next_key


@pytest.fixture(autouse=True)
def private_caches_stay_in_a_temp_folder(monkeypatch, tmp_path_factory):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))


@pytest.fixture(autouse=True)
def settings_stay_in_a_temp_folder(monkeypatch, tmp_path_factory):
    folder = str(tmp_path_factory.mktemp("config"))
    monkeypatch.setenv("XDG_CONFIG_HOME", folder)
    monkeypatch.setenv("APPDATA", folder)


@pytest.fixture(autouse=True)
def no_scan_of_this_computers_ports(monkeypatch):
    from arty_cli import local_servers
    monkeypatch.setattr(local_servers, "scan", lambda *arguments, **options: [])


@pytest.fixture(autouse=True)
def console_keys_come_from_typed_lines(monkeypatch):
    from arty_cli import prompt_line
    monkeypatch.setattr(prompt_line, "console_keys", keys_from_typed_lines)


class PretendTime:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def retries_wait_in_pretend_time(monkeypatch):
    from arty_cli import retry
    pretend = PretendTime()
    monkeypatch.setattr(retry, "clock", pretend.clock, raising=False)
    monkeypatch.setattr(retry, "sleep", pretend.sleep)
    return pretend


def no_network_in_tests(*_arguments, **_options):
    raise OSError("tests never check GitHub for a newer version")


@pytest.fixture(autouse=True)
def update_checks_stay_offline(monkeypatch):
    from arty_cli import update
    monkeypatch.setenv("ARTY_CLI_UPDATE_NOTICE", "off")
    monkeypatch.setattr(update, "read_release", no_network_in_tests)


@pytest.fixture(scope="session", autouse=True)
def interrupts_reach_python_when_started_in_the_background():
    import signal
    if signal.getsignal(signal.SIGINT) != signal.SIG_IGN:
        yield
        return
    signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, signal.SIG_IGN)


PATHLIB_CHECKS = ("exists", "is_dir", "is_file", "is_symlink", "is_socket", "is_fifo", "is_block_device",
                  "is_char_device", "is_mount")


def answering_no_when_refused(check):
    def checked(self, *arguments, **options):
        try:
            return check(self, *arguments, **options)
        except OSError:
            return False

    return checked


@pytest.fixture(params=["pathlib_as_installed", "pathlib_from_3_14"])
def pathlib_checks(request, monkeypatch):
    if request.param == "pathlib_from_3_14":
        for name in PATHLIB_CHECKS:
            monkeypatch.setattr(Path, name, answering_no_when_refused(getattr(Path, name)))
    return request.param
