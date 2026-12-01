import getpass
import os
import re
import sys
import tempfile
from pathlib import Path

ESCALATING_PROGRAMS = {"sudo", "su", "doas", "pkexec", "run0", "sudoedit", "gksudo", "gksu", "kdesu", "kdesudo",
                       "gsudo", "runas", "runuser", "sg", "newgrp", "calife"}
NAMED_ESCALATIONS = ("sudo", "su", "doas", "pkexec", "run0", "sudoedit", "gksudo", "gksu", "kdesu", "kdesudo", "gsudo",
                     "runas")
ESCALATION_MENTION = re.compile(r"(?<![\w.%$-])(" + "|".join(NAMED_ESCALATIONS) + r")(?:\.exe)?(?![\w.-])",
                                re.IGNORECASE)

HELP_WORDS = {"help", "--help", "-h", "-?", "/?", "--version", "-v", "-V", "version"}
PACKAGE_LOOKING = {
    "apt": {"list", "search", "show", "showsrc", "policy", "depends", "rdepends", "changelog", "madison", "download"},
    "apt-get": {"download", "changelog", "source"},
    "aptitude": {"search", "show", "why", "why-not", "versions", "download", "changelog"},
    "dnf": {"list", "info", "search", "provides", "whatprovides", "repolist", "repoquery", "check-update", "deplist",
            "download"},
    "yum": {"list", "info", "search", "provides", "whatprovides", "repolist", "check-update", "deplist"},
    "zypper": {"search", "se", "info", "if", "list-updates", "lu", "repos", "lr", "packages", "pa", "patches",
               "patterns", "products", "what-provides", "wp"},
    "snap": {"list", "info", "find", "search", "connections", "services", "changes", "change", "tasks", "warnings",
             "known", "interfaces", "aliases", "logs", "get"},
    "winget": {"list", "ls", "search", "find", "show", "view", "export", "hash", "validate", "features", "--info"},
    "choco": {"list", "search", "find", "info", "outdated"},
    "apk": {"info", "search", "list", "policy", "dot", "stats", "audit"},
    "pkg": {"info", "search", "query", "audit", "which", "stats"},
    "port": {"search", "info", "installed", "list", "deps", "contents", "variants", "outdated", "provides", "location"},
    "pamac": {"search", "info", "list", "checkupdates", "clone"},
    "xbps-install": set(),
    "xbps-remove": set(),
    "dpkg-reconfigure": set(),
    "eopkg": {"search", "info", "list-installed", "li", "list-available", "la"},
}
PACMAN_LIKE = {"pacman", "yay", "paru"}
PACMAN_CHANGING_OPERATIONS = set("SRUD")
PACMAN_CHANGING_LONG = {"--sync", "--remove", "--upgrade", "--database"}
PACMAN_QUERY_LETTERS = set("silgpqv")
PACMAN_REFRESH_LETTERS = set("yuwc")
HELPERS_UPGRADING_ALONE = {"yay", "paru"}
DPKG_CHANGING_LETTERS = set("irPA")
DPKG_CHANGING_OPTIONS = {"--install", "--remove", "--purge", "--configure", "--unpack", "--triggers-only",
                         "--set-selections", "--clear-selections", "--update-avail", "--merge-avail", "--clear-avail",
                         "--forget-old-unavail", "--add-architecture", "--remove-architecture", "--record-avail"}
RPM_CHANGING_LETTERS = set("iUFe")
RPM_CHANGING_OPTIONS = {"--install", "--upgrade", "--freshen", "--erase", "--import", "--initdb", "--rebuilddb",
                        "--setperms", "--setugids", "--restore", "--reinstall"}
ALTERNATIVES_CHANGING = {"--install", "--set", "--remove", "--remove-all", "--auto", "--config", "--all",
                         "--set-selections"}
FLATPAK_CHANGING = {"install", "uninstall", "remove", "update", "upgrade", "remote-add", "remote-delete",
                    "remote-modify", "override", "repair", "mask", "pin", "config", "permission-set",
                    "permission-remove", "permission-reset"}
SYSTEM_SCOPE, USER_SCOPE = "--system", "--user"
GLOBAL_FLAGS = {"-g", "--global"}

