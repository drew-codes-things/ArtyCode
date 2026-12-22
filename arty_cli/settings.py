import fnmatch
import hashlib
import json
import os
import re
import secrets
import sys
import time
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from urllib.parse import urlparse

from arty_cli import own_files
from arty_cli.origins import LOOPBACK_HOSTS, is_same_address
from arty_cli.remote_model import (TEXT_TOOL_FORMAT, THINKING_CHOICES, TOOL_FORMAT_CHOICES, ModelOverride,
                                   merged_profile)

APP_FOLDER = "arty-cli"
AUTO_CACHES_FOLDER = "auto-caches"
REVIEW_FOLDER = "review"
PROJECT_KEY_CHARS = 16
PROJECT_NAME_CHARS = 40
UNSAFE_NAME_CHARACTERS = re.compile(r"[^A-Za-z0-9._-]")
WHOLE_NUMBER = re.compile(r"[0-9]{1,18}")
CONFIG_NAME = "config.json"
DEFAULT_MODEL = "arty/bonsai2.5-27b-ptq1:latest"
RETIRED_DEFAULT_MODELS = ("arty/qwen2.5-coder:14b",)
RETIRED_MODEL_PATH = "arty/hf.co/"
PRIVATE_FILE_MODE = 0o600
OPTIONAL_SETTINGS = ("context_tokens", "max_command_seconds", "search_with", "finish_check", "auto_revert", "notify",
                     "outside_url", "outside_key", "outside_protocol", "remote_servers", "model_overrides", "update_notice", "skipped_update",
                     "plan_model", "build_model")
PROJECT_SETTINGS = Path(".arty") / "settings.json"
GLOB_CHARACTERS = "*?["
NOT_STORED = ("project_model_overrides", "key_addresses", "secret_addresses")
MOST_TEMPERATURE = 2
SWITCHED_ON = ("on", "true", "yes", "1")
SWITCHED_OFF = ("off", "false", "no", "0")
LEGACY_SERVER_NAME = "outside"
OUTSIDE_FIELDS = ("outside_url", "outside_key", "outside_protocol")
SERVER_NAME = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
TEMPORARY_NAME_BYTES = 8
REPLACE_ATTEMPTS = 20
REPLACE_PAUSE_SECONDS = 0.05
ENVIRONMENT_NAMES = {
    "base_url": "ARTY_URL",
    "remote_url": "ARTY_REMOTE_URL",
    "api_key": "ARTY_API_KEY",
    "access_client_id": "ARTY_ACCESS_CLIENT_ID",
    "access_client_secret": "ARTY_ACCESS_CLIENT_SECRET",
    "outside_url": "ARTY_OUTSIDE_URL",
    "outside_key": "ARTY_OUTSIDE_KEY",
    "outside_protocol": "ARTY_OUTSIDE_PROTOCOL",
    "model": "ARTY_CLI_MODEL",
    "context_tokens": "ARTY_CLI_CONTEXT_TOKENS",
    "max_command_seconds": "ARTY_CLI_MAX_COMMAND_SECONDS",
    "search_with": "ARTY_CLI_SEARCH_WITH",
    "finish_check": "ARTY_CLI_FINISH_CHECK",
    "auto_revert": "ARTY_CLI_AUTO_REVERT",
    "notify": "ARTY_CLI_NOTIFY",
    "plan_model": "ARTY_CLI_PLAN_MODEL",
    "build_model": "ARTY_CLI_BUILD_MODEL",
    "update_notice": "ARTY_CLI_UPDATE_NOTICE",
}


class SettingsError(Exception):
    pass


def is_on_this_computer(url: str) -> bool:
    return (urlparse(url).hostname or "") in LOOPBACK_HOSTS


@dataclass(frozen=True)
class RemoteServer:
    name: str
    url: str
    key: str = field(repr=False)
    protocol: str = ""

    def is_valid(self) -> bool:
        return bool(SERVER_NAME.match(self.name) and self.url and (self.key or is_on_this_computer(self.url)))


