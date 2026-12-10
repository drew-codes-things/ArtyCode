import os
import posixpath
import re
from pathlib import Path

from arty_cli import admin

EXTRA_ELEVATING_PROGRAMS = {"sudo-rs", "pfexec", "please", "ksu", "lxsu", "ktsuss", "beesu", "psexec", "psexec64",
                            "paexec", "nsudo", "nsudolg"}
ELEVATING_PROGRAMS = admin.ESCALATING_PROGRAMS | EXTRA_ELEVATING_PROGRAMS
ELEVATING_NAMES = ELEVATING_PROGRAMS | set(admin.NAMED_ESCALATIONS)
RUN_AS_VERB = re.compile(r"\bverb\b['\"]?\s*[:=]?\s*['\"]?runas\b|['\"]runas['\"]", re.IGNORECASE)
WINDOWS_SHAPED = re.compile(r"(?<![\w-])(?:cmd|powershell|pwsh|start-process|saps|runas|winget|iex|invoke-expression)"
                            r"(?:\.exe)?(?![\w-])", re.IGNORECASE)
WINDOWS_ESCAPES = re.compile(r"[\^`'\"]")
QUOTED_JOIN = re.compile(r"(['\"])\s*\+\s*\1")
VERB_VALUE = re.compile(r"(?:(?<![\w-])-|\.)verb(?![\w-])\s*[:=]?\s*([^\s;|]*)")
SAFE_VERBS = {"open", "edit", "print", "printto", "find", "explore", "opennew", "play", "properties", "openas"}
VERB_EDGES = "(){},"
STARTS_PROCESS = re.compile(r"(?<![\w-])(?:start-process|saps)(?![\w-])|(?:^|[;|&({]|-c\s|-command\s)\s*start(?![\w-])")
UNICODE_DASHES = re.compile("[\u2010-\u2015\u2212]")
SHELL_EXECUTE = re.compile(r"\.shellexecute(?:ex)?\s*\(")
BUILT_PROGRAM = re.compile(r"(?:^|[;|({]|&&|-c\s|-command\s)\s*&\s*[($]|(?:^|&|\||\(|\bcall\s)\s*%[a-z_][\w]*%")
CLASSES_KEY = "software/classes"
REGISTRY_WRITE = re.compile(r"(?<![\w-])(?:reg(?:\.exe)?\s+(?:add|import|copy|restore|load)|new-item|set-item|"
                            r"new-itemproperty|set-itemproperty|copy-item|move-item|rename-item)(?![\w-])|"
                            r"createsubkey|setvalue")
ENVIRONMENT_HIJACK = re.compile(r"(?:hkcu|hkey_current_user|currentuser)[:/.\s]*(?:/\s*)?environment.*"
                                r"(?:windir|systemroot)|setx\s+(?:windir|systemroot)\b|setenvironmentvariable\(\s*"
                                r"(?:windir|systemroot)\b")
SYSTEM_TASK_RUN = re.compile(r"schtasks(?:\.exe)?\s.*/run\b.*/tn\s+/?microsoft/windows/|"
                             r"schtasks(?:\.exe)?\s.*/tn\s+/?microsoft/windows/.*/run\b")
SPLATTED = re.compile(r"(?<![\w@$])@[a-z_]\w*(?![\w{(])")
POWERSHELL_NAMED = re.compile(r"(?<![\w-])(?:powershell|pwsh)(?:\.exe)?(?![\w-])")
OPTION_WORD = re.compile(r"(?<![\w-])[-/]([a-z]+)(?=[\s:]|$)")
ENCODED_COMMAND_NAME = "encodedcommand"
ENCODED_COMMAND_SHORT = "ec"
INVOKES_CODE = re.compile(r"(?<![\w-])(?:iex|invoke-expression)(?![\w-])|\[scriptblock\]::create")
FETCHES_CODE = re.compile(r"(?<![\w-])(?:iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget|start-bitstransfer)"
                          r"(?![\w-])|downloadstring|downloaddata|downloadfile|net\.webclient")
DECODES_BASE64 = "frombase64string"
HIJACK_KEYS = re.compile(r"software[\\/]+classes[\\/]+(?:ms-settings|mscfile|exefile|folder[\\/]+shell|"
                         r"launcher\.systemsettings|appx82a6gwre4fdg3bt635tn5ctqjf8msdd2)|"
                         r"currentversion[\\/]+app paths[\\/]+control\.exe")
AUTO_ELEVATING_PROGRAMS = {"fodhelper", "computerdefaults", "sdclt", "eventvwr", "wsreset", "slui",
                           "changepk"}
