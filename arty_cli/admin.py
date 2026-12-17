import fnmatch
import getpass
import glob
import itertools
import os
import re
import shlex
import stat
import sys
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from arty_cli import settings

ESCALATING_PROGRAMS = {"sudo", "su", "doas", "pkexec", "run0", "sudoedit", "gksudo", "gksu", "kdesu", "kdesudo",
                       "gsudo", "runas", "runuser", "sg", "newgrp", "calife"}
NAMED_ESCALATIONS = ("sudo", "su", "doas", "pkexec", "run0", "sudoedit", "gksudo", "gksu", "kdesu", "kdesudo", "gsudo",
                     "runas")
ESCALATION_MENTION = re.compile(r"(?<![\w.%$-])(" + "|".join(NAMED_ESCALATIONS) + r")(?:\.exe)?(?![\w.-])",
                                re.IGNORECASE)

HELP_WORDS = {"help", "--help", "-h", "-?", "/?", "--version", "-v", "-V", "version"}
HELP_OPTIONS = {"--help", "--version"}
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
    "pkcon": {"search", "resolve", "get-details", "get-details-local", "get-files", "get-files-local", "get-updates",
              "get-update-detail", "get-packages", "get-categories", "get-depends", "get-requires", "what-provides",
              "get-repos", "get-distro-upgrades", "get-time", "get-roles", "get-transactions", "backend-details"},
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
SERVICE_ALL_STATUS = "--status-all"
SYSTEMCTL_PROGRAM = "systemctl"
SYSTEMCTL_POWER = {"reboot", "poweroff", "halt", "kexec", "suspend", "hibernate", "hybrid-sleep",
                   "suspend-then-hibernate", "soft-reboot", "emergency", "rescue"}
SYSTEMCTL_LATER = {"enable", "reenable", "link", "edit", "preset", "preset-all", "add-wants", "add-requires",
                   "set-property", "revert", "mask", "set-environment", "import-environment"}
OTHER_MACHINE_OPTIONS = ("-M", "--machine", "-H", "--host")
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
HOSTNAMECTL_PROGRAM = "hostnamectl"
HOSTNAMECTL_SETTING = {"hostname", "icon-name", "chassis", "deployment", "location"}
LOGINCTL_PROGRAM = "loginctl"
LOGINCTL_LOOKING = {"list-sessions", "list-users", "list-seats", "session-status", "show-session", "user-status",
                    "show-user", "seat-status", "show-seat"}
DBUS_PROGRAMS = {"dbus-send", "busctl", "gdbus", "qdbus", "qdbus6", "qdbus-qt5", "dbus-monitor"}
DBUS_SYSTEM_OPTIONS = {"--system", "-y"}
DBUS_LOOKING = {"list", "status", "monitor", "capture", "tree", "introspect", "get-property", "help", "--version"}
BUSCTL_PROGRAM, DBUS_SEND_PROGRAM = "busctl", "dbus-send"
SYSTEM_SERVICE_NAMES = ("org.freedesktop.login1", "org.freedesktop.systemd1", "org.freedesktop.PolicyKit1",
                        "org.freedesktop.UDisks2", "org.freedesktop.PackageKit", "org.freedesktop.NetworkManager",
                        "org.freedesktop.hostname1", "org.freedesktop.timedate1", "org.freedesktop.locale1",
                        "org.freedesktop.machine1", "org.freedesktop.Flatpak", "org.freedesktop.portal.Flatpak",
                        "org.freedesktop.import1", "org.freedesktop.resolve1", "org.freedesktop.network1",
                        "org.freedesktop.home1", "org.freedesktop.fwupd")

DISK_PROGRAMS = {"umount", "pmount", "pumount", "fdisk", "sfdisk", "cfdisk", "gdisk", "sgdisk", "parted", "partprobe",
                 "wipefs", "losetup",
                 "cryptsetup", "mdadm", "mkswap", "swapon", "swapoff", "blkdiscard", "hdparm", "tune2fs", "resize2fs",
                 "e2fsck", "fsck", "xfs_repair", "xfs_growfs", "lvcreate", "lvremove", "lvextend", "lvresize",
                 "lvreduce", "vgcreate", "vgremove", "vgextend", "pvcreate", "pvremove", "pvmove", "mke2fs", "mkdosfs",
                 "diskpart", "format", "format-volume", "clear-disk", "initialize-disk", "new-partition",
                 "remove-partition", "resize-partition", "set-partition", "set-disk", "mount-diskimage",
                 "dismount-diskimage", "mountvol"}
DISK_PREFIXES = ("mkfs", "fsck.", "mount.", "umount.")
MOUNT_PROGRAM = "mount"
DISK_LOOKING = {"zfs": {"list", "get"}, "zpool": {"list", "status", "get", "iostat", "history"},
                "diskutil": {"list", "info", "activity"}, "udisksctl": {"status", "info", "dump", "monitor"}}
ALWAYS_DISK_PROGRAMS = {"eject"}
GIO_PROGRAM, GIO_MOUNT = "gio", "mount"
GIO_MOUNT_LOOKING = {"-l", "--list", "-i", "--detail", "-o", "--monitor", "-h", "--help"}

SESSION_POWER_PROGRAMS = {"gnome-session-quit", "xfce4-session-logout", "cinnamon-session-quit", "mate-session-save",
                          "lxqt-leave", "lxsession-logout"}
SESSION_POWER_SERVICES = ("org.kde.Shutdown", "org.kde.ksmserver", "org.kde.LogoutPrompt", "org.gnome.SessionManager",
                          "org.xfce.SessionManager", "org.mate.SessionManager", "org.cinnamon.SessionManager")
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
    "route": {"add", "del", "delete", "change", "flush"},
    "tc": {"add", "del", "delete", "change", "replace", "link"},
    "brctl": {"addbr", "delbr", "addif", "delif", "setageing", "stp"},
    "wg": {"set", "setconf", "addconf", "syncconf"},
    "iw": {"set", "connect", "disconnect", "del", "add"},
}
NMCLI_PROGRAM = "nmcli"
NMCLI_VALUE_OPTIONS = {"-f", "--fields", "-g", "--get-values", "-e", "--escape", "-c", "--colors", "-m", "--mode", "-w",
                       "--wait"}
NMCLI_OBJECTS = ("general", "networking", "radio", "connection", "device", "agent", "monitor")
NMCLI_LOOKING = {"general": ("status", "permissions"), "networking": ("connectivity",), "radio": (),
                 "connection": ("show",), "device": ("status", "show", "lldp"), "agent": (), "monitor": ()}
NMCLI_SHOWING_ALONE = {"general": ("hostname", "logging"), "radio": ("all", "wifi", "wwan"), "device": ("wifi",)}
NMCLI_LISTING = "list"
NMCLI_DEVICE = "device"
NMCLI_WATCHING = "monitor"
BLUETOOTHCTL_PROGRAM = "bluetoothctl"
BLUETOOTHCTL_LOOKING = {"list", "show", "devices", "paired-devices", "info", "version"}
IFCONFIG_PROGRAM = "ifconfig"
IP_PROGRAM = "ip"
IP_VALUE_OPTIONS = {"-n", "-netns", "-f", "-family", "-rc", "-rcvbuf", "-l", "-loops"}
IP_BATCH_OPTIONS = {"-b", "-batch", "-force"}
IP_LOOKING_WORDS = ("show", "list", "lst")
IP_LOOKING_EXACT = {"get", "help", "l"}
IP_LOOKING_OBJECTS = {"monitor", "mon"}
MIN_IP_ABBREVIATION = 2
RESOLVECTL_PROGRAM = "resolvectl"
RESOLVECTL_SETTING = {"dns", "domain", "default-route", "llmnr", "mdns", "dnssec", "dnsovertls", "nta"}
RESOLVECTL_CHANGING = {"revert", "flush-caches", "reset-statistics", "reset-server-features", "log-level"}
RESOLVECTL_SETTING_WORDS = 3
RFKILL_PROGRAM = "rfkill"
RFKILL_CHANGING = {"block", "unblock", "toggle"}
POWERSHELL_NETWORK = re.compile(r"^(new|set|remove|enable|disable|restart|rename|add|reset)-(net|dnsclient)")

KERNEL_PROGRAMS = {"modprobe", "insmod", "rmmod", "depmod", "bcdedit", "bcdboot", "update-grub", "update-grub2",
                   "update-initramfs", "mkinitcpio", "dracut", "efibootmgr", "kernelstub", "dkms", "mokutil"}
KERNEL_PREFIXES = ("grub-", "grub2-")
BOOTCTL_LOOKING = {"status", "list", "is-installed"}
SYSCTL_PROGRAM = "sysctl"
SYSCTL_WRITING = {"-w", "--write", "-p", "--load", "--system"}

OWNERSHIP_PROGRAMS = {"chown", "takeown"}
CAPABILITY_PROGRAMS = {"setcap"}
CRONTAB_PROGRAM = "crontab"
CRONTAB_USER_OPTION = "-u"
CRONTAB_LOOKING = {"-l"}
AT_PROGRAMS = {"at", "batch"}
AT_LOOKING = {"-l", "-c", "-V"}

CONTAINER_LOOKING = {"ps", "images", "version", "info", "logs", "inspect", "search", "stats", "top", "events",
                     "history", "port", "diff", "help", "ls", "list", "df", "show", "config", "login", "logout"}
CONTAINER_GROUPS = {"container", "image", "network", "volume", "system", "compose", "buildx", "context", "plugin",
                    "builder", "manifest", "machine", "pod", "secret", "node", "service", "stack", "swarm"}
