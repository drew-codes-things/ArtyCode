import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from arty_cli import admin, own_files, sandbox_windows, secret_files, settings, switches, tools

SWITCH = "sandbox"
NETWORK_SWITCH = "sandboxNetwork"
OFF, ON, REQUIRED = "off", "on", "required"
STRENGTH = {OFF: 0, ON: 1, REQUIRED: 2}
PROBE_SECONDS = 10
LINUX_SHELL = "/bin/bash"
SECRET_FOLDERS = secret_files.SECRET_HOME_FOLDERS
SECRET_FILES = secret_files.SECRET_HOME_FILES
SECRET_PATTERNS = secret_files.SECRET_HOME_PATTERNS
GIT_FOLDER = admin.GIT_FOLDER
PROTECTED_GIT_PARTS = ("config", "config.worktree", "hooks", "info", "commondir", "gitdir", "objects/info/alternates")
ARTY_FOLDER = ".arty"
CONFIG_FOLDER = ".config"
LINUX_ISOLATION = ["--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent", "--new-session"]
SESSION_VARIABLES = ("SSH_AUTH_SOCK", "SSH_AGENT_PID", "DBUS_SESSION_BUS_ADDRESS", "GPG_AGENT_INFO")
SECRET_NAME = re.compile(r"(^|_)(KEYS?|TOKENS?|SECRETS?|PASSWORD|PASSWD|PASS|PASSPHRASE|CREDENTIALS?|AUTH|COOKIE|DSN"
                         r"|WEBHOOK)(_|$)|(KEY|TOKEN|SECRET|PASSWORD)$|(^|_)DATABASE_URL$")
BUS_PATH_PREFIX = "unix:path="
FALLBACK_NOTE = ("The sandbox is switched on but can't run here ({reason}), so commands run without the sandbox, "
                 "behind the usual approvals.")
REFUSED_NOTE = ("The sandbox is set to required but can't run here ({reason}), so commands are refused. "
                "Set \"sandbox\": true to fall back, or fix the reason.")
STATUS_OFF = "off: commands run on your computer behind the usual approvals"
GIT_SETTINGS_WARNING = ("it cannot stop a command from planting git settings that run programs the next time "
                        "you use git in this project, so use auto mode for repositories that matter")
STATUS_ON = "on: commands run in a sandbox, only the project folder is writable, {network}; " + GIT_SETTINGS_WARNING
STATUS_REQUIRED = ("required: commands only run in the sandbox, only the project folder is writable, {network}; "
                   + GIT_SETTINGS_WARNING)
STATUS_ON_COPY = ("on: commands and edits work in a copy of {project} ({copy}), only the copy is writable, {network}; "
                  "/diff shows the changes and /apply brings them back")
STATUS_REQUIRED_COPY = ("required: commands only run in the sandbox, and they and edits work in a copy of {project} "
                        "({copy}), only the copy is writable, {network}; /diff shows the changes and /apply brings "
                        "them back")
COPY_DESCRIPTION = ("Commands run in a sandbox and edits go to a copy of the project ({copy}); your folder {project} "
                    "stays as it is until you look at the changes with /diff and bring them in with /apply (/discard "
                    "throws them away). Only the copy is writable, {network}.")
STATUS_FELL_BACK = "on, but fell back: {reason}, so commands run without the sandbox"
STATUS_REFUSING = "required, but can't run here: {reason}, so commands are refused"
AUTO_SANDBOXED = ("commands run in the auto sandbox: the project, temp folders and what is in your home folder are "
                  "writable apart from ArtyCode's own files and what runs later, the rest is read-only and admin "
                  "rights can't be gained")
AUTO_UNSANDBOXED = "auto without the sandbox: commands run directly, nothing asks ({reason})"
AUTO_BLOCKED = "auto, but the sandbox is blocked, so each command is asked first: {reason}"
BLOCKED_PLACE = re.compile(r"(?:source path|chdir to|create file at|mkdir|mount on) (?P<place>/.*): (?P<why>[^:]+)$",
                           re.S)
