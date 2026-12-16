import json
import os
import stat
import sys
from pathlib import Path

import pytest

from arty_cli import settings


def test_a_fresh_install_uses_the_default_model_and_is_not_ready(tmp_path):
    loaded = settings.load(tmp_path / "missing.json", environ={})
    assert loaded.model == settings.DEFAULT_MODEL
    assert not loaded.is_ready()


def test_the_environment_overrides_the_config_file(tmp_path):
    path = tmp_path / "config.json"
    settings.save(settings.Settings(base_url="http://brain.lan:8081/v1", api_key="from-file"), path)
    loaded = settings.load(path, environ={"ARTY_API_KEY": "from-env", "ARTY_CLI_MODEL": "arty/other"})
    assert (loaded.base_url, loaded.api_key, loaded.model) == ("http://brain.lan:8081/v1", "from-env", "arty/other")
    assert loaded.is_ready()


def test_a_remote_address_alone_is_enough(tmp_path):
    loaded = settings.load(tmp_path / "none.json", environ={"ARTY_REMOTE_URL": "https://arty.example/v1", "ARTY_API_KEY": "k"})
    assert loaded.is_ready()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_the_saved_config_is_private(tmp_path):
    path = settings.save(settings.Settings(api_key="secret"), tmp_path / "deep" / "config.json")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_windows_keeps_the_config_in_appdata():
    folder = settings.config_dir(environ={"APPDATA": r"C:\Users\me\AppData\Roaming"}, platform="win32")
    assert str(folder).endswith("arty-cli")
    assert "Roaming" in str(folder)


def test_linux_follows_xdg_config_home():
    folder = settings.config_dir(environ={"XDG_CONFIG_HOME": "/tmp/cfg"}, platform="linux")
    assert folder == Path("/tmp/cfg") / "arty-cli"


def test_a_broken_config_file_says_where_it_is(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json")
    with pytest.raises(settings.SettingsError, match=str(path).replace("\\", "\\\\")):
        settings.load(path, environ={})


ARTY_ONLY_FIELDS = {"base_url", "remote_url", "api_key", "access_client_id", "access_client_secret", "model"}


def test_unknown_keys_in_a_saved_config_are_ignored_and_dropped_on_the_next_save(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"base_url": "http://brain.lan:8081/v1", "api_key": "k", "provider": "other",
                                "other_api_key": "old-a", "other_model": "big-model", "web_search": "on"}))
    loaded = settings.load(path, environ={"ARTY_CLI_PROVIDER": "other", "OTHER_API_KEY": "env-a"})
    assert loaded.is_ready()
    assert all(secret not in repr(loaded) for secret in ("old-a", "env-a"))
    settings.remember(path, model="arty/qwen3:14b")
    assert set(json.loads(path.read_text())) == ARTY_ONLY_FIELDS


def test_a_saved_old_default_moves_to_the_new_default_but_a_chosen_model_stays(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"base_url": "http://brain.lan:8081/v1", "model": "arty/qwen2.5-coder:14b"}))
    assert settings.load(path, environ={}).model == settings.DEFAULT_MODEL
    assert settings.load(path, environ={"ARTY_CLI_MODEL": "arty/qwen2.5-coder:14b"}).model == "arty/qwen2.5-coder:14b"
    path.write_text(json.dumps({"base_url": "http://brain.lan:8081/v1", "model": "arty/qwen2.5:72b"}))
    assert settings.load(path, environ={}).model == "arty/qwen2.5:72b"


def disk_fills_up(data, handle, **options):
    handle.write('{"half')
    raise OSError(28, "No space left on device")