CONTAINER_PROGRAMS = {"docker", "podman", "nerdctl", "docker-compose", "podman-compose"}
MACHINE_LOOKING = {
    "lxc": {"list", "ls", "info", "version", "remote", "help"},
    "incus": {"list", "ls", "info", "version", "remote", "help"},
    "virsh": {"list", "dominfo", "domstate", "version", "nodeinfo", "capabilities", "net-list", "pool-list",
              "vol-list", "dumpxml", "help", "uri", "hostname", "domblklist", "domiflist"},
    "machinectl": {"list", "status", "show", "list-images", "image-status", "show-image", "help"},
    "distrobox": {"list", "ls", "version"},
    "toolbox": {"list"},
    "buildah": {"images", "containers", "inspect", "info", "version", "ps", "ls"},
    "multipass": {"list", "ls", "info", "find", "version", "networks", "get", "aliases"},
}
KUBECTL_PROGRAM = "kubectl"
KUBECTL_RUNNING = {"exec", "attach", "debug", "cp", "run"}
ALWAYS_MACHINE_PROGRAMS = {"systemd-nspawn"}
HOST_SPAWNING = {"flatpak-spawn": "--host"}
REMOTE_LOGIN_PROGRAMS = {"ssh", "scp", "sftp", "rsync", "mosh", "sshfs"}
ROOT_LOGIN_WORD = re.compile(r"(?:^|//)root@|^user[=\s]+root$", re.IGNORECASE)
SSH_PROGRAM, SCP_PROGRAM, SFTP_PROGRAM, RSYNC_PROGRAM, SSHFS_PROGRAM = "ssh", "scp", "sftp", "rsync", "sshfs"
SSH_VALUE_LETTERS = {SSH_PROGRAM: set("BbcDEeFIiJLlmOoPpQRSWw"), SCP_PROGRAM: set("cDFiJlOoPSX"),
                     SFTP_PROGRAM: set("BbcDFiJloPRSs"), SSHFS_PROGRAM: set("Fop")}
SSH_CONFIG_OPTION, SSH_SETTING_OPTION, SSH_LIBRARY_OPTION = "-F", "-o", "-I"
SSH_RUNNING_SETTINGS = {"proxycommand", "localcommand", "permitlocalcommand", "match", "knownhostscommand", "include",
                        "pkcs11provider", "securitykeyprovider"}
SSH_SETTING_NAME = re.compile(r"^\s*([A-Za-z0-9]+)")
RSYNC_SHELL_OPTIONS = ("-e", "--rsh")
END_OF_OPTIONS = "--"
REMOTE_OPERAND = re.compile(r"^((?:[^@/:\s]+@)?(?:[^@/:\s\[]+|\[[^\]]+\])):(?!:)")
REMOTE_ADDRESS = re.compile(r"^(?:scp|sftp|ssh)://((?:[^@/:\s]+@)?(?:[^@/:\s\[]+|\[[^\]]+\]))(?::\d+)?(?:/|$)")
SFTP_DESTINATION = re.compile(r"^((?:[^@/:\s]+@)?(?:[^@/:\s\[]+|\[[^\]]+\]))(?::|$)")
WINDOWS_PROGRAM_EXTENSIONS = ".COM;.EXE;.BAT;.CMD"
LOGIN_NAME_OPTION, ROOT_NAME = "-l", "root"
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
CONTAINERS = "runs containers or machines with system access ({program})"
ROOT_LOGIN = "logs in as root ({program})"
OWN_SSH_SETTINGS = "gives ssh its own settings that can run programs ({program})"
SESSIONS = "manages login sessions or power ({program})"
SYSTEM_BUS = "talks to system services over D-Bus ({program})"
CAPABILITIES = "changes file capabilities ({program})"
LATER = "could run code later or at login ({program})"
LATER_PLACE = "could run code later or at login: {path}"
SCRIPT_WRITTEN = "runs a script this command writes: {path}"
IN_SCRIPT = "{reason} (in {path})"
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
DEVICE = "writes to a device: {path}"
OWN_SETTINGS = "changes ArtyCode's own settings: {path}"
NAMES_OWN_SETTINGS = "names ArtyCode's own settings ({name})"
UNREADABLE = "ArtyCode can't tell which programs this runs"
SCRIPT_READERS = re.compile(r"^(python[0-9.]*|pypy[0-9.]*|py|node|nodejs|deno|bun|ruby|perl|php|lua|sh|bash|zsh|dash|"
                            r"ksh|fish|pwsh|powershell|cmd|busybox|rbash|ash|mksh|yash|posh|tcsh|csh|oksh|loksh|hush|"
                            r"elvish|nu|xonsh)$")
FROM_INPUT_MARKS = {"-", "-s"}
STANDARD_INPUT_PATH = re.compile(r"^(/dev/stdin|/dev/fd/\d+|/proc/(self|thread-self|\d+)/fd/\d+)$")
MAKE_PROGRAMS = {"make", "gmake", "bmake"}
MAKEFILE_OPTIONS = ("-f", "--file", "--makefile")
POWERSHELL_PROGRAMS = {"pwsh", "powershell"}
ENCODED_COMMAND = "encodedcommand"
ENCODED_SHORT = "ec"
OPTION_LEADS = "-/"

WRITING_EVERY_ARGUMENT = {"gzip", "gunzip", "bzip2", "bunzip2", "xz", "unxz", "lzma", "unlzma", "zstd", "unzstd",
                          "lz4", "compress", "uncompress", "patch", "rm", "rmdir", "unlink", "shred", "truncate",
                          "touch", "mkdir", "chmod", "chgrp", "chattr",
                          "setfacl", "tee", "mv", "mkfifo", "mknod", "icacls", "cacls", "attrib", "del", "erase", "rd",
                          "md", "ren", "rename", "robocopy", "sc", "set-acl", "remove-item", "ri", "new-item", "ni",
                          "move-item", "mi", "move", "rename-item", "rni", "set-content", "add-content", "ac",
                          "clear-content", "clc", "out-file", "set-item", "si", "clear-item", "cli", "tee-object",
                          "new-itemproperty", "set-itemproperty", "sp", "remove-itemproperty", "rp"}
WRITING_LAST_ARGUMENT = {"cp", "ln", "install", "rsync", "scp", "copy", "xcopy", "copy-item", "cpi", "mklink",
                         "split", "csplit"}
WRITING_FIRST_ARGUMENT = {"sqlite3", "sqlite"}
TARGET_DIRECTORY_OPTIONS = ("-t", "--target-directory")
IN_PLACE_EDITORS = {"sed", "perl"}
IN_PLACE_LETTER = "i"
IN_PLACE_OPTION = "--in-place"
DD_PROGRAM, DD_OUTPUT = "dd", "of="
OUTPUT_OPTIONS = {"curl": ("-o", "--output"), "wget": ("-O", "--output-document"), "sort": ("-o", "--output"),
                  "find": ("-fprint", "-fprint0", "-fprintf", "-fls")}
INTO_FOLDER_OPTIONS = {"curl": ("--output-dir",), "wget": ("-P", "--directory-prefix"), "unzip": ("-d",),
                       "tar": ("-C", "--directory", "--one-top-level"), "git": ("-C",), "env": ("-C", "--chdir"),
                       "make": ("-C", "--directory"), "cpio": ("-D", "--directory"), "7z": ("-o",), "7za": ("-o",),
                       "7zr": ("-o",), "7zz": ("-o",)}
CURL_NAMING = ("-O", "--remote-name", "--remote-name-all", "-J", "--remote-header-name")
WGET_ELSEWHERE = ("-O", "--output-document", "-P", "--directory-prefix", "--spider")
ANY_FILE = "*"
MIN_LONG_PREFIX = 4
TAR_PROGRAM, TAR_FILE_OPTION, TAR_FILE_LETTER = "tar", ("--file",), "f"
TAR_PROGRAMS = {TAR_PROGRAM, "bsdtar", "gtar"}
GIT_FOLDER = ".git"
TAR_VALUE_LETTERS = set("bCfFgHIKLNTVX")
TAR_DIRECTORY_LETTER = "C"
TAR_EXTRACTING_LETTERS = set("x")
TAR_EXTRACTING_OPTIONS = ("--extract", "--get")
TAR_ANYWHERE_OPTIONS = ("-P", "--absolute-names")
TAR_ANYWHERE_LETTER = "P"
CURL_PROGRAM, WGET_PROGRAM, UNZIP_PROGRAM = "curl", "wget", "unzip"
GIT_PROGRAM = "git"
GIT_MAKING = {"clone", "init"}
GIT_CONFIG_COMMAND = "config"
GIT_CONFIG_SHOWN = "git config"
GIT_GLOBAL_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"}
GIT_CONFIG_VALUE_OPTIONS = {"-f", "--file", "--blob", "-t", "--type", "--default", "--comment", "--value"}
GIT_CONFIG_VERBS = {"get", "set", "unset", "list", "rename-section", "remove-section", "edit"}
GIT_CONFIG_EDITING = {"-e", "--edit", "edit"}
GIT_CONFIG_SET = "set"
GIT_CONFIG_ADDING = {"--add", "--replace-all"}
GIT_CONFIG_LOOKING = {"get", "list", "unset", "--get", "--get-all", "--get-regexp", "--get-urlmatch", "-l", "--list",
                      "--unset", "--unset-all", "--get-color", "--get-colorbool"}
GIT_RUNNING_SETTINGS = re.compile(r"^(core\.(hookspath|fsmonitor|sshcommand|pager|editor|askpass|gitproxy|"
                                  r"alternaterefscommand)|alias\..+|filter\..+|"
                                  r"diff\.external|diff\..+\.(textconv|command)|credential(\..+)?\.helper|"
                                  r"include\.path|includeif\..+\.path|pager\..+|sequence\.editor|gpg(\..+)?\.program|"
                                  r"merge\..+\.driver|(diff|merge)tool\..+\.cmd|interactive\.difffilter|"
                                  r"submodule\..+\.update|gpg\.ssh\.defaultkeycommand|trailer\..+\.(command|cmd)|"
                                  r"tar\..+\.command|protocol\.(ext\.)?allow|remote\..+\.(uploadpack|receivepack)|"
                                  r"mergetool\..+\.path|sendemail\.sendmailcmd|imap\.tunnel|browser\..+\.cmd)$",
                                  re.IGNORECASE)
LN_PROGRAM = "ln"
LINK_PROGRAMS = {LN_PROGRAM, "mklink"}
MODE_ONLY_PROGRAMS = {"chmod", "chgrp", "chattr", "setfacl", "touch", "icacls", "cacls", "attrib", "set-acl"}
CP_PROGRAM, ENV_PROGRAM = "cp", "env"
TAR_CREATING_LETTERS = set("cru")
TAR_CREATING_OPTIONS = {"--create", "--append", "--update"}
CHANGE_DIRECTORY = {"cd", "chdir", "pushd", "set-location", "sl"}
UNKNOWN_DIRECTORY_WORDS = {"-"}
POPD, PUSHD, HOME_MARK = "popd", "pushd", "~"
CHANGING_FOLDER_FIRST = {ENV_PROGRAM: INTO_FOLDER_OPTIONS[ENV_PROGRAM], "sudo": ("-D", "--chdir")}
OWN_PROJECT_FOLDER = ".arty"
SECRET_HOME_FOLDERS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".config/arty-cli", ".config/Arty",
                       ".config/gh", ".password-store", ".local/share/keyrings", ".config/gcloud", ".config/rclone",
                       ".mozilla", ".config/chromium", ".config/BraveSoftware")