BLOCKED_REMEDIES = (
    ("Permission denied", "give yourself rights to it (chmod u+rwx) or move it away, then start ArtyCode again"),
    ("No such file", "make it again or remove what points at it, then start ArtyCode again"),
    ("number of arguments", "too many places need protecting, often a great many git repositories in the project: "
                            "remove them or start ArtyCode in a smaller folder"),
    ("Argument list too long", "too many places need protecting, often a great many git repositories in the project: "
                               "remove them or start ArtyCode in a smaller folder"),
)
OTHER_REMEDY = "put that right, then start ArtyCode again"
MAX_PROBLEM_LENGTH = 600
BOX_NOT_BUILT = "Not run: the sandbox couldn't be set up ({reason}). Nothing ran outside it."
AUTO_PLATFORM_PROBLEM = "there is no auto sandbox for {platform}"
BWRAP_MISSING = "bubblewrap (bwrap) isn't installed"
BWRAP_UNTRUSTED = ("bubblewrap (bwrap) was only found where you or a command can change it ({path}), so it isn't "
                   "used")
BWRAP_GONE = ("Not run: bubblewrap ({path}) is no longer there, so the sandbox can't start. Nothing ran outside it. "
              "Say so; reinstall bubblewrap and start ArtyCode again.")
BWRAP_NAME = "bwrap"
BLOCKED_NOTE = ("blocked by the auto sandbox; not run outside{reason}. Tell the user they can run it outside the "
                "sandbox by typing it at the prompt after ! (as !command) or by switching to allow-all")
NOT_PAUSED = ("not run outside the sandbox: the background jobs could not be paused while it ran; stop them with "
              "stop_command first")
MAX_BLOCKED_LINE = 160
ENDED_WITH_COMMAND = ("auto sandbox: anything this command left running with & was stopped when it finished; start "
                      "servers and other long-running programs with background: true instead")
BLOCKED_SIGNS = ("Read-only file system", "Device or resource busy", "no new privileges", "must be setuid root",
                 "Failed to connect to system scope bus", "Failed to connect to user scope bus",
                 "Error connecting to the udisks daemon", "Could not connect: No such file or directory",
                 "mkstemp: Permission denied", "Cannot connect to the Docker daemon", "Cannot connect to Podman",
                 "cannot open display", "Can't open display", "could not connect to display",
                 "Failed to connect to Wayland display", "no $DISPLAY environment variable")
QUOTED_PLACE = r"""(?:'([^']*)'|"([^"]*)")"""
LINK_NOT_REPLACED = re.compile(
    rf"failed to create (?:symbolic link {QUOTED_PLACE}|hard link {QUOTED_PLACE} => {QUOTED_PLACE}): Already exists")
EXIT_CODE_LINE = re.compile(r"\n\[exit code (-?\d+)\]$")
MISSING_WRITE_PLACE = re.compile(r"ENOENT: no such file or directory, (?:mkdir|open) '(/[^']+)'")
ADMIN_SOCKETS = ("/run/dbus/system_bus_socket", "/var/run/dbus/system_bus_socket", "/run/docker.sock",
                 "/var/run/docker.sock", "/run/podman", "/run/containerd", "/run/libvirt", "/var/run/libvirt",
                 "/run/incus", "/var/lib/incus/unix.socket", "/var/lib/lxd/unix.socket",
                 "/var/snap/lxd/common/lxd/unix.socket", "/run/snapd.socket", "/run/snapd-snap.socket",
                 "/run/systemd/private", "/run/systemd/io.systemd.Manager", "/run/polkit-1",
                 "/run/systemd/seats", "/run/systemd/sessions", "/run/systemd/users")
PRIVATE_FOLDERS = (".ssh", ".gnupg")
WRITABLE_BIND = "--bind"
READ_ONLY_BIND = "--ro-bind"
PRIVATE_CACHES = (("XDG_CACHE_HOME", "xdg"), ("PIP_CACHE_DIR", "pip"), ("UV_CACHE_DIR", "uv"),
                  ("POETRY_CACHE_DIR", "poetry"), ("PRE_COMMIT_HOME", "pre-commit"), ("npm_config_cache", "npm"),
                  ("YARN_CACHE_FOLDER", "yarn"), ("BUN_INSTALL_CACHE_DIR", "bun"), ("DENO_DIR", "deno"),
                  ("GOMODCACHE", "go-mod"), ("GOCACHE", "go-build"), ("CARGO_HOME", "cargo"),
                  ("GRADLE_USER_HOME", "gradle"), ("COMPOSER_CACHE_DIR", "composer"), ("NUGET_PACKAGES", "nuget"),
                  ("CCACHE_DIR", "ccache"), ("SCCACHE_DIR", "sccache"), ("ZIG_GLOBAL_CACHE_DIR", "zig"),
                  ("PUB_CACHE", "dart-pub"), ("COURSIER_CACHE", "coursier"), ("CONDA_PKGS_DIRS", "conda-pkgs"))
