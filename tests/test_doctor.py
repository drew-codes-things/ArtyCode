import io
import os
import sys
import urllib.error
from dataclasses import replace
from pathlib import Path

import pytest

from arty_cli import brain, doctor, settings

KEY = "arty_dev_s3cr3t-key-value"
ACCESS_SECRET = "access-s3cr3t-value"
HOME = "http://192.0.2.13:8081/v1"
AWAY = "https://arty.example/v1"
MODELS = [("arty/qwen3:14b", "the main model"), ("arty/coder:7b", "for code")]


class FakeClient:
    reachable = HOME
    marks_coding = True
    desktop_page = "results from the desktop"
    brain_search = "results from the brain"
    listing_fails = False
    window = 24_576
    down_servers = ()

    def __init__(self, config, config_file=None):
        self.settings = config

    def pick_route(self):
        if not FakeClient.reachable:
            raise brain.BrainError(f"Can't reach Arty's brain (tried {HOME}). Is the server on, and is this computer online?")
        return brain.Route(FakeClient.reachable, {})

    def available_models(self):
        if FakeClient.listing_fails:
            raise brain.BrainError("Arty's brain couldn't list its models: 500")
        return list(MODELS)

    def with_protocol(self, server):
        return server

    def server_models(self, server):
        if server.name in FakeClient.down_servers:
            raise brain.BrainError(f"{server.name} at {server.url} didn't answer")
        return [(f"outside/{server.name}/{name}", "tag") for name in ("alpha", "beta")]

    def model_entries(self, path):
        return [{"id": name, "coding": name.endswith("coder:7b")} if FakeClient.marks_coding else {"id": name}
                for name, _ in MODELS]

    def desktop_search(self, query):
        return FakeClient.desktop_page

    def context_origin(self):
        return "" if self.settings.has_arty() else "server"

    def context_tokens(self):
        return FakeClient.window

    def brain_tool(self, name, arguments):
        if FakeClient.brain_search is None:
            raise brain.ToolMissing("This Arty brain has no web search.")
        return FakeClient.brain_search


class Answered:
    def __enter__(self):
        return self

    def __exit__(self, *problem):
        return False

    def read(self):
        return b"{}"


def accepts(request, timeout=None):
    return Answered()


def refuses(request, timeout=None):
    raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))


@pytest.fixture
def world(tmp_path, monkeypatch):
    FakeClient.reachable, FakeClient.marks_coding, FakeClient.listing_fails = HOME, True, False
    FakeClient.desktop_page, FakeClient.brain_search = "results from the desktop", "results from the brain"
    FakeClient.window = 24_576
    FakeClient.down_servers = ()
    config = tmp_path / "config" / "arty-cli" / "config.json"
    settings.save(settings.Settings(base_url=HOME, remote_url=AWAY, api_key=KEY, access_client_secret=ACCESS_SECRET,
                                    access_client_id="access-id"), config)
    return doctor.World(environ={"XDG_CONFIG_HOME": str(tmp_path / "config"), "APPDATA": str(tmp_path / "config")},
                        platform=sys.platform, make_client=FakeClient, open_url=accepts,
                        which=lambda name: f"/usr/bin/{name}", find_browser=lambda: "/usr/bin/chromium",
                        sandbox_problem=lambda root: "", terminal_size=lambda: os.terminal_size((120, 40)),
                        is_terminal=lambda: True)


def report(world):
    out = io.StringIO()
    code = doctor.main([], out=out, world=world)
    return code, out.getvalue()


def line_about(shown: str, word: str) -> str:
    return next(line for line in shown.splitlines() if word in line and (word == "Settings" or "Settings" not in line))


def test_a_healthy_setup_gets_a_tick_on_every_line_and_exit_code_0(world):
    code, shown = report(world)
    lines = [line for line in shown.splitlines() if line.strip()]
    assert code == 0
    assert all(line.startswith(doctor.TICK) for line in lines[:-1]), shown
    assert len(lines) == 12
    assert "24576" in line_about(shown, "Context window")
    assert "private" in line_about(shown, "Settings")
    assert HOME in line_about(shown, "answered") and "home" in line_about(shown, "answered")
    assert "accepted" in line_about(shown, "key")
    assert "2 models" in shown and settings.DEFAULT_MODEL in shown
    assert "arty/coder:7b" in line_about(shown, "oding")
    assert "desktop" in line_about(shown, "search")
    assert "/usr/bin/chromium" in shown and "120x40" in shown and "colour on" in shown
    assert lines[-1] == doctor.ALL_GOOD


def test_no_secret_is_ever_printed(world):
    FakeClient.reachable = AWAY
    _, shown = report(world)
    assert KEY not in shown and ACCESS_SECRET not in shown and "s3cr3t" not in shown
    assert "from anywhere" in line_about(shown, "answered")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_a_settings_file_others_can_read_is_a_cross_with_the_fix(world):
    path = settings.config_path(world.environ)
    path.chmod(0o644)
    code, shown = report(world)
    assert code == 1
    assert line_about(shown, "Settings").startswith(doctor.CROSS)
    assert "chmod 600" in shown and "644" in shown


def test_without_a_brain_it_reports_and_does_not_crash(world):
    FakeClient.reachable = ""
    code, shown = report(world)
    assert code == 1
    assert line_about(shown, "Can't reach").startswith(doctor.CROSS)
    assert line_about(shown, "key").startswith(doctor.CROSS) and "not checked" in line_about(shown, "key")
    assert line_about(shown, "git").startswith(doctor.TICK)
    assert "needs" in shown.splitlines()[-1]


def test_not_logged_in_says_so_and_still_checks_this_computer(world):
    settings.config_path(world.environ).unlink()
    code, shown = report(world)
    assert code == 1
    assert "arty login" in shown
    assert "/usr/bin/chromium" in shown