SECRET_HOME_FILES = (".netrc", ".git-credentials", ".npmrc", ".pypirc", ".arty-android.properties",
                     ".config/git/credentials", ".cargo/credentials", ".cargo/credentials.toml",
                     ".gradle/gradle.properties", ".m2/settings.xml", ".gem/credentials",
                     ".terraform.d/credentials.tfrc.json", ".vault-token", ".android/adbkey", ".bash_history",
                     ".zsh_history", ".python_history", ".psql_history", ".mysql_history", ".node_repl_history",
                     ".local/share/fish/fish_history", "token.txt", "service-account.json")
SECRET_HOME_PATTERNS = (".config/*chrome*", "*.jks", "*.keystore", "*.p12", "*.pfx", "*.pem", "*.key")
ANSI_C_STRING = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
ESCAPE = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c.|.)", re.DOTALL)
SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f",
                  "v": "\v", "_": " "}
LINE_CONTINUATION = "\\\n"
HEX_ESCAPES = "xuU"
OCTAL_DIGITS = "01234567"
CONTROL_ESCAPE = "c"
CONTROL_MASK = 31
LARGEST_CHARACTER = 0x10FFFF
QUOTING = re.compile(r"[\\'\"]")
GLOB_CHARACTERS = set("*?[")
WORD_SPLITTING = re.compile(r"[\s/\\;&|<>()=:,]+")
NAME_EDGE_BEFORE, NAME_EDGE_AFTER = r"(?<![\w.-])", r"(?![\w.-])"
VARIABLE_FORMS = ("$HOME/", "${HOME}/", "~/")
DEVICE_FOLDER = Path("/dev")
HARMLESS_DEVICES = {Path("/dev/null"), Path("/dev/stdout"), Path("/dev/stderr"), Path("/dev/tty"), Path("/dev/zero")}
DEVICE_DESCRIPTORS = Path("/dev/fd")
POSIX_TEMP_FOLDERS = ("/tmp", "/var/tmp", "/dev/shm")
TEMP_VARIABLES = ("TMPDIR", "TEMP", "TMP")
POSIX_SYSTEM_FOLDERS = ("/etc", "/usr", "/boot", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/sys",
                        "/proc", "/dev", "/run", "/System", "/Library", "/private/etc")
LATER_RUNNING_FILES = (".bashrc", ".profile", ".zshrc", ".bash_profile", ".bash_login", ".bash_logout", ".bash_aliases",
                       ".bash_completion", ".xprofile", ".xsession", ".xsessionrc", ".pam_environment", ".gitconfig",
                       ".config/git/config", ".ssh/rc", ".gnupg/gpg-agent.conf", ".zprofile", ".zshenv", ".zlogin",
                       ".ssh/authorized_keys", ".ssh/config", ".aws/config", ".kube/config", ".npmrc",
                       ".cargo/config.toml", ".cargo/config", ".gdbinit", ".config/gdb/gdbinit", ".vimrc",
                       ".tmux.conf", ".docker/config.json", ".config/nvim/init.lua", ".config/nvim/init.vim", ".psqlrc",
                       ".config/konsolerc", ".config/pip/pip.conf", ".ssh/environment", ".ssh/authorized_keys2",
                       ".gnupg/gpg.conf", ".gnupg/scdaemon.conf", ".gnupg/dirmngr.conf", ".config/starship.toml")
LATER_RUNNING_FOLDERS = (".config/fish", ".config/autostart", ".config/autostart-scripts", ".config/systemd/user",
                         ".local/share/systemd/user", ".local/share/applications", ".config/environment.d",
                         ".config/plasma-workspace/env", ".config/plasma-workspace/shutdown",
                         ".local/share/dbus-1/services", ".gradle/init.d", ".local/share/konsole",
                         ".local/share/bash-completion/completions", ".vim", ".config/nvim",
                         ".local/share/direnv/allow", ".local/share/kio/servicemenus",
                         ".local/share/kservices5/ServiceMenus", ".config/gdb")
SHELL_START_FILES = (".bashrc", ".profile", ".bash_profile", ".bash_login", ".bash_logout", ".bash_aliases",
                     ".bash_completion", ".zshrc", ".zprofile", ".zshenv", ".zlogin", ".xprofile", ".xsession",
                     ".xsessionrc", ".config/fish/config.fish")
FISH_START_FOLDER = ".config/fish/conf.d"
ZSH_ENVIRONMENT_FILE = ".zshenv"
ZSH_FOLDER_VARIABLE = "ZDOTDIR"
ZSH_START_FILES = (".zshenv", ".zprofile", ".zshrc", ".zlogin", ".zlogout")
FISH_START_FILES = "*.fish"
MENTION_DEPTH = 8
MAX_MENTIONING_BYTES = 256 * 1024
MAX_MENTIONED_FILES = 200
SHELL_ASSIGNMENT = re.compile(r"^\s*(?:export\s+|set\s+-gx\s+)?([A-Za-z_]\w*)(?:=|\s+)([\"']?)([^\"'\s;]*)\2")
SHELL_NAME = re.compile(r"[A-Za-z_]\w*")
BRACED_DEFAULT = re.compile(r"([A-Za-z_]\w*)(:?[-=])(.*)\Z", re.DOTALL)
START_FILE_VARIABLES = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "ZDOTDIR")
HOME_TILDE = re.compile(r"(?<![\w/~])~/")
SOURCING_WORDS = ("source", ".")
LOOPING_WORD = "for"
UNRESOLVED_SHELL = re.compile(r"[$`]")
GLOB_PATTERN = re.compile(r"[*?\[]")
MENTIONED_WORD = re.compile(r"[^\s\"'`;|&()<>:=,]+")
PYTHON_USER_SITES = ".local/lib/python*/site-packages"
PYTHON_STARTUP_FILES = ("*.pth", "*.py")
PYTHON_PACKAGE_START = "__init__.py"
PYTHON_NOT_PACKAGES = ("__pycache__", "*.dist-info", "*.egg-info")
GIT_HOOKS, GIT_CONFIG, GIT_WORKTREE_CONFIG = "hooks", "config", "config.worktree"
GIT_ATTRIBUTES = ("info", "attributes")
GIT_INFO = "info"
GIT_COMMON_NAME, GIT_OWN_NAME = "commondir", "gitdir"
GIT_ALTERNATES = ("objects", "info", "alternates")
GIT_RUNNING_PARTS = ((GIT_CONFIG,), (GIT_WORKTREE_CONFIG,), GIT_ATTRIBUTES, (GIT_COMMON_NAME,), (GIT_OWN_NAME,),
                     GIT_ALTERNATES)
GIT_RUNNING_FOLDERS = (GIT_HOOKS,)
GIT_INNER_FOLDERS = ("modules", "worktrees")
GIT_HEAD_FILE = "HEAD"
GIT_FOLDER_LINK, GIT_COMMON_FILE = "gitdir:", GIT_COMMON_NAME
GIT_OWN_SETTINGS_ONLY = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
MAX_GIT_SEARCH_FOLDERS = 20000
MAX_SEARCHED_FOLDERS = 200000
MAX_SEARCHED_ENTRIES = 2000
MAX_TRACKED_NAMES = 200000
UNSURE_CHANGE_NANOSECONDS = 2_000_000_000
BARE_OBJECTS = "objects"
BARE_REFS = "refs"
BARE_SETTING = re.compile(rb"^\s*bare\s*=\s*true\s*$", re.IGNORECASE | re.MULTILINE)
MAX_BARE_CONFIG_BYTES = 64 * 1024
MAX_HEAD_BYTES = 1024
GIT_HEAD_CONTENT = re.compile(rb"ref: \S|[0-9a-f]{40}\s*$|[0-9a-f]{64}\s*$")
SEARCH_CAPPED_NOTE = ("{count} folders in the project were not searched for git repositories (more than "
                      f"{MAX_SEARCHED_ENTRIES:,} entries, or past {MAX_SEARCHED_FOLDERS:,} folders), so hooks in "
                      "them are not watched")
LINKED_CAPPED_NOTE = ("{count} folders reached through links out of the project were not searched for git "
                      f"repositories (more than {MAX_SEARCHED_ENTRIES:,} entries, or past {MAX_SEARCHED_FOLDERS:,} "
                      "folders), so hooks in them are not watched; a new link like that is put back")
SKIPPED_SEARCH_FOLDERS = {"node_modules", ".venv", "venv", "__pycache__", GIT_FOLDER}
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
        return SYSTEM_SETTINGS.format(program=program) if sets_system(program, arguments) else ""
    if program == SYSTEMCTL_PROGRAM:
        return systemctl_reason(arguments)
    if program == SERVICE_PROGRAM:
        return "" if service_looks_only(arguments) else SERVICES.format(program=program)
    if program not in SERVICE_LOOKING or USER_SCOPE in arguments:
        return ""
    return "" if looks_only(arguments, SERVICE_LOOKING[program]) else SERVICES.format(program=program)


def sets_system(program: str, arguments: list[str]) -> bool:
    if any(word.startswith(SETTING_PREFIX) for word in arguments):
        return True
    words = non_options(arguments)
    return program == HOSTNAMECTL_PROGRAM and len(words) > 1 and words[0] in HOSTNAMECTL_SETTING


def reaches_other_machine(arguments: list[str]) -> bool:
    return bool(option_values(arguments, OTHER_MACHINE_OPTIONS))


def systemctl_reason(arguments: list[str]) -> str:
    verb = first_argument(arguments)
    if verb in SYSTEMCTL_POWER:
        return POWER.format(program=SYSTEMCTL_PROGRAM)
    only_yours = USER_SCOPE in arguments and SYSTEM_SCOPE not in arguments and not reaches_other_machine(arguments)
    if only_yours:
        return LATER.format(program=SYSTEMCTL_PROGRAM) if verb in SYSTEMCTL_LATER else ""
    if looks_only(arguments, SERVICE_LOOKING[SYSTEMCTL_PROGRAM]):
        return ""
    return SERVICES.format(program=SYSTEMCTL_PROGRAM)


def service_looks_only(arguments: list[str]) -> bool:
    words = non_options(arguments)
    if SERVICE_ALL_STATUS in arguments or not words:
        return True
    return len(words) == 2 and words[1] == SERVICE_STATUS_WORD