SERVICE_LOOKING = {
    "systemctl": {"status", "show", "cat", "list-units", "list-unit-files", "list-sockets", "list-timers", "list-jobs",
                  "list-dependencies", "list-machines", "list-automounts", "list-paths", "is-active", "is-enabled",
                  "is-failed", "is-system-running", "get-default", "show-environment"},
    "launchctl": {"list", "print", "print-cache", "print-disabled", "blame", "managerpid", "manageruid",
                  "managername", "error"},
    "service": {"--status-all"},
    "systemd-run": set(),
}
SERVICE_STATUS_WORD = "status"
SERVICE_PROGRAM = "service"
SERVICE_ALWAYS = {"rc-service", "rc-update", "update-rc.d", "chkconfig", "new-service", "set-service",
                  "remove-service", "start-service", "sasv", "stop-service", "spsv", "restart-service",
                  "suspend-service", "resume-service"}
SC_CHANGING = {"create", "config", "delete", "start", "stop", "pause", "continue", "failure", "sdset", "description",
               "privs", "sidtype", "triggerinfo", "control"}
NET_SERVICE_WORDS = {"start", "stop", "pause", "continue"}
NET_USER_WORDS = {"user", "localgroup", "group", "accounts"}
NET_SHARE_WORD = "share"
SETTING_PREFIX = "set-"
SETTING_TOOLS = {"hostnamectl", "timedatectl", "localectl"}

DISK_PROGRAMS = {"umount", "fdisk", "sfdisk", "cfdisk", "gdisk", "sgdisk", "parted", "partprobe", "wipefs", "losetup",
                 "cryptsetup", "mdadm", "mkswap", "swapon", "swapoff", "blkdiscard", "hdparm", "tune2fs", "resize2fs",
                 "e2fsck", "fsck", "xfs_repair", "xfs_growfs", "lvcreate", "lvremove", "lvextend", "lvresize",
                 "lvreduce", "vgcreate", "vgremove", "vgextend", "pvcreate", "pvremove", "pvmove", "mke2fs", "mkdosfs",
                 "diskpart", "format", "format-volume", "clear-disk", "initialize-disk", "new-partition",
                 "remove-partition", "resize-partition", "set-partition", "set-disk", "mount-diskimage",
                 "dismount-diskimage", "mountvol"}
DISK_PREFIXES = ("mkfs", "fsck.", "mount.", "umount.")
MOUNT_PROGRAM = "mount"
DISK_LOOKING = {"zfs": {"list", "get"}, "zpool": {"list", "status", "get", "iostat", "history"},
                "diskutil": {"list", "info", "activity"}}

POWER_PROGRAMS = {"shutdown", "reboot", "poweroff", "halt", "telinit", "stop-computer", "restart-computer", "kexec"}
INIT_PROGRAM = "init"

USER_PROGRAMS = {"useradd", "userdel", "usermod", "adduser", "deluser", "addgroup", "delgroup", "groupadd", "groupdel",
                 "groupmod", "passwd", "chpasswd", "chage", "gpasswd", "vipw", "vigr", "visudo", "newusers", "chsh",
                 "chfn", "smbpasswd", "sysadminctl", "new-localuser", "remove-localuser", "set-localuser",
                 "disable-localuser", "enable-localuser", "rename-localuser", "add-localgroupmember",
                 "remove-localgroupmember", "new-localgroup", "remove-localgroup"}
DSCL_LOOKING = {"-read", "-list", "-search", "-readall", "-readpl"}

FIREWALL_PROGRAMS = {"iptables", "ip6tables", "iptables-restore", "ip6tables-restore", "iptables-legacy",
                     "iptables-nft", "ebtables", "arptables", "nft", "ufw", "netsh", "firewall-cmd", "pfctl", "ipfw",
                     "ifup", "ifdown", "ifenslave", "wg-quick"}
NETWORK_CHANGING_WORDS = {
    "ip": {"add", "del", "delete", "set", "change", "replace", "flush", "append", "prepend", "exec"},
    "route": {"add", "del", "delete", "change", "flush"},
    "nmcli": {"add", "modify", "delete", "up", "down", "connect", "disconnect", "reload", "on", "off", "edit",
              "import", "set", "clone", "migrate"},
    "tc": {"add", "del", "delete", "change", "replace", "link"},
    "brctl": {"addbr", "delbr", "addif", "delif", "setageing", "stp"},
    "wg": {"set", "setconf", "addconf", "syncconf"},
    "iw": {"set", "connect", "disconnect", "del", "add"},
}
IFCONFIG_PROGRAM = "ifconfig"
POWERSHELL_NETWORK = re.compile(r"^(new|set|remove|enable|disable|restart|rename|add|reset)-(net|dnsclient)")