AUTO_ELEVATING_NAMED = re.compile(r"(?<![\w-])(" + "|".join(sorted(AUTO_ELEVATING_PROGRAMS)) + r")(?:\.exe)?(?![\w-])")
OSASCRIPT_PROGRAM = "osascript"
OSASCRIPT_CODE_OPTION = "-e"
OSASCRIPT_VALUE_OPTIONS = ("-l", "-s")
UNREAD_APPLESCRIPT = re.compile(r"run\s+script|\s&\s|\$\(|`|\bstring\s+id\b|\bcharacter\s+id\b", re.IGNORECASE)
WINGET_PROGRAM = "winget"
WINGET_SCOPE = ("--scope",)
MACHINE_SCOPE = "machine"
WRITTEN_SCRIPT_MENTION = re.compile(r"(?:(?<![A-Za-z0-9_.%$-])|(?<=\\[nrt]))(?:" + "|".join(sorted(ELEVATING_NAMES)) + r")"
                                    r"(?![\w.-])", re.IGNORECASE)
MACOS_ADMINISTRATOR = re.compile(r"administrator(?:\s|['\"]|-e)*privilege|administratorprivileges", re.IGNORECASE)
WINDOWS_SERVICE_PROGRAMS = {"sc", "net", "new-service", "set-service", "remove-service", "start-service",
                            "sasv", "stop-service", "spsv", "restart-service", "suspend-service", "resume-service"}
WINDOWS_ADMIN_PROGRAMS = {"pnputil", "devcon", "drvload", "dism", "bcdedit", "bcdboot", "diskpart", "sfc", "vssadmin",
                          "msiexec", "choco", "enable-psremoting", "add-computer", "rename-computer",
                          "remove-computer", "new-netfirewallrule", "set-netfirewallrule", "remove-netfirewallrule",
                          "enable-netfirewallrule", "disable-netfirewallrule", "set-netfirewallprofile",
                          "enable-windowsoptionalfeature", "disable-windowsoptionalfeature", "add-windowscapability",
                          "remove-windowscapability", "add-windowspackage", "remove-windowspackage",
                          "install-windowsfeature", "uninstall-windowsfeature", "add-mppreference",
                          "set-mppreference", "remove-mppreference", "set-executionpolicy"}
LOCAL_SCOPES = {"currentuser", "process"}
SCOPE_OPTION = "-scope"
SCOPED_PROGRAMS = {"set-executionpolicy"}
SCOOP_PROGRAM = "scoop"
CONTAINER_RUNNERS = {"docker", "podman", "nerdctl"}
CONTAINER_STARTING_WORDS = {"run", "create"}
CONTAINER_PRIVILEGED = "--privileged"
CONTAINER_FALSE_VALUES = {"false", "0", "no"}
CONTAINER_HOST_NAMESPACES = ("--pid", "--net", "--network", "--ipc", "--userns")
CONTAINER_HOST = "host"
CONTAINER_CAPABILITY = "--cap-add"
CAPABILITY_PREFIX = "CAP_"
CONTAINER_SAFE_CAPABILITIES = {"CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "KILL", "SETGID", "SETUID", "SETPCAP",
                               "NET_BIND_SERVICE", "NET_RAW", "SYS_CHROOT", "MKNOD", "AUDIT_WRITE", "SETFCAP",
                               "NET_ADMIN", "SYS_NICE", "IPC_LOCK"}
CONTAINER_DEVICE_OPTIONS = ("--device", "--device-cgroup-rule")
CONTAINER_VOLUME_OPTIONS = ("-v", "--volume")
CONTAINER_MOUNT_OPTION = "--mount"
CONTAINER_VOLUME_WORD = "volume"
CONTAINER_VOLUME_OPTION_NAMES = ("-o", "--opt")
MOUNT_SOURCE_KEYS = ("source", "src")
MOUNT_VOLUME_OPTION = "volume-opt"
VOLUME_DEVICE_KEY = "device"
CONTAINER_CREATING = "create"
LEADING_SLASHES = re.compile(r"^/+")
HOST_ROOT = "/"
SENSITIVE_HOST_PLACES = ("/etc", "/root", "/dev", "/proc", "/sys", "/boot", "/usr", "/bin", "/sbin", "/lib", "/lib32",
                         "/lib64", "/libx32", "/run", "/var/run", "/var/lib/docker", "/var/lib/containers")
CONTAINER_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock", "/run/podman/podman.sock",
                     "/run/containerd/containerd.sock")
KNOWN_SOURCE_STARTS = re.compile(r"^(?:\$PWD|\$\{PWD\}|\$\(pwd\)|`pwd`|\$HOME|\$\{HOME\}|~)(?:/|$)")
UNKNOWN_SOURCE_MARKS = ("$", "`")
CONTAINER_ESCAPE = "gives a container the host's root rights ({program})"
REGISTRY_CHANGING_PROGRAMS = {"set-itemproperty", "sp", "new-itemproperty", "remove-itemproperty", "rp",
                              "clear-itemproperty", "clp", "move-itemproperty", "mp", "copy-itemproperty", "cpp",
                              "rename-itemproperty", "rnp", "new-item", "ni", "remove-item", "ri", "rm", "del",
                              "erase", "rd", "rmdir", "set-item", "si", "copy-item", "cpi", "cp", "copy",
                              "move-item", "mi", "mv", "move", "rename-item", "rni", "ren"}