def net_reason(verb: str) -> str:
    if verb in NET_SERVICE_WORDS:
        return SERVICES.format(program=NET_PROGRAM)
    if verb in NET_USER_WORDS:
        return USERS.format(program=NET_PROGRAM)
    return NETWORK.format(program=NET_PROGRAM) if verb == NET_SHARE_WORD else ""


def disk_reason(program: str, arguments: list[str]) -> str:
    if program in DISK_PROGRAMS or program in ALWAYS_DISK_PROGRAMS or program.startswith(DISK_PREFIXES):
        return DISKS.format(program=program)
    if program == GIO_PROGRAM and first_argument(arguments) == GIO_MOUNT:
        options = {word for word in arguments if word.startswith("-")}
        return "" if options and options <= GIO_MOUNT_LOOKING else DISKS.format(program=program)
    if program == MOUNT_PROGRAM and arguments:
        return DISKS.format(program=program)
    if program in DISK_LOOKING and not looks_only(arguments, DISK_LOOKING[program]):
        return DISKS.format(program=program)
    return ""


def power_reason(program: str, arguments: list[str]) -> str:
    if program in POWER_PROGRAMS or (program == INIT_PROGRAM and arguments):
        return POWER.format(program=program)
    return ""


def session_reason(program: str, arguments: list[str]) -> str:
    if program == LOGINCTL_PROGRAM:
        return "" if looks_only(arguments, LOGINCTL_LOOKING) else SESSIONS.format(program=program)
    if program in SESSION_POWER_PROGRAMS:
        return "" if HELP_OPTIONS & set(arguments) else SESSIONS.format(program=program)
    if program not in DBUS_PROGRAMS:
        return ""
    names_power = any(name in word for word in arguments for name in SESSION_POWER_SERVICES)
    if names_power and not looks_only(arguments, DBUS_LOOKING):
        return SESSIONS.format(program=program)
    names_system = any(name in word for word in arguments for name in SYSTEM_SERVICE_NAMES)
    busctl_default = program == BUSCTL_PROGRAM and USER_SCOPE not in arguments
    on_system = bool(DBUS_SYSTEM_OPTIONS & set(arguments)) or busctl_default
    sends = program == DBUS_SEND_PROGRAM or not looks_only(arguments, DBUS_LOOKING)
    return SYSTEM_BUS.format(program=program) if sends and (on_system or names_system) else ""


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
    if program == NMCLI_PROGRAM and nmcli_changes(arguments):
        return NETWORK.format(program=program)
    if program == BLUETOOTHCTL_PROGRAM and not looks_only(arguments, BLUETOOTHCTL_LOOKING):
        return SYSTEM_SETTINGS.format(program=program)
    if program == IFCONFIG_PROGRAM and len([word for word in arguments if not word.startswith("-")]) > 1:
        return NETWORK.format(program=program)
    if program == IP_PROGRAM and ip_changes(arguments):
        return NETWORK.format(program=program)
    if program == RESOLVECTL_PROGRAM and resolvectl_changes(arguments):
        return NETWORK.format(program=program)
    if program == RFKILL_PROGRAM and first_argument(arguments) in RFKILL_CHANGING:
        return NETWORK.format(program=program)
    return ""


def without_option_values(arguments: list[str], taking_values: set[str]) -> list[str]:
    words, skipping = [], False
    for word in arguments:
        if skipping:
            skipping = False
        elif word in taking_values:
            skipping = True
        elif not word.startswith("-"):
            words.append(word)
    return words


def is_abbreviation(word: str, names) -> bool:
    return any(name.startswith(word) for name in names)


def nmcli_changes(arguments: list[str]) -> bool:
    words = without_option_values(arguments, NMCLI_VALUE_OPTIONS)
    if not words or words[0] in HELP_WORDS:
        return False
    found = next((name for name in NMCLI_OBJECTS if name.startswith(words[0])), "")
    if not found:
        return True
    if found == NMCLI_WATCHING:
        return False
    rest = words[1:]
    if not rest or rest[0] in HELP_WORDS or is_abbreviation(rest[0], NMCLI_LOOKING[found]):
        return False
    if is_abbreviation(rest[0], NMCLI_SHOWING_ALONE.get(found, ())):
        return len(rest) > 1 and not (found == NMCLI_DEVICE and NMCLI_LISTING.startswith(rest[1]))
    return True


def ip_words(arguments: list[str]) -> list[str] | None:
    words, skipping = [], False
    for word in arguments:
        if skipping:
            skipping = False
            continue
        if not word.startswith("-"):
            words.append(word)
            continue
        name = word.split("=", 1)[0]
        if name in IP_BATCH_OPTIONS:
            return None
        skipping = name in IP_VALUE_OPTIONS and "=" not in word and not words
    return words


def is_ip_looking(verb: str) -> bool:
    if verb in IP_LOOKING_EXACT or verb in HELP_WORDS:
        return True
    return len(verb) >= MIN_IP_ABBREVIATION and any(word.startswith(verb) for word in IP_LOOKING_WORDS)


def ip_changes(arguments: list[str]) -> bool:
    words = ip_words(arguments)
    if words is None:
        return True
    if len(words) < 2 or words[0] in IP_LOOKING_OBJECTS:
        return False
    return not is_ip_looking(words[1])


def resolvectl_changes(arguments: list[str]) -> bool:
    words = non_options(arguments)
    if not words:
        return False
    if words[0] in RESOLVECTL_CHANGING:
        return words[0] != "log-level" or len(words) > 1
    return words[0] in RESOLVECTL_SETTING and len(words) >= RESOLVECTL_SETTING_WORDS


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
    if program in CAPABILITY_PROGRAMS:
        return CAPABILITIES.format(program=program)
    if program == CRONTAB_PROGRAM:
        named = crontab_user(arguments)
        return OTHER_CRONTAB if named and named != current_user() else ""
    return ""


def later_reason(program: str, arguments: list[str]) -> str:
    if program == CRONTAB_PROGRAM and not CRONTAB_LOOKING & set(arguments) and not HELP_OPTIONS & set(arguments):
        return LATER.format(program=program)
    if program in AT_PROGRAMS and not AT_LOOKING & set(arguments) and not HELP_OPTIONS & set(arguments):
        return LATER.format(program=program)
    return ""


def container_looks_only(arguments: list[str]) -> bool:
    words = non_options(arguments)
    if not words:
        return True
    if words[0] in CONTAINER_GROUPS:
        return len(words) < 2 or words[1] in CONTAINER_LOOKING or words[1] in HELP_WORDS
    return words[0] in CONTAINER_LOOKING or words[0] in HELP_WORDS


def container_reason(program: str, arguments: list[str]) -> str:
    if program == KUBECTL_PROGRAM:
        return CONTAINERS.format(program=program) if KUBECTL_RUNNING & set(non_options(arguments)) else ""
    if program in CONTAINER_PROGRAMS:
        return "" if container_looks_only(arguments) else CONTAINERS.format(program=program)
    if program in MACHINE_LOOKING:
        return "" if looks_only(arguments, MACHINE_LOOKING[program]) else CONTAINERS.format(program=program)
    if program in ALWAYS_MACHINE_PROGRAMS:
        return CONTAINERS.format(program=program)
    if program in HOST_SPAWNING and HOST_SPAWNING[program] in arguments:
        return CONTAINERS.format(program=program)
    return ""


def remote_reason(program: str, arguments: list[str]) -> str:
    if program not in REMOTE_LOGIN_PROGRAMS:
        return ""
    named = [value.lower() for value in option_values(arguments, (LOGIN_NAME_OPTION, "-o"))]
    as_root = any(ROOT_LOGIN_WORD.search(word) for word in arguments + named) or ROOT_NAME in named
    return ROOT_LOGIN.format(program=program) if as_root else ""


def ssh_destination_at(arguments: list[str], program: str = SSH_PROGRAM) -> int:
    value_letters = SSH_VALUE_LETTERS.get(program, SSH_VALUE_LETTERS[SSH_PROGRAM])
    skipping = False
    for index, word in enumerate(arguments):
        if skipping:
            skipping = False
            continue
        if word == END_OF_OPTIONS:
            return index + 1
        if word.startswith("-") and len(word) > 1:
            letters = word[1:]
            taking = next((position for position, letter in enumerate(letters) if letter in value_letters), -1)
            skipping = taking == len(letters) - 1
            continue
        return index
    return len(arguments)


def ssh_option_words(program: str, arguments: list[str]) -> list[str]:
    if program == SSH_PROGRAM:
        return [word for word in arguments[:ssh_destination_at(arguments)] if word != END_OF_OPTIONS]
    return arguments


def ssh_setting_name(value: str) -> str:
    found = SSH_SETTING_NAME.match(value)
    return found.group(1).lower() if found else ""


def gives_running_ssh_settings(program: str, arguments: list[str]) -> bool:
    if program == RSYNC_PROGRAM:
        return any(gives_running_ssh_settings(*shell_words(value)) for value in option_values(arguments,
                                                                                              RSYNC_SHELL_OPTIONS))
    if program not in SSH_VALUE_LETTERS:
        return False
    options = ssh_option_words(program, arguments)
    named = option_values(options, (SSH_CONFIG_OPTION, SSH_LIBRARY_OPTION))
    settings_given = option_values(options, (SSH_SETTING_OPTION,))
    return bool(named) or any(ssh_setting_name(value) in SSH_RUNNING_SETTINGS for value in settings_given)


def shell_words(text: str) -> tuple[str, list[str]]:
    try:
        words = shlex.split(text)
    except ValueError:
        words = text.split()
    if not words:
        return "", []
    return os.path.basename(words[0]).lower(), words[1:]


def ssh_settings_reason(program: str, arguments: list[str]) -> str:
    return OWN_SSH_SETTINGS.format(program=program) if gives_running_ssh_settings(program, arguments) else ""


def remote_operand_host(word: str) -> str:
    found = REMOTE_ADDRESS.match(word) or REMOTE_OPERAND.match(word)
    return found.group(1) if found else ""


def remote_hosts(program: str, arguments: list[str]) -> list[str]:
    if program in (SSH_PROGRAM, SFTP_PROGRAM):
        at = ssh_destination_at(arguments, program)
        named = arguments[at:at + 1]
        found = (REMOTE_ADDRESS.match(word) or SFTP_DESTINATION.match(word) for word in named)
        return [match.group(1) for match in found if match]
    if program not in (SCP_PROGRAM, RSYNC_PROGRAM, SSHFS_PROGRAM):
        return []
    found = (remote_operand_host(word) for word in arguments if not word.startswith("-"))
    return [host for host in found if host]