KERNEL_PROGRAMS = {"modprobe", "insmod", "rmmod", "depmod", "bcdedit", "bcdboot", "update-grub", "update-grub2",
                   "update-initramfs", "mkinitcpio", "dracut", "efibootmgr", "kernelstub", "dkms", "mokutil"}
KERNEL_PREFIXES = ("grub-", "grub2-")
BOOTCTL_LOOKING = {"status", "list", "is-installed"}
SYSCTL_PROGRAM = "sysctl"
SYSCTL_WRITING = {"-w", "--write", "-p", "--load", "--system"}

OWNERSHIP_PROGRAMS = {"chown", "takeown"}
CRONTAB_PROGRAM = "crontab"
CRONTAB_USER_OPTION = "-u"
REG_PROGRAM = "reg"
REG_CHANGING = {"add", "delete", "import", "restore", "load", "unload", "copy"}
REG_WHOLE_HIVE = {"import", "restore", "load", "unload"}
SYSTEM_HIVE = re.compile(r"^(registry::)?(hklm|hkey_local_machine)")
REGISTRY_READERS = {"get-item", "gi", "get-itemproperty", "gp", "get-itempropertyvalue", "gpv", "get-childitem", "gci",
                    "ls", "dir", "test-path", "get-acl", "reg"}
POLICY_PROGRAMS = {"set-executionpolicy", "set-mppreference", "add-mppreference", "remove-mppreference"}
WINDOWS_FEATURE_PROGRAMS = {"dism", "enable-windowsoptionalfeature", "disable-windowsoptionalfeature",
                            "add-windowscapability", "remove-windowscapability", "install-windowsfeature",
                            "uninstall-windowsfeature", "regedit", "wmic"}
SC_PROGRAM, SC_EXECUTABLE, NET_PROGRAM, DSCL_PROGRAM = "sc", "sc.exe", "net", "dscl"
BOOTCTL_PROGRAM, ALTERNATIVES_PROGRAM, FLATPAK_PROGRAM, SCOOP_PROGRAM = (
    "bootctl", "update-alternatives", "flatpak", "scoop")
DPKG_PROGRAM, RPM_PROGRAM = "dpkg", "rpm"

USES = "uses {program}"
MAY_USE = "may use {program}"
RUN_AS_ADMINISTRATOR = "runs as administrator (RunAs)"
RUN_AS = "runas"
PACKAGES = "changes system packages ({program})"
SERVICES = "manages system services ({program})"
DISKS = "mounts, formats or partitions disks ({program})"
POWER = "shuts down or restarts the computer ({program})"
USERS = "changes users, groups or passwords ({program})"
NETWORK = "changes the firewall or network settings ({program})"
KERNEL = "changes the kernel or boot settings ({program})"
OWNERSHIP = "changes who owns files ({program})"
OTHER_CRONTAB = "changes another user's crontab"
SYSTEM_REGISTRY = "changes the system part of the registry (HKLM)"
POLICY = "changes a system security setting ({program})"
WINDOWS_FEATURES = "changes Windows features or system settings ({program})"
SYSTEM_SETTINGS = "changes system settings ({program})"
OUTSIDE_HOME = "changes files outside your home folder: {path}"
WHOLE_FOLDER = "changes the whole of {path}"
UNKNOWN_FOLDER = "changes files where ArtyCode can't tell the folder: {path}"
DEVICE = "writes to a device: {path}"
OWN_SETTINGS = "changes ArtyCode's own settings: {path}"
UNREADABLE = "ArtyCode can't tell which programs this runs"
SCRIPT_READERS = re.compile(r"^(python[0-9.]*|pypy[0-9.]*|py|node|nodejs|deno|bun|ruby|perl|php|lua|sh|bash|zsh|dash|"
                            r"ksh|fish|pwsh|powershell|cmd|busybox)$")
