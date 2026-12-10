import glob
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from arty_cli import admin, sandbox_windows, settings, switches, tools

SWITCH = "sandbox"
NETWORK_SWITCH = "sandboxNetwork"
OFF, ON, REQUIRED = "off", "on", "required"
STRENGTH = {OFF: 0, ON: 1, REQUIRED: 2}
PROBE_SECONDS = 10
LINUX_SHELL = "/bin/bash"
SECRET_FOLDERS = admin.SECRET_HOME_FOLDERS
SECRET_FILES = admin.SECRET_HOME_FILES
SECRET_PATTERNS = admin.SECRET_HOME_PATTERNS
GIT_FOLDER = admin.GIT_FOLDER
PROTECTED_GIT_PARTS = ("config", "config.worktree", "hooks", "info")
ARTY_FOLDER = ".arty"
CONFIG_FOLDER = ".config"
LINUX_ISOLATION = ["--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent", "--new-session"]
SESSION_VARIABLES = ("SSH_AUTH_SOCK", "SSH_AGENT_PID", "DBUS_SESSION_BUS_ADDRESS", "GPG_AGENT_INFO")
SECRET_NAME = re.compile(r"(^|_)(KEYS?|TOKENS?|SECRETS?|PASSWORD|PASSWD|PASSPHRASE|CREDENTIALS?|AUTH|COOKIE)(_|$)"
                         r"|(KEY|TOKEN|SECRET|PASSWORD)$")
BUS_PATH_PREFIX = "unix:path="
FALLBACK_NOTE = ("The sandbox is switched on but can't run here ({reason}), so commands run without the sandbox, "
                 "behind the usual approvals.")
REFUSED_NOTE = ("The sandbox is set to required but can't run here ({reason}), so commands are refused. "
                "Set \"sandbox\": true to fall back, or fix the reason.")
STATUS_OFF = "off: commands run on your computer behind the usual approvals"
STATUS_ON = "on: commands run in a sandbox, only the project folder is writable, {network}"
STATUS_REQUIRED = "required: commands only run in the sandbox, only the project folder is writable, {network}"
STATUS_FELL_BACK = "on, but fell back: {reason}, so commands run without the sandbox"
STATUS_REFUSING = "required, but can't run here: {reason}, so commands are refused"
AUTO_SANDBOXED = ("commands run in the auto sandbox: your home, temp and project folders are writable apart from "
                  "ArtyCode's own settings, the rest is read-only and admin rights can't be gained")
AUTO_UNSANDBOXED = "auto without the sandbox: elevation checks are best effort ({reason})"
AUTO_PLATFORM_PROBLEM = "there is no auto sandbox for {platform}"
BLOCKED_NOTE = ("it failed in the auto sandbox with a message that looks like a sandbox block, and the user did not run "
                "it outside the sandbox")
MAX_BLOCKED_LINE = 160
ENDED_WITH_COMMAND = ("auto sandbox: anything this command left running with & was stopped when it finished; start "
                      "servers and other long-running programs with background: true instead")
BLOCKED_SIGNS = ("Read-only file system", "no new privileges", "must be setuid root",
                 "Failed to connect to system scope bus", "Failed to connect to user scope bus",
                 "Error connecting to the udisks daemon", "Could not connect: No such file or directory",
                 "mkstemp: Permission denied", "Cannot connect to the Docker daemon", "Cannot connect to Podman")
EXIT_CODE_LINE = re.compile(r"\n\[exit code (-?\d+)\]$")
ADMIN_SOCKETS = ("/run/dbus/system_bus_socket", "/var/run/dbus/system_bus_socket", "/run/docker.sock",
                 "/var/run/docker.sock", "/run/podman", "/run/containerd", "/run/libvirt", "/var/run/libvirt",
                 "/run/incus", "/var/lib/incus/unix.socket", "/var/lib/lxd/unix.socket",
                 "/var/snap/lxd/common/lxd/unix.socket", "/run/snapd.socket", "/run/snapd-snap.socket",
                 "/run/systemd/private", "/run/systemd/io.systemd.Manager", "/run/polkit-1",
                 "/run/systemd/seats", "/run/systemd/sessions", "/run/systemd/users")