def git_subcommand_at(arguments: list[str]) -> int:
    skipping = False
    for index, word in enumerate(arguments):
        if skipping:
            skipping = False
        elif word in GIT_GLOBAL_VALUE_OPTIONS:
            skipping = True
        elif not word.startswith("-"):
            return index
    return -1


def git_config_sets_a_program(arguments: list[str]) -> bool:
    if GIT_CONFIG_EDITING & set(arguments):
        return True
    words = without_option_values(arguments, GIT_CONFIG_VALUE_OPTIONS)
    verb = words[0] if words and words[0] in GIT_CONFIG_VERBS else ""
    if verb in GIT_CONFIG_EDITING:
        return True
    named = words[1:] if verb else words
    looking = bool(GIT_CONFIG_LOOKING & set(arguments)) or verb in GIT_CONFIG_LOOKING
    sets = verb == GIT_CONFIG_SET or len(named) > 1 or bool(GIT_CONFIG_ADDING & set(arguments))
    return not looking and sets and bool(named) and bool(GIT_RUNNING_SETTINGS.match(named[0]))


def git_reason(program: str, arguments: list[str]) -> str:
    if program != GIT_PROGRAM:
        return ""
    start = git_subcommand_at(arguments)
    if start < 0 or arguments[start] != GIT_CONFIG_COMMAND:
        return ""
    return LATER.format(program=GIT_CONFIG_SHOWN) if git_config_sets_a_program(arguments[start + 1:]) else ""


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


AWK_PROGRAMS = {"awk", "gawk", "mawk", "nawk"}
INLINE_CODE_READERS = re.compile(r"^(python[0-9.]*|pypy[0-9.]*|py|node|nodejs|deno|bun|ruby|perl|php|lua)$")
INLINE_CODE_OPTIONS = ("-c", "-e", "-E", "-r", "--eval", "--print")
LISTED_NEXT = re.compile(r"\s*,\s*['\"`]")
RUNNING_CALL = re.compile(r"(?:\b(?:system|popen|run|call|check_call|check_output|Popen|getoutput|getstatusoutput|"
                          r"exec\w*|spawn\w*|shell_exec|passthru|proc_open|startfile)\s*\(\s*\[?\s*|\bqx\s*[({]?\s*)$")
PERL_RUBY_RUNNING = "`"
FIND_PLACEHOLDER = re.compile(r"(?<!\S)\{\}(?=$|[\s;+])")
PLACEHOLDER_WORD = "_"
STRING_LITERAL = re.compile(r"'([^']*)'|\"([^\"]*)\"|`([^`]*)`")
ADMIN_PROGRAM_NAMES = (ESCALATING_PROGRAMS | set(PACKAGE_LOOKING) | PACMAN_LIKE | set(SERVICE_LOOKING) | SERVICE_ALWAYS
                       | DISK_PROGRAMS | ALWAYS_DISK_PROGRAMS | set(DISK_LOOKING) | POWER_PROGRAMS | USER_PROGRAMS
                       | FIREWALL_PROGRAMS | set(NETWORK_CHANGING_WORDS) | KERNEL_PROGRAMS | OWNERSHIP_PROGRAMS
                       | CAPABILITY_PROGRAMS | CONTAINER_PROGRAMS | set(MACHINE_LOOKING) | ALWAYS_MACHINE_PROGRAMS
                       | DBUS_PROGRAMS | AT_PROGRAMS | POLICY_PROGRAMS | WINDOWS_FEATURE_PROGRAMS
                       | {DPKG_PROGRAM, RPM_PROGRAM, ALTERNATIVES_PROGRAM, MOUNT_PROGRAM, IFCONFIG_PROGRAM, IP_PROGRAM,
                          RESOLVECTL_PROGRAM, RFKILL_PROGRAM, SYSCTL_PROGRAM, BOOTCTL_PROGRAM, LOGINCTL_PROGRAM,
                          CRONTAB_PROGRAM, INIT_PROGRAM, NMCLI_PROGRAM, BLUETOOTHCTL_PROGRAM, KUBECTL_PROGRAM,
                          *SETTING_TOOLS} | SESSION_POWER_PROGRAMS)


def names_admin_program(word: str) -> str:
    name = Path(word).name.lower().removesuffix(".exe")
    return name if name in ADMIN_PROGRAM_NAMES else ""


def inline_code(program: str, arguments: list[str]) -> list[str]:
    if program in AWK_PROGRAMS:
        return non_options(arguments)[:1]
    if INLINE_CODE_READERS.match(program):
        return option_values(arguments, INLINE_CODE_OPTIONS)
    return []


def starts_a_command(code: str, found: re.Match, words: list[str]) -> bool:
    return len(words) > 1 or bool(LISTED_NEXT.match(code, found.end()))


def is_run_by_the_code(code: str, found: re.Match) -> bool:
    return found.group(0).startswith(PERL_RUBY_RUNNING) or bool(RUNNING_CALL.search(code, 0, found.start()))


def code_reason(code: str, naming=names_admin_program) -> str:
    for found in STRING_LITERAL.finditer(code):
        words = next(group for group in found.groups() if group is not None).split()
        named = naming(words[0]) if words else ""
        if named and starts_a_command(code, found, words) and is_run_by_the_code(code, found):
            return MAY_USE.format(program=named)
    return ""


def without_find_placeholders(command: str) -> str:
    return FIND_PLACEHOLDER.sub(PLACEHOLDER_WORD, command)


REASON_FINDERS = (service_reason, package_reason, disk_reason, power_reason, session_reason, user_reason,
                  network_reason, kernel_reason, ownership_reason, later_reason, container_reason, remote_reason,
                  ssh_settings_reason, windows_reason, git_reason)


def run_reason(program: str, arguments: list[str]) -> str:
    if program in ESCALATING_PROGRAMS:
        return USES.format(program=program)
    return next((reason for reason in (finder(program, arguments) for finder in REASON_FINDERS) if reason), "")


def is_encoded_option(word: str) -> bool:
    name = word.lstrip(OPTION_LEADS).lower()
    return word[:1] in OPTION_LEADS and bool(name) and (name == ENCODED_SHORT or ENCODED_COMMAND.startswith(name))


def reads_standard_input(word: str) -> bool:
    return word == "-" or bool(STANDARD_INPUT_PATH.match(word))


def hides_a_script(program: str, arguments: list[str], piped: bool) -> bool:
    if program in POWERSHELL_PROGRAMS and any(is_encoded_option(word) for word in arguments):
        return True
    if SCRIPT_READERS.match(program) and any(STANDARD_INPUT_PATH.match(word) for word in arguments):
        return True
    makefiles = option_values(arguments, MAKEFILE_OPTIONS) if program in MAKE_PROGRAMS else []
    if any(reads_standard_input(word) for word in makefiles):
        return True
    if not piped or not SCRIPT_READERS.match(program):
        return False
    return not non_options(arguments) or bool(FROM_INPUT_MARKS & set(arguments))


def non_options(arguments: list[str]) -> list[str]:
    return [word for word in arguments if not word.startswith("-")]


def is_short_option(option: str) -> bool:
    return len(option) == 2 and option.startswith("-") and option != "--"


def abbreviates(word: str, option: str) -> bool:
    name = word.split("=", 1)[0]
    return word.startswith("--") and len(name) >= MIN_LONG_PREFIX and option.startswith(name)


def short_option_values(word: str, following: list[str], letter: str) -> list[str]:
    letters = short_letters(word)
    if letter not in letters:
        return []
    rest = letters.split(letter, 1)[1]
    return [rest, *following] if rest else following


def option_values(arguments: list[str], options: tuple[str, ...]) -> list[str]:
    values = []
    for index, word in enumerate(arguments):
        following = arguments[index + 1:index + 2]
        for option in options:
            if is_short_option(option):
                values += short_option_values(word, following, option[1])
            elif option.startswith("--") and abbreviates(word, option):
                values += [word.split("=", 1)[1]] if "=" in word else following
            elif word == option:
                values += following
            elif word.startswith(option + "="):
                values.append(word.split("=", 1)[1])
    return values


def edits_in_place(arguments: list[str]) -> bool:
    return any(IN_PLACE_LETTER in short_letters(word) or abbreviates(word, IN_PLACE_OPTION) for word in arguments)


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


def tar_old_style_values(arguments: list[str], wanted: str) -> list[str]:
    if not arguments or arguments[0].startswith("-"):
        return []
    values, waiting = [], iter(arguments[1:])
    for letter in arguments[0]:
        if letter in TAR_VALUE_LETTERS:
            value = next(waiting, "")
            values += [value] if letter == wanted and value else []
    return values


def tar_extracts(arguments: list[str]) -> bool:
    first = arguments[0] if arguments and not arguments[0].startswith("-") else ""
    lettered = any(TAR_EXTRACTING_LETTERS & set(short_letters(word)) for word in arguments)
    named = any(abbreviates(word, option) for word in arguments for option in TAR_EXTRACTING_OPTIONS)
    return bool(TAR_EXTRACTING_LETTERS & set(first)) or lettered or named


def tar_folders(arguments: list[str]) -> list[str]:
    folders = option_values(arguments, INTO_FOLDER_OPTIONS[TAR_PROGRAM])
    folders += tar_old_style_values(arguments, TAR_DIRECTORY_LETTER)
    old_style = arguments[0] if arguments and not arguments[0].startswith("-") else ""
    if uses_option(arguments, TAR_ANYWHERE_OPTIONS) or TAR_ANYWHERE_LETTER in old_style:
        folders.append(os.sep)
    return folders or (["."] if tar_extracts(arguments) else [])


def uses_option(arguments: list[str], options: tuple[str, ...]) -> bool:
    return any(option[1] in short_letters(word) if is_short_option(option)
               else abbreviates(word, option) or word == option or word.startswith(option + "=")
               for word in arguments for option in options)


def downloads_here(program: str, arguments: list[str]) -> bool:
    if program == CURL_PROGRAM:
        return uses_option(arguments, CURL_NAMING) and not option_values(arguments, INTO_FOLDER_OPTIONS[CURL_PROGRAM])
    if program == WGET_PROGRAM:
        return not uses_option(arguments, WGET_ELSEWHERE)
    if program == UNZIP_PROGRAM:
        return not option_values(arguments, INTO_FOLDER_OPTIONS[UNZIP_PROGRAM])
    return False