MAVEN_OPTIONS = "MAVEN_OPTS"
MAVEN_REPOSITORY = "maven-repository"
GIT_WORKTREES = "worktrees"
WORKTREE_SHARED_WRITABLE = ("objects", "refs", "logs")
WORKTREE_BRANCH_PREFIX, WORKTREES_FOLDER_SUFFIX, WORKTREE_BASE_SETTING = "arty/", ".worktrees", "arty-base"
HOME_PROJECT = ("the project is your home folder or holds it, so the auto sandbox can't keep the rest of your home "
                "folder read-only")
GNUPG_FOLDER = ".gnupg"
GNUPG_SOCKETS = "S.*"
LINKED_OWN_PLACE = ("ArtyCode's own files are reached through a link ({path}) that a command in the sandbox could "
                    "swap")
X11_SOCKETS = Path("/tmp/.X11-unix")
RUN_FOLDER = Path("/run")
RESOLVER_PLACES = ("/run/systemd/resolve", "/run/nscd")
RESOLVER_FILE = Path("/etc/resolv.conf")
AUTO_DEVICES = ("/dev/dri", "/dev/nvidia*", "/dev/kvm", "/dev/fuse", "/dev/bus/usb")
RECORDING_DEVICES = ("/dev/snd", "/dev/video*")
RECORDING_SWITCH = "autoSoundAndCamera"
AUTO_KEPT_VARIABLES = ("GPG_TTY", "GNUPGHOME", "GH_TOKEN", "GITHUB_TOKEN")
DISPLAY_VARIABLES = ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "KONSOLE_DBUS_SERVICE", "KONSOLE_DBUS_SESSION",
                     "KONSOLE_DBUS_WINDOW")
DISPLAY_COOKIES = (".Xauthority", ".ICEauthority")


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
        modes.append(mode_of(switches.project_value(project_root, SWITCH)))
    if any(map(own_files.is_locked, switches.consulted(personal_folder, project_root, include_project))):
        modes.append(REQUIRED)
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
    return list(dict.fromkeys(path for path in candidates if is_reachable(path)))


def is_reachable(path: Path) -> bool:
    try:
        return own_files.is_there(path)
    except PermissionError:
        return False


def nearest_reachable(path: Path) -> Path | None:
    try:
        return path if own_files.is_there(path) else None
    except PermissionError:
        return next((parent for parent in path.parents if is_reachable(parent)), None)


def places_to_protect(places, root: Path, home: Path) -> list[Path]:
    found = []
    for place in places:
        near = nearest_reachable(Path(place))
        if near == Path(place) or (near is not None and near != Path(home) and not holds_project(near, root)):
            found.append(near)
    return list(dict.fromkeys(found))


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
    found = [path for path in dict.fromkeys(candidates) if is_reachable(path)]
    return [path for path in found if not any(path != other and path.is_relative_to(other) for other in found)]


def git_folders_held(git: Path) -> list[Path]:
    if os.path.isfile(git) or os.path.islink(git) or not os.path.isdir(git):
        return []
    return [git, *admin.inner_git_folders(git)]


def protected_places(root: Path) -> list[Path]:
    git = Path(root) / GIT_FOLDER
    candidates = [git] if os.path.isfile(git) else [place for folder in git_folders_held(git)
                                                     for place in protected_parts(folder)]
    candidates.append(Path(root) / ARTY_FOLDER)
    found = (nearest_reachable(path) for path in candidates if not os.path.islink(path))
    return list(dict.fromkeys(path for path in found if path is not None and path != Path(root)))


def protected_parts(folder: Path) -> list[Path]:
    return [folder] if admin.is_shut(folder) else [folder / part for part in PROTECTED_GIT_PARTS]


def plain_mounts(root: Path) -> list[tuple[Path, str]]:
    protected = protected_places(root)
    pinned = pinned_folders(protected, [(Path(root), WRITABLE_BIND)])
    mounts = [*((place, WRITABLE_BIND) for place in pinned), *((place, READ_ONLY_BIND) for place in protected)]
    return sorted(mounts, key=lambda mount: len(mount[0].parts))


@dataclass(frozen=True)
class LinkedGit:
    top: Path
    common: Path
    own: Path
    read_only: bool = False


def nearest_git_marker(root: Path) -> Path | None:
    for folder in (Path(root), *Path(root).parents):
        marker = folder / GIT_FOLDER
        if os.path.lexists(marker):
            return marker
    return None