PROTECTED_DRIVES = r"(?:[a-z]:|%systemdrive%|\$env:systemdrive|\$\{env:systemdrive\})"
PROTECTED_FOLDERS = r"(?:program files(?: \(x86\))?|windows)"
PROTECTED_VARIABLES = (r"(?:%(?:programfiles(?:\(x86\))?|programw6432|windir|systemroot)%|"
                       r"\$env:(?:programfiles|programw6432|windir|systemroot)|"
                       r"\$\{env:(?:programfiles(?:\(x86\))?|programw6432|windir|systemroot)\})")
PROTECTED_WINDOWS_FOLDER = re.compile(rf"(?<![\w])(?:{PROTECTED_DRIVES}[\\/]+{PROTECTED_FOLDERS}|{PROTECTED_VARIABLES})"
                                      r"(?:[\\/]|$|(?=['\"\s]))", re.IGNORECASE)
WINDOWS_PROTECTED_PLACE = "writes under a Windows system folder: {path}"
RUNS_AS_ADMINISTRATOR = "runs as administrator (-Verb RunAs)"
UNREADABLE_VERB = "starts a program with a -Verb ArtyCode can't read, and it could be RunAs"
SPLATTED_START = "passes Start-Process its options from a variable, and they could hold -Verb RunAs"
ENCODED_POWERSHELL = "runs PowerShell code that is encoded, so ArtyCode can't read it"
HIJACKS_AUTO_ELEVATION = "changes a registry key that Windows programs read when they start as administrator"
AUTO_ELEVATING = "starts a Windows program that gets administrator rights by itself ({program})"
MACOS_ADMINISTRATOR_REASON = "runs with administrator privileges"
UNREAD_APPLESCRIPT_REASON = ("runs AppleScript that ArtyCode can't read in full, and it could ask for administrator "
                             "privileges")
NEEDS_ADMINISTRATOR = "needs administrator rights ({program})"
UNKNOWN_PROGRAM = "ArtyCode can't tell which program this runs, and it could be sudo"
SHELL_EXECUTED = "starts a program through Shell.Application, which can ask Windows for administrator rights"
CLASSES_CHANGED = "changes keys under HKCU\\Software\\Classes, where programs that start as administrator look"
ENVIRONMENT_CHANGED = "changes windir or SystemRoot for your account, which tasks that run as administrator use"
SYSTEM_TASK = "runs a Windows system task, and some of them run as administrator"
DOWNLOADING_PROGRAMS = {"curl", "wget"}
DOWNLOADED_AND_RUN = "downloads a script and runs it: {path}"
DOWNLOADED_AND_RUN_DIRECTLY = "downloads a script and runs it without saving it first"
POLKIT_RUN = "asks systemd to run a program as another user or system wide ({program})"
POLKIT_SHELL = "opens a shell through systemd, which can be a root shell ({program})"
POLKIT_UNIT = "asks system services to start or stop a unit ({program})"
GIT_SETTING_ELEVATES = "sets a git setting that runs {program}"
SHIM_PLANTED = "puts a program named {name} where your shell looks for programs, so it could catch your password"
SHIM_DEFINED = "defines {name} for your shell, so it could catch your password"
SYSTEMD_RUN = "systemd-run"
SYSTEMD_USER_OPTION = "--user"
SYSTEMD_UID_OPTION = ("--uid",)
SYSTEMD_PROPERTY_OPTIONS = ("-p", "--property")
SYSTEMD_USER_PROPERTY = "user="
MACHINECTL = "machinectl"
MACHINECTL_SHELLS = {"shell"}
SYSTEM_BUS_BY_DEFAULT = {"busctl": True, "dbus-send": False, "gdbus": False}
SESSION_BUS_OPTIONS = {"--user", "--session"}
SYSTEM_BUS_OPTION = "--system"
UNIT_CHANGING_METHOD = re.compile(r"(?:^|\.)(?:start|stop|restart|reload|tryrestart|reloadorrestart|"
                                  r"reloadortryrestart|kill|enable|disable|mask|unmask|link|preset|reenable|"
                                  r"starttransient)unit(?:s|files)?$", re.IGNORECASE)
GIT_CONFIG_WORD = "config"
SHIM_NAMES = {"sudo", "doas", "su", "pkexec", "run0"}
SHIM_NAME_PATTERN = "|".join(sorted(SHIM_NAMES, key=len, reverse=True))
SHIM_DEFINITION = re.compile(rf"(?<![\w.-])(?:alias\s+(?:-\S+\s+)*['\"]?({SHIM_NAME_PATTERN})['\"]?(?:\s*=|\s)|"
                             rf"function\s+({SHIM_NAME_PATTERN})(?![\w-])|({SHIM_NAME_PATTERN})\s*\(\s*\))")