def git_made(arguments: list[str]) -> list[str]:
    words = non_options(arguments)
    verb = next((word for word in words if word in GIT_MAKING), "")
    if not verb:
        return []
    after = words[words.index(verb) + 1:]
    if verb == "clone":
        return after[1:2] or ["."]
    return after[:1] or ["."]


def folders_written_into(program: str, arguments: list[str]) -> list[str]:
    if program in TAR_PROGRAMS:
        return tar_folders(arguments)
    folders = option_values(arguments, INTO_FOLDER_OPTIONS.get(program, ()))
    if program == ENV_PROGRAM:
        return []
    if program == GIT_PROGRAM:
        folders += git_made(arguments)
    if downloads_here(program, arguments):
        folders.append(".")
    return folders


def written_paths(program: str, arguments: list[str]) -> list[str]:
    into = [os.path.join(folder, ANY_FILE) for folder in folders_written_into(program, arguments)]
    if program in WRITING_EVERY_ARGUMENT:
        return non_options(arguments) + into
    if program in WRITING_LAST_ARGUMENT:
        targets = option_values(arguments, TARGET_DIRECTORY_OPTIONS)
        return (targets or non_options(arguments)[-1:]) + into
    if program in WRITING_FIRST_ARGUMENT:
        return non_options(arguments)[:1]
    if program in IN_PLACE_EDITORS:
        return non_options(arguments) if edits_in_place(arguments) else []
    if program == DD_PROGRAM:
        return [word[len(DD_OUTPUT):] for word in arguments if word.startswith(DD_OUTPUT)]
    found = option_values(arguments, OUTPUT_OPTIONS.get(program, ())) + into
    if program in TAR_PROGRAMS and tar_creates(arguments):
        found += tar_files(arguments)
    return found


def content_written_paths(program: str, arguments: list[str]) -> list[str]:
    return [] if program in MODE_ONLY_PROGRAMS else written_paths(program, arguments)


def directory_after(program: str, arguments: list[str]) -> str | None:
    if program == POPD:
        return None
    if program in CHANGING_FOLDER_FIRST:
        moved = option_values(arguments, CHANGING_FOLDER_FIRST[program])
        return moved[0] if moved else ""
    if program not in CHANGE_DIRECTORY:
        return ""
    target = first_argument(arguments)
    if UNKNOWN_DIRECTORY_WORDS & set(arguments) or (not target and program == PUSHD):
        return None
    return target or HOME_MARK


def home_path_folders(home: Path, project: Path, environ=os.environ) -> list[Path]:
    home_place, project_place = real_place(str(home)), real_place(str(project))
    entries = [os.path.expanduser(entry) for entry in environ.get("PATH", "").split(os.pathsep)]
    found = [real_place(entry) for entry in entries if os.path.isabs(entry)]
    return list(dict.fromkeys(place for place in found if is_inside(place, home_place)
                              and not is_within(place, project_place) and not is_within(project_place, place)))


def python_user_sites(home: Path) -> list[Path]:
    return [Path(found) for found in sorted(glob.glob(str(Path(home) / PYTHON_USER_SITES)))]


def python_startup_files(home: Path) -> list[Path]:
    return [place for site in python_user_sites(home) for pattern in PYTHON_STARTUP_FILES
            for place in sorted(site.glob(pattern))]


def is_python_package(folder: Path) -> bool:
    return folder.is_dir() and not any(fnmatch.fnmatch(folder.name, pattern) for pattern in PYTHON_NOT_PACKAGES)


def python_packages(home: Path) -> list[Path]:
    return [folder for site in python_user_sites(home) for folder in sorted(site.iterdir()) if is_python_package(folder)]


def is_python_startup_file(place: Path, home: Path) -> bool:
    home_place = real_place(str(home))
    if not is_inside(place, home_place):
        return False
    relative = PurePosixPath(Path(os.path.relpath(place, home_place)).as_posix())
    if is_user_site(relative.parent):
        return any(fnmatch.fnmatch(relative.name, pattern) for pattern in PYTHON_STARTUP_FILES)
    return relative.name == PYTHON_PACKAGE_START and is_user_site(relative.parent.parent)


def is_user_site(relative: PurePosixPath) -> bool:
    site = PurePosixPath(PYTHON_USER_SITES)
    return len(relative.parts) == len(site.parts) and fnmatch.fnmatch(relative.as_posix(), str(site))


MAX_LINK_HOPS = 40


def own_program_folder(projects: list[Path]) -> list[str]:
    if sys.prefix == sys.base_prefix:
        return []
    folder = Path(sys.executable).parent
    return [] if any(is_within(real_place(str(folder)), project) for project in projects) else [str(folder)]


def user_can_change(place: Path) -> bool:
    if sys.platform == "win32":
        return False
    return any(os.access(folder, os.W_OK) for folder in (place, *place.parents) if folder.exists())


def is_trusted_folder(place: Path, writable: list[Path]) -> bool:
    return not any(is_within(place, folder) for folder in writable) and not user_can_change(place)


def is_trusted_path(path: str, writable: list[Path], hops: int = 0) -> bool:
    if hops > MAX_LINK_HOPS:
        return False
    parts = Path(os.path.normpath(path)).parts
    current = Path(parts[0])
    for index, part in enumerate(parts[1:], start=1):
        step = current / part
        if os.path.islink(step):
            if not is_trusted_folder(real_place(str(current)), writable):
                return False
            target = Path(os.path.normpath(current / os.readlink(step)))
            return is_trusted_path(str(target.joinpath(*parts[index + 1:])), writable, hops + 1)
        current = step
    return is_trusted_folder(current.parent, writable)


def link_holders(path: str, hops: int = 0) -> list[Path]:
    if hops > MAX_LINK_HOPS:
        return []
    parts = Path(os.path.normpath(path)).parts
    current = Path(parts[0])
    for index, part in enumerate(parts[1:], start=1):
        step = current / part
        if os.path.islink(step):
            target = Path(os.path.normpath(current / os.readlink(step)))
            return [real_place(str(current)), *link_holders(str(target.joinpath(*parts[index + 1:])), hops + 1)]
        current = step
    return []


def path_link_holders(environ=os.environ) -> list[Path]:
    entries = [os.path.expanduser(entry) for entry in environ.get("PATH", "").split(os.pathsep)]
    return list(dict.fromkeys(holder for entry in entries if os.path.isabs(entry) for holder in link_holders(entry)))


def changeable_places(project: Path | None = None) -> tuple[list[Path], list[Path]]:
    projects = [real_place(str(place)) for place in dict.fromkeys([Path.cwd(), *([project] if project else [])])]
    return [*writable_folders(Path.cwd()), *projects, *(writable_folders(project) if project else [])], projects


def trusted_program(path: str, project: Path | None = None) -> str:
    writable, _projects = changeable_places(project)
    return path if is_trusted_path(path, writable) else ""


def system_program(name: str, project: Path | None = None, environ=os.environ) -> str:
    writable, projects = changeable_places(project)
    entries = [entry for entry in environ.get("PATH", "").split(os.pathsep) if os.path.isabs(entry)]
    for entry in entries:
        found = program_in(name, [entry], environ)
        if found and is_trusted_path(found, writable):
            return found
    return program_in(name, own_program_folder(projects), environ)


def program_names(name: str, environ=os.environ) -> list[str]:
    if sys.platform != "win32" or os.path.splitext(name)[1]:
        return [name]
    extensions = [extension for extension in environ.get("PATHEXT", WINDOWS_PROGRAM_EXTENSIONS).split(";") if extension]
    return [name, *(name + extension.lower() for extension in extensions)]


def program_in(name: str, folders: list[str], environ=os.environ) -> str:
    for folder in folders:
        for candidate in program_names(name, environ):
            path = os.path.join(folder, candidate)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
    return ""


def git_environment(environ=os.environ) -> dict:
    return {**environ, **GIT_OWN_SETTINGS_ONLY}


def enclosing_git_markers(root: Path) -> list[Path]:
    markers = [folder / GIT_FOLDER for folder in (Path(root), *Path(root).parents)]
    return [marker for marker in markers if marker.is_dir() or marker.is_file()]


def named_common_folder(own: Path) -> Path | None:
    try:
        named = (own / GIT_COMMON_FILE).read_text(errors="replace").strip()
    except OSError:
        return None
    return real_place(str(own / named)) if named else None


def marked_git_folders(marker: Path) -> list[Path]:
    own = real_place(str(marker)) if marker.is_dir() else linked_git_folder(marker)
    if own is None:
        return []
    common = named_common_folder(own)
    return [own, *([common] if common is not None else [])]


def git_folders_found(root: Path) -> list[Path]:
    return list(dict.fromkeys(folder for marker in enclosing_git_markers(root) for folder in marked_git_folders(marker)))


def is_git_folder(folder: Path) -> bool:
    marked = (folder / GIT_CONFIG).is_file() or (folder / GIT_COMMON_FILE).is_file()
    return marked and (folder / GIT_HEAD_FILE).is_file()


def inner_git_folders(git_folder: Path) -> list[Path]:
    found = []
    for name in GIT_INNER_FOLDERS:
        inner = git_folder / name
        if not inner.is_dir() or inner.is_symlink():
            continue
        for current, folders, _files in os.walk(inner):
            if is_git_folder(Path(current)):
                found.append(real_place(current))
            if len(found) >= MAX_GIT_SEARCH_FOLDERS:
                return found
    return found


def linked_git_folder(marker: Path) -> Path | None:
    try:
        named = marker.read_text(errors="replace").strip()
    except OSError:
        return None
    if not named.startswith(GIT_FOLDER_LINK):
        return None
    return real_place(str(marker.parent / named[len(GIT_FOLDER_LINK):].strip()))


@dataclass
class RepositorySearch:
    root: Path
    folders: dict = field(default_factory=dict)
    markers: dict = field(default_factory=dict)
    unsearched: set = field(default_factory=set)
    enclosing: list = field(default_factory=list)
    marker_files: set = field(default_factory=set)
    links: set = field(default_factory=set)
    names: dict = field(default_factory=dict)

    def git_folders(self) -> list[Path]:
        return list(dict.fromkeys(folder for found in self.markers.values() for folder in found))

    def unsearched_in_project(self) -> list[str]:
        return [folder for folder in self.unsearched if is_within(Path(folder), self.root)]

    def note(self) -> str:
        inside = len(self.unsearched_in_project())
        linked = len(self.unsearched) - inside
        notes = [SEARCH_CAPPED_NOTE.format(count=inside)] if inside else []
        return "; ".join(notes + ([LINKED_CAPPED_NOTE.format(count=linked)] if linked else []))