@dataclass(frozen=True)
class Settings:
    base_url: str = ""
    remote_url: str = ""
    api_key: str = ""
    access_client_id: str = ""
    access_client_secret: str = ""
    outside_url: str = ""
    outside_key: str = ""
    outside_protocol: str = ""
    remote_servers: tuple[RemoteServer, ...] = ()
    model_overrides: tuple[ModelOverride, ...] = ()
    project_model_overrides: tuple[ModelOverride, ...] = ()
    model: str = DEFAULT_MODEL
    context_tokens: str = ""
    max_command_seconds: str = ""
    search_with: str = ""
    finish_check: str = ""
    auto_revert: str = ""
    notify: str = ""
    plan_model: str = ""
    build_model: str = ""
    update_notice: str = ""
    skipped_update: str = ""
    key_addresses: tuple[str, ...] | None = None
    secret_addresses: tuple[str, ...] | None = None

    def is_ready(self) -> bool:
        return self.has_arty() or self.has_outside()

    def has_arty(self) -> bool:
        return bool(self.api_key and (self.base_url or self.remote_url))

    def has_outside(self) -> bool:
        return bool(self.servers())

    def has_legacy_server(self) -> bool:
        return bool(self.outside_url and (self.outside_key or is_on_this_computer(self.outside_url)))

    def servers(self) -> tuple[RemoteServer, ...]:
        named = {server.name for server in self.remote_servers}
        if not self.has_legacy_server() or LEGACY_SERVER_NAME in named:
            return self.remote_servers
        legacy = RemoteServer(LEGACY_SERVER_NAME, self.outside_url, self.outside_key, self.outside_protocol)
        return self.remote_servers + (legacy,)

    def override_for(self, model: str) -> ModelOverride | None:
        entries = [*profiles_matching(self.project_model_overrides, model), *profiles_matching(self.model_overrides, model)]
        return merged_profile(model, entries) if entries else None

    def code_mode_for(self, model: str) -> bool | None:
        stated = [entry.code_mode for entry in profiles_matching(self.model_overrides, model)
                  if entry.code_mode is not None]
        return stated[0] if stated else None

    def context_comes_from_project(self, model: str) -> bool:
        return any(entry.context_tokens for entry in profiles_matching(self.project_model_overrides, model))

    def uses_only_the_legacy_server(self) -> bool:
        return not self.remote_servers and self.has_legacy_server()

    def is_legacy(self, server: RemoteServer) -> bool:
        named = any(each.name == server.name for each in self.remote_servers)
        return server.name == LEGACY_SERVER_NAME and (not named or server.url == self.outside_url)

    def with_server(self, server: RemoteServer) -> "Settings":
        if any(each.name == server.name for each in self.remote_servers):
            return replace(self, remote_servers=tuple(server if each.name == server.name else each
                                                      for each in self.remote_servers))
        return replace(self, outside_protocol=server.protocol)


def positive_number(settings: Settings, name: str) -> int | None:
    given = str(getattr(settings, name) or "").strip()
    if not given:
        return None
    if not WHOLE_NUMBER.fullmatch(given) or int(given) <= 0:
        raise SettingsError(f"{name} should be a whole number above 0 (set it in {CONFIG_NAME} or "
                            f"{ENVIRONMENT_NAMES[name]}), not {given!r}.")
    return int(given)


def is_on(settings: Settings, name: str) -> bool:
    given = str(getattr(settings, name) or "").strip().lower()
    if not given or given in SWITCHED_ON:
        return True
    if given in SWITCHED_OFF:
        return False
    raise SettingsError(f"{name} should be on or off (set it in {CONFIG_NAME} or {ENVIRONMENT_NAMES[name]}), "
                        f"not {given!r}.")