def test_a_refused_key_is_a_cross_and_the_models_are_not_asked_for(world):
    world = replace(world, open_url=refuses)
    code, shown = report(world)
    assert code == 1
    assert line_about(shown, "key").startswith(doctor.CROSS) and "arty login" in line_about(shown, "key")
    assert "not checked" in line_about(shown, "odels")


def test_optional_things_missing_are_crosses_that_do_not_fail_the_run(world):
    FakeClient.marks_coding, FakeClient.desktop_page, FakeClient.brain_search = False, None, None
    world = replace(world, which=lambda name: None, find_browser=lambda: None,
                    sandbox_problem=lambda root: "bubblewrap (bwrap) isn't installed", is_terminal=lambda: False)
    code, shown = report(world)
    assert code == 0
    for word in ("oding", "search", "bubblewrap", "rowser", "git"):
        assert line_about(shown, word).startswith(doctor.CROSS), word
        assert doctor.OPTIONAL in line_about(shown, word)
    assert "colour off" in shown
    assert shown.splitlines()[-1] == doctor.ALL_GOOD


def test_search_through_the_brain_is_named_when_the_desktop_does_not_answer(world):
    FakeClient.desktop_page = None
    _, shown = report(world)
    assert "the brain" in line_about(shown, "search") and line_about(shown, "search").startswith(doctor.TICK)


def test_a_model_list_that_cannot_be_read_is_a_required_cross(world):
    FakeClient.listing_fails = True
    code, shown = report(world)
    assert code == 1 and line_about(shown, "odels").startswith(doctor.CROSS)


def test_settings_from_environment_variables_count_without_a_file(world):
    settings.config_path(world.environ).unlink()
    world = replace(world, environ={**world.environ, "ARTY_URL": HOME, "ARTY_API_KEY": KEY})
    code, shown = report(world)
    assert code == 0 and "environment" in line_about(shown, "Settings")
    assert KEY not in shown


def test_doctor_takes_no_arguments(world):
    out = io.StringIO()
    assert doctor.main(["--fix"], out=out, world=world) == 2
    assert "arty doctor" in out.getvalue()


def test_the_default_world_uses_the_real_computer():
    made = doctor.World()
    assert made.make_client is brain.Brain and made.platform and callable(made.which)
    assert isinstance(settings.config_path(made.environ), Path)


def test_a_context_window_below_16k_is_warned_about_without_failing_the_check(world):
    FakeClient.window = 12_288
    code, shown = report(world)
    line = line_about(shown, "Context window")
    assert code == 0 and line.startswith(doctor.CROSS) and "12288" in line and doctor.OPTIONAL in line


def test_a_brain_that_does_not_report_its_window_is_said_so(world):
    FakeClient.window = None
    _code, shown = report(world)
    assert "doesn't report" in line_about(shown, "Context window")


def test_a_notice_from_the_client_is_shown_as_an_optional_line(world, monkeypatch):
    monkeypatch.setattr(FakeClient, "notices", ["Found that this is the Messages API server, but couldn't save that"],
                        raising=False)
    code, shown = report(world)
    assert code == 0
    assert f"{doctor.CROSS} Found that this is the Messages API server, but couldn't save that {doctor.OPTIONAL}" in shown


def outside_only(world, *names, address="127.0.0.1:9"):
    path = settings.config_path(world.environ)
    servers = tuple(settings.RemoteServer(name, f"http://{address}/{name}/v1", "key-for-" + name, "openai") for name in names)
    settings.save(settings.Settings(remote_servers=servers, model=f"outside/{names[0]}/alpha"), path)
    return world


def test_an_outside_server_alone_passes_without_any_arty_brain(world):
    code, shown = report(outside_only(world, "mine"))
    assert code == 0, shown
    assert "Arty's brain" not in shown and "No brain" not in shown
    assert line_about(shown, "mine").startswith(f"{doctor.TICK} Server mine answered")
    assert "mine" in shown and "2 models" in shown and "key-for-mine" not in shown
    assert shown.splitlines()[-1] == doctor.ALL_GOOD


def test_each_outside_server_gets_a_line_and_a_down_one_fails_the_run(world):
    FakeClient.down_servers = ("second",)
    code, shown = report(outside_only(world, "first", "second"))
    assert code == 1
    assert line_about(shown, "first").startswith(doctor.TICK)
    assert line_about(shown, "second").startswith(doctor.CROSS) and "didn't answer" in line_about(shown, "second")


def test_an_outside_window_that_is_not_reported_names_the_server_not_the_brain(world):
    FakeClient.window = None
    _code, shown = report(outside_only(world, "mine"))
    assert "the server doesn't report" in line_about(shown, "Context window")
    assert "brain" not in line_about(shown, "Context window")


def test_a_small_outside_window_hint_names_the_server(world):
    FakeClient.window = 8_192
    _code, shown = report(outside_only(world, "mine"))
    assert "on the server" in line_about(shown, "Context window") and "brain" not in line_about(shown, "Context window")


def test_a_client_notice_is_shown_for_an_outside_server_too(world, monkeypatch):
    monkeypatch.setattr(FakeClient, "notices", ["Found the kind of server, but couldn't save that"], raising=False)
    _code, shown = report(outside_only(world, "mine"))
    assert f"{doctor.CROSS} Found the kind of server, but couldn't save that {doctor.OPTIONAL}" in shown


def test_a_password_in_a_server_address_is_never_printed(world):
    _code, shown = report(outside_only(world, "mine", address="someone:secretpw@127.0.0.1:9"))
    assert "secretpw" not in shown and "someone" not in shown
    assert "127.0.0.1:9" in line_about(shown, "mine")