KEPT_RUNTIME_PARTS = ("gnupg",)
X11_SOCKETS = Path("/tmp/.X11-unix")
RUN_FOLDER = Path("/run")
RESOLVER_PLACES = ("/run/systemd/resolve", "/run/nscd")
RESOLVER_FILE = Path("/etc/resolv.conf")
AUTO_DEVICES = ("/dev/dri", "/dev/nvidia*", "/dev/kvm", "/dev/fuse", "/dev/bus/usb")
RECORDING_DEVICES = ("/dev/snd", "/dev/video*")
RECORDING_SWITCH = "autoSoundAndCamera"
AUTO_KEPT_VARIABLES = ("SSH_AUTH_SOCK", "SSH_AGENT_PID", "GPG_AGENT_INFO", "GPG_TTY", "GNUPGHOME", "GH_TOKEN",
                       "GITHUB_TOKEN")


@dataclass(frozen=True)
class Choice:
    mode: str
    network: bool


def mode_of(value) -> str:
    if value is True:
        return ON
    return REQUIRED if value == REQUIRED else OFF


def chosen(personal_folder: Path, project_root: Path, include_project: bool, asked: bool) -> Choice:
    personal_file = Path(personal_folder) / switches.SETTINGS_FILE
    modes = [mode_of(switches.value_in(personal_file, SWITCH)), ON if asked else OFF]
    if include_project:
        modes.append(mode_of(switches.value_in(Path(project_root) / switches.PROJECT_SETTINGS, SWITCH)))
    network = switches.value_in(personal_file, NETWORK_SWITCH) is True
    return Choice(max(modes, key=STRENGTH.get), network)


def status_of(workspace) -> str:
    found = getattr(workspace, "sandbox", None)
    return found.status() if found is not None else ""


def has_problem(workspace) -> bool:
    found = getattr(workspace, "sandbox", None)
    return bool(found is not None and found.problem)


def hidden_paths(home: Path, extra: tuple = ()) -> list[Path]:
    home = Path(home)
    patterned = sorted(path for pattern in SECRET_PATTERNS for path in home.glob(pattern))
    candidates = [home / name for name in SECRET_FOLDERS + SECRET_FILES] + patterned + [Path(path) for path in extra]
    return list(dict.fromkeys(path for path in candidates if path.exists()))


def is_secret_name(name: str) -> bool:
    return bool(SECRET_NAME.search(name.upper()))


def sandbox_environment(environ) -> dict:
    return {name: value for name, value in environ.items()
            if name not in SESSION_VARIABLES and not is_secret_name(name)}


def bus_paths(address: str) -> list[Path]:
    return [Path(part.split(",")[0][len(BUS_PATH_PREFIX):]) for part in address.split(";")
            if part.startswith(BUS_PATH_PREFIX)]