FROM_INPUT_MARKS = {"-", "-s"}
POWERSHELL_PROGRAMS = {"pwsh", "powershell"}
ENCODED_COMMAND = "encodedcommand"
ENCODED_SHORT = "ec"
OPTION_LEADS = "-/"

WRITING_EVERY_ARGUMENT = {"rm", "rmdir", "unlink", "shred", "truncate", "touch", "mkdir", "chmod", "chgrp", "chattr",
                          "setfacl", "tee", "mv", "mkfifo", "mknod", "icacls", "cacls", "attrib", "del", "erase", "rd",
                          "md", "ren", "rename", "robocopy", "sc", "set-acl", "remove-item", "ri", "new-item", "ni",
                          "move-item", "mi", "move", "rename-item", "rni", "set-content", "add-content", "ac",
                          "clear-content", "clc", "out-file", "set-item", "si", "clear-item", "cli", "tee-object",
                          "new-itemproperty", "set-itemproperty", "sp", "remove-itemproperty", "rp"}
WRITING_LAST_ARGUMENT = {"cp", "ln", "install", "rsync", "scp", "copy", "xcopy", "copy-item", "cpi", "mklink"}
TARGET_DIRECTORY_OPTIONS = ("-t", "--target-directory")
IN_PLACE_EDITORS = {"sed", "perl"}
IN_PLACE_LETTER = "i"
IN_PLACE_OPTION = "--in-place"
DD_PROGRAM, DD_OUTPUT = "dd", "of="
OUTPUT_OPTIONS = {"curl": ("-o", "--output"), "wget": ("-O", "--output-document", "-P", "--directory-prefix"),
                  "unzip": ("-d",), "tar": ("-C", "--directory")}
TAR_PROGRAM, TAR_FILE_OPTION, TAR_FILE_LETTER = "tar", ("--file",), "f"
TAR_CREATING_LETTERS = set("cru")
TAR_CREATING_OPTIONS = {"--create", "--append", "--update"}
CHANGE_DIRECTORY = {"cd", "chdir", "pushd", "set-location", "sl"}
UNKNOWN_DIRECTORY_WORDS = {"-"}
POPD, PUSHD, HOME_MARK = "popd", "pushd", "~"
FOLDER_UNKNOWN_MARK = "%"
DEVICE_FOLDER = Path("/dev")
HARMLESS_DEVICES = {Path("/dev/null"), Path("/dev/stdout"), Path("/dev/stderr"), Path("/dev/tty"), Path("/dev/zero")}
DEVICE_DESCRIPTORS = Path("/dev/fd")
POSIX_TEMP_FOLDERS = ("/tmp", "/var/tmp", "/dev/shm")
TEMP_VARIABLES = ("TMPDIR", "TEMP", "TMP")
POSIX_SYSTEM_FOLDERS = ("/etc", "/usr", "/boot", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/sys",
                        "/proc", "/dev", "/run", "/System", "/Library", "/private/etc")
WINDOWS_SYSTEM_VARIABLES = ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
                            "ProgramData")


def escalation_named(command: str) -> str:
    found = ESCALATION_MENTION.search(command)
    return found.group(1).lower() if found else ""


def mention_reason(command: str) -> str:
    named = escalation_named(command)
    if not named:
        return ""
    return RUN_AS_ADMINISTRATOR if named == RUN_AS else MAY_USE.format(program=named)


def first_argument(arguments: list[str]) -> str:
    return next((word for word in arguments if not word.startswith("-")), "")


def short_letters(word: str) -> str:
    return word[1:] if word.startswith("-") and not word.startswith("--") else ""


def looks_only(arguments: list[str], looking: set[str]) -> bool:
    verb = first_argument(arguments)
    return not verb or verb in looking or verb in HELP_WORDS


def package_reason(program: str, arguments: list[str]) -> str:
    if program in PACKAGE_LOOKING:
        return "" if looks_only(arguments, PACKAGE_LOOKING[program]) else PACKAGES.format(program=program)
    if program in PACMAN_LIKE:
        return PACKAGES.format(program=program) if pacman_changes(program, arguments) else ""
    if program == DPKG_PROGRAM:
        return PACKAGES.format(program=program) if flags_change(arguments, DPKG_CHANGING_LETTERS,
                                                                  DPKG_CHANGING_OPTIONS) else ""
    if program == RPM_PROGRAM:
        return PACKAGES.format(program=program) if rpm_changes(arguments) else ""
    if program == ALTERNATIVES_PROGRAM:
        return PACKAGES.format(program=program) if ALTERNATIVES_CHANGING & set(arguments) else ""
    if program == FLATPAK_PROGRAM:
        return PACKAGES.format(program=program) if flatpak_changes_the_system(arguments) else ""
    if program == SCOOP_PROGRAM:
        return PACKAGES.format(program=program) if GLOBAL_FLAGS & set(arguments) else ""
    return ""