def test_a_save_that_fails_part_way_leaves_the_old_config_whole(tmp_path, monkeypatch):
    path = settings.save(settings.Settings(api_key="kept"), tmp_path / "config.json")
    monkeypatch.setattr(settings.json, "dump", disk_fills_up)
    with pytest.raises(OSError):
        settings.save(settings.Settings(api_key="new"), path)
    monkeypatch.undo()
    assert settings.load(path, environ={}).api_key == "kept"
    assert [found.name for found in tmp_path.iterdir()] == ["config.json"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_saving_over_an_open_config_makes_it_private(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}")
    path.chmod(0o644)
    settings.save(settings.Settings(api_key="secret"), path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_limits_can_come_from_the_environment_as_whole_numbers(tmp_path):
    loaded = settings.load(tmp_path / "none.json", environ={"ARTY_CLI_CONTEXT_TOKENS": "32768",
                                                             "ARTY_CLI_MAX_COMMAND_SECONDS": "3600"})
    assert settings.positive_number(loaded, "context_tokens") == 32768
    assert settings.positive_number(loaded, "max_command_seconds") == 3600
    assert settings.positive_number(settings.Settings(), "context_tokens") is None


@pytest.mark.parametrize("given", ["lots", "0", "-5", "1.5"])
def test_a_limit_that_is_not_a_whole_number_says_where_to_fix_it(given):
    with pytest.raises(settings.SettingsError, match="ARTY_CLI_MAX_COMMAND_SECONDS"):
        settings.positive_number(settings.Settings(max_command_seconds=given), "max_command_seconds")


def test_a_saved_config_keeps_set_limits_and_leaves_unset_ones_out(tmp_path):
    path = tmp_path / "config.json"
    settings.save(settings.Settings(api_key="k", context_tokens="24576"), path)
    saved = json.loads(path.read_text())
    assert saved["context_tokens"] == "24576" and "max_command_seconds" not in saved


@pytest.mark.parametrize("given, wanted", [("", True), ("on", True), ("OFF", False), ("false", False), ("0", False),
                                           ("yes", True)])
def test_the_finish_check_is_on_unless_switched_off(given, wanted):
    assert settings.is_on(settings.Settings(finish_check=given), "finish_check") is wanted


def test_the_finish_check_can_be_switched_off_from_the_environment(tmp_path):
    loaded = settings.load(tmp_path / "none.json", {"ARTY_CLI_FINISH_CHECK": "off"})
    assert settings.is_on(loaded, "finish_check") is False


def test_the_update_notice_is_on_unless_switched_off_in_the_file_or_the_environment(tmp_path):
    assert settings.is_on(settings.load(tmp_path / "none.json", {}), "update_notice") is True
    assert settings.is_on(settings.load(tmp_path / "none.json", {"ARTY_CLI_UPDATE_NOTICE": "off"}), "update_notice") is False
    saved = tmp_path / "config.json"
    saved.write_text('{"update_notice": "off", "skipped_update": "9.0.0"}')
    loaded = settings.load(saved, {})
    assert settings.is_on(loaded, "update_notice") is False and loaded.skipped_update == "9.0.0"


def test_a_finish_check_setting_that_is_not_on_or_off_says_where_to_fix_it():
    with pytest.raises(settings.SettingsError, match="ARTY_CLI_FINISH_CHECK"):
        settings.is_on(settings.Settings(finish_check="sometimes"), "finish_check")


def flaky_replace(monkeypatch, failures: int) -> list:
    attempts = []
    real_replace = os.replace

    def replace(source, target):
        attempts.append(target)
        if len(attempts) <= failures:
            raise PermissionError(13, "The process cannot access the file because it is being used", str(target))
        real_replace(source, target)

    monkeypatch.setattr(settings.os, "replace", replace)
    monkeypatch.setattr(settings.time, "sleep", lambda seconds: None)
    return attempts


def test_on_windows_a_file_held_open_for_a_moment_is_replaced_once_it_is_free(tmp_path, monkeypatch):
    source, target = tmp_path / "new.json", tmp_path / "saved.json"
    source.write_text("new")
    target.write_text("old")
    attempts = flaky_replace(monkeypatch, 2)
    settings.replaced(source, target, platform="win32")
    assert len(attempts) == 3 and target.read_text() == "new" and not source.exists()


def test_on_windows_a_file_that_stays_locked_still_fails_in_the_end(tmp_path, monkeypatch):
    source, target = tmp_path / "new.json", tmp_path / "saved.json"
    source.write_text("new")
    attempts = flaky_replace(monkeypatch, settings.REPLACE_ATTEMPTS)
    with pytest.raises(PermissionError):
        settings.replaced(source, target, platform="win32")
    assert len(attempts) == settings.REPLACE_ATTEMPTS


def test_elsewhere_a_refused_replace_is_not_tried_again(tmp_path, monkeypatch):
    source, target = tmp_path / "new.json", tmp_path / "saved.json"
    source.write_text("new")
    attempts = flaky_replace(monkeypatch, 1)
    with pytest.raises(PermissionError):
        settings.replaced(source, target, platform="linux")
    assert len(attempts) == 1


def test_writing_private_json_goes_through_the_retrying_replace(tmp_path, monkeypatch):
    attempts = flaky_replace(monkeypatch, 1)
    retrying = settings.replaced
    monkeypatch.setattr(settings, "replaced", lambda source, target: retrying(source, target, platform="win32"))
    target = tmp_path / "saved.json"
    settings.write_private_json(target, {"a": 1})
    assert json.loads(target.read_text()) == {"a": 1} and len(attempts) == 2


def test_the_default_model_is_the_big_main_and_the_old_default_stays_a_choice(tmp_path):
    assert settings.DEFAULT_MODEL == "arty/bonsai2.5-27b-ptq1:latest"
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"model": "arty/qwen3:14b"}))
    assert settings.model_was_chosen(path, environ={})
    assert settings.load(path, environ={}).model == "arty/qwen3:14b"


def test_a_saved_model_named_by_its_download_path_falls_back_to_the_default(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"base_url": "http://brain.lan:8081/v1", "model": "arty/hf.co/owner/old-main:q4"}))
    assert settings.load(path, environ={}).model == settings.DEFAULT_MODEL
    assert not settings.model_was_chosen(path, environ={})
    path.write_text(json.dumps({"model": "arty/qwen3.8-27b-q2:latest"}))
    assert settings.load(path, environ={}).model == "arty/qwen3.8-27b-q2:latest"


@pytest.mark.parametrize("given", ["²", "１６", "٣٢٧٦٨", "9" * 5000])
def test_a_number_setting_in_other_digits_or_far_too_long_is_explained_not_a_crash(given):
    with pytest.raises(settings.SettingsError):
        settings.positive_number(settings.Settings(context_tokens=given), "context_tokens")
