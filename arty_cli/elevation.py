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


def run_reason(program: str, arguments: list[str]) -> str:
    if program in ELEVATING_PROGRAMS:
        return admin.USES.format(program=program)
    return windows_reason(program, arguments)


def renamed_elevation(names: list[str]) -> str:
    named = next((name for name in map(names_elevating_program, names) if name), "")
    return admin.MAY_USE.format(program=named) if named else ""