def pacman_changes(program: str, arguments: list[str]) -> bool:
    if not arguments and program in HELPERS_UPGRADING_ALONE:
        return True
    if PACMAN_CHANGING_LONG & {word.split("=", 1)[0] for word in arguments}:
        return True
    for word in arguments:
        letters = set(short_letters(word))
        operations = letters & PACMAN_CHANGING_OPERATIONS
        if not operations:
            continue
        only_looks = operations == {"S"} and bool(letters & PACMAN_QUERY_LETTERS) and not letters & PACMAN_REFRESH_LETTERS
        if not only_looks:
            return True
    return False


def flags_change(arguments: list[str], letters: set[str], options: set[str]) -> bool:
    return any(letters & set(short_letters(word)) or word.split("=", 1)[0] in options for word in arguments)


def rpm_changes(arguments: list[str]) -> bool:
    if RPM_CHANGING_OPTIONS & {word.split("=", 1)[0] for word in arguments}:
        return True
    first = next((short_letters(word) for word in arguments if short_letters(word)), "")
    return first[:1] in RPM_CHANGING_LETTERS


def flatpak_changes_the_system(arguments: list[str]) -> bool:
    if SYSTEM_SCOPE in arguments:
        return True
    return first_argument(arguments) in FLATPAK_CHANGING and USER_SCOPE not in arguments


def service_reason(program: str, arguments: list[str]) -> str:
    if program in SERVICE_ALWAYS:
        return SERVICES.format(program=program)
    if program == SC_PROGRAM:
        return SERVICES.format(program=SC_EXECUTABLE) if first_argument(arguments).lower() in SC_CHANGING else ""
    if program == NET_PROGRAM:
        return net_reason(first_argument(arguments).lower())
    if program in SETTING_TOOLS:
        changing = any(word.startswith(SETTING_PREFIX) for word in arguments)
        return SYSTEM_SETTINGS.format(program=program) if changing else ""
    if program not in SERVICE_LOOKING or USER_SCOPE in arguments:
        return ""
    if program == SERVICE_PROGRAM and SERVICE_STATUS_WORD in arguments:
        return ""
    return "" if looks_only(arguments, SERVICE_LOOKING[program]) else SERVICES.format(program=program)


def net_reason(verb: str) -> str:
    if verb in NET_SERVICE_WORDS:
        return SERVICES.format(program=NET_PROGRAM)
    if verb in NET_USER_WORDS:
        return USERS.format(program=NET_PROGRAM)
    return NETWORK.format(program=NET_PROGRAM) if verb == NET_SHARE_WORD else ""


def disk_reason(program: str, arguments: list[str]) -> str:
    if program in DISK_PROGRAMS or program.startswith(DISK_PREFIXES):
        return DISKS.format(program=program)
    if program == MOUNT_PROGRAM and arguments:
        return DISKS.format(program=program)
    if program in DISK_LOOKING and not looks_only(arguments, DISK_LOOKING[program]):
        return DISKS.format(program=program)
    return ""


def power_reason(program: str, arguments: list[str]) -> str:
    if program in POWER_PROGRAMS or (program == INIT_PROGRAM and arguments):
        return POWER.format(program=program)
    return ""


def user_reason(program: str, arguments: list[str]) -> str:
    if program in USER_PROGRAMS:
        return USERS.format(program=program)
    if program == DSCL_PROGRAM and not DSCL_LOOKING & set(arguments):
        return USERS.format(program=program)
    return ""


def network_reason(program: str, arguments: list[str]) -> str:
    if program in FIREWALL_PROGRAMS or POWERSHELL_NETWORK.match(program):
        return NETWORK.format(program=program)
    if program in NETWORK_CHANGING_WORDS and NETWORK_CHANGING_WORDS[program] & set(arguments):
        return NETWORK.format(program=program)
    if program == IFCONFIG_PROGRAM and len([word for word in arguments if not word.startswith("-")]) > 1:
        return NETWORK.format(program=program)
    return ""