def has_recorded_base(common: Path, branch: str) -> bool:
    try:
        text = (common / admin.GIT_CONFIG).read_text(errors="replace")
    except OSError:
        return False
    section = re.compile(r'^\s*\[branch\s+"' + re.escape(branch) + r'"\]\s*$(.*?)(?=^\s*\[|\Z)', re.M | re.S)
    return any(re.search(r"^\s*" + re.escape(WORKTREE_BASE_SETTING) + r"\s*=", found.group(1), re.M | re.I)
               for found in section.finditer(text))


def points_back(own: Path, marker: Path) -> bool:
    try:
        named = (own / admin.GIT_OWN_NAME).read_text(errors="replace").strip()
    except OSError:
        return False
    return bool(named) and os.path.realpath(named) == os.path.realpath(marker)


def is_arty_worktree(top: Path, common: Path) -> bool:
    beside = common.parent
    return (top.parent == beside.parent / f"{beside.name}{WORKTREES_FOLDER_SUFFIX}"
            and has_recorded_base(common, f"{WORKTREE_BRANCH_PREFIX}{top.name}"))


def verified_worktree_git(root: Path) -> LinkedGit | None:
    marker = nearest_git_marker(Path(root).resolve())
    if marker is None or os.path.islink(marker) or not os.path.isfile(marker):
        return None
    own = admin.linked_git_folder(marker)
    common = admin.named_common_folder(own) if own is not None else None
    if common is None or own.parent != common / GIT_WORKTREES or not admin.is_git_folder(common):
        return None
    if not points_back(own, marker) or not is_arty_worktree(marker.parent, common):
        return None
    return LinkedGit(marker.parent, common, own)


def worktree_git_mounts(linked: LinkedGit | None) -> list[tuple[Path, str]]:
    if linked is None:
        return []
    if linked.read_only:
        return [(linked.common, READ_ONLY_BIND), (linked.top / GIT_FOLDER, READ_ONLY_BIND)]
    common, own = linked.common, linked.own
    writable = [common / name for name in WORKTREE_SHARED_WRITABLE]
    guarded = [own / part for part in PROTECTED_GIT_PARTS] + [common / "objects" / "info"]
    if any(os.path.islink(place) for place in (*writable, *guarded, own)):
        return []
    mounts = [(common, READ_ONLY_BIND), (linked.top / GIT_FOLDER, READ_ONLY_BIND),
              *((place, WRITABLE_BIND) for place in (*writable, own) if os.path.isdir(place)),
              *((place, READ_ONLY_BIND) for place in map(nearest_reachable, guarded) if place is not None)]
    return sorted(mounts, key=lambda mount: len(mount[0].parts))