HOME_PROGRAM_FOLDERS = (".local/bin", "bin")
SHELL_INTERPRETERS = {"sh", "bash", "zsh", "dash", "ksh", "ash", "mksh", "fish", "busybox"}
CODE_INTERPRETERS = {"perl", "ruby", "node", "php"}
PYTHON_NAME = re.compile(r"^python[\d.]*$")
INLINE_LETTERS = {"shell": "c", "python": "cm", "perl": "eE", "ruby": "e", "node": "ep", "php": "r"}
INLINE_LONG_OPTIONS = {"--eval", "--command", "--print", "--version", "--help"}
STDIN_SCRIPT_LETTER = "s"
STDIN_WORD = "-"
SOURCING_PROGRAMS = {"eval", "source", "."}
PASS_THROUGH_PROGRAMS = {"env", "command", "exec", "nohup", "time", "nice", "stdbuf", "setsid", "timeout", "builtin"}
ASSIGNED = re.compile(r"^[A-Za-z_]\w*=")
SUBSTITUTION_OPENERS = ("$(", "<(", "`")
PROCESS_SUBSTITUTION = "<("
INPUT_REDIRECTION = "<"
GROUPING_EDGES = "(){} \t"
GROUP_OPENERS = "({"
GROUP_CLOSERS = ")}"
MAX_DOWNLOAD_DEPTH = 4
SCOOP_GLOBAL = "installs for every user ({program})"


def names_elevating_program(word: str) -> str:
    name = word.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower().removesuffix(".exe")
    return name if name in ELEVATING_NAMES else ""


def escalation_in_text(text: str) -> str:
    if RUN_AS_VERB.search(text):
        return RUNS_AS_ADMINISTRATOR
    return MACOS_ADMINISTRATOR_REASON if MACOS_ADMINISTRATOR.search(text) else ""


def mentions_elevation_loosely(text: str) -> bool:
    return bool(WRITTEN_SCRIPT_MENTION.search(text))


def names_protected_windows_folder(word: str) -> bool:
    return bool(PROTECTED_WINDOWS_FOLDER.search(word))


def place_reason(place: str) -> str:
    return WINDOWS_PROTECTED_PLACE.format(path=place) if names_protected_windows_folder(place) else ""


def has_local_scope(arguments: list[str]) -> bool:
    lowered = [word.lower() for word in arguments]
    for index, word in enumerate(lowered):
        if word.startswith(SCOPE_OPTION + ":") and word.split(":", 1)[1] in LOCAL_SCOPES:
            return True
        if word == SCOPE_OPTION and index + 1 < len(lowered) and lowered[index + 1] in LOCAL_SCOPES:
            return True
    return False


def names_system_hive_when_changing(program: str, arguments: list[str]) -> bool:
    if program == admin.REG_PROGRAM:
        return bool(admin.windows_reason(program, arguments))
    return program in REGISTRY_CHANGING_PROGRAMS and any(admin.names_system_hive(word) for word in arguments)


def windows_reason(program: str, arguments: list[str]) -> str:
    if program in WINDOWS_SERVICE_PROGRAMS:
        return admin.service_reason(program, arguments)
    if program == SCOOP_PROGRAM:
        return SCOOP_GLOBAL.format(program=program) if admin.GLOBAL_FLAGS & set(arguments) else ""
    if program in SCOPED_PROGRAMS and has_local_scope(arguments):
        return ""
    if program in WINDOWS_ADMIN_PROGRAMS:
        return NEEDS_ADMINISTRATOR.format(program=program)
    if names_system_hive_when_changing(program, arguments):
        return admin.SYSTEM_REGISTRY
    return ""


def option_values(arguments: list[str], names: tuple[str, ...]) -> list[str]:
    found = []
    for index, word in enumerate(arguments):
        for name in names:
            if word == name and index + 1 < len(arguments):
                found.append(arguments[index + 1])
            elif word.startswith(name + "="):
                found.append(word[len(name) + 1:])
            elif len(name) == 2 and word.startswith(name) and len(word) > 2 and word[2] != "=":
                found.append(word[2:])
    return found


def expanded_source(source: str) -> str:
    started = KNOWN_SOURCE_STARTS.match(source)
    if not started:
        return source
    lead = started.group(0).rstrip("/")
    base = str(Path.home()) if "HOME" in lead or lead == "~" else os.getcwd()
    return base + source[len(lead):]


def normalised_host_path(source: str) -> str:
    absolute = source if source.startswith(HOST_ROOT) else os.path.join(os.getcwd(), source)
    return posixpath.normpath(LEADING_SLASHES.sub(HOST_ROOT, absolute))


