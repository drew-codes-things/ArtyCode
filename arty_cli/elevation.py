import re

from arty_cli import admin

EXTRA_ELEVATING_PROGRAMS = {"sudo-rs", "pfexec", "please", "ksu", "lxsu", "ktsuss", "beesu", "psexec", "psexec64",
                            "paexec", "nsudo", "nsudolg"}
ELEVATING_PROGRAMS = admin.ESCALATING_PROGRAMS | EXTRA_ELEVATING_PROGRAMS
ELEVATING_NAMES = ELEVATING_PROGRAMS | set(admin.NAMED_ESCALATIONS)
RUN_AS_VERB = re.compile(r"\bverb\b['\"]?\s*[:=]?\s*['\"]?runas\b|['\"]runas['\"]", re.IGNORECASE)
WRITTEN_SCRIPT_MENTION = re.compile(r"(?:(?<![A-Za-z0-9_.%$-])|(?<=\\[nrt]))(?:" + "|".join(sorted(ELEVATING_NAMES)) + r")"
                                    r"(?![\w.-])", re.IGNORECASE)
MACOS_ADMINISTRATOR = re.compile(r"with\s+administrator\s+privileges", re.IGNORECASE)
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
CONTAINER_HOST_PID = ("--pid", "host")
CONTAINER_CAPABILITY = "--cap-add"
CONTAINER_BROAD_CAPABILITIES = {"SYS_ADMIN", "CAP_SYS_ADMIN", "ALL", "CAP_ALL"}
CONTAINER_VOLUME_OPTIONS = ("-v", "--volume")
CONTAINER_MOUNT_OPTION = "--mount"
HOST_ROOT = "/"
ROOT_MOUNT_SOURCES = {"source=/", "src=/"}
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
MACOS_ADMINISTRATOR_REASON = "runs with administrator privileges"
NEEDS_ADMINISTRATOR = "needs administrator rights ({program})"
UNKNOWN_PROGRAM = "ArtyCode can't tell which program this runs, and it could be sudo"
DOWNLOADING_PROGRAMS = {"curl", "wget"}
DOWNLOADED_AND_RUN = "downloads a script and runs it: {path}"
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


def mounts_host_root(arguments: list[str]) -> bool:
    volumes = option_values(arguments, CONTAINER_VOLUME_OPTIONS)
    if any(value.split(":", 1)[0] == HOST_ROOT for value in volumes):
        return True
    mounts = [part.strip() for value in option_values(arguments, (CONTAINER_MOUNT_OPTION,))
              for part in value.split(",")]
    return any(part in ROOT_MOUNT_SOURCES for part in mounts)


def container_reason(program: str, arguments: list[str]) -> str:
    if program not in CONTAINER_RUNNERS or not CONTAINER_STARTING_WORDS & set(arguments):
        return ""
    privileged = any(word == CONTAINER_PRIVILEGED or (
        word.startswith(CONTAINER_PRIVILEGED + "=") and word.split("=", 1)[1].lower() not in CONTAINER_FALSE_VALUES)
        for word in arguments)
    host_pid = CONTAINER_HOST_PID[1] in option_values(arguments, (CONTAINER_HOST_PID[0],))
    capabilities = {value.upper() for value in option_values(arguments, (CONTAINER_CAPABILITY,))}
    broad = bool(capabilities & CONTAINER_BROAD_CAPABILITIES)
    if privileged or host_pid or broad or mounts_host_root(arguments):
        return CONTAINER_ESCAPE.format(program=program)
    return ""


def run_reason(program: str, arguments: list[str]) -> str:
    if program in ELEVATING_PROGRAMS:
        return admin.USES.format(program=program)
    return windows_reason(program, arguments) or container_reason(program, arguments) or admin.remote_reason(
        program, arguments)


def renamed_elevation(names: list[str]) -> str:
    named = next((name for name in map(names_elevating_program, names) if name), "")
    return admin.MAY_USE.format(program=named) if named else ""