def kernel_reason(program: str, arguments: list[str]) -> str:
    if program in KERNEL_PROGRAMS or program.startswith(KERNEL_PREFIXES):
        return KERNEL.format(program=program)
    if program == BOOTCTL_PROGRAM and not looks_only(arguments, BOOTCTL_LOOKING):
        return KERNEL.format(program=program)
    if program == SYSCTL_PROGRAM and (SYSCTL_WRITING & set(arguments) or any(
            "=" in word and not word.startswith("-") for word in arguments)):
        return KERNEL.format(program=program)
    return ""


def crontab_user(arguments: list[str]) -> str:
    for index, word in enumerate(arguments):
        if word == CRONTAB_USER_OPTION:
            return (arguments[index + 1:index + 2] or [""])[0]
        if word.startswith(CRONTAB_USER_OPTION) and not word.startswith("--"):
            return word[len(CRONTAB_USER_OPTION):]
    return ""


def current_user() -> str:
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return ""


def ownership_reason(program: str, arguments: list[str]) -> str:
    if program in OWNERSHIP_PROGRAMS:
        return OWNERSHIP.format(program=program)
    if program == CRONTAB_PROGRAM:
        named = crontab_user(arguments)
        return OTHER_CRONTAB if named and named != current_user() else ""
    return ""


def names_system_hive(word: str) -> bool:
    return bool(SYSTEM_HIVE.match(word.lower().lstrip("'\"")))


def windows_reason(program: str, arguments: list[str]) -> str:
    if program == REG_PROGRAM:
        verb = first_argument(arguments).lower()
        hive = verb in REG_WHOLE_HIVE or any(names_system_hive(word) for word in arguments)
        return SYSTEM_REGISTRY if verb in REG_CHANGING and hive else ""
    if program not in REGISTRY_READERS and any(names_system_hive(word) for word in arguments):
        return SYSTEM_REGISTRY
    if program in POLICY_PROGRAMS:
        return POLICY.format(program=program)
    if program in WINDOWS_FEATURE_PROGRAMS:
        return WINDOWS_FEATURES.format(program=program)
    return ""


REASON_FINDERS = (service_reason, package_reason, disk_reason, power_reason, user_reason, network_reason, kernel_reason,
                  ownership_reason, windows_reason)


def run_reason(program: str, arguments: list[str]) -> str:
    if program in ESCALATING_PROGRAMS:
        return USES.format(program=program)
    return next((reason for reason in (finder(program, arguments) for finder in REASON_FINDERS) if reason), "")


def is_encoded_option(word: str) -> bool:
    name = word.lstrip(OPTION_LEADS).lower()
    return word[:1] in OPTION_LEADS and bool(name) and (name == ENCODED_SHORT or ENCODED_COMMAND.startswith(name))


def hides_a_script(program: str, arguments: list[str], piped: bool) -> bool:
    if program in POWERSHELL_PROGRAMS and any(is_encoded_option(word) for word in arguments):
        return True
    if not piped or not SCRIPT_READERS.match(program):
        return False
    return not non_options(arguments) or bool(FROM_INPUT_MARKS & set(arguments))


def non_options(arguments: list[str]) -> list[str]:
    return [word for word in arguments if not word.startswith("-")]


def option_values(arguments: list[str], options: tuple[str, ...]) -> list[str]:
    values = []
    for index, word in enumerate(arguments):
        for option in options:
            if word == option:
                values += arguments[index + 1:index + 2]
            elif option.startswith("--") and word.startswith(option + "="):
                values.append(word.split("=", 1)[1])
            elif not option.startswith("--") and word.startswith(option) and len(word) > len(option):
                values.append(word[len(option):])
    return values


def edits_in_place(arguments: list[str]) -> bool:
    return any(IN_PLACE_LETTER in short_letters(word) or word.startswith(IN_PLACE_OPTION) for word in arguments)


def tar_creates(arguments: list[str]) -> bool:
    first = arguments[:1]
    bundled = first and not first[0].startswith("-") and TAR_CREATING_LETTERS & set(first[0])
    return bool(bundled or any(TAR_CREATING_LETTERS & set(short_letters(word)) for word in arguments)
                or TAR_CREATING_OPTIONS & set(arguments))