def folder_time(folder: str) -> int | None:
    try:
        seen = os.stat(folder, follow_symlinks=False)
    except OSError:
        return None
    return seen.st_ctime_ns if stat.S_ISDIR(seen.st_mode) else None


def listed_entries(folder: str) -> list[os.DirEntry] | None:
    try:
        with os.scandir(folder) as found:
            return list(itertools.islice(found, MAX_SEARCHED_ENTRIES + 1))
    except OSError:
        return None


def git_marker_folder(entry: os.DirEntry) -> Path | None:
    try:
        if entry.is_dir(follow_symlinks=False):
            return real_place(entry.path)
        return linked_git_folder(Path(entry.path)) if entry.is_file(follow_symlinks=False) else None
    except OSError:
        return None


def small_file_start(path: Path, limit: int) -> bytes | None:
    handle = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        return os.read(handle, limit) if stat.S_ISREG(os.fstat(handle).st_mode) else None
    finally:
        os.close(handle)


def has_git_head(folder: Path) -> bool:
    head = small_file_start(folder / GIT_HEAD_FILE, MAX_HEAD_BYTES)
    return head is not None and bool(GIT_HEAD_CONTENT.match(head))


def says_bare(folder: Path) -> bool:
    config = small_file_start(folder / GIT_CONFIG, MAX_BARE_CONFIG_BYTES)
    return config is not None and bool(BARE_SETTING.search(config))


def is_bare_repository(folder: Path) -> bool:
    try:
        if not has_git_head(folder):
            return False
        return ((folder / BARE_OBJECTS).is_dir() and (folder / BARE_REFS).is_dir()) or says_bare(folder)
    except OSError:
        return False


def is_plain_file(entry: os.DirEntry) -> bool:
    try:
        return entry.is_file(follow_symlinks=False)
    except OSError:
        return False


def is_searched_folder(entry: os.DirEntry) -> bool:
    try:
        return entry.name not in SKIPPED_SEARCH_FOLDERS and entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def is_link(entry: os.DirEntry) -> bool:
    try:
        return entry.is_symlink()
    except OSError:
        return False


def writable_places_outside(root: Path) -> list[Path]:
    return [*temporary_folders(), real_place(str(settings.auto_cache_dir(root)))]


def leads_outside_into_writable(link: str, root: Path) -> bool:
    target = real_place(link)
    return (not is_within(target, real_place(str(root)))
            and any(is_within(target, place) for place in writable_places_outside(root)))


def is_unwatched_link(search: RepositorySearch, link: str) -> bool:
    target = real_place(link)
    return (target in writable_places_outside(search.root)
            or any(is_within(Path(folder), target) for folder in search.unsearched))


def is_fully_tracked(search: RepositorySearch, target: Path) -> bool:
    return all(folder in search.names for folder in search.unsearched if is_within(Path(folder), target))


def linked_states(search: RepositorySearch) -> frozenset[tuple[str, str, bool, bool]]:
    found = set()
    for link in search.links:
        if os.path.islink(link):
            target = real_place(link)
            found.add((link, str(target), target.is_dir(), is_fully_tracked(search, target)))
    return frozenset(found)


def unwatched_links(search: RepositorySearch) -> frozenset[tuple[str, str, bool, bool]]:
    return frozenset(state for state in linked_states(search) if is_unwatched_link(search, state[0]))


def linked_folder_to_search(search: RepositorySearch, link: str) -> str | None:
    if not os.path.islink(link) or not leads_outside_into_writable(link, search.root):
        return None
    target = str(real_place(link))
    return target if os.path.isdir(target) and target not in search.folders else None


def followed_links(search: RepositorySearch, entries: list[os.DirEntry]) -> list[str]:
    links = [entry.path for entry in entries if is_link(entry) and leads_outside_into_writable(entry.path, search.root)]
    search.links.update(links)
    return [found for found in (linked_folder_to_search(search, link) for link in links) if found]


def all_entries(folder: str) -> list[os.DirEntry] | None:
    try:
        with os.scandir(folder) as found:
            return list(itertools.islice(found, MAX_TRACKED_NAMES + 1))
    except OSError:
        return None


def known_names(search: RepositorySearch, folder: str, had_marker: bool) -> frozenset[str]:
    children = {os.path.basename(place) for place in search.folders if os.path.dirname(place) == folder}
    return frozenset(children | ({GIT_FOLDER} if had_marker else set()))


def registered_subfolders(search: RepositorySearch, entries: list[os.DirEntry]) -> None:
    for entry in entries:
        if len(search.folders) >= MAX_SEARCHED_FOLDERS:
            return
        changed = folder_time(entry.path) if is_searched_folder(entry) and entry.path not in search.folders else None
        if changed is not None:
            search.folders[entry.path] = (changed, time.time_ns())


def newly_named(search: RepositorySearch, folder: str, seen_before: bool, had_marker: bool) -> list[str]:
    entries = None if is_within(Path(folder), search.root) else all_entries(folder)
    if entries is None or len(entries) > MAX_TRACKED_NAMES:
        search.names.pop(folder, None)
        return []
    names = frozenset(entry.name for entry in entries)
    known = search.names.get(folder)
    if known is None and seen_before:
        known = known_names(search, folder, had_marker)
    elif known is None and os.path.dirname(folder) in search.folders:
        known = frozenset()
    elif known is None:
        registered_subfolders(search, entries)
        known = names
    search.names[folder] = names
    fresh = [entry for entry in entries if entry.name not in known or (had_marker and entry.name == GIT_FOLDER)]
    marker = next((git_marker_folder(entry) for entry in fresh if entry.name == GIT_FOLDER), None)
    if marker is not None:
        search.markers[folder] = (marker,)
    return [*(entry.path for entry in fresh if is_searched_folder(entry) and entry.path not in search.folders),
            *followed_links(search, fresh)]


def scanned_into(search: RepositorySearch, folder: str) -> list[str]:
    seen_before = folder in search.folders
    had_marker = search.markers.pop(folder, None) is not None
    search.unsearched.discard(folder)
    changed = folder_time(folder)
    entries = listed_entries(folder) if changed is not None else None
    if entries is None:
        search.folders.pop(folder, None)
        search.names.pop(folder, None)
        return []
    search.folders[folder] = (changed, time.time_ns())
    if len(entries) > MAX_SEARCHED_ENTRIES:
        search.unsearched.add(folder)
        return newly_named(search, folder, seen_before, had_marker)
    search.names.pop(folder, None)
    marker = next((git_marker_folder(entry) for entry in entries if entry.name == GIT_FOLDER), None)
    search.marker_files.update(entry.path for entry in entries if entry.name == GIT_FOLDER and is_plain_file(entry))
    bare = is_bare_repository(Path(folder))
    found = [*([marker] if marker is not None else []), *([real_place(folder)] if bare else [])]
    if found:
        search.markers[folder] = tuple(found)
    skipped = {BARE_OBJECTS} if bare else set()
    return [*(entry.path for entry in entries
              if is_searched_folder(entry) and entry.name not in skipped and entry.path not in search.folders),
            *followed_links(search, entries)]


def searched_from(search: RepositorySearch, starts: list[str]) -> RepositorySearch:
    waiting = deque(starts)
    while waiting:
        if len(search.folders) >= MAX_SEARCHED_FOLDERS:
            search.unsearched.update(waiting)
            break
        waiting.extend(scanned_into(search, waiting.popleft()))
    return search


def searched(root: Path) -> RepositorySearch:
    search = RepositorySearch(Path(root), enclosing=git_folders_found(root))
    return searched_from(search, [str(root)])


def may_have_changed(folder: str, seen: tuple[int, int]) -> bool:
    changed, scanned = seen
    return folder_time(folder) != changed or scanned - changed < UNSURE_CHANGE_NANOSECONDS


def refreshed(search: RepositorySearch) -> RepositorySearch:
    changed = [folder for folder, seen in list(search.folders.items()) if may_have_changed(folder, seen)]
    for folder in changed:
        searched_from(search, scanned_into(search, folder))
    search.links = {link for link in search.links if os.path.islink(link)}
    newly_reached = [found for found in (linked_folder_to_search(search, link) for link in sorted(search.links)) if found]
    return searched_from(search, newly_reached)


def nested_git_folders(root: Path) -> list[Path]:
    return searched(root).git_folders()


def git_folders_in_reach(root: Path, search: RepositorySearch | None = None) -> list[Path]:
    search = search or searched(root)
    found = [*search.enclosing, *git_folders_found(root), *search.git_folders()]
    found += [inner for folder in list(found) for inner in inner_git_folders(folder)]
    return list(dict.fromkeys(found))


def git_places(root: Path, search: RepositorySearch | None = None) -> tuple[list[Path], list[Path]]:
    return places_in_git_folders(git_folders_in_reach(root, search))


def places_in_git_folders(folders: list[Path]) -> tuple[list[Path], list[Path]]:
    running = [folder / name for folder in folders for name in GIT_RUNNING_FOLDERS]
    return running, [folder.joinpath(*part) for folder in folders for part in GIT_RUNNING_PARTS]


def is_git_running_part(parts: tuple[str, ...]) -> bool:
    if parts[:1] and parts[0] in GIT_RUNNING_FOLDERS or parts in GIT_RUNNING_PARTS:
        return True
    if parts[:1] and parts[0] in GIT_INNER_FOLDERS:
        return any(is_git_running_part(parts[index:]) for index in range(2, len(parts)))
    return False


def runs_in_git(place: Path, root: Path | None) -> bool:
    parts = compared(place).parts
    if any(is_git_running_part(parts[index + 1:]) for index, part in enumerate(parts) if part == GIT_FOLDER):
        return True
    if any(is_git_running_part(parts[len(folder.parts):]) for folder in Path(place).parents
           if is_bare_repository(folder)):
        return True
    if root is None:
        return False
    asked = git_folders_found(root)
    return any(is_within(place, folder) and is_git_running_part(compared(place).relative_to(compared(folder)).parts)
               for folder in asked)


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


def folded(place: Path) -> Path:
    return Path(str(compared(place)).casefold())


def is_own_setting(place: Path, own_settings: list[Path]) -> bool:
    return any(folded(place).is_relative_to(folded(real_place(str(folder)))) for folder in own_settings)