def is_sensitive_host_path(path: str) -> bool:
    if path == HOST_ROOT:
        return True
    places = SENSITIVE_HOST_PLACES + CONTAINER_SOCKETS
    return any(path == place or path.startswith(place + "/") or place.startswith(path + "/") for place in places)


def names_sensitive_host_place(source: str) -> bool:
    expanded = expanded_source(source)
    if any(mark in expanded for mark in UNKNOWN_SOURCE_MARKS):
        return True
    if not expanded.startswith((HOST_ROOT, ".")):
        return False
    path = normalised_host_path(expanded)
    return is_sensitive_host_path(path) or is_sensitive_host_path(os.path.realpath(path))


def mount_parts(value: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for part in value.split(","):
        key, _equals, setting = part.strip().partition("=")
        found.setdefault(key.lower(), []).append(setting)
    return found


def mount_sources(value: str) -> list[str]:
    parts = mount_parts(value)
    return [setting for key in MOUNT_SOURCE_KEYS for setting in parts.get(key, [])]


def mount_devices(value: str) -> list[str]:
    return [setting.partition("=")[2] for setting in mount_parts(value).get(MOUNT_VOLUME_OPTION, [])
            if setting.partition("=")[0].lower() == VOLUME_DEVICE_KEY]


def is_host_device(device: str) -> bool:
    return device.startswith(HOST_ROOT) or names_sensitive_host_place(device)


def mounts_sensitive_host_place(arguments: list[str]) -> bool:
    volumes = [value.split(":", 1)[0] for value in option_values(arguments, CONTAINER_VOLUME_OPTIONS)]
    mounts = option_values(arguments, (CONTAINER_MOUNT_OPTION,))
    sources = volumes + [source for value in mounts for source in mount_sources(value)]
    devices = [device for value in mounts for device in mount_devices(value)]
    return any(names_sensitive_host_place(source) for source in sources if source) or any(
        is_host_device(device) for device in devices)


def volume_device_reaches_host(arguments: list[str]) -> bool:
    settings = option_values(arguments, CONTAINER_VOLUME_OPTION_NAMES)
    return any(is_host_device(setting.partition("=")[2]) for setting in settings
               if setting.partition("=")[0].lower() == VOLUME_DEVICE_KEY)


def is_privileged(arguments: list[str]) -> bool:
    return any(word == CONTAINER_PRIVILEGED or (
        word.startswith(CONTAINER_PRIVILEGED + "=") and word.split("=", 1)[1].lower() not in CONTAINER_FALSE_VALUES)
        for word in arguments)


def shares_host_namespace(arguments: list[str]) -> bool:
    return any(value.lower() == CONTAINER_HOST for value in option_values(arguments, CONTAINER_HOST_NAMESPACES))


def adds_unsafe_capability(arguments: list[str]) -> bool:
    added = [name.strip().upper().removeprefix(CAPABILITY_PREFIX)
             for value in option_values(arguments, (CONTAINER_CAPABILITY,)) for name in value.split(",")]
    return any(name and name not in CONTAINER_SAFE_CAPABILITIES for name in added)


def passes_devices(arguments: list[str]) -> bool:
    return any(word in CONTAINER_DEVICE_OPTIONS or word.startswith(tuple(option + "=" for option in
                                                                         CONTAINER_DEVICE_OPTIONS))
               for word in arguments)


def creates_host_volume(arguments: list[str]) -> bool:
    words = [word.lower() for word in arguments]
    if CONTAINER_VOLUME_WORD not in words:
        return False
    after = words[words.index(CONTAINER_VOLUME_WORD) + 1:]
    return bool(after) and after[0] == CONTAINER_CREATING and volume_device_reaches_host(arguments)


def container_reason(program: str, arguments: list[str]) -> str:
    if program not in CONTAINER_RUNNERS:
        return ""
    if creates_host_volume(arguments):
        return CONTAINER_ESCAPE.format(program=program)
    if not CONTAINER_STARTING_WORDS & set(arguments):
        return ""
    if (is_privileged(arguments) or shares_host_namespace(arguments) or adds_unsafe_capability(arguments)
            or passes_devices(arguments) or mounts_sensitive_host_place(arguments)):
        return CONTAINER_ESCAPE.format(program=program)
    return ""


def systemd_run_reason(arguments: list[str]) -> str:
    other_user = bool(option_values(arguments, SYSTEMD_UID_OPTION)) or any(
        value.lower().startswith(SYSTEMD_USER_PROPERTY) for value in option_values(arguments, SYSTEMD_PROPERTY_OPTIONS))
    return POLKIT_RUN.format(program=SYSTEMD_RUN) if other_user or SYSTEMD_USER_OPTION not in arguments else ""


def uses_system_bus(program: str, arguments: list[str]) -> bool:
    if SESSION_BUS_OPTIONS & set(arguments):
        return False
    return SYSTEM_BUS_BY_DEFAULT[program] or SYSTEM_BUS_OPTION in arguments


def polkit_reason(program: str, arguments: list[str]) -> str:
    if program == SYSTEMD_RUN:
        return systemd_run_reason(arguments)
    if program == MACHINECTL:
        named = admin.non_options(arguments)
        return POLKIT_SHELL.format(program=program) if named and named[0] in MACHINECTL_SHELLS else ""
    if program in SYSTEM_BUS_BY_DEFAULT and uses_system_bus(program, arguments):
        changes_unit = any(UNIT_CHANGING_METHOD.search(word) for word in arguments)
        return POLKIT_UNIT.format(program=program) if changes_unit else ""
    return ""


def winget_reason(program: str, arguments: list[str]) -> str:
    if program != WINGET_PROGRAM:
        return ""
    scopes = [value.lower() for value in option_values([word.lower() for word in arguments], WINGET_SCOPE)]
    return NEEDS_ADMINISTRATOR.format(program=program) if MACHINE_SCOPE in scopes else ""


def git_setting_reason(program: str, arguments: list[str]) -> str:
    if program != admin.GIT_PROGRAM or GIT_CONFIG_WORD not in arguments:
        return ""
    values = admin.non_options(arguments[arguments.index(GIT_CONFIG_WORD) + 1:])
    named = next((name for name in (names_elevating_program(value.lstrip("!").split()[0])
                                    for value in values if value.lstrip("!").split()) if name), "")
    return GIT_SETTING_ELEVATES.format(program=named) if named else ""


def osascript_code(arguments: list[str]) -> list[str]:
    code, index = [], 0
    while index < len(arguments):
        word = arguments[index]
        if word == OSASCRIPT_CODE_OPTION and index + 1 < len(arguments):
            code.append(arguments[index + 1])
        index += 2 if word == OSASCRIPT_CODE_OPTION or word in OSASCRIPT_VALUE_OPTIONS else 1
    return code


def osascript_reason(program: str, arguments: list[str]) -> str:
    if program != OSASCRIPT_PROGRAM:
        return ""
    code = osascript_code(arguments)
    return UNREAD_APPLESCRIPT_REASON if not code or any(UNREAD_APPLESCRIPT.search(text) for text in code) else ""


def run_reason(program: str, arguments: list[str]) -> str:
    if program in ELEVATING_PROGRAMS:
        return admin.USES.format(program=program)
    if program in AUTO_ELEVATING_PROGRAMS:
        return AUTO_ELEVATING.format(program=program)
    return (windows_reason(program, arguments) or winget_reason(program, arguments)
            or osascript_reason(program, arguments)
            or container_reason(program, arguments) or polkit_reason(program, arguments)
            or git_setting_reason(program, arguments) or admin.remote_reason(program, arguments))


def renamed_elevation(names: list[str]) -> str:
    named = next((name for name in map(names_elevating_program, names) if name), "")
    return admin.MAY_USE.format(program=named) if named else ""


def is_windows_shaped(text: str, platform: str) -> bool:
    return platform == "win32" or bool(WINDOWS_SHAPED.search(text))


def windows_normalised(text: str) -> str:
    joined = QUOTED_JOIN.sub("", text)
    return UNICODE_DASHES.sub("-", WINDOWS_ESCAPES.sub("", joined)).replace("\\", "/").lower()


def built_program_reason(normalised: str) -> str:
    return UNKNOWN_PROGRAM if BUILT_PROGRAM.search(normalised) else ""


def has_unsafe_verb(normalised: str) -> bool:
    return any(found.strip(VERB_EDGES) not in SAFE_VERBS for found in VERB_VALUE.findall(normalised))


def is_encoded_option_name(name: str) -> bool:
    return name == ENCODED_COMMAND_SHORT or ENCODED_COMMAND_NAME.startswith(name)


def runs_encoded_powershell(normalised: str) -> bool:
    if INVOKES_CODE.search(normalised) and DECODES_BASE64 in normalised:
        return True
    return bool(POWERSHELL_NAMED.search(normalised)) and any(
        is_encoded_option_name(name) for name in OPTION_WORD.findall(normalised))


def windows_text_reason(text: str) -> str:
    normalised = windows_normalised(text)
    if RUN_AS_VERB.search(normalised):
        return RUNS_AS_ADMINISTRATOR
    if has_unsafe_verb(normalised):
        return UNREADABLE_VERB
    if STARTS_PROCESS.search(normalised) and SPLATTED.search(normalised):
        return SPLATTED_START
    if HIJACK_KEYS.search(normalised):
        return HIJACKS_AUTO_ELEVATION
    if CLASSES_KEY in normalised and REGISTRY_WRITE.search(normalised):
        return CLASSES_CHANGED
    if ENVIRONMENT_HIJACK.search(normalised):
        return ENVIRONMENT_CHANGED
    if SYSTEM_TASK_RUN.search(normalised):
        return SYSTEM_TASK
    if SHELL_EXECUTE.search(normalised):
        return SHELL_EXECUTED
    named = AUTO_ELEVATING_NAMED.search(normalised)
    if named:
        return AUTO_ELEVATING.format(program=named.group(1))
    if INVOKES_CODE.search(normalised) and FETCHES_CODE.search(normalised):
        return DOWNLOADED_AND_RUN_DIRECTLY
    return ""


def encoded_powershell_reason(text: str) -> str:
    return ENCODED_POWERSHELL if runs_encoded_powershell(windows_normalised(text)) else ""


def shim_definition_reason(text: str) -> str:
    found = SHIM_DEFINITION.search(text)
    return SHIM_DEFINED.format(name=next(name for name in found.groups() if name)) if found else ""


def program_folders(home: Path, environ=os.environ) -> list[Path]:
    entries = [os.path.expanduser(entry) for entry in environ.get("PATH", "").split(os.pathsep) if entry]
    named = [Path(entry) for entry in entries if os.path.isabs(entry)]
    return [admin.real_place(str(place)) for place in [*named, *(Path(home) / name for name in HOME_PROGRAM_FOLDERS)]]


def is_shim(place: Path, folders: list[Path]) -> bool:
    name = place.name.lower().removesuffix(".exe")
    return name in SHIM_NAMES and admin.real_place(str(place.parent)) in folders


def shim_place_reason(places: list[Path], home: Path) -> str:
    folders = program_folders(home)
    planted = next((place for place in places if is_shim(place, folders)), None)
    return SHIM_PLANTED.format(name=planted.name) if planted is not None else ""


def opener_at(text: str, index: int) -> str:
    return next((opener for opener in SUBSTITUTION_OPENERS if text.startswith(opener, index)), "")


def closing_index(text: str, start: int, opener: str) -> int:
    if opener == "`":
        found = text.find("`", start)
        return found if found >= 0 else len(text)
    depth, quote, index = 1, "", start
    while index < len(text):
        character = text[index]
        if quote:
            quote = "" if character == quote else quote
        elif character in "'\"":
            quote = character
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if not depth:
                return index
        index += 1
    return len(text)


def substitution_bodies(text: str) -> list[tuple[str, str]]:
    found, index, quote = [], 0, ""
    while index < len(text):
        character = text[index]
        if quote == "'":
            quote = "" if character == "'" else quote
            index += 1
            continue
        opener = opener_at(text, index)
        if opener:
            end = closing_index(text, index + len(opener), opener)
            found.append((opener, text[index + len(opener):end]))
            index = end + 1
            continue
        if character == "'" and not quote:
            quote = "'"
        elif character == '"':
            quote = "" if quote == '"' else '"'
        index += 1
    return found


def split_word_or_break(text: str, index: int) -> tuple[str, int]:
    if text.startswith("||", index) or text.startswith("&&", index):
        return "chain", 2
    if text.startswith("|&", index):
        return "pipe", 2
    character = text[index]
    if character == "|":
        return "pipe", 1
    if character in ";\n":
        return "chain", 1
    if character == "&" and text[index - 1:index] not in ("<", ">") and text[index + 1:index + 2] != ">":
        return "chain", 1
    return "", 0


def pipelines(text: str) -> list[list[str]]:
    found, stages, current, depth, quote, index = [], [], "", 0, "", 0
    while index < len(text):
        character = text[index]
        if quote:
            if character == "\\" and quote != "'":
                current, index = current + text[index:index + 2], index + 2
                continue
            quote = "" if character == quote else quote
            current, index = current + character, index + 1
            continue
        if character == "\\":
            current, index = current + text[index:index + 2], index + 2
            continue
        if character in "'\"`":
            quote, current, index = character, current + character, index + 1
            continue
        depth += 1 if character in GROUP_OPENERS else -1 if character in GROUP_CLOSERS and depth else 0
        kind, size = split_word_or_break(text, index) if not depth else ("", 0)
        if kind:
            stages.append(current)
            if kind == "chain":
                found.append(stages)
                stages = []
            current, index = "", index + size
            continue
        current, index = current + character, index + 1
    found.append(stages + [current])
    return [[stage.strip() for stage in pipeline if stage.strip()] for pipeline in found if any(
        stage.strip() for stage in pipeline)]


def stage_words(stage: str) -> list[str]:
    words, current, depth, quote = [], "", 0, ""
    for character in stage:
        if quote:
            quote = "" if character == quote else quote
        elif character in "'\"`":
            quote = character
        elif character == "(":
            depth += 1
        elif character == ")" and depth:
            depth -= 1
        elif character.isspace() and not depth:
            if current:
                words.append(current)
            current = ""
            continue
        current += character
    return words + ([current] if current else [])


def bare(word: str) -> str:
    return word.replace("\\", "").strip("'\"")


def bare_name(word: str) -> str:
    return bare(word).rsplit("/", 1)[-1].lower()


def program_index(words: list[str]) -> int:
    index = 0
    while index < len(words):
        name = bare_name(words[index])
        if ASSIGNED.match(bare(words[index])) or name in PASS_THROUGH_PROGRAMS or (
                index and bare_name(words[index - 1]) in PASS_THROUGH_PROGRAMS and (
                    words[index].startswith("-") or bare(words[index]).replace(".", "").isdigit())):
            index += 1
            continue
        return index
    return len(words)


def interpreter_kind(name: str) -> str:
    if name in SHELL_INTERPRETERS:
        return "shell"
    if PYTHON_NAME.match(name):
        return "python"
    return name if name in CODE_INTERPRETERS else ""


def has_inline_code(kind: str, arguments: list[str]) -> bool:
    for word in arguments:
        plain = bare(word)
        if plain in INLINE_LONG_OPTIONS:
            return True
        if plain.startswith("-") and not plain.startswith("--") and set(plain[1:]) & set(INLINE_LETTERS[kind]):
            return True
    return False


def runs_input_as_code(words: list[str]) -> bool:
    index = program_index(words)
    kind = interpreter_kind(bare_name(words[index])) if index < len(words) else ""
    if not kind or has_inline_code(kind, words[index + 1:]):
        return False
    for word in words[index + 1:]:
        plain = bare(word)
        if plain == STDIN_WORD or (kind == "shell" and plain.startswith("-") and not plain.startswith("--")
                                   and STDIN_SCRIPT_LETTER in plain[1:]):
            return True
        if plain.startswith(INPUT_REDIRECTION):
            continue
        if not plain.startswith("-"):
            return False
    return True


def downloads_in(text: str, depth: int) -> bool:
    if depth > MAX_DOWNLOAD_DEPTH:
        return False
    for pipeline in pipelines(text.strip(GROUPING_EDGES)):
        for stage in pipeline:
            words = stage_words(stage.strip(GROUPING_EDGES))
            index = program_index(words)
            if index < len(words) and bare_name(words[index]) in DOWNLOADING_PROGRAMS:
                return True
            if any(downloads_in(body, depth + 1) for _opener, body in substitution_bodies(stage)):
                return True
            if words and words[0].startswith(("(", "{")) and downloads_in(stage, depth + 1):
                return True
    return False


def substitution_downloads(word: str, depth: int, openers: tuple[str, ...] = SUBSTITUTION_OPENERS) -> bool:
    return any(opener in openers and downloads_in(body, depth + 1) for opener, body in substitution_bodies(word))


def first_operand(words: list[str]) -> str:
    return next((word for word in words if not bare(word).startswith("-")), "")


def stage_runs_download(words: list[str], depth: int) -> bool:
    index = program_index(words)
    if index >= len(words):
        return False
    program, arguments = bare_name(words[index]), words[index + 1:]
    if words[index].startswith(("$(", "`")) and substitution_downloads(words[index], depth):
        return True
    if program in SOURCING_PROGRAMS:
        return any(substitution_downloads(word, depth) for word in arguments)
    kind = interpreter_kind(program)
    if not kind:
        return False
    if has_inline_code(kind, arguments):
        return any(substitution_downloads(word, depth, ("$(", "`")) or (
            kind == "shell" and downloads_and_runs(bare(word), depth + 1)) for word in arguments)
    script = first_operand(arguments)
    if script.startswith(PROCESS_SUBSTITUTION) and substitution_downloads(script, depth):
        return True
    redirected = [following for word, following in zip(arguments, arguments[1:]) if word == INPUT_REDIRECTION]
    return runs_input_as_code(words) and any(substitution_downloads(word, depth) for word in redirected)


def pipeline_runs_download(stages: list[list[str]], depth: int) -> bool:
    for position, words in enumerate(stages):
        index = program_index(words)
        fetches = index < len(words) and (bare_name(words[index]) in DOWNLOADING_PROGRAMS or any(
            substitution_downloads(word, depth) for word in words) or (
            words[0].startswith(("(", "{")) and downloads_in(" ".join(words), depth + 1)))
        if fetches and any(runs_input_as_code(later) for later in stages[position + 1:] if later):
            return True
    return False


def downloads_and_runs(text: str, depth: int = 0) -> bool:
    if depth > MAX_DOWNLOAD_DEPTH:
        return False
    for pipeline in pipelines(text):
        stages = [stage_words(stage) for stage in pipeline]
        if pipeline_runs_download(stages, depth) or any(stage_runs_download(words, depth) for words in stages if words):
            return True
    return False


def download_reason(text: str) -> str:
    return DOWNLOADED_AND_RUN_DIRECTLY if downloads_and_runs(text) else ""