def config_dir(environ=os.environ, platform=sys.platform) -> Path:
    if platform == "win32":
        return Path(environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_FOLDER
    return Path(environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP_FOLDER


def state_dir(environ=os.environ, platform=sys.platform) -> Path:
    if platform == "win32":
        return Path(environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_FOLDER
    return Path(environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / APP_FOLDER


def auto_caches_dir(environ=os.environ) -> Path:
    return state_dir(environ) / AUTO_CACHES_FOLDER


def project_folder_name(root: Path) -> str:
    real = os.path.realpath(root)
    key = hashlib.sha256(real.encode("utf-8")).hexdigest()[:PROJECT_KEY_CHARS]
    name = UNSAFE_NAME_CHARACTERS.sub("_", Path(real).name)[:PROJECT_NAME_CHARS]
    return f"{name}-{key}"


def auto_cache_dir(root: Path, environ=os.environ) -> Path:
    return auto_caches_dir(environ) / project_folder_name(root)


def review_dir(root: Path, environ=os.environ) -> Path:
    return state_dir(environ) / REVIEW_FOLDER / project_folder_name(root)


def runtime_dir(environ=os.environ) -> Path:
    return Path(environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def config_path(environ=os.environ) -> Path:
    return config_dir(environ) / CONFIG_NAME


def is_glob(name: str) -> bool:
    return any(character in name for character in GLOB_CHARACTERS)


def profiles_matching(profiles: tuple[ModelOverride, ...], model: str) -> list[ModelOverride]:
    exact = [profile for profile in profiles if profile.model == model]
    patterns = [profile for profile in profiles if profile.model != model and is_glob(profile.model)
                and fnmatch.fnmatchcase(model, profile.model)]
    return exact + patterns


def stored_object(path: Path, root: Path | None = None) -> dict:
    try:
        if not own_files.is_there(path):
            return {}
        stored = json.loads(own_files.settings_text(path, root))
    except (OSError, ValueError) as error:
        raise SettingsError(f"Can't read the settings in {path}: {error}") from None
    if not isinstance(stored, dict):
        raise SettingsError(f"The settings in {path} should be a JSON object.")
    return stored


def read_file(path: Path) -> dict:
    stored = stored_object(path)
    known = {field.name for field in fields(Settings)} - set(NOT_STORED)
    return {name: stored_value(name, value, path) for name, value in stored.items()
            if name in known and value is not None}


def stored_value(name: str, value, path: Path):
    if name == "remote_servers":
        return stored_servers_in(value, path)
    return stored_overrides_in(value, path) if name == "model_overrides" else str(value)


def temperature_or_none(value, path: Path) -> float | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MOST_TEMPERATURE:
        raise SettingsError(f"temperature in model_overrides in {path} should be a number from 0 to "
                            f"{MOST_TEMPERATURE}, not {value!r}.")
    return float(value)


def switch_or_none(value, name: str, path: Path) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise SettingsError(f"{name} in model_overrides in {path} should be true or false, not {value!r}.")
    return value


def count_or_none(value, name: str, path: Path) -> int | None:
    if value in (None, ""):
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise SettingsError(f"{name} in model_overrides in {path} should be a whole number above 0, not {value!r}.")
    return value


def stored_overrides_in(value, path: Path) -> tuple[ModelOverride, ...]:
    if not isinstance(value, list):
        raise SettingsError(f"model_overrides in {path} should be a list.")
    found = []
    for entry in value:
        if not isinstance(entry, dict) or not isinstance(entry.get("model"), str) or not entry["model"]:
            raise SettingsError(f"Each entry in model_overrides in {path} needs a model.")
        thinking = str(entry.get("thinking") or "")
        if thinking and thinking not in THINKING_CHOICES:
            raise SettingsError(f"thinking in model_overrides in {path} should be one of "
                                f"{', '.join(THINKING_CHOICES)}, not {thinking!r}.")
        tool_format = str(entry.get("tool_format") or "")
        if tool_format and tool_format not in TOOL_FORMAT_CHOICES:
            raise SettingsError(f"tool_format in model_overrides in {path} should be {' or '.join(TOOL_FORMAT_CHOICES)}"
                                f", not {tool_format!r}.")
        found.append(ModelOverride(entry["model"], count_or_none(entry.get("context_tokens"), "context_tokens", path),
                                   count_or_none(entry.get("output_tokens"), "output_tokens", path), thinking,
                                   tool_format, temperature_or_none(entry.get("temperature"), path),
                                   count_or_none(entry.get("thinking_tokens"), "thinking_tokens", path),
                                   switch_or_none(entry.get("code_mode"), "code_mode", path)))
    return tuple(found)


def stored_servers_in(value, path: Path) -> tuple[RemoteServer, ...]:
    if not isinstance(value, list):
        raise SettingsError(f"remote_servers in {path} should be a list of servers.")
    found = []
    for entry in value:
        known = {field.name for field in fields(RemoteServer)}
        if not isinstance(entry, dict) or not {"name", "url", "key"} <= set(entry):
            raise SettingsError(f"Each server in remote_servers in {path} needs a name, url and key.")
        server = RemoteServer(**{name: str(item) for name, item in entry.items() if name in known})
        if not server.is_valid():
            raise SettingsError(f"The server {server.name!r} in {path} has a bad name (use letters, digits, - and _), "
                                "or no url or key.")
        found.append(server)
    return tuple(found)


def is_retired_model(value: str) -> bool:
    return value in RETIRED_DEFAULT_MODELS or value.startswith(RETIRED_MODEL_PATH)


def without_retired_default(stored: dict) -> dict:
    return {name: value for name, value in stored.items() if not (name == "model" and is_retired_model(value))}


def model_was_chosen(path: Path | None = None, environ=os.environ) -> bool:
    saved = without_retired_default(read_file(path or config_path(environ)))
    return bool(environ.get(ENVIRONMENT_NAMES["model"]) or saved.get("model"))


def key_not_sent_elsewhere() -> SettingsError:
    return SettingsError(f"{ENVIRONMENT_NAMES['outside_url']} names another address than the saved server "
                         f"{LEGACY_SERVER_NAME!r}, and the saved key is not sent there. Set "
                         f"{ENVIRONMENT_NAMES['outside_key']} too, or unset {ENVIRONMENT_NAMES['outside_url']}.")


def without_key_for_another_address(saved: Settings, given: dict) -> Settings:
    if not saved.outside_key or is_same_address(given.get("outside_url", saved.outside_url), saved.outside_url):
        return saved
    is_named = any(server.name == LEGACY_SERVER_NAME for server in saved.remote_servers)
    if not is_named and "outside_key" not in given and not is_on_this_computer(given["outside_url"]):
        raise key_not_sent_elsewhere()
    return replace(saved, outside_key="", outside_protocol="")


def with_environment_server(loaded: Settings, given: dict) -> Settings:
    saved = next((server for server in loaded.remote_servers if server.name == LEGACY_SERVER_NAME), None)
    if saved is None or not any(name in given for name in OUTSIDE_FIELDS):
        return loaded
    url = given.get("outside_url", saved.url)
    kept = saved if is_same_address(url, saved.url) else RemoteServer(LEGACY_SERVER_NAME, url, "")
    server = replace(kept, url=url, key=given.get("outside_key", kept.key),
                     protocol=given.get("outside_protocol", kept.protocol))
    if not server.is_valid():
        raise key_not_sent_elsewhere()
    return loaded.with_server(server)


def addresses_among(*urls: str) -> tuple[str, ...]:
    return tuple(url for url in urls if url)


def with_places_for_saved_secrets(loaded: Settings, saved: Settings, given: dict) -> Settings:
    key_places = addresses_among(saved.base_url, saved.remote_url)
    secret_places = addresses_among(saved.remote_url)
    return replace(loaded, key_addresses=None if "api_key" in given else key_places,
                   secret_addresses=None if "access_client_secret" in given else secret_places)


def load(path: Path | None = None, environ=os.environ) -> Settings:
    loaded = Settings(**without_retired_default(read_file(path or config_path(environ))))
    overrides = {name: environ[variable] for name, variable in ENVIRONMENT_NAMES.items() if environ.get(variable)}
    kept = without_key_for_another_address(loaded, overrides)
    placed = with_places_for_saved_secrets(replace(kept, **overrides), loaded, overrides)
    return with_environment_server(placed, overrides)


def with_project_profiles(config: Settings, root: Path, trusted: bool) -> Settings:
    path = Path(root) / PROJECT_SETTINGS
    if not trusted or own_files.is_locked(path) or not path.exists():
        return config
    return replace(config, project_model_overrides=stored_overrides_in(
        stored_object(path, root).get("model_overrides", []), path))


def replaced(source: Path, target: Path, platform: str = sys.platform) -> None:
    for attempt in range(1, REPLACE_ATTEMPTS + 1):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if platform != "win32" or attempt == REPLACE_ATTEMPTS:
                raise
            time.sleep(REPLACE_PAUSE_SECONDS)


def write_private_json(target: Path, data, indent: int | None = None) -> None:
    temporary = target.parent / f".{target.name}.{secrets.token_hex(TEMPORARY_NAME_BYTES)}.tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE_MODE)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), PRIVATE_FILE_MODE)
            json.dump(data, handle, indent=indent)
            handle.flush()
            os.fsync(handle.fileno())
        replaced(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def linked_target(path: Path) -> Path:
    return Path(os.path.realpath(path))


def save(settings: Settings, path: Path | None = None) -> Path:
    asked = path or config_path()
    target = linked_target(asked)
    target.parent.mkdir(parents=True, exist_ok=True)
    kept = {name: value for name, value in asdict(settings).items()
            if name not in NOT_STORED and (value or name not in OPTIONAL_SETTINGS)}
    write_private_json(target, kept, indent=2)
    return asked


def stored_settings(path: Path | None = None) -> Settings:
    return Settings(**read_file(path or config_path()))


def stored_servers(path: Path | None = None) -> tuple[RemoteServer, ...]:
    return stored_settings(path).servers()


def remember_servers(servers: tuple[RemoteServer, ...], path: Path | None = None, **changes) -> Path:
    return remember(path, remote_servers=servers, outside_url="", outside_key="", outside_protocol="", **changes)


def remember(path: Path | None = None, **changes) -> Path:
    target = path or config_path()
    stored = replace(Settings(**read_file(target)), **changes)
    return save(stored, target)


def remember_text_tool_format(model: str, path: Path | None = None) -> Path:
    target = path or config_path()
    stored = Settings(**read_file(target)).model_overrides
    current = next((override for override in stored if override.model == model), ModelOverride(model))
    others = tuple(override for override in stored if override.model != model)
    return remember(target, model_overrides=others + (replace(current, tool_format=TEXT_TOOL_FORMAT),))


def remember_only(path: Path, **changes) -> Path:
    unknown = set(changes) - {field.name for field in fields(Settings)}
    if unknown:
        raise TypeError(f"unknown settings: {', '.join(sorted(unknown))}")
    target = linked_target(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_private_json(target, {**read_file(target), **changes}, indent=2)
    return path


def is_saved_unchecked(entry, server: RemoteServer) -> bool:
    return (isinstance(entry, dict) and str(entry.get("name")) == server.name and str(entry.get("url")) == server.url
            and str(entry.get("key")) == server.key and not entry.get("protocol"))


def is_saved_legacy_unchecked(stored: dict, server: RemoteServer) -> bool:
    named = [entry for entry in stored.get("remote_servers") or [] if isinstance(entry, dict)
             and str(entry.get("name")) == LEGACY_SERVER_NAME]
    return (server.name == LEGACY_SERVER_NAME and not named and str(stored.get("outside_url")) == server.url
            and str(stored.get("outside_key")) == server.key and not stored.get("outside_protocol"))


def remember_protocol(server: RemoteServer, path: Path | None = None) -> bool:
    target = linked_target(path or config_path())
    stored = stored_object(target)
    entries = stored.get("remote_servers")
    entries = entries if isinstance(entries, list) else []
    matching = [entry for entry in entries if is_saved_unchecked(entry, server)]
    if matching:
        matching[0]["protocol"] = server.protocol
    elif is_saved_legacy_unchecked(stored, server):
        stored["outside_protocol"] = server.protocol
    else:
        return False
    write_private_json(target, stored, indent=2)
    return True
