import hashlib
import json
import os
import re
import secrets
import sys
import time
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

APP_FOLDER = "arty-cli"
AUTO_CACHES_FOLDER = "auto-caches"
PROJECT_KEY_CHARS = 16
PROJECT_NAME_CHARS = 40
UNSAFE_NAME_CHARACTERS = re.compile(r"[^A-Za-z0-9._-]")
WHOLE_NUMBER = re.compile(r"[0-9]{1,18}")
CONFIG_NAME = "config.json"
DEFAULT_MODEL = "arty/bonsai2.5-27b-ptq1:latest"
RETIRED_DEFAULT_MODELS = ("arty/qwen2.5-coder:14b",)
RETIRED_MODEL_PATH = "arty/hf.co/"
PRIVATE_FILE_MODE = 0o600
OPTIONAL_SETTINGS = ("context_tokens", "max_command_seconds", "search_with", "finish_check", "notify", "outside_url",
                     "outside_key", "update_notice", "skipped_update")
SWITCHED_ON = ("on", "true", "yes", "1")
SWITCHED_OFF = ("off", "false", "no", "0")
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
    "model": "ARTY_CLI_MODEL",
    "context_tokens": "ARTY_CLI_CONTEXT_TOKENS",
    "max_command_seconds": "ARTY_CLI_MAX_COMMAND_SECONDS",
    "search_with": "ARTY_CLI_SEARCH_WITH",
    "finish_check": "ARTY_CLI_FINISH_CHECK",
    "notify": "ARTY_CLI_NOTIFY",
    "update_notice": "ARTY_CLI_UPDATE_NOTICE",
}


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    base_url: str = ""
    remote_url: str = ""
    api_key: str = ""
    access_client_id: str = ""
    access_client_secret: str = ""
    outside_url: str = ""
    outside_key: str = ""
    model: str = DEFAULT_MODEL
    context_tokens: str = ""
    max_command_seconds: str = ""
    search_with: str = ""
    finish_check: str = ""
    notify: str = ""
    update_notice: str = ""
    skipped_update: str = ""

    def is_ready(self) -> bool:
        return self.has_arty() or self.has_outside()

    def has_arty(self) -> bool:
        return bool(self.api_key and (self.base_url or self.remote_url))

    def has_outside(self) -> bool:
        return bool(self.outside_url and self.outside_key)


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


def auto_cache_dir(root: Path, environ=os.environ) -> Path:
    real = os.path.realpath(root)
    key = hashlib.sha256(real.encode("utf-8")).hexdigest()[:PROJECT_KEY_CHARS]
    name = UNSAFE_NAME_CHARACTERS.sub("_", Path(real).name)[:PROJECT_NAME_CHARS]
    return auto_caches_dir(environ) / f"{name}-{key}"


def runtime_dir(environ=os.environ) -> Path:
    return Path(environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def config_path(environ=os.environ) -> Path:
    return config_dir(environ) / CONFIG_NAME


def read_file(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SettingsError(f"Can't read the settings in {path}: {error}") from None
    if not isinstance(stored, dict):
        raise SettingsError(f"The settings in {path} should be a JSON object.")
    known = {field.name for field in fields(Settings)}
    return {name: str(value) for name, value in stored.items() if name in known and value is not None}


def is_retired_model(value: str) -> bool:
    return value in RETIRED_DEFAULT_MODELS or value.startswith(RETIRED_MODEL_PATH)


def without_retired_default(stored: dict) -> dict:
    return {name: value for name, value in stored.items() if not (name == "model" and is_retired_model(value))}


def model_was_chosen(path: Path | None = None, environ=os.environ) -> bool:
    saved = without_retired_default(read_file(path or config_path(environ)))
    return bool(environ.get(ENVIRONMENT_NAMES["model"]) or saved.get("model"))


def load(path: Path | None = None, environ=os.environ) -> Settings:
    loaded = Settings(**without_retired_default(read_file(path or config_path(environ))))
    overrides = {name: environ[variable] for name, variable in ENVIRONMENT_NAMES.items() if environ.get(variable)}
    return replace(loaded, **overrides)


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


def save(settings: Settings, path: Path | None = None) -> Path:
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    kept = {name: value for name, value in asdict(settings).items() if value or name not in OPTIONAL_SETTINGS}
    write_private_json(target, kept, indent=2)
    return target


def remember(path: Path | None = None, **changes) -> Path:
    target = path or config_path()
    stored = replace(Settings(**read_file(target)), **changes)
    return save(stored, target)


def remember_only(path: Path, **changes) -> Path:
    unknown = set(changes) - {field.name for field in fields(Settings)}
    if unknown:
        raise TypeError(f"unknown settings: {', '.join(sorted(unknown))}")
    path.parent.mkdir(parents=True, exist_ok=True)
    write_private_json(path, {**read_file(path), **changes}, indent=2)
    return path