def session_paths(environ) -> list[Path]:
    runtime = Path(environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    agent = [Path(environ["SSH_AUTH_SOCK"])] if environ.get("SSH_AUTH_SOCK") else []
    candidates = [runtime, *agent, *bus_paths(environ.get("DBUS_SESSION_BUS_ADDRESS", ""))]
    found = [path for path in dict.fromkeys(candidates) if path.exists()]
    return [path for path in found if not any(path != other and path.is_relative_to(other) for other in found)]


def protected_places(root: Path) -> list[Path]:
    git = Path(root) / GIT_FOLDER
    candidates = [git] if git.is_file() else [git / part for part in PROTECTED_GIT_PARTS]
    candidates.append(Path(root) / ARTY_FOLDER)
    return [path for path in candidates if path.exists() and not path.is_symlink()]


def linux_arguments(bwrap: str, root: Path, command: str, network: bool, hidden: list[Path]) -> list[str]:
    arguments = [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    arguments += ["--bind", str(root), str(root)]
    for place in protected_places(root):
        arguments += ["--ro-bind", str(place), str(place)]
    for path in hidden:
        arguments += ["--tmpfs", str(path)] if Path(path).is_dir() else ["--ro-bind", "/dev/null", str(path)]
    arguments += LINUX_ISOLATION + ([] if network else ["--unshare-net"])
    return arguments + ["--chdir", str(root), LINUX_SHELL, "-c", command]


def unique_places(paths) -> list[Path]:
    found = [Path(os.path.realpath(path)) for path in paths if Path(path).exists()]
    return sorted(dict.fromkeys(found), key=lambda place: len(place.parts))


def auto_writable(root: Path, home: Path) -> list[Path]:
    project = [] if admin.is_system_place(Path(os.path.realpath(root))) else [root]
    return unique_places([home, *admin.temporary_folders(), *project])


def made(place: Path) -> bool:
    try:
        place.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return True


def own_settings_folders(root: Path, home: Path, environ) -> list[Path]:
    named = [settings.config_dir(os.environ), settings.config_dir(environ),
             Path(home) / CONFIG_FOLDER / settings.APP_FOLDER, Path(root) / ARTY_FOLDER]
    return unique_places([place for place in named if made(place)])


def holding_folder(place: Path, writable: list[Path]) -> Path | None:
    holders = [folder for folder in writable if place != folder and place.is_relative_to(folder)]
    return max(holders, key=lambda folder: len(folder.parts), default=None)


def pinned_folders(places: list[Path], writable: list[Path]) -> list[Path]:
    found = []
    for place in places:
        holder = holding_folder(place, writable)
        if holder is not None:
            found += [parent for parent in place.parents if parent != holder and parent.is_relative_to(holder)]
    return sorted(dict.fromkeys(found), key=lambda folder: len(folder.parts))


def auto_environment(environ) -> dict:
    return {name: value for name, value in environ.items() if name in AUTO_KEPT_VARIABLES or not is_secret_name(name)}


def records_sound_and_camera() -> bool:
    return switches.value_in(settings.config_dir() / switches.SETTINGS_FILE, RECORDING_SWITCH) is True


def auto_devices() -> list[str]:
    patterns = AUTO_DEVICES + (RECORDING_DEVICES if records_sound_and_camera() else ())
    return [found for pattern in patterns for found in sorted(glob.glob(pattern))]


def resolver_places() -> list[Path]:
    linked = Path(os.path.realpath(RESOLVER_FILE)).parent
    named = [linked] if linked.is_relative_to(RUN_FOLDER) else []
    return [place for place in unique_places([*RESOLVER_PLACES, *named]) if place.is_relative_to(RUN_FOLDER)]


def runtime_folder(environ) -> Path:
    return Path(environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def kept_runtime_parts(environ) -> list[Path]:
    runtime = runtime_folder(environ)
    agent = [Path(environ["SSH_AUTH_SOCK"])] if environ.get("SSH_AUTH_SOCK") else []
    kept = [*agent, *(runtime / part for part in KEPT_RUNTIME_PARTS)]
    return [path for path in kept if path.exists() and path.is_relative_to(runtime)]


def auto_hidden(environ) -> list[Path]:
    runtime = runtime_folder(environ)
    sockets = [path for path in (*ADMIN_SOCKETS, *bus_paths(environ.get("DBUS_SESSION_BUS_ADDRESS", "")))
               if not Path(path).is_relative_to(runtime)]
    return [place for place in unique_places([*sockets, X11_SOCKETS]) if not place.is_relative_to(RUN_FOLDER)]


def hiding(path: Path) -> list[str]:
    return ["--tmpfs", str(path)] if path.is_dir() else ["--ro-bind", "/dev/null", str(path)]


def auto_arguments(bwrap: str, root: Path, command: str, home: Path, environ) -> list[str]:
    arguments = [bwrap, "--ro-bind", "/", "/", "--dev", "/dev"]
    for device in auto_devices():
        arguments += ["--dev-bind-try", device, device]
    arguments += ["--proc", "/proc", "--tmpfs", str(RUN_FOLDER)]
    for place in resolver_places():
        arguments += ["--ro-bind", str(place), str(place)]
    writable = auto_writable(root, home)
    for place in writable:
        arguments += ["--bind", str(place), str(place)]
    runtime = runtime_folder(environ)
    if runtime.is_dir():
        arguments += ["--tmpfs", str(runtime)]
        for part in kept_runtime_parts(environ):
            arguments += ["--bind", str(part), str(part)]
    own = own_settings_folders(root, home, environ)
    for place in pinned_folders(own, writable):
        arguments += ["--bind", str(place), str(place)]
    for place in own:
        arguments += ["--ro-bind", str(place), str(place)]
    for path in auto_hidden(environ):
        arguments += hiding(path)
    return arguments + LINUX_ISOLATION + ["--chdir", str(root), LINUX_SHELL, "-c", command]


def auto_problem(root: Path, home: Path, environ=os.environ) -> str:
    if not sys.platform.startswith("linux"):
        return AUTO_PLATFORM_PROBLEM.format(platform=sys.platform)
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return "bubblewrap (bwrap) isn't installed"
    probe = auto_arguments(bwrap, root, "true", home, environ)
    try:
        finished = subprocess.run(probe, capture_output=True, text=True, timeout=PROBE_SECONDS, errors="replace")
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"bwrap didn't start: {error}"
    if finished.returncode != 0:
        return f"bwrap failed: {(finished.stderr.strip() or f'exit code {finished.returncode}')[:200]}"
    return ""


def blocked_line(result: str) -> str:
    ended = EXIT_CODE_LINE.search(result)
    if not ended or ended.group(1) == "0":
        return ""
    found = next((line for line in result.splitlines() if any(sign in line for sign in BLOCKED_SIGNS)), "")
    return found.strip()[:MAX_BLOCKED_LINE]



def auto_status_of(workspace) -> tuple[str, bool]:
    found = getattr(workspace, "sandbox", None)
    if found is None:
        return AUTO_UNSANDBOXED.format(reason="no sandbox was set up"), True
    return found.auto_status()


def linux_problem(root: Path) -> str:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return "bubblewrap (bwrap) isn't installed"
    probe = linux_arguments(bwrap, root, "true", network=False, hidden=[])
    try:
        finished = subprocess.run(probe, capture_output=True, text=True, timeout=PROBE_SECONDS, errors="replace")
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"bwrap didn't start: {error}"
    if finished.returncode != 0:
        return f"bwrap failed: {(finished.stderr.strip() or f'exit code {finished.returncode}')[:200]}"
    return ""


def linux_sandbox_works(root: Path = Path.home()) -> bool:
    return sys.platform.startswith("linux") and not linux_problem(root)


def windows_problem() -> str:
    return sandbox_windows.problem()


def windows_sandbox_works() -> bool:
    return sys.platform == "win32" and not windows_problem()


def platform_problem(root: Path) -> str:
    if sys.platform == "win32":
        return windows_problem()
    if sys.platform.startswith("linux"):
        return linux_problem(root)
    return f"there is no sandbox for {sys.platform} yet"


def auto_warning(workspace) -> str:
    said, troubled = auto_status_of(workspace)
    return said if troubled else ""


class Sandbox:
    def __init__(self, project_root, choice: Choice, home=None, secret_paths: tuple = ()):
        self.root = Path(project_root).resolve()
        self.choice = choice
        self.home = Path(home) if home else Path.home()
        self.secret_paths = tuple(secret_paths)
        self.reason = platform_problem(self.root) if choice.mode != OFF else ""
        if choice.mode != OFF and not self.reason and sys.platform == "win32":
            self.reason = sandbox_windows.prepared(self.root, self.home)
        self.active = choice.mode != OFF and not self.reason
        self.problem = self.note()
        self.auto_reason = None
        self.repository_search = None

    def repositories(self) -> admin.RepositorySearch:
        if self.repository_search is None:
            self.repository_search = admin.searched(self.root)
        return self.repository_search

    def auto_problem(self) -> str:
        if self.auto_reason is None:
            self.auto_reason = auto_problem(self.root, self.home, os.environ)
        return self.auto_reason

    def auto_status(self) -> tuple[str, bool]:
        if self.active:
            return self.status(), bool(self.problem)
        problem = self.auto_problem()
        if problem:
            return AUTO_UNSANDBOXED.format(reason=problem), True
        capped = self.repositories().note()
        return (f"{AUTO_SANDBOXED}; {capped}", True) if capped else (AUTO_SANDBOXED, False)

    def note(self) -> str:
        if self.choice.mode == OFF or self.active:
            return ""
        template = REFUSED_NOTE if self.choice.mode == REQUIRED else FALLBACK_NOTE
        return template.format(reason=self.reason)

    def status(self) -> str:
        network = "network allowed" if self.choice.network else "no network"
        if self.choice.mode == OFF:
            return STATUS_OFF
        if self.active and self.choice.mode == REQUIRED:
            return STATUS_REQUIRED.format(network=network)
        if self.active:
            return STATUS_ON.format(network=network)
        if self.choice.mode == REQUIRED:
            return STATUS_REFUSING.format(reason=self.reason)
        return STATUS_FELL_BACK.format(reason=self.reason)

    def describe(self) -> str:
        if not self.active:
            return ""
        network = "network allowed" if self.choice.network else "no network"
        return f"Commands run in a sandbox: the project folder is writable, the rest is read-only, {network}."

    def wrapped(self, command: str) -> list[str] | None:
        if not self.active:
            if self.choice.mode == REQUIRED:
                raise tools.ToolError(self.problem)
            return None
        hidden = hidden_paths(self.home, self.secret_paths + tuple(session_paths(os.environ)))
        return linux_arguments(shutil.which("bwrap"), self.root, command, self.choice.network, hidden)

    def start(self, command: str, confined: bool = False, **options):
        if sys.platform == "win32" and self.active:
            return sandbox_windows.start(self.root, command, self.choice.network)
        arguments = self.wrapped(command)
        if arguments is not None:
            return subprocess.Popen(arguments, start_new_session=True, env=sandbox_environment(os.environ), **options)
        if not confined or self.auto_problem():
            return None
        confining = auto_arguments(shutil.which("bwrap"), self.root, command, self.home, os.environ)
        return subprocess.Popen(confining, start_new_session=True, env=auto_environment(os.environ), **options)