def place_reason_of_own_settings(place: Path, own_settings: list[Path]) -> str:
    return OWN_SETTINGS.format(path=place) if is_own_setting(place, own_settings) else ""


def closing_brace(text: str, start: int) -> int:
    depth = 0
    for index in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return index
    return -1


def braced_value(inner: str, known: dict) -> str | None:
    if SHELL_NAME.fullmatch(inner):
        return known.get(inner)
    found = BRACED_DEFAULT.match(inner)
    if not found:
        return None
    name, operator, word = found.groups()
    value = known.get(name)
    if value is None or (operator.startswith(":") and value == ""):
        value = with_variables(word, known)
        if operator.endswith("="):
            known[name] = value
    return value


def expanded_at(text: str, index: int, known: dict) -> tuple[str, int]:
    if text.startswith("${", index):
        end = closing_brace(text, index + 1)
        if end < 0:
            return text[index:], len(text)
        value = braced_value(text[index + 2:end], known)
        return (text[index:end + 1] if value is None else value), end + 1
    named = SHELL_NAME.match(text, index + 1)
    if named and named.group(0) in known:
        return known[named.group(0)], named.end()
    return text[index], index + 1


def with_variables(text: str, known: dict) -> str:
    text, pieces, index = HOME_TILDE.sub(known["HOME"] + "/", text), [], 0
    while index < len(text):
        if text[index] != "$":
            pieces.append(text[index])
            index += 1
            continue
        piece, index = expanded_at(text, index, known)
        pieces.append(piece)
    return "".join(pieces)


def starting_variables(home: Path, environ) -> dict:
    named = {name: environ[name] for name in START_FILE_VARIABLES if os.path.isabs(environ.get(name, ""))}
    return {**named, "HOME": str(home)}


@dataclass
class StartFileReading:
    files: list = field(default_factory=list)
    folders: list = field(default_factory=list)


def line_words(expanded: str) -> list[str]:
    try:
        return shlex.split(expanded, comments=True)
    except ValueError:
        return MENTIONED_WORD.findall(expanded)


def word_parts(word: str) -> list[str]:
    return MENTIONED_WORD.findall(word)


def sourced_operands(words: list[str]) -> list[str]:
    return [words[index + 1] for index, word in enumerate(words[:-1]) if word in SOURCING_WORDS]


def is_resolved_place(word: str) -> bool:
    return os.path.isabs(word) and not UNRESOLVED_SHELL.search(word)


def literal_folder(word: str, pattern: re.Pattern) -> Path:
    prefix = word[:pattern.search(word).start()]
    return Path(prefix) if prefix.endswith("/") else Path(prefix).parent


def glob_folder(word: str) -> Path:
    return literal_folder(word, GLOB_PATTERN)


def unresolved_source_folder(operand: str, place: Path, home: Path) -> Path:
    if operand.startswith(str(home) + "/") and UNRESOLVED_SHELL.search(operand):
        folder = literal_folder(operand, UNRESOLVED_SHELL)
        if folder != home:
            return folder
    return place.parent


def noted_mention(word: str, sources: bool, sourced: bool, reading: StartFileReading) -> Path | None:
    place = Path(word)
    if GLOB_PATTERN.search(word):
        reading.folders.append(glob_folder(word))
        return None
    if place.is_dir():
        if sources:
            reading.folders.append(place)
        return None
    reading.files.append(place)
    if sourced and not place.exists():
        reading.folders.append(nearest_existing_folder(place))
    return place if place.is_file() else None


def read_start_text(place: Path, home: Path, known: dict, reading: StartFileReading) -> list[tuple[Path, dict]]:
    following, home_prefix = [], str(home) + "/"
    if is_too_big(place):
        reading.folders.append(place.parent)
    for raw in mentioning_text(place).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        assigned = SHELL_ASSIGNMENT.match(line)
        if assigned:
            known[assigned.group(1)] = with_variables(assigned.group(3), known)
        words = line_words(with_variables(line, known))
        operands = sourced_operands(words)
        reading.folders += [unresolved_source_folder(operand, place, home) for operand in operands
                            if not is_resolved_place(operand)]
        sources = bool(operands) or LOOPING_WORD in words
        for word in words:
            for part in (part for part in word_parts(word) if is_resolved_place(part) and part.startswith(home_prefix)):
                found = noted_mention(part, sources, part in operands, reading)
                if found is not None:
                    following.append((found, dict(known)))
    return following


def read_start_files(home: Path, environ=os.environ) -> StartFileReading:
    home, seen = Path(home), set()
    reading = StartFileReading(files=zsh_start_files(home, environ))
    waiting = [(place, 0, starting_variables(home, environ)) for place in shell_start_files(home, environ)]
    while waiting and len(reading.files) < MAX_MENTIONED_FILES:
        place, depth, known = waiting.pop(0)
        key = real_place(str(place))
        if key in seen:
            continue
        seen.add(key)
        for found, carried in read_start_text(place, home, known, reading):
            if real_place(str(found)) in seen:
                continue
            if depth + 1 < MENTION_DEPTH:
                waiting.append((found, depth + 1, carried))
            else:
                reading.folders.append(found.parent)
    reading.folders += [place.parent for place, _depth, _known in waiting]
    folders = [folder for folder in dict.fromkeys(reading.folders) if folder != home]
    return StartFileReading(list(dict.fromkeys(reading.files))[:MAX_MENTIONED_FILES], folders)


def nearest_existing_folder(place: Path) -> Path:
    return next((folder for folder in place.parents if folder.is_dir()), Path(place.anchor))


def is_too_big(place: Path) -> bool:
    try:
        return place.is_file() and place.stat().st_size > MAX_MENTIONING_BYTES
    except OSError:
        return False


def mentioning_text(place: Path) -> str:
    try:
        if not place.is_file() or place.stat().st_size > MAX_MENTIONING_BYTES:
            return ""
        return place.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def zsh_folder(home: Path, environ) -> Path | None:
    known = starting_variables(home, environ)
    for raw in mentioning_text(Path(home) / ZSH_ENVIRONMENT_FILE).splitlines():
        assigned = SHELL_ASSIGNMENT.match(raw.strip())
        if assigned:
            known[assigned.group(1)] = with_variables(assigned.group(3), known)
    named = known.get(ZSH_FOLDER_VARIABLE, "")
    return Path(named) if is_resolved_place(named) else None


def zsh_start_files(home: Path, environ) -> list[Path]:
    folder = zsh_folder(home, environ)
    return [folder / name for name in ZSH_START_FILES] if folder is not None else []


def shell_start_files(home: Path, environ=os.environ) -> list[Path]:
    fish = sorted(Path(home, FISH_START_FOLDER).glob(FISH_START_FILES))
    return [*(Path(home) / name for name in SHELL_START_FILES), *fish, *zsh_start_files(home, environ)]


def runs_later(place: Path, home: Path, project: Path | None = None) -> bool:
    files = [real_place(str(Path(home) / name)) for name in LATER_RUNNING_FILES]
    reading = read_start_files(home)
    files += [real_place(str(found)) for found in reading.files]
    folders = [real_place(str(Path(home) / name)) for name in LATER_RUNNING_FOLDERS]
    folders += [real_place(str(found)) for found in reading.folders
                if project is None or not is_within(real_place(str(project)), found)]
    folders += home_path_folders(home, project) if project is not None else []
    if any(compared(place) == compared(file) for file in files) or any(is_within(place, folder) for folder in folders):
        return True
    return is_python_startup_file(place, home) or runs_in_git(place, project)


def place_reason(place: Path, project: Path, own_settings: list[Path]) -> str:
    if place_reason_of_own_settings(place, own_settings):
        return OWN_SETTINGS.format(path=place)
    if runs_later(place, Path.home(), project):
        return LATER_PLACE.format(path=place)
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


def lexical_place(path: str, folder: Path | None) -> Path | None:
    expanded = os.path.expanduser(path)
    if os.path.isabs(expanded):
        return Path(os.path.normpath(expanded))
    return Path(os.path.normpath(Path(folder) / expanded)) if folder is not None else None


def escaped_character(found: re.Match) -> str:
    code = found.group(1)
    if code[0] in HEX_ESCAPES and len(code) > 1:
        value = int(code[1:], 16)
        return chr(value) if value <= LARGEST_CHARACTER else ""
    if code[0] in OCTAL_DIGITS:
        return chr(int(code, 8))
    if code[0] == CONTROL_ESCAPE and len(code) > 1:
        return chr(ord(code[1]) & CONTROL_MASK)
    return SIMPLE_ESCAPES.get(code, code)


def decoded_escapes(text: str) -> str:
    return ESCAPE.sub(escaped_character, text)


def without_line_continuations(command: str) -> str:
    return command.replace(LINE_CONTINUATION, "")


def with_ansi_c_decoded(command: str) -> str:
    return ANSI_C_STRING.sub(lambda found: shlex_quoted(decoded_escapes(found.group(1))), command)


def shlex_quoted(text: str) -> str:
    return "'" + text.replace("'", "'\"'\"'") + "'"


def flattened(command: str) -> str:
    return QUOTING.sub("", without_line_continuations(command))


def setting_spellings(folder: Path, home: Path) -> list[str]:
    folder, home = Path(folder), Path(home)
    spellings = [str(folder)]
    if folder.is_relative_to(home) and folder != home:
        relative = folder.relative_to(home).as_posix()
        spellings += [relative, *(form + relative for form in VARIABLE_FORMS)]
    if len(folder.parts) > 1:
        spellings.append(f"{folder.parent.name}/{folder.name}")
    return spellings


def names_spelling(text: str, spelling: str) -> bool:
    flexible = re.escape(spelling).replace("/", r"[\\/]+")
    return bool(re.search(NAME_EDGE_BEFORE + flexible + NAME_EDGE_AFTER, text, re.IGNORECASE))


def glob_names(text: str, name: str) -> bool:
    return any(GLOB_CHARACTERS & set(word) and fnmatch.fnmatch(name.casefold(), word.casefold())
               for word in WORD_SPLITTING.split(text) if word)


def own_settings_named(command: str, own_settings: list[Path], home: Path) -> str:
    text = flattened(command)
    for folder in own_settings:
        spellings = setting_spellings(folder, home) if folder.name != OWN_PROJECT_FOLDER else [OWN_PROJECT_FOLDER]
        named = next((spelling for spelling in spellings if names_spelling(text, spelling)), "")
        if named or glob_names(text, folder.name):
            return NAMES_OWN_SETTINGS.format(name=named or folder.name)
    return ""