def tar_files(arguments: list[str]) -> list[str]:
    found = option_values(arguments, TAR_FILE_OPTION)
    for index, word in enumerate(arguments):
        letters = short_letters(word) or (word if index == 0 and not word.startswith("-") else "")
        if letters.endswith(TAR_FILE_LETTER):
            found += arguments[index + 1:index + 2]
    return found


def written_paths(program: str, arguments: list[str]) -> list[str]:
    if program in WRITING_EVERY_ARGUMENT:
        return non_options(arguments)
    if program in WRITING_LAST_ARGUMENT:
        targets = option_values(arguments, TARGET_DIRECTORY_OPTIONS)
        return targets or non_options(arguments)[-1:]
    if program in IN_PLACE_EDITORS:
        return non_options(arguments) if edits_in_place(arguments) else []
    if program == DD_PROGRAM:
        return [word[len(DD_OUTPUT):] for word in arguments if word.startswith(DD_OUTPUT)]
    found = option_values(arguments, OUTPUT_OPTIONS.get(program, ()))
    if program == TAR_PROGRAM and tar_creates(arguments):
        found += tar_files(arguments)
    return found


def directory_after(program: str, arguments: list[str]) -> str | None:
    if program == POPD:
        return None
    if program not in CHANGE_DIRECTORY:
        return ""
    target = first_argument(arguments)
    if UNKNOWN_DIRECTORY_WORDS & set(arguments) or (not target and program == PUSHD):
        return None
    return target or HOME_MARK


def real_place(path: str) -> Path:
    return Path(os.path.realpath(os.path.expanduser(path)))


def temporary_folders(environ=os.environ) -> list[Path]:
    named = [environ.get(variable, "") for variable in TEMP_VARIABLES]
    posix = list(POSIX_TEMP_FOLDERS) if sys.platform != "win32" else []
    return [real_place(folder) for folder in dict.fromkeys([tempfile.gettempdir(), *named, *posix]) if folder]


def system_folders(environ=os.environ) -> list[Path]:
    if sys.platform == "win32":
        return [real_place(environ[name]) for name in WINDOWS_SYSTEM_VARIABLES if environ.get(name)]
    return [Path(folder) for folder in POSIX_SYSTEM_FOLDERS]


def compared(place: Path) -> Path:
    return Path(os.path.normcase(str(place)))


def is_within(place: Path, folder: Path) -> bool:
    return compared(place).is_relative_to(compared(folder))


def is_inside(place: Path, folder: Path) -> bool:
    return is_within(place, folder) and compared(place) != compared(folder)


def is_system_place(place: Path) -> bool:
    return place == Path(place.anchor) or any(is_within(place, folder) for folder in system_folders())


def writable_folders(project: Path) -> list[Path]:
    project_place = real_place(str(project))
    own_project = [] if is_system_place(project_place) else [project_place]
    return [real_place(str(Path.home())), *temporary_folders(), *own_project]


def is_harmless_device(place: Path) -> bool:
    return place in HARMLESS_DEVICES or place.is_relative_to(DEVICE_DESCRIPTORS)


def place_reason(place: Path, project: Path, own_settings: list[Path]) -> str:
    if any(is_within(place, real_place(str(folder))) for folder in own_settings):
        return OWN_SETTINGS.format(path=place)
    if is_harmless_device(place):
        return ""
    if place.is_relative_to(DEVICE_FOLDER) and sys.platform != "win32":
        return DEVICE.format(path=place)
    folders = writable_folders(project)
    if any(is_inside(place, folder) for folder in folders):
        return ""
    if any(is_within(place, folder) for folder in folders):
        return WHOLE_FOLDER.format(path=place)
    return OUTSIDE_HOME.format(path=place)


def folder_reason(path: str, folder: Path | None, project: Path, own_settings: list[Path]) -> str:
    expanded = os.path.expanduser(path)
    if FOLDER_UNKNOWN_MARK in path or (folder is None and not os.path.isabs(expanded)):
        return UNKNOWN_FOLDER.format(path=path)
    place = real_place(expanded if os.path.isabs(expanded) else str(Path(folder) / expanded))
    return place_reason(place, project, own_settings)