def linux_arguments(bwrap: str, root: Path, command: str, network: bool, hidden: list[Path],
                    linked: LinkedGit | None = None) -> list[str]:
    arguments = [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    if linked is not None and linked.top != Path(root):
        arguments += ["--ro-bind", str(linked.top), str(linked.top)]
    arguments += ["--bind", str(root), str(root)]
    for place, kind in plain_mounts(root):
        arguments += [kind, str(place), str(place)]
    for place, kind in worktree_git_mounts(linked):
        arguments += [kind, str(place), str(place)]
    for path in hidden:
        arguments += ["--tmpfs", str(path)] if Path(path).is_dir() else ["--ro-bind", "/dev/null", str(path)]
    arguments += LINUX_ISOLATION + ([] if network else ["--unshare-net"])
    return arguments + ["--chdir", str(root), LINUX_SHELL, "-c", command]


def unique_places(paths) -> list[Path]:
    found = [Path(os.path.realpath(path)) for path in paths if is_reachable(path)]
    return sorted(dict.fromkeys(found), key=lambda place: len(place.parts))


def writable_by_owner(root: Path, home: Path) -> list[Path]:
    return unique_places([home, *auto_writable(root, home)])


def auto_writable(root: Path, home: Path) -> list[Path]:
    return tools.jobs_writable_roots(root)


def made(place: Path) -> bool:
    try:
        place.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return True


def named_own_settings(root: Path, home: Path, environ) -> list[Path]:
    return [settings.config_dir(os.environ), settings.config_dir(environ),
            Path(home) / CONFIG_FOLDER / settings.APP_FOLDER, Path(root) / ARTY_FOLDER]


def own_settings_folders(root: Path, home: Path, environ) -> list[Path]:
    named = named_own_settings(root, home, environ)
    for place in named:
        made(place)
    return unique_places(places_to_protect(named, root, home))


def is_inside_any(place: Path, folders: list[Path]) -> bool:
    return any(place.is_relative_to(folder) for folder in folders)


def named_install_places() -> list[Path]:
    return [Path(sys.prefix), Path(__file__).parent, *(Path(entry) for entry in sys.path if os.path.isabs(entry))]


def install_places(root: Path, writable: list[Path]) -> list[Path]:
    project = Path(os.path.realpath(root))
    found = unique_places(named_install_places())
    return [place for place in found if is_inside_any(place, writable) and not place.is_relative_to(project)
            and not holds_project(place, project)]


def named_private_folders(home: Path, environ=os.environ) -> list[Path]:
    chosen_gnupg = [Path(environ["GNUPGHOME"])] if os.path.isabs(environ.get("GNUPGHOME", "")) else []
    return [*(Path(home) / name for name in PRIVATE_FOLDERS), *chosen_gnupg]


def holds_project(place: Path, root: Path) -> bool:
    return Path(os.path.realpath(root)).is_relative_to(Path(os.path.realpath(place)))


def git_markers(repositories: admin.RepositorySearch | None) -> list[Path]:
    return [Path(found) for found in sorted(repositories.marker_files)] if repositories is not None else []


def later_running_places(root: Path, home: Path, environ, repositories=None) -> list[Path]:
    home = Path(home)
    reading = admin.read_start_files(home, environ)
    in_reach = admin.git_folders_in_reach(root, repositories)
    hooks, git_files = admin.places_in_git_folders(in_reach)
    shut = [folder for folder in in_reach if admin.is_shut(folder)]
    hidden = [*agent_sockets(home, environ), *display_cookies(home, environ)]
    shut_away = [place for place in hidden if not is_reachable(place)]
    git_folders = [hook.parent / name for hook in hooks for name in (admin.GIT_INFO, GIT_WORKTREES)]
    found = [*named_private_folders(home, environ), *hooks, *git_folders, *git_files, *git_markers(repositories),
             *reading.files, *reading.folders, *admin.path_link_holders(environ), *shut, *shut_away]
    return [place for place in places_to_protect(found, root, home)
            if place != home and not holds_project(place, root)]


def prepared_places(root: Path, home: Path, environ) -> list[Path]:
    return own_settings_folders(root, home, environ)


def without_nested(places: list[Path]) -> list[Path]:
    held = set(places)
    return [place for place in places if held.isdisjoint(place.parents)]


def auto_protected_places(root: Path, home: Path, environ, binds: list[tuple[Path, str]],
                          repositories=None) -> list[Path]:
    later = later_running_places(root, home, environ, repositories)
    writable = [place for place, kind in binds if kind == WRITABLE_BIND]
    own = [*own_settings_folders(root, home, environ), *install_places(root, writable)]
    found = unique_places([*own, *later])
    return without_nested([place for place in found if is_writable_in(place, binds)])


def linked_part(place: Path, binds: list[tuple[Path, str]]) -> Path | None:
    for part in (*reversed(place.parents), place):
        holder = Path(os.path.realpath(part.parent))
        if os.path.islink(part) and is_writable_in(holder, binds):
            return part
    return None


def linked_own_place(root: Path, home: Path, environ) -> Path | None:
    binds = auto_binds(root, home)
    named = [*named_own_settings(root, home, environ), *named_install_places()]
    return next((part for part in (linked_part(place, binds) for place in named) if part), None)


def deepest_bind(place: Path, binds: list[tuple[Path, str]], strictly: bool = False) -> tuple[Path, str] | None:
    holders = [bind for bind in binds if place.is_relative_to(bind[0]) and not (strictly and place == bind[0])]
    return max(holders, key=lambda bind: len(bind[0].parts), default=None)


def is_writable_in(place: Path, binds: list[tuple[Path, str]]) -> bool:
    found = deepest_bind(place, binds)
    return found is not None and found[1] == WRITABLE_BIND


def holding_folder(place: Path, binds: list[tuple[Path, str]]) -> Path | None:
    found = deepest_bind(place, binds, strictly=True)
    return found[0] if found is not None and found[1] == WRITABLE_BIND else None


def pinned_folders(places: list[Path], binds: list[tuple[Path, str]]) -> list[Path]:
    found = []
    for place in places:
        holder = holding_folder(place, binds)
        if holder is not None:
            found += [parent for parent in place.parents if parent != holder and parent.is_relative_to(holder)]
    held = set(places)
    outside = [folder for folder in dict.fromkeys(found) if folder not in held and held.isdisjoint(folder.parents)]
    return sorted(outside, key=lambda folder: len(folder.parts))


def auto_environment(environ, root: Path | None = None) -> dict:
    kept = {name: value for name, value in environ.items() if name not in SESSION_VARIABLES
            and name not in DISPLAY_VARIABLES and (name in AUTO_KEPT_VARIABLES or not is_secret_name(name))}
    cache = tools.private_cache(root) if root is not None else None
    return {**kept, **private_cache_variables(cache, environ)} if cache is not None else kept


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
    return settings.runtime_dir(environ)


def agent_sockets(home: Path, environ) -> list[Path]:
    agent = [Path(environ["SSH_AUTH_SOCK"])] if environ.get("SSH_AUTH_SOCK") else []
    gnupg = [Path(home) / GNUPG_FOLDER, *([Path(environ["GNUPGHOME"])] if environ.get("GNUPGHOME") else [])]
    return [*agent, *(Path(found) for folder in gnupg for found in sorted(glob.glob(str(folder / GNUPG_SOCKETS))))]


def display_cookies(home: Path, environ) -> list[Path]:
    named = [Path(environ["XAUTHORITY"])] if os.path.isabs(environ.get("XAUTHORITY", "")) else []
    return [*(Path(home) / name for name in DISPLAY_COOKIES), *named]


def auto_hidden(home: Path, environ) -> list[Path]:
    runtime = runtime_folder(environ)
    sockets = [path for path in (*ADMIN_SOCKETS, *bus_paths(environ.get("DBUS_SESSION_BUS_ADDRESS", "")),
                                 *agent_sockets(home, environ), *display_cookies(home, environ))
               if not Path(path).is_relative_to(runtime)]
    return [place for place in unique_places([*sockets, X11_SOCKETS]) if not place.is_relative_to(RUN_FOLDER)]


def is_below_any(place: Path, folders: list[Path]) -> bool:
    return any(place != folder and place.is_relative_to(folder) for folder in folders)


def hiding(path: Path) -> list[str]:
    return ["--tmpfs", str(path)] if path.is_dir() else ["--ro-bind", "/dev/null", str(path)]


def private_cache_variables(cache: Path, environ) -> dict:
    named = {name: str(cache / folder) for name, folder in PRIVATE_CACHES}
    maven = f"-Dmaven.repo.local={cache / MAVEN_REPOSITORY}"
    named[MAVEN_OPTIONS] = " ".join(part for part in (environ.get(MAVEN_OPTIONS, ""), maven) if part)
    return named


def auto_binds(root: Path, home: Path, linked: LinkedGit | None = None) -> list[tuple[Path, str]]:
    found = [(place, WRITABLE_BIND if writable else READ_ONLY_BIND) for place, writable in tools.jobs_binds(root, home)]
    return found + worktree_git_mounts(linked)


def auto_arguments(bwrap: str, root: Path, command: str, home: Path, environ, repositories=None,
                   linked: LinkedGit | None = None) -> list[str]:
    arguments = [bwrap, "--ro-bind", "/", "/", "--dev", "/dev"]
    for device in auto_devices():
        arguments += ["--dev-bind-try", device, device]
    arguments += ["--proc", "/proc", "--tmpfs", str(RUN_FOLDER)]
    for place in resolver_places():
        arguments += ["--ro-bind", str(place), str(place)]
    binds = auto_binds(root, home, linked)
    mounts = [(place, [kind, str(place), str(place)]) for place, kind in binds]
    runtime = runtime_folder(environ)
    mounts += [(runtime, ["--tmpfs", str(runtime)])] if os.path.isdir(runtime) else []
    protected = auto_protected_places(root, home, environ, binds, repositories)
    mounts += [(place, [WRITABLE_BIND, str(place), str(place)]) for place in pinned_folders(protected, binds)]
    mounts += [(place, [READ_ONLY_BIND, str(place), str(place)]) for place in protected]
    hidden = auto_hidden(home, environ)
    mounts = [mount for mount in mounts if not is_below_any(mount[0], hidden)]
    mounts += [(path, hiding(path)) for path in hidden]
    for _place, words in sorted(mounts, key=lambda mount: len(mount[0].parts)):
        arguments += words
    return arguments + LINUX_ISOLATION + ["--chdir", str(root), LINUX_SHELL, "-c", command]


def trusted_bwrap(root: Path, environ=os.environ) -> str:
    entries = [entry for entry in environ.get("PATH", "").split(os.pathsep) if os.path.isabs(entry)]
    for entry in entries:
        found = admin.program_in(BWRAP_NAME, [entry], environ)
        if found and admin.trusted_program(found, Path(root)) and not os.access(found, os.W_OK):
            return found
    return ""


def bwrap_problem(bwrap: str, environ=os.environ) -> str:
    if bwrap:
        return ""
    found = shutil.which(BWRAP_NAME, path=environ.get("PATH"))
    return BWRAP_UNTRUSTED.format(path=found) if found else BWRAP_MISSING


def auto_problem(root: Path, home: Path, environ=os.environ, repositories=None, bwrap=None) -> str:
    if not sys.platform.startswith("linux"):
        return AUTO_PLATFORM_PROBLEM.format(platform=sys.platform)
    bwrap = trusted_bwrap(root) if bwrap is None else bwrap
    missing = bwrap_problem(bwrap)
    if missing:
        return missing
    linked = linked_own_place(root, home, environ)
    if linked is not None:
        said = LINKED_OWN_PLACE.format(path=linked)
        planted_in_project = linked.is_relative_to(Path(root))
        return blocked(said) if planted_in_project and bare_sandbox_works(bwrap) else said
    if holds_project(Path(root), home):
        return HOME_PROJECT
    return start_problem(bwrap, lambda: auto_arguments(bwrap, root, "true", home, environ, repositories))


class Blocked(str):
    pass


def blocked(said: str) -> Blocked:
    named = BLOCKED_PLACE.search(said)
    what = f"{named['place']} stops it ({named['why']})" if named else said
    remedy = next((advice for sign, advice in BLOCKED_REMEDIES if sign in said), OTHER_REMEDY)
    return Blocked(f"{what}; {remedy}")


def probe_problem(arguments: list[str]) -> str:
    try:
        finished = subprocess.run(arguments, capture_output=True, text=True, timeout=PROBE_SECONDS, errors="replace")
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"bwrap didn't start: {error}"
    if finished.returncode != 0:
        said = finished.stderr.strip() or f"exit code {finished.returncode}"
        return f"bwrap failed: {said[:MAX_PROBLEM_LENGTH]}"
    return ""


def bare_sandbox_works(bwrap: str, *isolation: str) -> bool:
    return not probe_problem([bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", *LINUX_ISOLATION,
                              *isolation, LINUX_SHELL, "-c", "true"])


def start_problem(bwrap: str, built: Callable[[], list[str]], *isolation: str) -> str:
    try:
        said = probe_problem(built())
    except OSError as error:
        said = f"the sandbox couldn't be set up: {error}"
    if not said:
        return ""
    return blocked(said) if bare_sandbox_works(bwrap, *isolation) else said


def is_read_only_home_place(path: str, home: Path, binds: list[tuple[Path, str]]) -> bool:
    place = Path(os.path.realpath(path))
    return place.is_relative_to(Path(os.path.realpath(home))) and not is_writable_in(place, binds)


def is_read_only_link_parent(quoted: tuple[str | None, ...], home: Path, binds: list[tuple[Path, str]]) -> bool:
    link = next((place for place in reversed(quoted) if place), "")
    if not os.path.isabs(link):
        return False
    parent = Path(os.path.realpath(Path(link).parent))
    return parent.is_relative_to(Path(os.path.realpath(home))) and not is_writable_in(parent / Path(link).name, binds)


def is_blocked(line: str, home: Path | None, binds: list[tuple[Path, str]]) -> bool:
    if any(sign in line for sign in BLOCKED_SIGNS):
        return True
    unreplaced = LINK_NOT_REPLACED.search(line)
    if unreplaced and home is not None and is_read_only_link_parent(unreplaced.groups(), home, binds):
        return True
    missing = MISSING_WRITE_PLACE.search(line)
    return bool(missing and home is not None and is_read_only_home_place(missing.group(1), home, binds))


def failed(result: str) -> bool:
    ended = EXIT_CODE_LINE.search(result)
    return bool(ended) and ended.group(1) != "0"


def blocked_line(result: str, home: Path | None = None, binds: list[tuple[Path, str]] = ()) -> str:
    if not failed(result):
        return ""
    found = next((line for line in result.splitlines() if is_blocked(line, home, list(binds))), "")
    return found.strip()[:MAX_BLOCKED_LINE]



def auto_status_of(workspace) -> tuple[str, bool]:
    found = getattr(workspace, "sandbox", None)
    if found is None:
        return AUTO_UNSANDBOXED.format(reason="no sandbox was set up"), True
    return found.auto_status()


def linux_problem(root: Path, bwrap=None) -> str:
    bwrap = trusted_bwrap(root) if bwrap is None else bwrap
    missing = bwrap_problem(bwrap)
    if missing:
        return missing
    return start_problem(bwrap, lambda: linux_arguments(bwrap, root, "true", network=False, hidden=[]),
                         "--unshare-net")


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
    def __init__(self, project_root, choice: Choice, home=None, secret_paths: tuple = (), copy_of=None):
        self.root = Path(project_root).resolve()
        self.copy_of = Path(copy_of).resolve() if copy_of is not None else None
        self.choice = choice
        self.home = Path(home) if home else Path.home()
        self.secret_paths = tuple(secret_paths)
        self.bwrap = trusted_bwrap(self.root) if sys.platform.startswith("linux") else ""
        self.reason = platform_problem(self.root) if choice.mode != OFF else ""
        if choice.mode != OFF and not self.reason and sys.platform == "win32":
            self.reason = sandbox_windows.prepared(self.root, self.home)
        self.active = choice.mode != OFF and not self.reason
        self.problem = self.note()
        self.auto_reason = None
        self.repository_search = None
        found = verified_worktree_git(self.root)
        self.linked_git = replace(found, read_only=True) if found is not None and self.copy_of is not None else found

    def repositories(self) -> admin.RepositorySearch:
        if self.repository_search is None:
            self.repository_search = admin.searched(self.root)
        return self.repository_search

    def fresh_repositories(self) -> admin.RepositorySearch:
        return admin.refreshed(self.repositories())

    def auto_problem(self) -> str:
        if self.auto_reason is None:
            self.auto_reason = auto_problem(self.root, self.home, os.environ, self.repositories(), self.bwrap)
        return self.auto_reason

    def auto_status(self) -> tuple[str, bool]:
        if self.active:
            return self.status(), bool(self.problem)
        problem = self.auto_problem()
        if isinstance(problem, Blocked):
            return AUTO_BLOCKED.format(reason=problem), True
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
        if self.active and self.copy_of is not None:
            template = STATUS_REQUIRED_COPY if self.choice.mode == REQUIRED else STATUS_ON_COPY
            return template.format(project=self.copy_of, copy=self.root, network=network)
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
        if self.copy_of is not None:
            return COPY_DESCRIPTION.format(copy=self.root, project=self.copy_of, network=network)
        return (f"Commands run in a sandbox: the project folder is writable, the rest is read-only, {network}. "
                f"Note: {GIT_SETTINGS_WARNING}.")

    def bwrap_program(self) -> str:
        if not self.bwrap or not (os.path.isfile(self.bwrap) and os.access(self.bwrap, os.X_OK)):
            raise tools.ToolError(BWRAP_GONE.format(path=self.bwrap or BWRAP_NAME))
        return self.bwrap

    def wrapped(self, command: str) -> list[str] | None:
        if not self.active:
            if self.choice.mode == REQUIRED:
                raise tools.ToolError(self.problem)
            return None
        try:
            hidden = hidden_paths(self.home, self.secret_paths + tuple(session_paths(os.environ)))
            return linux_arguments(self.bwrap_program(), self.root, command, self.choice.network, hidden,
                                   self.linked_git)
        except OSError as error:
            raise tools.ToolError(BOX_NOT_BUILT.format(reason=error)) from None

    def prepare_auto(self) -> None:
        prepared_places(self.root, self.home, os.environ)

    def confined_program(self, arguments: list[str]) -> tuple[list[str], dict] | None:
        if self.auto_problem():
            return None
        wrapped = auto_arguments(self.bwrap_program(), self.root, shlex.join(arguments), self.home, os.environ,
                                 self.fresh_repositories(), self.linked_git)
        return wrapped, auto_environment(os.environ, self.root)

    def start(self, command: str, confined: bool = False, **options):
        if sys.platform == "win32" and self.active:
            return sandbox_windows.start(self.root, command, self.choice.network)
        arguments = self.wrapped(command)
        if arguments is not None:
            return subprocess.Popen(arguments, start_new_session=True, env=sandbox_environment(os.environ), **options)
        if not confined or self.auto_problem():
            return None
        confining = auto_arguments(self.bwrap_program(), self.root, command, self.home, os.environ,
                                   self.fresh_repositories(), self.linked_git)
        environment = auto_environment(os.environ, self.root)
        return subprocess.Popen(confining, start_new_session=True, env=environment, **options)
