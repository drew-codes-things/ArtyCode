import base64
import difflib
import fnmatch
import glob
import importlib
import itertools
import json
import ntpath
import os
import posixpath
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from arty_cli import (admin, asked_call, docked, elevation, eyes, finish, own_files, plans, pullrequests, rules, safe_git,
                      sandbox, settings, tools)

YES, NO, ALWAYS, SAVE = "y", "n", "a", "s"
GIT_TEXT_ON_WINDOWS = {**safe_git.UTF8_ON_WINDOWS, "errors": "surrogateescape"} if safe_git.UTF8_ON_WINDOWS else {}
AUTO_ANSWER = "u"
AGREEING = (YES, ALWAYS, SAVE)
RULE_WILDCARDS = re.compile(r"([*?\[])")
MAX_PREVIEW_CHARS = 6_000
POWERSHELL_READ_ONLY = {"get-childitem", "get-content", "select-string", "get-location"}
READ_ONLY_PROGRAMS = {"ls", "pwd", "cat", "head", "tail", "wc", "grep", "rg", "find", "tree", "which", "file", "stat",
                      "du", "diff", "dir", "type"} | POWERSHELL_READ_ONLY
READ_ONLY_GIT = {"status", "diff", "log", "show", "branch", "blame", "rev-parse", "ls-files"}
FIND_ACTIONS = {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"}
RG_RUNNING_OPTIONS = ("--pre", "--hostname-bin")
GIT_WRITING_OPTIONS = ("--output", "--ext-diff", "--exec-path")
GIT_RUNNING_OPTIONS = ("--textconv", "--upload-pack", "--receive-pack", "--exec=", "--open-files-in-pager")
GIT_NAMED = re.compile(r"\bgit\b")
UNREAD_GIT_STEP = "git"
GIT_CONFIG_OPTIONS = ("-c", "--config-env")
GIT_GREP_PAGER_OPTION = "-O"
GH_PROGRAM = "gh"
READ_ONLY_GH = {"pr": {"view", "list", "diff", "checks", "status"}, "issue": {"view", "list", "status"},
                "run": {"view", "list"}, "release": {"view", "list"}, "repo": {"view"}, "workflow": {"view", "list"}}
READ_ONLY_GH_ALONE = {"status"}
GH_ASKING_OPTIONS = {"--web", "--output", "--dir", "--watch"}
GH_ASKING_LETTERS = set("wOD")
GH_REPO_SHORT = "-R"
GH_REPO_LETTER = "R"
GH_REPO_OPTION = "--repo"
GH_HOSTNAME_OPTION = "--hostname"
GH_REPO_GROUP = "repo"
GH_FILTER_SHORTS = ("-q", "-t")
GH_FILTER_OPTIONS = {"--jq", "--template"}
GH_FILTER_REACHING_WORDS = ("env", "import", "include", "input")
GITHUB_HOST = "github.com"
URL_MARK = "://"
SSH_ADDRESS = re.compile(r"^[^@/\s]+@([^:/\s]+):")
HOST_PATH_SLASHES = 2
HOST_WITH_PORT = re.compile(r"^[^/\s@:]+:\d+/")
PROGRAMS_RUNNING_GIT = {"git", GH_PROGRAM}
BRANCH_LISTING_FLAGS = {"-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "-l", "--list", "--show-current",
                        "--color", "--no-color", "--column", "--no-column", "-i", "--ignore-case", "--abbrev",
                        "--no-abbrev", "--omit-empty", "-q", "--quiet"}
BRANCH_FILTERS = {"--contains", "--no-contains", "--merged", "--no-merged", "--points-at", "--sort", "--format"}
BRANCH_LIST_ONLY = {"-l", "--list"}
GREP_LINK_FOLLOWING = ("R", ("--dereference-recursive",))
LINK_FOLLOWING_FLAGS = {"grep": GREP_LINK_FOLLOWING, "egrep": GREP_LINK_FOLLOWING, "fgrep": GREP_LINK_FOLLOWING,
                        "rg": ("L", ("--follow",)),
                        "ls": ("L", ("--dereference",)), "du": ("L", ("--dereference",)),
                        "tree": ("loRH", ("--o",)), "file": ("C", ("--compile",)), "diff": ("r", ("--recursive",))}
FIND_LINK_FOLLOWING = {"-L", "-follow"}
SHELL_DIRECTORY_STACK = ("~+", "~-")
WINDOWS_ABSOLUTE = re.compile(r"^([A-Za-z]:|\\\\|//)")
WINDOWS_PATH_SEPARATORS = re.compile(r"[\\/:]")
POWERSHELL_DRIVES = {"alias", "cert", "env", "function", "hkcu", "hklm", "variable", "wsman", "temp"}
PROVIDER_QUALIFIER = "::"
POWERSHELL_LIST_MARK = ","
FLAG_VALUE_MARKS = ":="
GLOB_CHARACTERS = set("*?[")
SHELL_EXPANDING_CHARACTERS = GLOB_CHARACTERS | {"~"}
PARENT_FOLDER = ".."
SHELL_PATTERN = re.compile(r"[*?]|\[.*\]")
BASH_ONLY_BRACKETS = re.compile(r"\[(?:\^|!?\[[:=.])")
END_OF_OPTIONS = "--"
QUOTED_OR_ESCAPED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"|\\.", re.DOTALL)
GIT_PROGRAM_SETTINGS = re.compile(r"^(core\.(fsmonitor|pager|sshcommand|askpass|editor)|diff\.external|"
                                  r"diff\..+\.(textconv|command)|filter\..+\.(clean|smudge|process)|"
                                  r"gpg(\..+)?\.program|log\.showsignature|include(if)?\..+)=", re.IGNORECASE)
GIT_HARMLESS_VALUES = {"", "false", "true", "0", "1", "no", "yes", "off", "on", "cat", "less"}
GIT_LOCAL_SCOPES = ("local", "worktree", "command")
GIT_CONFIG_SECONDS = 10
SHELL_CONTROL = re.compile(r"[;&|<>`$\n]")
GROUPING = set("(){}")
QUOTES = "'\""
POWERSHELL_SINGLE_QUOTES = "\u2018\u2019\u201a\u201b"
POWERSHELL_DOUBLE_QUOTES = "\u201c\u201d\u201e"
POWERSHELL_DASHES = "\u2013\u2014\u2015"
PLAIN_SPACING = " \t\n"
COMMENT_MARK = "#"
LINE_CONTINUATION = "\\\n"
CARRIAGE_RETURN = "\r"
READING_TOOLS = ("read_file", "list_files", "search", "search_code", "impact", eyes.VIEW_IMAGE)
FREE_TOOLS = ("command_output", "stop_command", "todo_write", tools.TRANSCRIPT_TOOL, *docked.FREE_TOOLS)
TYPING_TOOLS = (docked.START_TOOL, docked.SEND_TOOL)
CONFINED_TOOLS = tools.COMMAND_TOOLS
EDITS = "edits"
WEB_SEARCH = "web_search"
DEFAULT, AUTO_EDIT, AUTO, PLAN, ALLOW_ALL = "default", "auto-edit", "auto", "plan", "allow-all"
MODES = (DEFAULT, AUTO_EDIT, AUTO, PLAN, ALLOW_ALL)
QUIET_MODES = (AUTO, ALLOW_ALL)
MODE_MEANINGS = {DEFAULT: "asks before it changes anything",
                 AUTO_EDIT: "edits without asking, asks before commands",
                 AUTO: "never asks; commands stay in the sandbox when there is one",
                 PLAN: "looks and plans, changes nothing",
                 ALLOW_ALL: "asks only before a command it can't read"}
PLAN_MODES = {ALWAYS: AUTO_EDIT, AUTO_ANSWER: AUTO}
BUILD_FRESH = "build-fresh"
BUILD_CANCELLED = "build-cancelled"
BUILD_PREFIX = "build:"
OWN_SETTINGS_FOLDER = ".arty"
REFUSED_LEAD = "The user didn't allow that, so it wasn't done."
AUTO_LEFT_ALONE_LEAD = ("Not changed: auto mode with the sandbox changes only files a sandboxed command could change (in "
                        "the project and temporary folders), and leaves alone files that need administrator rights, "
                        "run code later or hold ArtyCode's own settings")
AUTO_OUT_OF_REACH = "a sandboxed command can't change {path}"
AUTO_LEFT_ALONE = (AUTO_LEFT_ALONE_LEAD + " ({reason}). Don't try another way round it; say so. To change it, switch "
                   "to allow-all or another mode, or change it by hand.")
AUTO_HELPER_REFUSAL = ("Not done: a helper working for an auto session doesn't look outside the project or run git where "
                       "the repository's settings name a program for git to run. Say in your answer what you could not "
                       "look at.")
REFUSED = REFUSED_LEAD + " Don't try another way round it; say so and ask what they'd like."
REFUSED_INSTEAD = (REFUSED_LEAD + " They said what to do instead: {said}. Do that, and don't try another way round "
                   "what they refused.")
RULE_DENIED = ("A permission rule in the settings forbids this, so it wasn't done. Don't try another way round it; "
               "tell the user.")
UNCHECKABLE_COMMAND = ("A permission rule in the settings forbids some commands, and this command hides which "
                       "programs it runs from that rule (a $ or backtick expansion, brackets or braces, a < or a > "
                       "into a file, a # comment, or a wildcard where a program's name goes), so it wasn't run. If it "
                       "is allowed, write it again as plain words without those; don't try another way round the rule.")
UNCHECKABLE_QUESTION = "Run: {command}? (allow-all still asks: ArtyCode can't tell which programs this runs)"
RULE_SHAPE = re.compile(r"^([A-Za-z0-9_*?\[\]-]+)(?:\((.*)\))?$", re.DOTALL)
TOOL_PATTERN = re.compile(r"[A-Za-z0-9_*?\[\]-]+")
ALLOW_WORD, ASK_WORD, DENY_WORD = "allow", "ask", "deny"
RULE_WORDS = (ALLOW_WORD, ASK_WORD, DENY_WORD)
RULE_LIST_KEYS = (ALLOW_WORD, DENY_WORD)
RULES_KEY = "rules"
PERMISSION_KEYS = (*RULE_LIST_KEYS, RULES_KEY)
RULE_KEYS = ("tool", "match", "path", "do")
PATTERN_KEYS = ("match", "path")
PATH_KEY = "path"
EVERYTHING_INSIDE = "*"
EMPTY_PATH = "the path names nothing once ~, ./ and .. are worked out (write the folder or file it should cover)"
RULE_ASK_MARK = "\0rule-ask:"
RULE_ASK_QUESTION = "A permission rule in the settings asks before this: {call}. Allow it?"
UNREAD_RULES = ("Couldn't read {path}, so its permission rules and hooks are unknown: ArtyCode asks before every "
                "action")
UNREAD_IN_AUTO = ("Refused: a settings file can't be read, so every action has to be asked about, and auto mode "
                  "never asks")
RULE_ASKED_IN_AUTO = ("A permission rule in the settings says to ask before this, and auto mode never asks, so it "
                      "wasn't done. Don't try another way round it; tell the user, who can do it themselves or switch "
                      "to another mode.")
UNCHECKABLE_ASKED = ("A permission rule in the settings asks before some commands, and this command hides which "
                     "programs it runs from that rule (a $ or backtick expansion, brackets or braces, a < or a > into "
                     "a file, a # comment, or a wildcard where a program's name goes), so auto mode didn't run it. "
                     "If it isn't one of them, write it again as plain words without those; don't try another way "
                     "round the rule.")
RULES_STOP = ("{problem}. ArtyCode doesn't start while a permission rule it can't read might forbid or ask about "
              "something; fix it in that file.")
SESSION_RULES = "--session-rules"
SESSION_WORDS = (ASK_WORD, DENY_WORD)
SESSION_RULES_STOP = ("The rules given with {option} can't be used, so no session is opened: {problem}. Fix them where "
                      "ArtyCode is started.")
SESSION_WORD_PROBLEM = "do should be ask or deny, because these rules can only tighten the saved ones, not {given!r}"
RULE_LINES_LEAD = ("Deny rules win in every mode; otherwise the last allow or ask rule that matches decides "
                   "(project rules first, then your own).")
RULE_LINES_AUTO = "In auto mode an ask rule refuses the call and tells Arty why, instead of asking."
RULE_LINE = "{word:<5} {rule}  ({source})"
SAVED_THIS_SESSION = "saved this session"
COMMAND_PARTS = re.compile(r"[;&|\n]+")
SETTINGS_FILE = "settings.json"
PROJECT_SETTINGS = Path(".arty") / SETTINGS_FILE
PATH_TOOLS = ("read_file", "write_file", "edit_file", "multi_edit", "notebook_edit", "search", "search_code",
              eyes.VIEW_IMAGE)
LOOKING_TOOLS = (eyes.SCREENSHOT, eyes.HTTP_CHECK)
LOOK_QUESTIONS = {eyes.SCREENSHOT: "Open {url} in a headless browser?", eyes.HTTP_CHECK: "Check {url}?"}
OUTSIDE_PAGE_QUESTION = "Open a file outside the project in a headless browser: {path}?"
PROTECTED_FOLDERS = (".arty", ".git")
PROTECTED_NOTE = "it is part of the project's ArtyCode or git setup, which can run programs"
PLAN_REFUSAL = ("Plan mode is on: nothing may be changed or run except looking. Finish looking, then set out the plan "
                "step by step with present_plan so the user can approve it and switch plan mode off.")
PLAN_TOOL = "present_plan"
PLAN_APPROVED_LEAD = "The user approved the plan."
PLAN_APPROVED = (PLAN_APPROVED_LEAD + " Nothing has been changed yet: anything you tried while plan mode was on was "
                 "refused. Plan mode is off now (mode: {mode}), so carry the plan out with your tools, step by step, "
                 "and then say what you changed.")
PLAN_REJECTED = "The user rejected the plan and plan mode is still on: change nothing yet."
PLAN_FEEDBACK = " Their feedback: {feedback}. Look again if you need to, then present a new plan."
PLAN_NO_FEEDBACK = " They didn't say why; ask what they'd like changed."
PLAN_SAVED_NOT_BUILT = ("The user saved this plan but chose not to build it now, so nothing more is done here. Reply "
                        "with one short sentence saying the plan is saved, and stop.")
PLAN_SAVED_TO_BUILD = ("The user chose to save this plan and build it in a fresh conversation, so nothing more is done "
                       "here. Reply with one short sentence saying the plan is saved, and stop.")
NOT_PLANNING = "Error: plan mode isn't on, so there is nothing to approve; carry on with the work."
EMPTY_PLAN = "Error: the plan is empty; write it out step by step."
PREFIX_RULE_END = ":*"
SESSION_PREFIX_MARK = "run_command prefix:"
TYPING_MARK = "terminal typing:"
TYPING_QUESTION = ("Type into docked terminal {number} ({program}): {text}? This program runs what you type; "
                   "always lets every later line typed into it run")
SHELL_TYPING_QUESTION = "Type into docked shell {number} ({program}){then}: {text}"
THEN_ENTER, WITHOUT_ENTER = ", then press Enter", " (no Enter)"
SHELL_TYPING_REFUSAL = ("Not done: this terminal is a shell; run commands with run_command, or switch to default mode "
                        "to drive this shell line by line. Only ctrl-c, and ctrl-d on an empty line, still go "
                        "through.")
UNCONFINED_TERMINAL_QUESTION = ("Type into docked terminal {number} ({program}), which runs outside the sandbox: "
                                "{text}? Auto mode runs only confined programs without asking")
TERMINAL_HELPER_REFUSAL = ("Not done: a helper working for an auto session doesn't type into a docked program that "
                           "runs outside the sandbox. Say in your answer what you could not do.")
MAX_SUBCOMMAND_WORDS = 2
PROGRAM_WORD = re.compile(r"^[A-Za-z0-9_./+-]+$")
SUBCOMMAND_WORD = re.compile(r"^[a-z][a-z0-9_:-]*$")
SCRIPT_WORD = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_./-]*$")
MODULE_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
MODULE_FLAG = "-m"
RUNNER = re.compile(r"^(python[0-9.]*|pypy[0-9.]*|py|node|nodejs|deno|bun|bunx|npx|pnpx|uvx|ruby|perl|php|lua|java|"
                    r"sh|bash|zsh|dash|ksh|fish|pwsh|powershell|cmd)$")
LAUNCHER_PROGRAMS = {"systemd-run", "systemd-inhibit", "stdbuf", "setsid", "flock", "strace", "ltrace", "chroot",
                     "unshare", "nsenter", "script", "gdb", "lldb", "valgrind", "xvfb-run", "busybox", "toybox",
                     "parallel", "chrt", "taskset", "runuser", "pkexec", "fakeroot", "unbuffer", "dbus-run-session",
                     "ssh-agent", "firejail", "bwrap", "proot", "torsocks", "proxychains", "proxychains4", "faketime",
                     "sg", "newgrp", "start-stop-daemon", "daemonize", "catchsegv", "nocache", "run0"}
WRAPPER_PROGRAMS = {"sudo", "su", "doas", "env", "xargs", "eval", "exec", "source", ".", "nohup", "time", "timeout",
                    "nice", "ionice", "watch", "command", "builtin"} | LAUNCHER_PROGRAMS
SHELL_KEYWORDS = {"if", "then", "else", "elif", "fi", "while", "until", "do", "done", "for", "case", "esac", "in",
                  "function", "coproc", "select", "!", "[[", "]]", "{", "}"}
LAUNCHING_SUBCOMMANDS = {"run", "x", "dlx"}
SCRIPT_RUNNING_PROGRAMS = {"make", "gmake", "bmake", "cmake", "ninja", "tar", "zip", "vim", "vi", "nvim", "view",
                           "vimdiff", "gvim", "emacs", "nano", "ex", "ed", "less", "more", "most", "pager", "man",
                           "tmux", "screen"}
POWERSHELL_LAUNCHERS = {"start-process", "saps", "start", "invoke-expression", "iex", "invoke-command", "icm",
                        "invoke-item", "ii", "start-job", "sajb", "start-threadjob", "invoke-cimmethod",
                        "invoke-wmimethod", "add-type", "import-module", "ipmo", "set-alias", "sal", "new-alias", "nal"}
POWERSHELL_CHANGING = {"remove-item", "ri", "del", "erase", "rd", "new-item", "ni", "move-item", "mi", "move",
                       "copy-item", "cpi", "copy", "rename-item", "rni", "ren", "set-content", "sc", "add-content", "ac",
                       "clear-content", "clc", "out-file", "set-item", "si", "clear-item", "new-itemproperty",
                       "set-itemproperty", "sp", "remove-itemproperty", "rp", "invoke-webrequest", "iwr",
                       "invoke-restmethod", "irm", "stop-process", "spps", "cli", "md", "clear-itemproperty", "clp",
                       "move-itemproperty", "mp", "copy-itemproperty", "cpp", "rename-itemproperty", "rnp",
                       "tee-object", "start-bitstransfer"}
POWERSHELL_ALIAS_FAMILIES = {
    "remove-item": ("ri", "rm", "rmdir", "del", "erase", "rd"), "new-item": ("ni", "md", "mkdir"),
    "move-item": ("mi", "mv", "move"), "copy-item": ("cpi", "cp", "copy"), "rename-item": ("rni", "ren"),
    "set-content": ("sc",), "add-content": ("ac",), "clear-content": ("clc",), "set-item": ("si",),
    "clear-item": ("cli",), "set-itemproperty": ("sp",), "remove-itemproperty": ("rp",),
    "clear-itemproperty": ("clp",), "move-itemproperty": ("mp",), "copy-itemproperty": ("cpp",),
    "rename-itemproperty": ("rnp",), "invoke-webrequest": ("iwr", "curl", "wget"), "invoke-restmethod": ("irm",),
    "stop-process": ("spps", "kill"), "start-process": ("saps", "start"), "invoke-expression": ("iex",),
    "invoke-command": ("icm",), "invoke-item": ("ii",), "start-job": ("sajb",), "tee-object": ("tee",),
    "set-alias": ("sal",), "new-alias": ("nal",), "import-module": ("ipmo",), "get-content": ("gc", "cat", "type"),
    "get-childitem": ("gci", "ls", "dir"), "select-string": ("sls",), "get-location": ("gl", "pwd"),
}
POWERSHELL_COMMAND_OF_ALIAS = {alias: command for command, family in POWERSHELL_ALIAS_FAMILIES.items()
                               for alias in family}
NEVER_PREFIXED = WRAPPER_PROGRAMS | SHELL_KEYWORDS | SCRIPT_RUNNING_PROGRAMS | POWERSHELL_LAUNCHERS
EXACT_ONLY_PROGRAMS = NEVER_PREFIXED | POWERSHELL_CHANGING | {"rm", "rmdir", "mv", "cp", "ln", "touch", "mkdir", "chmod", "chown", "chgrp",
                                          "dd", "truncate", "shred", "tee", "install", "unlink", "rsync", "scp", "sftp",
                                          "ssh", "curl", "wget", "kill", "pkill", "killall", "find", "sed", "awk",
                                          "gawk", "trap", "alias", "export", "unset", "set", "crontab"}
SUBCOMMAND_PROGRAMS = {"git", "npm", "yarn", "pnpm", "cargo", "go", "docker", "podman", "kubectl", "pip", "pip3", "uv",
                       "poetry", "pipenv", "conda", "dotnet", "gradle", "gradlew", "mvn", "apt", "apt-get", "brew",
                       "systemctl", "gh", "helm", "terraform", "composer", "bundle", "gem", "rustup", "flutter",
                       "dart", "swift"}
ENVIRONMENT_SETTING = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
SHELL_PROGRAMS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "pwsh", "powershell", "cmd", "rbash", "ash", "mksh",
                  "yash", "posh", "tcsh", "csh", "oksh", "loksh", "hush", "elvish", "nu", "xonsh"}
LAUNCHING_OTHERS = WRAPPER_PROGRAMS | SHELL_PROGRAMS
UNREADABLE_COMMAND_STARTS = re.compile(r"\$\(|[;&|()`{}\n\r]")
UNREADABLE_WORD_EDGES = "\"'\\$<>"
MAX_INNER_RUN_WORDS = 64
PIPES = ("|", "|&")
SEPARATORS = ("||", "&&", "|&", "|", "&", ";", "\n")
ENDING_SEPARATORS = (";", "&", "\n")
REDIRECTION = re.compile(r"&?>>?(?:&(?:\d+|-)(?=$|[\s;&|])|[ \t]*([^\s;&|<>()]+))")
DESCRIPTOR_AT_END = re.compile(r"(^|\s)\d+$")
DISCARDED_OUTPUT = "/dev/null"
SUBSTITUTIONS = ("<(", ">(")
EXPANSIONS = "`$"
FILTER_PROGRAMS = {"tail", "head", "grep", "egrep", "fgrep", "wc", "sort", "uniq", "cat"}
FLAGS_ONLY_FILTERS = {"sort", "uniq"}
SORT_WRITING_LETTERS = set("oT")
SORT_WRITING_OPTIONS = ("--o", "--compress", "--temporary")
HEREDOC_MARK = "<<"
HERE_STRING = "<<<"
TAB_STRIPPING_MARK = "-"
DUPLICATING_INPUT = "<&"
OUTPUT_REDIRECTION = re.compile(r"(?:&>>?|>&|<&|>>?\|?)(?:[ \t]*(\d+|-)(?=$|[\s;&|<>()]))?")
REDIRECTION_SPACING = " \t"
WORD_ENDS = set(";&|<>()")
PIECE_BREAKS = set(";&|\n")
BODY_EXPANSIONS = ("`", "$(", "$[")
UNRESOLVABLE_TARGET = set("$`*?[{(")
STDIN_RUNNERS = {"ssh", "at", "batch", "expect", "tclsh", "wish", "osascript", "rscript", "r", "julia", "gdb", "lldb"}
INLINE_SCRIPT_PROGRAMS = {"awk", "gawk", "mawk", "nawk", "sed"}
ARGUMENTS_FROM_INPUT = {"xargs", "parallel"}
STANDARD_INPUT_FILES = {"/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"}
SCRIPT_FILE_OPTION = "-f"
TEE_PROGRAM = "tee"
KEEP_OR_PUT_BACK = "\0keep-or-put-back"
ASK_EACH_TIME = "\0each-time"
BLOCKED_SANDBOX_QUESTION = ("The sandbox can't start here: {reason}.\nRun this without the sandbox: {command}?")
BLOCKED_SANDBOX_HELPER = ("Not run: the sandbox can't start here ({reason}), and a helper has nobody to ask before "
                          "running a command without it.")
SSH_RESOLVE_SECONDS = 5
SSH_USER_SETTING = "user"
SSH_USER_CONFIG = Path(".ssh") / "config"
SSH_SYSTEM_CONFIG = Path("/etc/ssh/ssh_config")
SSH_SYSTEM_FOLDER = Path("/etc/ssh")
SSH_INCLUDE_LINE = "Include \"{path}\""
SSH_CONFIG_NAME = "ssh_config"
SSH_CHECK_FOLDER = "ssh-check-"
SSH_INCLUDE = re.compile(r"^[ \t]*include[ \t=]+(.+)$", re.IGNORECASE | re.MULTILINE)
SSH_MATCH_EXEC = re.compile(r"^[ \t]*match\b.*\bexec\b", re.IGNORECASE | re.MULTILINE)
MAX_SSH_INCLUDE_DEPTH = 4
SSH_NAMING_USER = ("-l", "-o")
SSH_USER_NAMED = re.compile(r"^\s*user\b", re.IGNORECASE)
UNKNOWN_USER = "\0unknown"
LOGIN_USER_UNKNOWN = "can't tell which user {program} logs in as, because your ssh settings run a program to decide"
PROGRAM_POSITION = re.compile(r"(?:^|[;&|\n({]|\bdo\b|\bthen\b|\belse\b)[ \t]*(?:[A-Za-z_]\w*=\S*[ \t]+)*(\S+)")
ASSIGNMENT = re.compile(r"^[A-Za-z_]\w*=")
VARIABLE_PROGRAM = re.compile(r"\$\(|`|[^/]*[$*?][^/]*$|[^/]*\[.+\][^/]*$")
POWERSHELL_COPYING = {"copy-item", "cpi", "cp", "copy"}
COPY_DESTINATION_OPTIONS = ("-destination", "-dest", "-de")
ENCODED_COMMAND_CODEC = "utf-16-le"
MAX_ELEVATION_DEPTH = 3
REPARSED_PROGRAMS = {"eval"}
TRAP_PROGRAM, FIND_PROGRAM, ALIAS_PROGRAM, HASH_PROGRAM, SSH_PROGRAM = "trap", "find", "alias", "hash", "ssh"
FIND_RUNNING = {"-exec", "-execdir", "-ok", "-okdir"}
FIND_RUN_ENDS = {";", "+"}
ENV_SPLITTING = ("-S", "--split-string")
GIT_SETTING_OPTION = ("-c",)
GIT_ENVIRONMENT_SETTING = ("--config-env",)
GIT_ALIAS_SETTING = "alias."
GIT_MORE_PROGRAM_SETTINGS = re.compile(r"^(credential(\..+)?\.helper|core\.hookspath|protocol\..+\.allow)=",
                                       re.IGNORECASE)
GIT_SAFE_SETTINGS = re.compile(r"^(color\..+|user\.(name|email)|advice\..+|core\.quotepath|init\.defaultbranch|"
                               r"safe\.directory|log\.(date|decorate|abbrevcommit|follow)|format\.pretty)$",
                               re.IGNORECASE)
GIT_SWITCH_SETTINGS = re.compile(r"^(core\.fsmonitor|log\.showsignature|merge\.verifysignatures|"
                                 r"(commit|tag|push)\.gpgsign|filter\..+\.required|protocol(\..+)?\.allow)$",
                                 re.IGNORECASE)
GIT_OFF_VALUES = {"false", "no", "off", "0", "never"}
GIT_SAFE_VARIABLES = re.compile(r"^(GIT_TRACE[A-Z0-9_]*|GIT_INDEX_FILE|GIT_DIFF_OPTS|"
                                r"GIT_(AUTHOR|COMMITTER)_(NAME|EMAIL|DATE)|GIT_TERMINAL_PROMPT)$")
GIT_VARIABLE_PREFIX = "GIT_"
GIT_RELATED_VARIABLES = {"PAGER", "EDITOR", "VISUAL", "LESS", "LESSOPEN", "LESSCLOSE", "HOME", "XDG_CONFIG_HOME",
                         "SSH_ASKPASS", "PATH"}
GIT_LOCATION_OPTIONS = ("-C", "--git-dir", "--work-tree")
GIT_VALUE_OPTIONS = (*GIT_SETTING_OPTION, *GIT_ENVIRONMENT_SETTING, *GIT_LOCATION_OPTIONS, "--namespace",
                     "--super-prefix", "--attr-source")
GIT_PROGRAM_PATH_OPTION = "--exec-path="
GIT_GIVEN_PROGRAM_OPTIONS = ("--upload-pack", "--receive-pack", "--exec", "--extcmd", "--open-files-in-pager")
GIT_GIVEN_PROGRAM_LETTERS = {"clone": "u", "ls-remote": "u", "rebase": "x", "difftool": "x", "grep": "O"}
GIT_COMMAND_RUNNERS = {"bisect": "run", "submodule": "foreach"}
GIT_FILTERING = "filter-branch"
GIT_SETTING_LISTING = ("config", "--list", "--show-scope", "--includes")
GIT_DIR_LISTING = ("rev-parse", "--absolute-git-dir")
VARIABLE_SETTERS = {"export", "declare", "typeset", "readonly", "local"}
INPUT_READING_CODE = re.compile(r"stdin|<>|\bgets\b|\bARGF\b|readFileSync\(\s*0|\binput\s*\(|\bopen\s*\(\s*0\b|"
                                r"fileinput", re.IGNORECASE)
STANDARD_INPUT_MARK = "-"
FOUND_FOLDER_RUNNING = {"-execdir", "-okdir"}
SOURCING_PROGRAMS = {"source", "."}
SHELL_ON_INPUT_LETTERS = {"sudo": "si"}
SHELL_ON_INPUT_OPTIONS = {"sudo": ("--shell", "--login")}
COMMAND_OPTIONS = {"su": ("-c", "--command", "--session-command")}
GIT_CONFIG_SUBCOMMAND = "config"
GIT_CONFIG_EDITING = {"edit", "-e", "--edit", "rename-section", "--rename-section"}
GIT_CONFIG_NOT_WRITING = {"get", "list", "unset", "remove-section", "--get", "--get-all", "--get-regexp",
                          "--get-urlmatch", "--get-color", "--get-colorbool", "--unset", "--unset-all",
                          "--remove-section", "-l", "--list"}
GIT_CONFIG_SETTING = "set"
EVERY_PROGRAM = "*"
INPUT_PLACEHOLDER = "{}"
ESCAPED_WILDCARD = re.compile(r"\[[*?\[]\]")
HASH_PATH_OPTION = ("-p",)
MAX_EXPANSION_DEPTH = 4
MAX_SCRIPT_BYTES = 256 * 1024
SCRIPT_SOURCES = {"source", "."}
SHELL_SCRIPT_READERS = {"sh", "bash", "zsh", "dash", "ksh", "busybox"}
INLINE_CODE_OPTIONS = {"-c", "-e", "-m", "--eval", "--command", "-E", "-r"}
SHEBANG = "#!"


def build_decision(mode: str) -> str:
    return f"{BUILD_PREFIX}{mode}"


def is_build_decision(decision: str) -> bool:
    return isinstance(decision, str) and decision.startswith(BUILD_PREFIX)


def build_mode_of(decision: str) -> str:
    mode = decision.removeprefix(BUILD_PREFIX)
    return mode if mode in MODES and mode != PLAN else DEFAULT


def refuse(question: str, preview: str = "", scope: str = "") -> str:
    return NO


def program_name(word: str) -> str:
    name = WINDOWS_PATH_SEPARATORS.split(word)[-1] if sys.platform == "win32" else Path(word).name
    return name.lower().removesuffix(".exe")


def looked_up_name(word: str) -> str:
    lowered = word.lower()
    return lowered if sys.platform == "win32" or lowered in POWERSHELL_READ_ONLY else word


def has_other_names(path: Path) -> bool:
    try:
        details = path.stat()
    except OSError:
        return False
    return stat.S_ISREG(details.st_mode) and details.st_nlink > 1


def discards_output(command: str, index: int) -> int:
    found = REDIRECTION.match(command, index)
    if found is None or (found.group(1) is not None and found.group(1) != DISCARDED_OUTPUT):
        return -1
    return found.end()


def backslash_escapes() -> bool:
    return sys.platform != "win32"


def starts_a_word(text: str) -> bool:
    return not text or text[-1].isspace()


def separator_at(command: str, index: int) -> str:
    return next((separator for separator in SEPARATORS if command.startswith(separator, index)), "")


def powershell_reads_differently(character: str, quote: str) -> bool:
    if sys.platform != "win32":
        return False
    if quote == "'":
        return character in POWERSHELL_SINGLE_QUOTES
    if quote == '"':
        return character in POWERSHELL_DOUBLE_QUOTES
    lookalikes = POWERSHELL_SINGLE_QUOTES + POWERSHELL_DOUBLE_QUOTES + POWERSHELL_DASHES
    return character in lookalikes or (character.isspace() and character not in PLAIN_SPACING)


def command_pieces(command: str) -> list[tuple[str, str]]:
    if CARRIAGE_RETURN in command:
        return []
    pieces, text, joiner, quote, index = [], "", "", "", 0
    while index < len(command):
        character = command[index]
        if powershell_reads_differently(character, quote):
            return []
        if quote == "'":
            quote = "" if character == "'" else quote
            text, index = text + character, index + 1
            continue
        if character == "\\" and backslash_escapes():
            escaped = command[index:index + 2]
            text, index = text + ("" if escaped == LINE_CONTINUATION else escaped), index + 2
            continue
        if character in EXPANSIONS:
            return []
        if quote == '"' or character in QUOTES:
            quote = "" if character == quote else quote or character
            text, index = text + character, index + 1
            continue
        if character == COMMENT_MARK and starts_a_word(text):
            return []
        if character in GROUPING or character == "<" or command.startswith(SUBSTITUTIONS, index):
            return []
        if character == ">" or command.startswith("&>", index):
            index = discards_output(command, index)
            if index < 0:
                return []
            text = DESCRIPTOR_AT_END.sub(r"\1", text)
            continue
        separator = separator_at(command, index)
        if separator:
            pieces.append((joiner, text.strip()))
            joiner, text, index = separator, "", index + len(separator)
            continue
        text, index = text + character, index + 1
    if quote:
        return []
    if text.strip() or joiner not in ENDING_SEPARATORS:
        pieces.append((joiner, text.strip()))
    return pieces if all(text for _joiner, text in pieces) else []


def subcommand_words(rest: list[str]) -> list[str] | None:
    taken = []
    for index, word in enumerate(rest[:MAX_SUBCOMMAND_WORDS]):
        if not SUBCOMMAND_WORD.match(word):
            return taken
        if RUNNER.match(word) or word in WRAPPER_PROGRAMS:
            inner = prefix_words(rest[index:])
            return taken + inner if inner else None
        taken.append(word)
    return taken


def runner_target(rest: list[str]) -> list[str]:
    if rest[:1] == [MODULE_FLAG] and len(rest) > 1 and MODULE_WORD.match(rest[1]):
        return rest[:2]
    if rest and SCRIPT_WORD.match(rest[0]):
        return rest[:1]
    return []


def prefix_words(words: list[str]) -> list[str]:
    if not words or not PROGRAM_WORD.match(words[0]):
        return []
    program = program_name(words[0])
    if program in EXACT_ONLY_PROGRAMS:
        return []
    target = runner_target(words[1:]) if RUNNER.match(program) else []
    if RUNNER.match(program) and not target:
        return []
    following = subcommand_words(words[1 + len(target):])
    if following is None or (program in SUBCOMMAND_PROGRAMS and not following):
        return []
    if following and following[-1] in LAUNCHING_SUBCOMMANDS:
        return []
    return [words[0], *target, *following]


def launches_anything(prefix: str) -> bool:
    words = prefix.split()
    return bool(words) and program_name(words[0]) in NEVER_PREFIXED


def has_unescaped_wildcard(pattern: str) -> bool:
    return bool(GLOB_CHARACTERS & set(ESCAPED_WILDCARD.sub("", pattern)))


def may_name_a_launcher(program: str) -> bool:
    if program in LAUNCHING_OTHERS:
        return True
    if program == EVERY_PROGRAM or not has_unescaped_wildcard(program):
        return False
    return any(fnmatch.fnmatchcase(launcher, program) for launcher in LAUNCHING_OTHERS)


def wildcard_on_a_launcher(name: str, pattern: str | None) -> bool:
    if name != "run_command" or pattern is None or not has_unescaped_wildcard(pattern):
        return False
    words = pattern.split()
    return bool(words) and may_name_a_launcher(program_name(words[0]))


def is_honoured_allow(rule: str) -> bool:
    parts = rule_parts(rule)
    return parts is None or not (launches_anything(command_prefix_of(*parts)) or wildcard_on_a_launcher(*parts))


def starts_with_words(words: list[str], prefix: str) -> bool:
    wanted = prefix.split()
    return words[:len(wanted)] == wanted


def without_covered(prefixes: list[str]) -> list[str]:
    unique = list(dict.fromkeys(prefixes))
    return [prefix for prefix in unique
            if not any(other != prefix and starts_with_words(prefix.split(), other) for other in unique)]


def prefix_rule(prefix: str) -> str:
    return f"run_command({prefix}{PREFIX_RULE_END})"


def scope_text(prefixes: list[str]) -> str:
    return ", ".join(f"`{prefix}`" for prefix in prefixes)


def has_flag_letters(arguments: list[str], letters: set[str]) -> bool:
    return any(letters & set(short_flags(word)) for word in arguments)


def words_of(command: str) -> list[str]:
    if not backslash_escapes():
        return literal_words_of(command)
    try:
        return shlex.split(command)
    except ValueError:
        return []


def literal_words_of(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True)
    lexer.whitespace_split = True
    lexer.escape = ""
    try:
        return list(lexer)
    except ValueError:
        return []


def short_flags(word: str) -> str:
    return word[1:] if word.startswith("-") and not word.startswith("--") else ""


def follows_links_or_writes(program: str, arguments: list[str]) -> bool:
    if program == "find":
        return bool(FIND_LINK_FOLLOWING & set(arguments))
    letters, long_options = LINK_FOLLOWING_FLAGS.get(program, ("", ()))
    return any(set(letters) & set(short_flags(word)) or option_name(word).startswith(long_options)
               for word in arguments if word.startswith("-")) if letters else False


def has_bare_grouping(command: str) -> bool:
    quote = ""
    for character in command:
        if quote:
            quote = "" if character == quote else quote
        elif character in QUOTES:
            quote = character
        elif character in GROUPING:
            return True
    return False


def option_name(word: str) -> str:
    return word.split("=", 1)[0]


def is_branch_listing(arguments: list[str]) -> bool:
    listing_only = bool(BRANCH_LIST_ONLY & set(arguments))
    value_due = False
    for word in arguments:
        if value_due:
            value_due = False
        elif option_name(word) in BRANCH_FILTERS:
            value_due = "=" not in word
        elif word in BRANCH_LISTING_FLAGS or option_name(word) in BRANCH_LISTING_FLAGS:
            continue
        elif word.startswith("-") or not listing_only:
            return False
    return True


def is_read_only_git(arguments: list[str]) -> bool:
    if not arguments or arguments[0] not in READ_ONLY_GIT:
        return False
    if git_option_runs_or_writes(arguments):
        return False
    return arguments[0] != "branch" or is_branch_listing(arguments[1:])


def git_writes_in(command: str) -> list[str]:
    runs = [words for words in auto_runs(command) if program_name(words[0].lstrip("\\")) == admin.GIT_PROGRAM]
    given = [git_global_options(words[1:]).rest for words in runs]
    writes = [words[0] for words in given if words and not is_read_only_git(words)]
    is_unreadable = not command_pieces(command)
    return writes or ([UNREAD_GIT_STEP] if is_unreadable and GIT_NAMED.search(command) else [])


def git_option_runs_or_writes(arguments: list[str]) -> bool:
    leading = list(itertools.takewhile(lambda word: word.startswith("-"), arguments))
    if any(word.startswith(GIT_CONFIG_OPTIONS) for word in leading):
        return True
    if any(word.startswith(GIT_WRITING_OPTIONS + GIT_RUNNING_OPTIONS) for word in arguments):
        return True
    subcommand = arguments[len(leading):len(leading) + 1]
    return subcommand == ["grep"] and any(word.startswith(GIT_GREP_PAGER_OPTION) for word in arguments)


def gh_options(arguments: list[str]) -> list[str] | None:
    group, verb = (arguments + ["", ""])[:2]
    if group in READ_ONLY_GH_ALONE:
        return arguments[1:]
    return arguments[2:] if verb in READ_ONLY_GH.get(group, ()) else None


def is_read_only_gh(arguments: list[str]) -> bool:
    options = gh_options(arguments)
    return options is not None and not gh_option_asks(options) and not gh_names_another_host(arguments)


def gh_option_asks(words: list[str]) -> bool:
    return any(gh_word_asks(word) for word in words)


def gh_word_asks(word: str) -> bool:
    if any(reaching in word.lower() for reaching in GH_FILTER_REACHING_WORDS) or has_unusual_spacing(word):
        return True
    return gh_option_opens_writes_or_waits(word)


def gh_option_reaches_further(arguments: list[str]) -> bool:
    filters_output = any(gh_filter_option(word) for word in arguments)
    return gh_names_another_host(arguments) or any(
        gh_option_opens_writes_or_waits(word) or has_unusual_spacing(word)
        or (filters_output and any(reaching in word.lower() for reaching in GH_FILTER_REACHING_WORDS))
        for word in arguments)


def gh_option_values(arguments: list[str], option: str, letter: str = "") -> list[str]:
    values = []
    for index, word in enumerate(arguments):
        following = arguments[index + 1:index + 2]
        if word == option:
            values += following
        elif word.startswith(option + "="):
            values.append(word.partition("=")[2])
        elif letter and letter in short_flags(word):
            glued = short_flags(word).partition(letter)[2].removeprefix("=")
            values += [glued] if glued else following
    return values


def gh_repositories(arguments: list[str]) -> list[str]:
    if arguments[:1] == [GH_REPO_GROUP]:
        return arguments[1:]
    return gh_option_values(arguments, GH_REPO_OPTION, GH_REPO_LETTER)


def names_a_url_elsewhere(word: str) -> bool:
    return URL_MARK in word and url_host(word.strip()) != GITHUB_HOST


def gh_names_another_host(arguments: list[str]) -> bool:
    if any(names_a_url_elsewhere(word) for word in arguments):
        return True
    if any(value.strip().lower() != GITHUB_HOST for value in gh_option_values(arguments, GH_HOSTNAME_OPTION)):
        return True
    return any(names_another_host(value) or names_another_host(value.lstrip("-"))
               for value in gh_repositories(arguments))


def gh_filter_option(word: str) -> bool:
    return option_name(word) in GH_FILTER_OPTIONS or word.startswith(GH_FILTER_SHORTS)


def has_unusual_spacing(word: str) -> bool:
    return any(not character.isprintable() or (character.isspace() and character != " ") for character in word)


def gh_option_opens_writes_or_waits(word: str) -> bool:
    if word.startswith("--"):
        return option_name(word) in GH_ASKING_OPTIONS
    if not word.startswith("-") or word.startswith((GH_REPO_SHORT, *GH_FILTER_SHORTS)):
        return False
    return bool(GH_ASKING_LETTERS & set(word[1:]))


def names_another_host(value: str) -> bool:
    value = value.strip()
    if URL_MARK in value:
        return url_host(value) != GITHUB_HOST
    address = SSH_ADDRESS.match(value)
    if address:
        return address.group(1).lower() != GITHUB_HOST
    if HOST_WITH_PORT.match(value):
        return True
    return value.count("/") >= HOST_PATH_SLASHES and value.split("/", 1)[0].lower() != GITHUB_HOST


def url_host(value: str) -> str:
    try:
        return urlparse(value).hostname or ""
    except ValueError:
        return ""


def option_runs_or_writes(words: list[str]) -> bool:
    program = program_name(words[0])
    if program == "git":
        return git_option_runs_or_writes(words[1:])
    if program == GH_PROGRAM:
        return gh_option_reaches_further(words[1:])
    if program in READ_ONLY_PROGRAMS or program == "find":
        return not is_read_only_piece(shlex.join(words))
    return False


def writes_tree_output(arguments: list[str]) -> bool:
    return any(word.startswith("--o") or (word.startswith("-") and not word.startswith("--") and "o" in word[1:])
               for word in arguments)


def is_read_only_command(command: str) -> bool:
    pieces = command_pieces(command)
    return bool(pieces) and all(is_read_only_piece(text) for _joiner, text in pieces)


def is_read_only_piece(command: str) -> bool:
    words = words_of(command)
    if not words:
        return False
    program, arguments = looked_up_name(words[0]), words[1:]
    if program == "git":
        return is_read_only_git(arguments)
    if words[0] == GH_PROGRAM:
        return is_read_only_gh(arguments) and not has_shell_expansion(command)
    if follows_links_or_writes(program, arguments):
        return False
    if program == "find":
        return not FIND_ACTIONS & set(arguments)
    if program == "rg" and any(word.startswith(RG_RUNNING_OPTIONS) for word in arguments):
        return False
    if program == "tree" and writes_tree_output(arguments):
        return False
    return program in READ_ONLY_PROGRAMS


def flag_values(word: str) -> list[str]:
    values = [word[index + 1:] for index, character in enumerate(word) if character in FLAG_VALUE_MARKS]
    if not word.startswith("--"):
        values += [word[index:] for index in range(2, len(word))]
    return values


def parameter_dashes() -> tuple[str, ...]:
    return ("-", *POWERSHELL_DASHES) if sys.platform == "win32" else ("-",)


def list_items(path: str) -> list[str]:
    return path.split(POWERSHELL_LIST_MARK) if sys.platform == "win32" else [path]


def paths_among(words: list[str]) -> list[str]:
    found = []
    for word in words[1:]:
        found += [*flag_values(word), word] if word.startswith(parameter_dashes()) else [word]
    items = [item for path in found for item in list_items(path)]
    return [path for path in dict.fromkeys(items) if path]


def names_a_provider_drive(path: str) -> bool:
    if sys.platform != "win32":
        return False
    if PROVIDER_QUALIFIER in path:
        return True
    drive, colon, _rest = path.partition(":")
    return bool(colon) and drive.lower() in POWERSHELL_DRIVES


def named_paths(command: str) -> list[str]:
    literal = [path.replace("\\", "/") for path in paths_among(literal_words_of(command))]
    return list(dict.fromkeys(paths_among(words_of(command)) + literal))


def is_directory_stack_form(path: str) -> bool:
    head = path.split("/", 1)[0]
    return head.startswith(SHELL_DIRECTORY_STACK) and head != "~+"


def has_shell_expansion(text: str) -> bool:
    return bool(SHELL_EXPANDING_CHARACTERS & set(QUOTED_OR_ESCAPED.sub("", text)))


def may_match_parent_folder(path: str) -> bool:
    return any(part.startswith(".") and GLOB_CHARACTERS & set(part) and fnmatch.fnmatchcase(PARENT_FOLDER, part)
               for part in path.replace("\\", "/").split("/"))


def has_bash_only_wildcard(text: str) -> bool:
    return bool(BASH_ONLY_BRACKETS.search(QUOTED_OR_ESCAPED.sub("", text)))


def raw_words_of(text: str) -> list[str]:
    try:
        return shlex.split(text, posix=False)
    except ValueError:
        return text.split()


def wildcard_names_an_option(text: str, folder: Path) -> bool:
    for word in raw_words_of(text)[1:]:
        if word == END_OF_OPTIONS:
            return False
        if not GLOB_CHARACTERS & set(QUOTED_OR_ESCAPED.sub("", word)):
            continue
        pattern = words_of(word)
        matches = glob.glob(pattern[0], root_dir=folder) if pattern else []
        if any(found.startswith("-") for found in matches):
            return True
    return False


def shell_matches(path: str, folder: Path) -> list[str]:
    pattern = path if os.path.isabs(path) else str(Path(folder) / path)
    if not GLOB_CHARACTERS & set(path):
        return [pattern]
    return glob.glob(pattern) or [pattern]


def with_tilde_expanded(path: str, folder) -> str:
    if path == "~+" or path.startswith("~+/"):
        return str(folder) + path[2:]
    return os.path.expanduser(path)


def git_settings_run_programs(root) -> bool:
    git = admin.system_program(admin.GIT_PROGRAM, Path(root))
    if not git:
        return True
    try:
        listed = subprocess.run([git, "config", "--list", "--show-scope", "--includes"], cwd=root, text=True,
                                capture_output=True, timeout=GIT_CONFIG_SECONDS, stdin=subprocess.DEVNULL,
                                env=safe_git.environment(), **GIT_TEXT_ON_WINDOWS)
    except (OSError, subprocess.TimeoutExpired):
        return True
    for line in listed.stdout.splitlines():
        scope, _, setting = line.partition("\t")
        if scope not in GIT_LOCAL_SCOPES or not GIT_PROGRAM_SETTINGS.match(setting):
            continue
        if setting.partition("=")[2].strip().lower() not in GIT_HARMLESS_VALUES:
            return True
    return False


def rule_parts(rule: str) -> tuple[str, str | None] | None:
    found = RULE_SHAPE.match(rule.strip())
    return (found.group(1), found.group(2)) if found else None


def call_target(workspace, name: str, arguments: dict) -> str:
    if name in PATH_TOOLS:
        try:
            return workspace.shown(workspace.resolve(str(arguments.get("path") or ".")))
        except (tools.ToolError, OSError, ValueError):
            return str(arguments.get("path") or "")
    if name == "list_files":
        return str(arguments.get("pattern") or "")
    if name in CONFINED_TOOLS:
        return str(arguments.get("command") or "").strip()
    if name == docked.SEND_TOOL:
        return str(arguments.get("text") or "").strip()
    if name == "web_fetch":
        return str(arguments.get("url") or "")
    if name in LOOKING_TOOLS:
        return looked_at_address(workspace, arguments)
    if name == WEB_SEARCH:
        return str(arguments.get("query") or "")
    return ""


def looked_at_address(workspace, arguments: dict) -> str:
    try:
        return eyes.page_address(str(arguments.get("url") or ""), workspace.root)
    except tools.ToolError:
        return str(arguments.get("url") or "")


def command_prefix_of(name: str, pattern: str | None) -> str:
    if name != "run_command" or pattern is None or not pattern.strip().endswith(PREFIX_RULE_END):
        return ""
    return pattern.strip().removesuffix(PREFIX_RULE_END).strip()


def rule_matches(rule: str, name: str, targets: list[str]) -> bool:
    parts = rule_parts(rule)
    if parts is None or not fnmatch.fnmatchcase(name, parts[0]):
        return False
    prefix = command_prefix_of(name, parts[1])
    if prefix:
        return any(starts_with_words(words_of(target), prefix) for target in targets)
    return parts[1] is None or any(fnmatch.fnmatchcase(target, parts[1].strip()) for target in targets)


def powershell_spelling(command: str) -> str:
    program, _space, rest = command.strip().partition(" ")
    name = program_name(program)
    return " ".join(filter(None, [POWERSHELL_COMMAND_OF_ALIAS.get(name, name), rest.lower()]))


def powershell_rule(rule: str) -> str:
    parts = rule_parts(rule)
    if parts is None or parts[1] is None:
        return rule
    pattern = parts[1].strip()
    if pattern.endswith(PREFIX_RULE_END):
        return f"{parts[0]}({powershell_spelling(pattern.removesuffix(PREFIX_RULE_END))}{PREFIX_RULE_END})"
    return f"{parts[0]}({powershell_spelling(pattern)})"


def without_settings_and_keywords(words: list[str]) -> list[str]:
    while words and (ENVIRONMENT_SETTING.match(words[0]) or words[0] in SHELL_KEYWORDS):
        words = words[1:]
    return words


def run_from(words: list[str]) -> str:
    return shlex.join([program_name(words[0].lstrip("\\")), *words[1:]])


def inner_runs(arguments: list[str]) -> list[str]:
    runs = []
    for index, word in enumerate(arguments):
        if any(character.isspace() for character in word):
            runs += program_runs(word)
        elif not word.startswith("-"):
            runs.append(run_from(arguments[index:index + MAX_INNER_RUN_WORDS]))
    return runs


def piece_runs(words: list[str]) -> list[str]:
    words = without_settings_and_keywords(words)
    if not words:
        return []
    program = program_name(words[0].lstrip("\\"))
    runs = [run_from(words)] + (inner_runs(words[1:]) if program in LAUNCHING_OTHERS else [])
    if program in ARGUMENTS_FROM_INPUT:
        runs += [f"{run} {INPUT_PLACEHOLDER}" for run in inner_runs(words[1:])]
    if program == FIND_PROGRAM:
        runs += [run for text in find_runs(words[1:]) for run in program_runs(text)]
    return runs


def program_runs(command: str) -> list[str]:
    pieces = command_pieces(command)
    if not pieces:
        return [run for part in UNREADABLE_COMMAND_STARTS.split(command) for run in piece_runs(rough_words(part))]
    return [run for _joiner, text in pieces for run in piece_runs(words_of(text) or text.split())]


def rough_words(part: str) -> list[str]:
    return [word.strip(UNREADABLE_WORD_EDGES) for word in part.split() if word.strip(UNREADABLE_WORD_EDGES)]


def git_setting_is_safe(setting: str) -> bool:
    name, has_value, value = setting.partition("=")
    if GIT_SAFE_SETTINGS.match(name):
        return True
    return bool(has_value) and bool(GIT_SWITCH_SETTINGS.match(name)) and value.strip().lower() in GIT_OFF_VALUES


def names_git_variable(name: str) -> bool:
    written = name.upper()
    if GIT_SAFE_VARIABLES.match(written):
        return False
    return written.startswith(GIT_VARIABLE_PREFIX) or written in GIT_RELATED_VARIABLES


def assignment_names_git_variable(setting: str) -> bool:
    return names_git_variable(setting.split("=", 1)[0])


@dataclass
class GitRun:
    settings: list[str]
    arguments: list[str]
    fed_from_input: bool
    in_found_folder: bool = False


@dataclass
class GitOptions:
    location: list[str] = field(default_factory=list)
    settings: list[str] = field(default_factory=list)
    program_path: bool = False
    rest: list[str] = field(default_factory=list)


def git_option_given(options: GitOptions, option: str, value: str) -> None:
    if option in GIT_LOCATION_OPTIONS:
        options.location += [option, os.path.expanduser(value)]
    elif option in GIT_SETTING_OPTION + GIT_ENVIRONMENT_SETTING:
        options.settings.append(value if option in GIT_SETTING_OPTION else value.split("=", 1)[0])


def git_global_options(arguments: list[str]) -> GitOptions:
    options, index = GitOptions(), 0
    while index < len(arguments) and arguments[index].startswith("-"):
        word = arguments[index]
        name, glued, value = word.partition("=")
        if word in GIT_VALUE_OPTIONS:
            git_option_given(options, word, (arguments[index + 1:index + 2] or [""])[0])
            index += 2
            continue
        if glued and name in GIT_VALUE_OPTIONS:
            git_option_given(options, name, value)
        elif word.startswith(GIT_SETTING_OPTION[0]) and not word.startswith("--"):
            git_option_given(options, GIT_SETTING_OPTION[0], word[len(GIT_SETTING_OPTION[0]):])
        options.program_path = options.program_path or word.startswith(GIT_PROGRAM_PATH_OPTION)
        index += 1
    options.rest = arguments[index:]
    return options


def names_option(arguments: list[str], options: tuple[str, ...]) -> bool:
    return any(admin.abbreviates(word, option) or word == option or word.startswith(option + "=")
               for word in arguments for option in options)


def git_subcommand_runs_given_program(rest: list[str]) -> bool:
    if not rest:
        return False
    subcommand, arguments = rest[0], rest[1:]
    if subcommand == GIT_FILTERING or names_option(arguments, GIT_GIVEN_PROGRAM_OPTIONS):
        return True
    if GIT_COMMAND_RUNNERS.get(subcommand) in arguments:
        return True
    letter = GIT_GIVEN_PROGRAM_LETTERS.get(subcommand)
    return bool(letter) and any(letter in admin.short_letters(word) for word in arguments)


def git_runs_in(words: list[str]) -> list[GitRun]:
    leading = list(itertools.takewhile(ENVIRONMENT_SETTING.match, words))
    stripped = without_settings_and_keywords(words)
    if not stripped:
        return []
    program = program_name(stripped[0].lstrip("\\"))
    if program == admin.GIT_PROGRAM:
        return [GitRun(leading, stripped[1:], False)]
    if program not in LAUNCHING_OTHERS and program != FIND_PROGRAM:
        return []
    found = []
    for index, word in enumerate(stripped[1:], start=1):
        if program_name(word.lstrip("\\")) != admin.GIT_PROGRAM:
            continue
        given = list(itertools.takewhile(ENVIRONMENT_SETTING.match, reversed(stripped[:index])))
        fed = any(program_name(each) in ARGUMENTS_FROM_INPUT for each in [program, *stripped[1:index]])
        in_found_folder = program == FIND_PROGRAM and bool(FOUND_FOLDER_RUNNING & set(stripped[1:index]))
        found.append(GitRun(leading + given, stripped[index + 1:], fed, in_found_folder))
    return found


def git_listing(location: list[str], folder: Path, listing: tuple[str, ...]) -> list[str] | None:
    git = admin.system_program(admin.GIT_PROGRAM, Path(folder))
    if not git:
        return None
    try:
        listed = subprocess.run([git, *location, *listing], cwd=folder, text=True, capture_output=True,
                                timeout=GIT_CONFIG_SECONDS, stdin=subprocess.DEVNULL, env=safe_git.environment(),
                                **GIT_TEXT_ON_WINDOWS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return listed.stdout.splitlines() if listed.returncode == 0 else None


def local_setting_names_a_program(line: str) -> bool:
    scope, _, setting = line.partition("\t")
    name = setting.partition("=")[0]
    if scope not in GIT_LOCAL_SCOPES or git_setting_is_safe(setting):
        return False
    return bool(name.lower().startswith(GIT_ALIAS_SETTING) or GIT_PROGRAM_SETTINGS.match(setting)
                or GIT_MORE_PROGRAM_SETTINGS.match(setting) or admin.git_setting_runs_a_program(name))


def git_place_names_programs(location: list[str], place: Path | None, folder: Path) -> bool:
    if place is None:
        return True
    reached = git_listing(location, place, GIT_DIR_LISTING)
    if reached is None and location:
        return True
    if reached is not None and reached == git_listing([], folder, GIT_DIR_LISTING):
        return False
    listed = git_listing(location, place, GIT_SETTING_LISTING)
    return listed is None or any(local_setting_names_a_program(line) for line in listed)


def git_config_operands(arguments: list[str]) -> tuple[list[str], list[str]]:
    operands, flags, index = [], [], 0
    while index < len(arguments):
        word = arguments[index]
        if word in admin.GIT_CONFIG_VALUE_OPTIONS:
            index += 2
            continue
        if word.startswith("-"):
            flags.append(word.split("=", 1)[0])
        else:
            operands.append(word)
        index += 1
    return operands, flags


def git_config_writes_a_program(arguments: list[str]) -> bool:
    operands, flags = git_config_operands(arguments)
    if GIT_CONFIG_EDITING & {*flags, *operands[:1]}:
        return True
    if GIT_CONFIG_NOT_WRITING & {*flags, *operands[:1]}:
        return False
    written = operands[1:] if operands[:1] == [GIT_CONFIG_SETTING] else operands
    return len(written) >= 2 and not git_setting_is_safe(f"{written[0]}={written[1]}")


def git_run_hides_programs(run: GitRun, places: list[Path | None], folder: Path) -> bool:
    if run.fed_from_input or any(assignment_names_git_variable(setting) for setting in run.settings):
        return True
    options = git_global_options(run.arguments)
    if options.program_path or not all(git_setting_is_safe(setting) for setting in options.settings):
        return True
    if git_subcommand_runs_given_program(options.rest):
        return True
    if options.rest[:1] == [GIT_CONFIG_SUBCOMMAND] and git_config_writes_a_program(options.rest[1:]):
        return True
    places = [*places, None] if run.in_found_folder else places
    elsewhere = [place for place in places if options.location or place != folder]
    return any(git_place_names_programs(options.location, place, folder) for place in elsewhere)


def sets_git_variable(words: list[str]) -> bool:
    words = [word for word in words if word not in SHELL_KEYWORDS]
    if not words:
        return False
    if not without_settings_and_keywords(words):
        return any(assignment_names_git_variable(word) for word in words)
    if program_name(words[0]) not in VARIABLE_SETTERS:
        return False
    return any(assignment_names_git_variable(word) for word in words[1:] if not word.startswith("-"))


def names_standard_input(arguments: list[str]) -> bool:
    return any(admin.STANDARD_INPUT_PATH.match(word) for word in arguments)


def starts_a_shell_on_input(program: str, arguments: list[str]) -> bool:
    letters = SHELL_ON_INPUT_LETTERS.get(program, "")
    if any(set(letters) & set(admin.short_letters(word)) for word in arguments):
        return True
    if names_option(arguments, SHELL_ON_INPUT_OPTIONS.get(program, ())):
        return True
    return program in COMMAND_OPTIONS and not names_option(arguments, COMMAND_OPTIONS[program])


def reads_script_from_input(program: str, arguments: list[str]) -> bool:
    if program in STDIN_RUNNERS or admin.hides_a_script(program, arguments, True):
        return True
    if starts_a_shell_on_input(program, arguments):
        return True
    if program in SOURCING_PROGRAMS and names_standard_input(arguments[:1]):
        return True
    if program in INLINE_SCRIPT_PROGRAMS:
        scripts = admin.option_values(arguments, (SCRIPT_FILE_OPTION,))
        return STANDARD_INPUT_MARK in scripts or names_standard_input(scripts)
    if not admin.INLINE_CODE_READERS.match(program):
        return False
    return any(INPUT_READING_CODE.search(code) for code in admin.option_values(arguments, admin.INLINE_CODE_OPTIONS))


def piped_runs(words: list[str]) -> list[list[str]]:
    stripped = without_settings_and_keywords(words)
    if not stripped or program_name(stripped[0].lstrip("\\")) not in LAUNCHING_OTHERS:
        return [stripped] if stripped else []
    runs = []
    for index, word in enumerate(stripped):
        if word.startswith("-") or (index and ENVIRONMENT_SETTING.match(word)):
            continue
        runs.append(stripped[index:])
        if index and stripped[index - 1].startswith("-"):
            runs.append(words_of(word) or word.split())
    return runs


def piped_program(word: str) -> str:
    return program_name(word.lstrip("\\")) or word


def script_text_reads_input(text: str) -> bool:
    return any(pipe_feeds_a_script(piece) for _joiner, piece in command_pieces(text))


def pipe_feeds_a_script(text: str) -> bool:
    words = words_of(text) or text.split()
    runs = [run for run in piped_runs(words) if run]
    if any(reads_script_from_input(piped_program(run[0]), run[1:]) for run in runs):
        return True
    launches = bool(words) and program_name(words[0].lstrip("\\")) in LAUNCHING_OTHERS
    return launches and any(script_text_reads_input(word) for word in words[1:]
                            if any(character.isspace() for character in word))


def script_words_hide_programs(words: list[str], folder: Path) -> bool:
    stripped = without_settings_and_keywords(words)
    if not stripped or (program_name(stripped[0].lstrip("\\")) not in LAUNCHING_OTHERS
                        and program_name(stripped[0]) != FIND_PROGRAM):
        return False
    return any(hides_programs_from_rules(word, folder) for word in stripped[1:]
               if any(character.isspace() for character in word))


def hides_programs_from_rules(command: str, folder: Path) -> bool:
    if hides_its_programs(command):
        return True
    places, variable_set = [folder], False
    for joiner, text in command_pieces(command):
        words = words_of(text) or text.split()
        if joiner in PIPES and pipe_feeds_a_script(text):
            return True
        if script_words_hide_programs(words, folder):
            return True
        stripped = without_settings_and_keywords(words)
        if stripped:
            places = folders_after(places, admin.directory_after(program_name(stripped[0]), stripped[1:]))
        runs = git_runs_in(words)
        if runs and (variable_set or any(git_run_hides_programs(run, places, folder) for run in runs)):
            return True
        variable_set = variable_set or sets_git_variable(words)
    return False


def typing_question(question: str, terminal, line: str) -> str:
    return question.format(number=terminal.number, program=terminal.command, text=line)


def shell_typing_question(terminal, line: str, pressed_enter: bool) -> str:
    asked = SHELL_TYPING_QUESTION.format(number=terminal.number, program=terminal.command, text=line,
                                         then=THEN_ENTER if pressed_enter else WITHOUT_ENTER)
    return " ".join([asked, docked.SHELL_EDITING_WARNING, *shell_line_warnings(terminal, line)])


def shell_line_warnings(terminal, line: str) -> list[str]:
    elevates = any(elevation.mentions_elevation_loosely(seen) for seen in (line, docked.unquoted(line)))
    found = [(docked.changes_shell_state(line), docked.STATE_WARNING),
             (docked.continues_line(line), docked.CONTINUATION_WARNING),
             (docked.reruns_history(line), docked.HISTORY_WARNING),
             (terminal.handed_over and elevates, docked.ELEVATION_WARNING),
             (terminal.left_by_user, docked.LEFT_WARNING)]
    return [warning for applies, warning in found if applies]


def hides_its_programs(command: str) -> bool:
    if not command.strip():
        return False
    pieces = command_pieces(command)
    return not pieces or any(piece_hides_programs(words_of(text) or text.split()) for _joiner, text in pieces)


def piece_hides_programs(words: list[str]) -> bool:
    words = without_settings_and_keywords(words)
    if not words:
        return False
    if SHELL_PATTERN.search(words[0]):
        return True
    program = program_name(words[0].lstrip("\\"))
    if program not in WRAPPER_PROGRAMS and program not in SHELL_PROGRAMS:
        return False
    return any(hides_its_programs(word) for word in words[1:] if not word.startswith("-"))


@dataclass
class Redirections:
    command: str
    targets: list[str] = field(default_factory=list)
    readable: bool = True


@dataclass
class Heredoc:
    delimiter: str
    quoted: bool
    strips_tabs: bool


def is_script_receiver(piece: str) -> bool:
    words = words_of(piece) or piece.split()
    if not without_settings_and_keywords(words) or STANDARD_INPUT_FILES & set(words):
        return True
    runs = [each for each in (words_of(run) or run.split() for run in program_runs(piece)) if each]
    return any(runs_its_input(program_name(each[0]), each[1:]) for each in runs)


def runs_its_input(program: str, arguments: list[str]) -> bool:
    if program in STDIN_RUNNERS or program in ARGUMENTS_FROM_INPUT:
        return True
    if program in INLINE_SCRIPT_PROGRAMS and SCRIPT_FILE_OPTION in arguments:
        return True
    return admin.hides_a_script(program, arguments, True)


def word_at(command: str, index: int) -> tuple[str, bool, int]:
    while index < len(command) and command[index] in REDIRECTION_SPACING:
        index += 1
    text, quoted, quote = "", False, ""
    while index < len(command):
        character = command[index]
        if quote:
            if character == quote:
                quote = ""
            else:
                text += character
            index += 1
        elif character in QUOTES:
            quote, quoted, index = character, True, index + 1
        elif character == "\\" and backslash_escapes():
            text, quoted, index = text + command[index + 1:index + 2], True, index + 2
        elif character.isspace() or character in WORD_ENDS:
            break
        else:
            text, index = text + character, index + 1
    return text, quoted and not quote, index if not quote else -1


def heredoc_body(command: str, index: int, heredoc: Heredoc) -> tuple[str, int]:
    lines = command[index:].split("\n")
    for number, line in enumerate(lines):
        shown = line.lstrip("\t") if heredoc.strips_tabs else line
        if shown == heredoc.delimiter:
            return "\n".join(lines[:number]), index + sum(len(each) + 1 for each in lines[:number]) + len(line)
    return "", -1


def body_expands(body: str) -> bool:
    return any(mark in body for mark in BODY_EXPANSIONS)


def without_redirections(command: str) -> Redirections:
    if not backslash_escapes() or CARRIAGE_RETURN in command:
        return Redirections(command, readable=False)
    found, written, quote, index, piece_start, waiting = Redirections(""), "", "", 0, 0, []
    while index < len(command):
        character = command[index]
        if quote:
            if character == "\\" and quote == '"':
                written, index = written + command[index:index + 2], index + 2
                continue
            quote = "" if character == quote else quote
            written, index = written + character, index + 1
            continue
        if character == "\\":
            written, index = written + command[index:index + 2], index + 2
            continue
        if character in QUOTES:
            quote, written, index = character, written + character, index + 1
            continue
        if command.startswith(SUBSTITUTIONS, index) or command.startswith(HERE_STRING, index):
            return Redirections(command, readable=False)
        if command.startswith(HEREDOC_MARK, index):
            if is_script_receiver(written[piece_start:]):
                return Redirections(command, readable=False)
            index += len(HEREDOC_MARK)
            strips_tabs = command.startswith(TAB_STRIPPING_MARK, index)
            delimiter, quoted, index = word_at(command, index + strips_tabs)
            if index < 0 or not delimiter:
                return Redirections(command, readable=False)
            waiting.append(Heredoc(delimiter, quoted, strips_tabs))
            continue
        if character == "\n" and waiting:
            index += 1
            for heredoc in waiting:
                body, index = heredoc_body(command, index, heredoc)
                if index < 0 or (not heredoc.quoted and body_expands(body)):
                    return Redirections(command, readable=False)
            waiting, written, piece_start = [], written + "\n", len(written) + 1
            continue
        if character == "<" and not command.startswith(DUPLICATING_INPUT, index):
            if is_script_receiver(written[piece_start:]):
                return Redirections(command, readable=False)
            target, _quoted, index = word_at(command, index + 1)
            if index < 0 or not target or has_unresolvable_target(target):
                return Redirections(command, readable=False)
            continue
        redirection = OUTPUT_REDIRECTION.match(command, index)
        if redirection:
            written = DESCRIPTOR_AT_END.sub(r"\1", written)
            index = redirection.end()
            if redirection.group(1):
                continue
            target, _quoted, index = word_at(command, index)
            if index < 0 or not target or has_unresolvable_target(target):
                return Redirections(command, readable=False)
            found.targets.append(target)
            continue
        if character in PIECE_BREAKS:
            piece_start = len(written) + 1
        written, index = written + character, index + 1
    if quote or waiting:
        return Redirections(command, readable=False)
    found.command = written
    return found


def has_unresolvable_target(target: str) -> bool:
    return bool(UNRESOLVABLE_TARGET & set(target))


def names_an_option_by_wildcard(command: str, folder: Path) -> bool:
    return any(wildcard_names_an_option(text, folder) for _joiner, text in command_pieces(command))


def runs_a_hidden_script(command: str, runs: list[list[str]]) -> bool:
    piped = PIPES[0] in command
    return any(admin.hides_a_script(program_name(words[0]), words[1:], piped) for words in runs)


def find_runs(arguments: list[str]) -> list[str]:
    texts, current = [], None
    for word in arguments:
        if word in FIND_RUNNING:
            current = []
        elif current is not None and word in FIND_RUN_ENDS:
            texts.append(shlex.join(current))
            current = None
        elif current is not None:
            current.append(word)
    return texts + ([shlex.join(current)] if current else [])


def ssh_remote_text(arguments: list[str]) -> str:
    at = admin.ssh_destination_at(arguments)
    remote = arguments[at + 1:]
    return shlex.join(remote) if END_OF_OPTIONS in arguments[:at] else " ".join(remote)


def login_home() -> Path:
    if sys.platform == "win32":
        return Path.home()
    return Path(importlib.import_module("pwd").getpwuid(os.getuid()).pw_dir)


@dataclass
class SshCopy:
    folder: Path
    texts: list = field(default_factory=list)
    count: int = 0


def ssh_include_targets(line: str, base: Path) -> list[Path]:
    words = words_of(line) or line.split()
    patterns = [os.path.expanduser(word) for word in words]
    return [Path(found) for pattern in patterns
            for found in sorted(glob.glob(pattern if os.path.isabs(pattern) else str(base / pattern)))]


def copied_ssh_config(path: Path, base: Path, copy: SshCopy, depth: int = 0) -> Path | None:
    if depth > MAX_SSH_INCLUDE_DEPTH:
        return None
    try:
        text = path.read_text(errors="replace")
    except OSError:
        text = ""
    lines = []
    for line in text.splitlines():
        found = SSH_INCLUDE.match(line)
        if not found:
            lines.append(line)
            continue
        for target in ssh_include_targets(found.group(1), base):
            copied = copied_ssh_config(target, base, copy, depth + 1) if target.is_file() else None
            if target.is_file() and copied is None:
                return None
            lines += [SSH_INCLUDE_LINE.format(path=copied)] if copied else []
    copy.count += 1
    place = copy.folder / f"{copy.count}.conf"
    content = "\n".join(lines) + "\n"
    place.write_text(content)
    copy.texts.append(content)
    return place


def checked_ssh_config(folder: Path) -> Path | None:
    copy = SshCopy(folder)
    user = copied_ssh_config(login_home() / SSH_USER_CONFIG, login_home() / SSH_USER_CONFIG.parent, copy)
    system = copied_ssh_config(Path(SSH_SYSTEM_CONFIG), SSH_SYSTEM_FOLDER, copy)
    if user is None or system is None or any(SSH_MATCH_EXEC.search(text) for text in copy.texts):
        return None
    main = folder / SSH_CONFIG_NAME
    main.write_text(f"{SSH_INCLUDE_LINE.format(path=user)}\n{SSH_INCLUDE_LINE.format(path=system)}\n")
    return main


def ssh_check_folder() -> Path:
    base = settings.config_dir()
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=SSH_CHECK_FOLDER, dir=base))


def names_login_user(program: str, arguments: list[str]) -> bool:
    options = admin.ssh_option_words(program, arguments)
    named = admin.option_values(options, SSH_NAMING_USER[:1]) if program == admin.SSH_PROGRAM else []
    return bool(named) or any(SSH_USER_NAMED.match(value) for value in admin.option_values(options,
                                                                                           SSH_NAMING_USER[1:]))


def resolved_login_user(host: str, run_shown: Callable[[list[str]], str]) -> str:
    if "@" in host:
        return host.split("@", 1)[0]
    ssh = admin.system_program(admin.SSH_PROGRAM)
    if not ssh:
        return ""
    try:
        folder = ssh_check_folder()
    except OSError:
        return UNKNOWN_USER
    try:
        config = checked_ssh_config(folder)
        if config is None:
            return UNKNOWN_USER
        shown = run_shown([ssh, "-F", str(config), "-G", admin.END_OF_OPTIONS, host.strip("[]")])
    finally:
        shutil.rmtree(folder)
    settings_shown = (line.split(None, 1) for line in shown.splitlines())
    return next((parts[1].strip() for parts in settings_shown if len(parts) == 2 and parts[0] == SSH_USER_SETTING), "")


def gives_login_user(program: str, arguments: list[str]) -> bool:
    if program != admin.RSYNC_PROGRAM:
        return names_login_user(program, arguments)
    shells = [admin.shell_words(value) for value in admin.option_values(arguments, admin.RSYNC_SHELL_OPTIONS)]
    return any(names_login_user(*shell) for shell in shells)


def login_users(program: str, arguments: list[str], run_shown: Callable[[list[str]], str]) -> list[str]:
    hosts = admin.remote_hosts(program, arguments)
    if not hosts or gives_login_user(program, arguments):
        return []
    return [resolved_login_user(host, run_shown) for host in hosts]


def plainly_shown(arguments: list[str]) -> str:
    try:
        shown = subprocess.run(arguments, capture_output=True, text=True, timeout=SSH_RESOLVE_SECONDS,
                               stdin=subprocess.DEVNULL, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return shown.stdout


def renamed_programs(words: list[str]) -> list[str]:
    program, arguments = program_name(words[0].lstrip("\\")), words[1:]
    if program == ALIAS_PROGRAM:
        return [(words_of(word.split("=", 1)[1]) or [""])[0] for word in arguments if "=" in word]
    if program == HASH_PROGRAM:
        return admin.option_values(arguments, HASH_PATH_OPTION)
    if program in admin.LINK_PROGRAMS:
        named = admin.non_options(arguments)
        return named[:-1] or named
    return []


def hidden_elevation_reason(runs: list[list[str]]) -> str:
    for words in runs:
        program, arguments = program_name(words[0].lstrip("\\")), words[1:]
        renamed = elevation.renamed_elevation(renamed_programs(words))
        if renamed:
            return renamed
        codes = admin.inline_code(program, arguments)
        coded = next((reason for reason in (admin.code_reason(code, elevation.names_elevating_program)
                                            for code in codes) if reason), "")
        if coded:
            return coded
    return ""


def elevation_in_runs(runs: list[list[str]]) -> str:
    for words in runs:
        program, arguments = program_name(words[0].lstrip("\\")), words[1:]
        found = elevation.run_reason(program, arguments) or windows_folder_write(program, arguments)
        if found:
            return found
    return ""


def copying_destinations(arguments: list[str]) -> list[str]:
    lowered = [word.lower() for word in arguments]
    return admin.option_values(lowered, COPY_DESTINATION_OPTIONS)


def windows_folder_write(program: str, arguments: list[str]) -> str:
    targets = admin.written_paths(program, arguments)
    if program in POWERSHELL_COPYING:
        targets += copying_destinations(arguments)
    elif program in POWERSHELL_CHANGING:
        targets += paths_among([program, *arguments])
    return next((elevation.place_reason(target) for target in targets
                 if elevation.names_protected_windows_folder(target)), "")


def windows_elevation_reason(text: str) -> str:
    if not elevation.is_windows_shaped(text, sys.platform):
        return elevation.windows_text_reason(text)
    normalised = elevation.windows_normalised(text)
    runs = auto_runs(normalised) + raw_runs(normalised)
    named = next((name for name in (elevation.names_elevating_program(words[0]) for words in runs) if name), "")
    if named:
        return admin.USES.format(program=named)
    return (elevation_in_runs(runs) or elevation.windows_text_reason(text)
            or elevation.built_program_reason(normalised))


def raw_runs(command: str) -> list[list[str]]:
    if command_pieces(command):
        return []
    parts = (without_settings_and_keywords([word.strip(QUOTES) for word in part.split()])
             for part in COMMAND_PARTS.split(command))
    return [words for words in parts if words]


def names_a_program_by_variable(command: str) -> bool:
    for found in PROGRAM_POSITION.finditer(command):
        word = found.group(1).strip(QUOTES).replace("\\", "/")
        if not ASSIGNMENT.match(word) and VARIABLE_PROGRAM.search(word):
            return True
    return False


def encoded_scripts(runs: list[list[str]]) -> list[str]:
    scripts = []
    for words in runs:
        if program_name(words[0]) not in admin.POWERSHELL_PROGRAMS:
            continue
        for index, word in enumerate(words[1:-1], start=1):
            if admin.is_encoded_option(word):
                scripts += decoded_base64(words[index + 1])
    return scripts


def decoded_base64(text: str) -> list[str]:
    try:
        return [base64.b64decode(text, validate=True).decode(ENCODED_COMMAND_CODEC)]
    except (ValueError, UnicodeDecodeError):
        return []


def hidden_texts(words: list[str]) -> list[str]:
    program, arguments = program_name(words[0].lstrip("\\")), words[1:]
    if program in REPARSED_PROGRAMS:
        return [" ".join(arguments)]
    if program == TRAP_PROGRAM:
        return arguments[:1]
    if program == FIND_PROGRAM:
        return find_runs(arguments)
    if program == admin.ENV_PROGRAM:
        return [admin.decoded_escapes(value) for value in admin.option_values(arguments, ENV_SPLITTING)]
    if program == admin.GIT_PROGRAM:
        settings_given = admin.option_values(arguments, GIT_SETTING_OPTION)
        return [value.split("=", 1)[1].lstrip("!") for value in settings_given if "=" in value]
    if program == ALIAS_PROGRAM:
        return [word.split("=", 1)[1] for word in arguments if "=" in word]
    if program == HASH_PROGRAM:
        return admin.option_values(arguments, HASH_PATH_OPTION)
    if program in admin.LINK_PROGRAMS:
        named = admin.non_options(arguments)
        return named[:-1] or named
    if program == SSH_PROGRAM:
        remote = ssh_remote_text(arguments)
        return [remote] if remote else []
    return []


def auto_runs(command: str, depth: int = 0) -> list[list[str]]:
    runs = [words for words in (words_of(run) or run.split() for run in program_runs(command)) if words]
    if depth >= MAX_EXPANSION_DEPTH:
        return runs
    found = list(runs)
    for words in runs:
        for text in hidden_texts(words):
            found += auto_runs(text, depth + 1)
    return found


def script_of(words: list[str]) -> tuple[str, bool] | None:
    words = without_settings_and_keywords(words)
    if not words:
        return None
    program, arguments = (words[0] if words[0] in SCRIPT_SOURCES else program_name(words[0].lstrip("\\"))), words[1:]
    if program in SCRIPT_SOURCES or program in SHELL_SCRIPT_READERS or admin.SCRIPT_READERS.match(program):
        if INLINE_CODE_OPTIONS & set(arguments):
            return None
        named = admin.non_options(arguments)
        return (named[0], program in SCRIPT_SOURCES or program in SHELL_SCRIPT_READERS) if named else None
    if program in WRAPPER_PROGRAMS:
        return wrapped_script(arguments)
    return (words[0], False) if "/" in words[0] else None


def wrapped_script(arguments: list[str]) -> tuple[str, bool] | None:
    for index, word in enumerate(arguments):
        if word.startswith("-") or ENVIRONMENT_SETTING.match(word):
            continue
        if "/" in word:
            return word, False
        if PROGRAM_WORD.match(word) and not word.isdigit():
            return script_of(arguments[index:])
    return None


def decoded_command(command: str) -> str:
    return admin.without_find_placeholders(admin.with_ansi_c_decoded(admin.without_line_continuations(command)))


def named_words(program: str, arguments: list[str]) -> list[str]:
    return [word.split("=", 1)[-1] for word in [program, *arguments]]


def scripts_run(command: str) -> list[tuple[str, bool]]:
    found = (script_of(words_of(text) or text.split()) for _joiner, text in command_pieces(command))
    return [script for script in found if script]


def script_text(place: Path) -> str | None:
    try:
        if not stat.S_ISREG(place.stat().st_mode) or place.stat().st_size > MAX_SCRIPT_BYTES:
            return None
        content = place.read_bytes()
    except OSError:
        return None
    return None if b"\0" in content else content.decode("utf-8", errors="replace")


def without_comment_lines(content: str) -> str:
    return "\n".join(line for line in content.splitlines() if not line.lstrip().startswith(COMMENT_MARK))


def reads_as_shell(content: str, shell: bool) -> bool:
    first = content.split("\n", 1)[0]
    if not first.startswith(SHEBANG):
        return True
    return shell or any(program_name(word) in SHELL_SCRIPT_READERS for word in first[len(SHEBANG):].split())


def folders_after(folders: list[Path | None], moved: str | None) -> list[Path | None]:
    if moved == "":
        return folders
    if moved is None:
        return list(dict.fromkeys([*folders, None]))
    target = os.path.expanduser(moved)
    reached = [Path(target) if os.path.isabs(target) else (base / target if base is not None else None)
               for base in folders]
    return list(dict.fromkeys([*folders, *reached]))


def prefix_covers_an_option(rule: str, name: str, target: str) -> bool:
    parts = rule_parts(rule)
    words = words_of(target)
    return bool(parts and command_prefix_of(name, parts[1]) and words and option_runs_or_writes(words))


def command_targets(target: str) -> list[str]:
    return [target, *[part.strip() for part in COMMAND_PARTS.split(target) if part.strip()], *program_runs(target)]


def matches_any(rule: str, name: str, targets: list[str]) -> bool:
    if rule_matches(rule, name, targets):
        return True
    if name != "run_command" or sys.platform != "win32":
        return False
    return rule_matches(powershell_rule(rule), name, [powershell_spelling(each) for each in targets])


def allow_fits(rule: str, name: str, target: str) -> bool:
    return (is_honoured_allow(rule) and rule_matches(rule, name, [target])
            and not prefix_covers_an_option(rule, name, target))


def names_commands(rule: str) -> bool:
    parts = rule_parts(rule)
    return parts is not None and parts[1] is not None and fnmatch.fnmatchcase("run_command", parts[0])


@dataclass(frozen=True)
class SaidRule:
    word: str
    rule: str


class Rules:
    def __init__(self, allow=(), deny=(), ask=()):
        self.deny = list(deny)
        self.said = [SaidRule(ALLOW_WORD, rule) for rule in allow] + [SaidRule(ASK_WORD, rule) for rule in ask]
        self.sources = {}
        self.unread = False

    @classmethod
    def from_lists(cls, allow: list[str], deny: list[str]) -> "Rules":
        return cls(allow, deny)

    @property
    def allow(self) -> list[str]:
        return [said.rule for said in self.said if said.word == ALLOW_WORD]

    @property
    def ask(self) -> list[str]:
        return [said.rule for said in self.said if said.word == ASK_WORD]

    def add(self, word: str, rule: str, source: str) -> None:
        if word == DENY_WORD:
            self.deny.append(rule)
        else:
            self.said.append(SaidRule(word, rule))
        self.sources.setdefault((word, rule), source)

    def add_saved_allow(self, rule: str) -> None:
        self.said.insert(0, SaidRule(ALLOW_WORD, rule))
        self.sources.setdefault((ALLOW_WORD, rule), SAVED_THIS_SESSION)

    def denies(self, name: str, target: str) -> bool:
        targets = command_targets(target) if name == "run_command" else [target]
        return any(matches_any(rule, name, targets) for rule in self.deny)

    def denies_commands(self) -> bool:
        return any(names_commands(rule) for rule in self.deny)

    def cannot_check(self, name: str, target: str, folder: Path) -> bool:
        return name == "run_command" and self.denies_commands() and hides_programs_from_rules(target, folder)

    def last_said(self, name: str, target: str, asked_targets: list[str]) -> str:
        for said in reversed(self.said):
            if said.word == ASK_WORD and matches_any(said.rule, name, asked_targets):
                return ASK_WORD
            if said.word == ALLOW_WORD and allow_fits(said.rule, name, target):
                return ALLOW_WORD
        return ""

    def allows(self, name: str, target: str) -> bool:
        if name != "run_command":
            return self.last_said(name, target, [target]) == ALLOW_WORD
        if SHELL_CONTROL.search(target) or has_bare_grouping(target) or not command_pieces(target):
            return False
        return self.last_said(name, target, [target, *program_runs(target)]) == ALLOW_WORD

    def asks(self, name: str, target: str) -> bool:
        if self.unread:
            return True
        if not self.ask:
            return False
        if name != "run_command":
            return self.last_said(name, target, [target]) == ASK_WORD
        pieces = [text for _joiner, text in command_pieces(target)]
        if not pieces:
            return any(matches_any(rule, name, command_targets(target)) for rule in self.ask)
        return any(self.last_said(name, piece, [piece, *program_runs(piece)]) == ASK_WORD for piece in pieces)

    def asks_commands(self) -> bool:
        return any(names_commands(rule) for rule in self.ask)

    def cannot_check_asks(self, name: str, target: str, folder: Path) -> bool:
        return name == "run_command" and self.asks_commands() and hides_programs_from_rules(target, folder)

    def command_prefixes(self) -> list[str]:
        found = [command_prefix_of(*parts) for parts in map(rule_parts, self.allow) if parts]
        return [prefix for prefix in found if prefix and not launches_anything(prefix)]


@dataclass
class RuleProblems:
    path: Path
    skipped: list[str] = field(default_factory=list)
    stopping: list[str] = field(default_factory=list)

    def note(self, word: object, problem: str) -> None:
        message = f"The permission rules in {self.path}: {problem}"
        if word == ALLOW_WORD:
            self.skipped.append(f"{message}; that allow rule is skipped")
        else:
            self.stopping.append(RULES_STOP.format(problem=message))


def pattern_problem(entry: dict) -> str:
    given = [key for key in PATTERN_KEYS if key in entry]
    if len(given) > 1:
        return "give match or path, not both"
    if not given:
        return ""
    key = given[0]
    pattern = entry[key]
    if not isinstance(pattern, str) or not pattern.strip():
        return f"{key} should be a pattern written as text, not {pattern!r}"
    tool = entry["tool"]
    if key == "path" and not any(fnmatch.fnmatchcase(name, tool) for name in PATH_TOOLS):
        return f"path only fits the file tools ({', '.join(PATH_TOOLS)}); use match for {tool}"
    return ""


def entry_problem(entry: object) -> str:
    if not isinstance(entry, dict):
        return 'it should be an object such as {"tool": "run_command", "match": "npm test*", "do": "allow"}'
    unknown = [str(key) for key in entry if key not in RULE_KEYS]
    if unknown:
        return f"it has {', '.join(unknown)}, which a rule doesn't take (only {', '.join(RULE_KEYS)})"
    if entry.get("do") not in RULE_WORDS:
        return f"do should be allow, ask or deny, not {entry.get('do')!r}"
    tool = entry.get("tool")
    if not isinstance(tool, str) or not TOOL_PATTERN.fullmatch(tool):
        return f"tool should be a tool name (letters, digits, _ and -, with * ? [ ] as wildcards), not {tool!r}"
    return pattern_problem(entry)


def names_path_tools(tool: str) -> bool:
    return any(fnmatch.fnmatchcase(name, tool) for name in PATH_TOOLS) and not fnmatch.fnmatchcase("run_command", tool)


def native_paths():
    return ntpath if sys.platform == "win32" else posixpath


def is_absolute_pattern(pattern: str) -> bool:
    return native_paths().isabs(pattern) or posixpath.isabs(pattern)


def absolute_pattern(pattern: str, root: Path) -> str:
    written = native_paths().normpath(pattern)
    if Path(written).is_relative_to(root):
        inside = Path(written).relative_to(root).as_posix()
        return "" if inside == posixpath.curdir else inside
    return written


def written_as_compared(pattern: str, root: Path) -> str:
    expanded = os.path.expanduser(pattern.strip())
    folder = expanded.endswith("/")
    if is_absolute_pattern(expanded):
        written = absolute_pattern(expanded, root)
    else:
        written = posixpath.normpath(expanded)
        if written == posixpath.curdir:
            return ""
        if written.split("/", 1)[0] == posixpath.pardir:
            written = absolute_pattern(os.path.join(root, written), root)
    if not written or not folder:
        return written
    separator = native_paths().sep if is_absolute_pattern(written) else "/"
    return f"{written.rstrip(separator)}{separator}{EVERYTHING_INSIDE}"


def normalised_rule(rule: str, root: Path) -> str:
    parts = rule_parts(rule)
    if parts is None or parts[1] is None or not names_path_tools(parts[0]):
        return rule
    written = written_as_compared(parts[1], root)
    return f"{parts[0]}({written})" if written else ""


def rule_of_entry(entry: dict, root: Path) -> str:
    key = next((key for key in PATTERN_KEYS if key in entry), None)
    if key is None:
        return entry["tool"]
    pattern = written_as_compared(entry[key], root) if key == PATH_KEY else entry[key].strip()
    return f"{entry['tool']}({pattern})" if pattern else ""


def read_rule_entries(listed: object, problems: RuleProblems, root: Path) -> list[tuple[str, str]]:
    if not isinstance(listed, list):
        problems.note(None, f"{RULES_KEY} should be a list of rules, not {type(listed).__name__}")
        return []
    found = []
    for number, entry in enumerate(listed, start=1):
        problem = entry_problem(entry)
        word = entry.get("do") if isinstance(entry, dict) else None
        rule = "" if problem else rule_of_entry(entry, root)
        if problem:
            problems.note(word, f"{RULES_KEY} entry {number} ({json.dumps(entry)}): {problem}")
        elif not rule:
            problems.note(None, f"{RULES_KEY} entry {number} ({json.dumps(entry)}): {EMPTY_PATH}")
        else:
            found.append((word, rule))
    return found


def read_rule_list(kind: str, listed: object, problems: RuleProblems, root: Path) -> list[tuple[str, str]]:
    if not isinstance(listed, list):
        problems.note(kind, f"{kind} should be a list of rules, not {type(listed).__name__}")
        return []
    found = []
    for rule in listed:
        if not (isinstance(rule, str) and rule_parts(rule)):
            problems.note(kind, f"the {kind} rule {rule!r} should be written as tool or tool(pattern)")
            continue
        written = normalised_rule(rule.strip(), root)
        if written:
            found.append((kind, written))
        else:
            problems.note(None, f"the {kind} rule {rule!r}: {EMPTY_PATH}")
    return found


def permission_table(path: Path, problems: RuleProblems, linked_within: Path | None) -> dict:
    try:
        whole = json.loads(own_files.settings_text(path, linked_within))
    except PermissionError:
        raise
    except (OSError, ValueError) as error:
        problems.note(None, f"couldn't read the file ({error})")
        return {}
    if not isinstance(whole, dict):
        problems.note(None, "the file should be a JSON object")
        return {}
    table = whole.get("permissions")
    if table is None:
        return {}
    if not isinstance(table, dict):
        problems.note(None, "permissions should be an object with allow, deny and rules")
        return {}
    for key in table:
        if key not in PERMISSION_KEYS:
            problems.note(None, f"permissions has {key!r}, which ArtyCode doesn't read (it reads "
                                f"{', '.join(PERMISSION_KEYS)}; write ask rules in rules)")
    return table


def rules_in(path: Path, root: Path, linked_within: Path | None = None) -> tuple[list[tuple[str, str]], RuleProblems]:
    problems = RuleProblems(path)
    if not own_files.is_file(path):
        return [], problems
    table = permission_table(path, problems, linked_within)
    found = []
    for kind in RULE_LIST_KEYS:
        if kind in table:
            found += read_rule_list(kind, table[kind], problems, root)
    if RULES_KEY in table:
        found += read_rule_entries(table[RULES_KEY], problems, root)
    return found, problems


def load_rules(personal_folder: Path, workspace, include_project: bool) -> tuple[Rules, list[str]]:
    personal = Path(personal_folder) / SETTINGS_FILE
    project = workspace.root / PROJECT_SETTINGS
    rules, skipped, stopping = Rules(), [], []

    def leave_unread(path: Path) -> None:
        rules.unread = True
        skipped.append(UNREAD_RULES.format(path=path))

    if not include_project and own_files.is_locked(project):
        leave_unread(project)
    for path, linked_within in ([(project, workspace.root)] if include_project else []) + [(personal, None)]:
        try:
            found, problems = rules_in(path, workspace.root, linked_within)
        except PermissionError:
            leave_unread(path)
            continue
        for word, rule in found:
            rules.add(word, rule, str(path))
        skipped += problems.skipped
        stopping += problems.stopping
    if stopping:
        raise settings.SettingsError("\n".join(stopping))
    return rules, skipped


def session_rule_problem(entry: object) -> str:
    if isinstance(entry, dict) and entry.get("do") not in SESSION_WORDS:
        return SESSION_WORD_PROBLEM.format(given=entry.get("do"))
    return entry_problem(entry)


class RepeatedKey(ValueError):
    pass


def without_repeated_keys(pairs: list[tuple[str, object]]) -> dict:
    found = {}
    for key, value in pairs:
        if key in found:
            raise RepeatedKey(f"a rule has {key!r} twice, so it isn't clear which one counts")
        found[key] = value
    return found


def session_rules_in(text: str, root: Path) -> list[tuple[str, str]]:
    try:
        listed = json.loads(text, object_pairs_hook=without_repeated_keys)
    except RepeatedKey:
        raise
    except (ValueError, RecursionError) as error:
        raise ValueError(f"they are not valid JSON ({error})") from None
    if not isinstance(listed, list):
        raise ValueError(f"they should be a JSON list of rules, not {type(listed).__name__}")
    found = []
    for number, entry in enumerate(listed, start=1):
        problem = session_rule_problem(entry)
        rule = "" if problem else rule_of_entry(entry, root)
        if not rule:
            raise ValueError(f"entry {number} ({json.dumps(entry)}): {problem or EMPTY_PATH}")
        found.append((entry["do"], rule))
    return found


def session_rules(given: list[str], root: Path) -> list[tuple[str, str]]:
    try:
        return [rule for text in given for rule in session_rules_in(text, root)]
    except ValueError as error:
        raise settings.SettingsError(SESSION_RULES_STOP.format(option=SESSION_RULES, problem=error)) from None


def rule_lines(rules: Rules, mode: str) -> list[str]:
    listed = [(DENY_WORD, rule) for rule in rules.deny] + [(said.word, said.rule) for said in rules.said]
    if not listed:
        return []
    lines = [RULE_LINE.format(word=word, rule=rule, source=rules.sources.get((word, rule), SAVED_THIS_SESSION))
             for word, rule in listed]
    return [RULE_LINES_LEAD, *lines] + ([RULE_LINES_AUTO] if mode == AUTO and rules.ask else [])


def literal_pattern(text: str) -> str:
    return RULE_WILDCARDS.sub(r"[\1]", text)


def site_rule(url: str, tool: str = "web_fetch") -> str:
    parts = urlparse(url)
    return f"{tool}({literal_pattern(f'{parts.scheme}://{parts.netloc}')}/*)" if parts.scheme and parts.netloc else ""


def saved_settings(path: Path) -> dict:
    if not own_files.is_file(path):
        return {}
    table = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(table, dict) or not isinstance(table.get("permissions", {}), dict):
        raise ValueError("it isn't a JSON object with a permissions object")
    return table


@dataclass
class RuleFile:
    path: Path
    tell: Callable[[str], None]
    root: Path | None = None

    def add_allow(self, rule: str) -> bool:
        try:
            if self.root is not None:
                tools.refuse_linked_place(self.root, self.path)
            table = saved_settings(self.path)
            rules = table.setdefault("permissions", {})
            allowed = rules.setdefault("allow", [])
            if not isinstance(allowed, list):
                raise ValueError("its allow rules aren't a list")
            if rule not in allowed:
                allowed.append(rule)
            tools.write_text_beneath(self.path, json.dumps(table, indent=2) + "\n", self.root)
        except (OSError, ValueError, tools.ToolError) as error:
            self.tell(f"Couldn't save the rule {rule} to {self.path} ({error}); allowed for this session only.")
            return False
        self.tell(f"Saved the rule {rule} to {self.path}.")
        return True


def change_verb(name: str, arguments: dict) -> str:
    if name != "write_file":
        return "Edit"
    return "Overwrite" if arguments.get("overwrite") else "Write"


def is_protected_place(path: Path, root: Path) -> bool:
    return path.is_relative_to(root) and any(part.lower() in PROTECTED_FOLDERS for part in path.relative_to(root).parts)


def diff_preview(workspace, name: str, arguments: dict) -> str:
    try:
        return change_preview(workspace, name, arguments)
    except (tools.ToolError, OSError):
        return ""


def asked_diff(workspace, name: str, arguments: dict) -> str:
    call = asked_call.current()
    try:
        return change_preview(workspace, name, arguments)
    except (tools.ToolError, OSError) as error:
        if call is not None and call.is_about(workspace, name):
            call.could_not_show(error)
        return ""


def change_preview(workspace, name: str, arguments: dict) -> str:
    path, before, after = tools.planned_change(name, arguments, workspace)
    shown = workspace.shown(path)
    lines = difflib.unified_diff(before.splitlines(), after.splitlines(), fromfile=shown, tofile=shown, lineterm="")
    preview = "\n".join(lines)
    return preview if len(preview) <= MAX_PREVIEW_CHARS else preview[:MAX_PREVIEW_CHARS] + "\n... (diff cut)"


class Gate:
    def __init__(self, workspace, ask, mode=DEFAULT):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        self.workspace = workspace
        self.ask = ask
        self.mode = mode
        self.always = set()
        self.rules = Rules()
        self.approved_servers = set()
        self.rule_file = None
        self.review = None
        self.instead = None
        self.notice = None
        self.auto_parented = False
        self.is_helper = False
        self.last_plan = ""
        self.build_plan = None
        self.on_plan_approved = None

    def refused(self) -> str:
        said = self.instead().strip().rstrip(".") if self.instead else ""
        return REFUSED_INSTEAD.format(said=said) if said else REFUSED

    def rule_refusal(self, name: str, arguments: dict) -> str | None:
        target = call_target(self.workspace, name, arguments)
        if self.rules.denies(name, target):
            return RULE_DENIED
        folder = self.command_folder(arguments)
        if self.rules.cannot_check(name, target, folder):
            return UNCHECKABLE_COMMAND
        if not self.runs_like_auto():
            return None
        if self.rules.unread:
            return UNREAD_IN_AUTO
        if self.rules.cannot_check_asks(name, target, folder):
            return UNCHECKABLE_ASKED
        return RULE_ASKED_IN_AUTO if self.rules.asks(name, target) else None

    def rule_asks(self, name: str, arguments: dict) -> bool:
        target = call_target(self.workspace, name, arguments)
        return self.rules.asks(name, target) or self.rules.cannot_check_asks(name, target,
                                                                              self.command_folder(arguments))

    def confirm_rule_ask(self, name: str, arguments: dict) -> str | None:
        target = call_target(self.workspace, name, arguments)
        remembered = f"{RULE_ASK_MARK}{name}:{target}"
        if remembered in self.always:
            return None
        changes = name in tools.CHANGING_TOOLS
        preview = asked_diff(self.workspace, name, arguments) if changes else ""
        protected = f" ({PROTECTED_NOTE})" if changes and self.protects(arguments) else ""
        call = f"{name}({target})" if target else name
        return self.confirm(RULE_ASK_QUESTION.format(call=call) + protected, preview, remember=remembered)

    def rule_allows(self, name: str, arguments: dict) -> bool:
        return self.rules.allows(name, call_target(self.workspace, name, arguments))

    def changes_things(self, name: str, arguments: dict) -> bool:
        if name in READING_TOOLS or name in FREE_TOOLS or name in ("web_fetch", WEB_SEARCH, *LOOKING_TOOLS):
            return False
        if name == "run_command":
            return not is_read_only_command(str(arguments.get("command", ""))) or bool(arguments.get("background"))
        return True

    def outside(self, arguments: dict) -> bool:
        path = arguments.get("path")
        if not path:
            return False
        try:
            return not self.workspace.contains(str(path))
        except tools.ToolError:
            return False

    def holds_only_here(self, path: str) -> bool:
        place = self.workspace.resolve(path)
        return place.is_relative_to(self.workspace.root) and not has_other_names(place)

    def reads_outside(self, arguments: dict) -> bool:
        path = arguments.get("path")
        if not path:
            return False
        try:
            return not self.holds_only_here(str(path))
        except tools.ToolError:
            return False

    def has_read(self, path: str) -> bool:
        try:
            return self.workspace.resolve(path) in self.workspace.seen
        except (tools.ToolError, OSError, ValueError):
            return False

    def shows_quietly(self, path: str) -> bool:
        arguments = {"path": path}
        if self.rule_refusal("read_file", arguments):
            return False
        if self.rule_asks("read_file", arguments):
            return self.has_read(path)
        if self.mode in QUIET_MODES or not self.reads_outside(arguments) or self.rule_allows("read_file", arguments):
            return True
        return self.has_read(path)

    def protects(self, arguments: dict) -> bool:
        path = str(arguments.get("path") or "")
        if not path:
            return False
        root = self.workspace.root
        as_written = Path(os.path.normpath(root / os.path.expanduser(path)))
        return any(is_protected_place(candidate, root) for candidate in (as_written, self.workspace.resolve(path)))

    def confirm_protected_change(self, name: str, arguments: dict) -> str | None:
        verb = change_verb(name, arguments)
        question = f"{verb} {arguments.get('path')}? ({PROTECTED_NOTE})"
        return None if self.ask(question, asked_diff(self.workspace, name, arguments)) in AGREEING else self.refused()

    def reaches_outside(self, path: str, folder: Path) -> bool:
        if is_directory_stack_form(path) or WINDOWS_ABSOLUTE.match(path) or names_a_provider_drive(path):
            return True
        if may_match_parent_folder(path):
            return True
        expanded = with_tilde_expanded(path, folder)
        try:
            return not all(self.holds_only_here(found) for found in shell_matches(expanded, folder))
        except (tools.ToolError, OSError, ValueError):
            return True

    def command_folder(self, arguments: dict) -> Path:
        cwd = str(arguments.get("cwd") or "")
        if not cwd:
            return self.workspace.root
        call = tools.asked_command(self.workspace)
        if call is not None and call.folder is not None:
            return self.workspace.root / call.folder.name
        try:
            return self.workspace.resolve(cwd)
        except (tools.ToolError, OSError, ValueError):
            return self.workspace.root

    def lists_outside(self, arguments: dict) -> bool:
        try:
            folder, _rest = tools.listing_folder(self.workspace, str(arguments.get("pattern") or ""),
                                                 str(arguments.get("path") or "."))
        except (tools.ToolError, OSError, ValueError):
            return False
        return not folder.is_relative_to(self.workspace.root)

    def rule_for(self, name: str, arguments: dict) -> str:
        if name == "web_fetch":
            return site_rule(str(arguments.get("url") or ""))
        target = call_target(self.workspace, name, arguments)
        rule = f"{name}({literal_pattern(target)})" if target else name
        return rule if self.rules.from_lists([rule], []).allows(name, target) else ""

    def saved_as_rule(self, rule: str) -> bool:
        if self.rule_file is None:
            return False
        if not rule:
            self.rule_file.tell("No rule fits this one, so it's allowed for this session only.")
            return False
        if not self.rule_file.add_allow(rule):
            return False
        self.rules.add_saved_allow(rule)
        return True

    def saved_as_rules(self, rules_to_save: list[str]) -> bool:
        return all([self.saved_as_rule(rule) for rule in rules_to_save or [""]])

    def confirm_once(self, question: str) -> str | None:
        return None if self.ask(question, "") in AGREEING else self.refused()

    def confirm_outward(self, question: str, preview: str = "", kind: str = pullrequests.PUSH,
                        owner_known: bool = True) -> str | None:
        if self.mode in QUIET_MODES:
            return None if owner_known else pullrequests.UNKNOWN_OWNER_REFUSAL
        remembered = f"{pullrequests.TOOL}:{kind}"
        if owner_known and remembered in self.always:
            return None
        return self.confirm(question, preview, remember=remembered if owner_known else "")

    def check_pull_request(self, arguments: dict) -> str | None:
        if self.mode == PLAN and pullrequests.publishes(arguments):
            return PLAN_REFUSAL
        return None

    def confirm(self, question: str, preview: str = "", remember: str = "", rule: str = "") -> str | None:
        return self.confirm_scoped(question, preview, [remember] if remember else [], [rule])

    def confirm_scoped(self, question: str, preview: str, remembered: list[str], rules_to_save: list[str],
                       scope: str = "") -> str | None:
        if self.rules.unread:
            return self.confirm_each_time(question, preview)
        answer = self.ask(question, preview, scope)
        if answer == SAVE and self.saved_as_rules(rules_to_save):
            return None
        if answer in (ALWAYS, SAVE):
            self.always.update(remembered)
        return None if answer in AGREEING else self.refused()

    def session_prefixes(self) -> list[str]:
        found = [mark.removeprefix(SESSION_PREFIX_MARK) for mark in self.always if mark.startswith(SESSION_PREFIX_MARK)]
        return [prefix for prefix in found if not launches_anything(prefix)]

    def is_quiet_filter(self, words: list[str], folder: Path) -> bool:
        program, arguments = looked_up_name(words[0]), words[1:]
        if program not in FILTER_PROGRAMS or follows_links_or_writes(program, arguments):
            return False
        if program == "cat":
            return not arguments
        if program in FLAGS_ONLY_FILTERS:
            writes = has_flag_letters(arguments, SORT_WRITING_LETTERS) or any(
                word.startswith(SORT_WRITING_OPTIONS) for word in arguments)
            return all(word.startswith("-") and word != "-" for word in arguments) and not writes
        return not any(self.reaches_outside(path, folder) for path in paths_among(words))

    def piece_allowed(self, joiner: str, text: str, prefixes: list[str], folder: Path) -> bool:
        words = words_of(text)
        if not words:
            return False
        if text in self.always or self.rules.allows("run_command", text):
            return True
        if any(starts_with_words(words, prefix) for prefix in prefixes) and not option_runs_or_writes(words):
            return True
        return joiner in PIPES and not has_bash_only_wildcard(text) and self.is_quiet_filter(words, folder)

    def pieces_allowed(self, command: str, folder: Path) -> bool:
        pieces = command_pieces(command)
        prefixes = self.session_prefixes() + self.rules.command_prefixes()
        return bool(pieces) and all(self.piece_allowed(joiner, text, prefixes, folder) for joiner, text in pieces)

    def prefixes_for(self, command: str, folder: Path | None = None) -> list[str]:
        found = []
        for joiner, text in command_pieces(command):
            words = words_of(text)
            if joiner in PIPES and words and self.is_quiet_filter(words, folder or self.workspace.root):
                continue
            prefix = prefix_words(words)
            if not prefix:
                return []
            found.append(" ".join(prefix))
        return without_covered(found)

    def confirm_command(self, question: str, command: str, folder: Path) -> str | None:
        prefixes = self.prefixes_for(command, folder)
        if not prefixes:
            return self.confirm(question, remember=command, rule=self.command_rule(command))
        return self.confirm_scoped(question, "", [SESSION_PREFIX_MARK + prefix for prefix in prefixes],
                                   [prefix_rule(prefix) for prefix in prefixes], scope_text(prefixes))

    def blocked_sandbox(self) -> str:
        box = getattr(self.workspace, "sandbox", None)
        if box is None or box.active or not (self.mode in QUIET_MODES or self.auto_parented):
            return ""
        problem = box.auto_problem() if self.runs_like_auto() else getattr(box, "reason", "")
        return problem if isinstance(problem, sandbox.Blocked) else ""

    def confirm_without_sandbox(self, command: str, reason: str) -> str | None:
        if self.auto_parented:
            return BLOCKED_SANDBOX_HELPER.format(reason=reason)
        return self.confirm_each_time(BLOCKED_SANDBOX_QUESTION.format(reason=reason, command=command))

    def check(self, name: str, arguments: dict) -> str | None:
        if name in TYPING_TOOLS:
            return self.rule_refusal(name, arguments) or self.check_typing_rule(name, arguments)
        denied = self.rule_refusal(name, arguments)
        if denied:
            return denied
        if name in tools.CHANGING_TOOLS and plans.is_plan_file(self.workspace, arguments):
            return plans.PLAN_FILE_REFUSAL
        if self.mode != PLAN and rules.is_record_change(self.workspace, name, arguments):
            return rules.append_only_refusal(self.workspace, name, arguments)
        unsandboxed = self.blocked_sandbox() if name == "run_command" else ""
        if unsandboxed:
            return self.confirm_without_sandbox(str(arguments.get("command") or ""), unsandboxed)
        if self.rule_asks(name, arguments) and not (self.mode == PLAN and self.changes_things(name, arguments)):
            return self.confirm_rule_ask(name, arguments)
        if name == pullrequests.TOOL:
            return self.check_pull_request(arguments)
        if self.mode == ALLOW_ALL and name == "run_command":
            return self.confirm_unreadable(str(arguments.get("command") or ""))
        if self.mode == AUTO:
            return self.check_auto_change(name, arguments) if name in tools.CHANGING_TOOLS else None
        if self.mode == ALLOW_ALL or name in FREE_TOOLS:
            return None
        if name in tools.CHANGING_TOOLS and self.mode != PLAN and self.protects(arguments):
            return self.confirm_protected_change(name, arguments)
        if name == finish.UNDO_TOOL:
            return PLAN_REFUSAL if self.mode == PLAN else self.confirm_once(finish.undo_question(self.workspace))
        if self.rule_allows(name, arguments) and (self.mode != PLAN or not self.changes_things(name, arguments)):
            return None
        if name in READING_TOOLS:
            if name == "list_files" and self.lists_outside(arguments):
                return self.confirm_reaching_out(f"List files outside the project: {arguments.get('pattern')}?")
            if not self.reads_outside(arguments):
                return None
            return self.confirm_reaching_out(f"Read outside the project: {arguments.get('path')}?")
        if name == "web_fetch":
            return self.check_fetch(str(arguments.get("url", "")))
        if name in LOOKING_TOOLS:
            return self.check_look(name, str(arguments.get("url") or ""))
        if name == WEB_SEARCH:
            return self.check_search(str(arguments.get("query", "")))
        if name in tools.CHANGING_TOOLS:
            return PLAN_REFUSAL if self.mode == PLAN else self.check_change(name, arguments)
        if name == "run_command":
            return self.check_command(str(arguments.get("command", "")), bool(arguments.get("background")),
                                      self.command_folder(arguments))
        return self.check_other(name, read_only=False, arguments=arguments)

    def check_typing_rule(self, name: str, arguments: dict) -> str | None:
        if self.mode == PLAN or not self.rule_asks(name, arguments):
            return self.check_docked(name, arguments)
        if name == docked.START_TOOL:
            return self.rule_refusal("run_command", arguments) or self.confirm_rule_ask(name, arguments)
        return self.confirm_rule_ask(name, arguments) or self.check_docked(name, arguments)

    def check_docked(self, name: str, arguments: dict) -> str | None:
        if name == docked.START_TOOL:
            return self.check("run_command", {"command": str(arguments.get("command") or ""), "background": True,
                                              "cwd": str(arguments.get("cwd") or "")})
        if self.mode == PLAN:
            return PLAN_REFUSAL
        terminals = getattr(self.workspace, "terminals", None)
        found = terminals.get(arguments.get("terminal") or "") if terminals is not None else None
        if found is None:
            return None
        typed = str(arguments.get("text") or "")
        key, enter = str(arguments.get("key") or ""), arguments.get("enter") is not False
        refusal = docked.typing_refusal(found, typed, key, enter)
        if refusal:
            return refusal
        if found.is_shell:
            return self.check_shell_typing(found, typed, key, enter)
        if not typed.strip():
            return None
        return self.check_program_line(found, found.pending_line + typed)

    def check_shell_typing(self, terminal, typed: str, key: str, enter: bool) -> str | None:
        if docked.only_reads_or_interrupts(terminal, typed, key):
            return None
        line = terminal.pending_line + typed
        denied = self.rule_refusal("run_command", {"command": line}) if line.strip() else None
        if denied:
            return denied
        if not self.drives_shells():
            return SHELL_TYPING_REFUSAL
        pressed_enter = docked.submits(typed, key, enter)
        if not typed and not pressed_enter:
            return None
        return self.confirm_each_time(shell_typing_question(terminal, line, pressed_enter))

    def drives_shells(self) -> bool:
        terminals = getattr(self.workspace, "terminals", None)
        has_keyboard = terminals is not None and terminals.keyboard is not None
        return has_keyboard and self.mode not in QUIET_MODES and not self.runs_like_auto() and not self.is_helper

    def confirm_each_time(self, question: str, preview: str = "") -> str | None:
        return None if self.ask(question, preview, ASK_EACH_TIME) in AGREEING else self.refused()

    def check_program_line(self, terminal, line: str) -> str | None:
        for piece in line.splitlines():
            refusal = self.program_line_refusal(piece)
            if refusal:
                return refusal
        if self.runs_like_auto() and not terminal.confined:
            return self.confirm_unconfined(terminal, line)
        remembered = f"{TYPING_MARK}{terminal.number}"
        if self.mode in QUIET_MODES or remembered in self.always:
            return None
        return self.confirm(typing_question(TYPING_QUESTION, terminal, line), remember=remembered)

    def program_line_refusal(self, piece: str) -> str | None:
        if self.rules.denies("run_command", piece):
            return RULE_DENIED
        if not self.rules.asks("run_command", piece):
            return None
        if self.runs_like_auto():
            return RULE_ASKED_IN_AUTO
        return self.confirm_rule_ask("run_command", {"command": piece})

    def confirm_unconfined(self, terminal, line: str) -> str | None:
        if not self.runs_like_auto() or terminal.confined:
            return None
        return self.confirm_typing(typing_question(UNCONFINED_TERMINAL_QUESTION, terminal, line))

    def confirm_typing(self, question: str) -> str | None:
        return TERMINAL_HELPER_REFUSAL if self.auto_parented else self.confirm(question)

    def confirm_unreadable(self, command: str) -> str | None:
        if command in self.always or not hides_its_programs(command):
            return None
        return self.confirm(UNCHECKABLE_QUESTION.format(command=command), remember=command)

    def check_other(self, name: str, read_only: bool, preview: str = "", arguments: dict | None = None) -> str | None:
        denied = self.rule_refusal(name, arguments or {})
        if denied:
            return denied
        if self.mode in QUIET_MODES or name in self.always:
            return None
        if self.rule_allows(name, arguments or {}) and (self.mode != PLAN or read_only):
            return None
        if self.mode == PLAN and not read_only:
            return PLAN_REFUSAL
        return self.confirm(f"Use {name}?", preview, remember=name, rule=self.rule_for(name, arguments or {}))

    def check_server(self, server: str, name: str, read_only: bool, preview: str, arguments: dict) -> str | None:
        denied = self.rule_refusal(name, arguments)
        if denied:
            return denied
        if self.rule_asks(name, arguments) and not (self.mode == PLAN and not read_only):
            return self.confirm_rule_ask(name, arguments)
        if self.mode in QUIET_MODES:
            return None
        if self.mode == PLAN and not read_only:
            return PLAN_REFUSAL
        if server in self.approved_servers and read_only:
            return None
        if server in self.approved_servers or self.rule_allows(name, arguments) or name in self.always:
            return self.check_other(name, read_only, preview, arguments)
        refusal = self.confirm(f"First use of the MCP server {server} this session: let it run {name}?", preview,
                               remember=name, rule=self.rule_for(name, arguments))
        if refusal is None:
            self.approved_servers.add(server)
        return refusal

    def allows(self, name: str, arguments: dict) -> bool:
        return self.check(name, arguments) is None

    def command_rule(self, command: str) -> str:
        return self.rule_for("run_command", {"command": command})

    def check_fetch(self, url: str) -> str | None:
        site = urlparse(url).netloc
        if site and f"site:{site}" in self.always:
            return None
        return self.confirm(f"Fetch {url}?", remember=f"site:{site}" if site else "", rule=site_rule(url))

    def check_look(self, name: str, url: str) -> str | None:
        try:
            address = eyes.page_address(url, self.workspace.root)
        except tools.ToolError as error:
            return f"Error: {error}"
        parts = urlparse(address)
        if parts.scheme == eyes.FILE_SCHEME:
            place = eyes.file_of(address)
            inside = self.holds_only_here(str(place))
            return None if inside else self.confirm_reaching_out(OUTSIDE_PAGE_QUESTION.format(path=place))
        if eyes.is_this_computer(parts.hostname or ""):
            return None
        remembered = f"{name}:{parts.netloc}"
        if remembered in self.always:
            return None
        return self.confirm(LOOK_QUESTIONS[name].format(url=address), remember=remembered,
                            rule=site_rule(address, name))

    def review_plan(self, plan: str) -> str:
        if self.mode != PLAN:
            return NOT_PLANNING
        if not plan.strip():
            return EMPTY_PLAN
        self.last_plan = plan
        if self.review is None:
            decision, feedback = self.ask(f"Approve this plan and leave plan mode?\n{plan}", ""), ""
        else:
            decision, feedback = self.review(plan)
        if decision == BUILD_CANCELLED:
            self.build_plan = (plan, "")
            return PLAN_SAVED_NOT_BUILT
        if is_build_decision(decision):
            self.build_plan = (plan, build_mode_of(decision))
            return PLAN_SAVED_TO_BUILD
        if decision not in AGREEING and decision not in PLAN_MODES:
            return PLAN_REJECTED + (PLAN_FEEDBACK.format(feedback=feedback) if feedback else PLAN_NO_FEEDBACK)
        self.mode = PLAN_MODES.get(decision, DEFAULT)
        if self.on_plan_approved is not None:
            self.on_plan_approved()
        return PLAN_APPROVED.format(mode=self.mode)

    def check_search(self, query: str) -> str | None:
        if WEB_SEARCH in self.always:
            return None
        return self.confirm(f"Search the web for: {query}?", remember=WEB_SEARCH, rule=WEB_SEARCH)

    def check_change(self, name: str, arguments: dict) -> str | None:
        if self.outside(arguments):
            return self.confirm(f"Change a file outside the project: {arguments.get('path')}?",
                                asked_diff(self.workspace, name, arguments))
        if self.mode == AUTO_EDIT or EDITS in self.always:
            return None
        preview = asked_diff(self.workspace, name, arguments)
        verb = change_verb(name, arguments)
        return self.confirm(f"{verb} {arguments.get('path')}?", preview, remember=EDITS,
                            rule=self.rule_for(name, arguments))

    def check_command(self, command: str, background: bool, folder: Path, note: str = "") -> str | None:
        hidden_option = names_an_option_by_wildcard(command, folder)
        if is_read_only_command(command) and not background and not hidden_option:
            return self.check_looking(command, folder)
        if self.mode == PLAN:
            return PLAN_REFUSAL
        if command in self.always or (not hidden_option and self.pieces_allowed(command, folder)):
            return None
        label = "Start in the background" if background else "Run"
        return self.confirm_command(f"{label}: {command}{f' ({note})' if note else ''}", command, folder)

    def elevation_reason_unless_look_only(self, command: str, folder: Path) -> str:
        if is_read_only_command(command) and not names_an_option_by_wildcard(command, folder):
            return ""
        return self.elevation_reason(command, folder)

    def runs_like_auto(self) -> bool:
        return self.mode == AUTO or self.auto_parented

    def confines(self, name: str, arguments: dict) -> bool:
        return name in CONFINED_TOOLS and self.runs_like_auto()

    def confirm_reaching_out(self, question: str, remember: str = "", rule: str = "") -> str | None:
        return AUTO_HELPER_REFUSAL if self.auto_parented else self.confirm(question, remember=remember, rule=rule)

    def confirm_keep(self, question: str) -> bool:
        if self.runs_like_auto():
            return False
        return self.ask(question, "", KEEP_OR_PUT_BACK) in AGREEING

    def auto_sandboxed(self) -> bool:
        box = getattr(self.workspace, "sandbox", None)
        if box is None:
            return False
        problem = "" if box.active else box.auto_problem()
        return not problem or isinstance(problem, sandbox.Blocked)

    def later_place_reason(self, place: Path) -> str:
        private = sandbox.named_private_folders(Path.home())
        runs_later = admin.runs_later(place, Path.home(), self.workspace.root)
        return admin.LATER_PLACE.format(path=place) if runs_later or admin.is_own_setting(place, private) else ""

    def check_auto_change(self, name: str, arguments: dict) -> str | None:
        if not self.auto_sandboxed():
            return None
        try:
            place = self.workspace.resolve(str(arguments.get("path") or ""))
        except (tools.ToolError, OSError, ValueError):
            return None
        reason = (elevation.place_reason(str(place)) or admin.place_reason_of_own_settings(place, self.own_settings())
                  or self.later_place_reason(place) or self.out_of_sandbox_reach_reason(place))
        return AUTO_LEFT_ALONE.format(reason=reason) if reason else None

    def out_of_sandbox_reach_reason(self, place: Path) -> str:
        linked = getattr(getattr(self.workspace, "sandbox", None), "linked_git", None)
        binds = sandbox.auto_binds(self.workspace.root, Path.home(), linked)
        return "" if sandbox.is_writable_in(place, binds) else AUTO_OUT_OF_REACH.format(path=place)

    def own_settings(self) -> list[Path]:
        root = self.workspace.root
        installed = sandbox.install_places(root, sandbox.writable_by_owner(root, Path.home()))
        return [settings.config_dir(), root / OWN_SETTINGS_FOLDER, *installed]



    def elevation_reason(self, command: str, folder: Path, depth: int = 0) -> str:
        decoded = decoded_command(command)
        redirected = without_redirections(decoded)
        looked_at = redirected.command if redirected.readable else decoded
        runs = auto_runs(looked_at)
        targets = [[TEE_PROGRAM, END_OF_OPTIONS, target] for target in redirected.targets]
        written = runs + targets
        found = (elevation_in_runs(written) or elevation_in_runs(raw_runs(looked_at))
                 or elevation.escalation_in_text(looked_at) or windows_elevation_reason(looked_at)
                 or elevation.download_reason(looked_at) or hidden_elevation_reason(runs)
                 or self.elevation_in_scripts(looked_at, written, folder)
                 or self.own_settings_reason(decoded, written) or self.shim_reason(decoded, written, folder)
                 or self.login_reason(runs))
        if found:
            return found
        if depth < MAX_ELEVATION_DEPTH:
            found = next((reason for reason in (self.elevation_reason(script, folder, depth + 1)
                                                for script in encoded_scripts(runs)) if reason), "")
        if found:
            return found
        encoded = elevation.encoded_powershell_reason(looked_at)
        if encoded:
            return encoded
        unreadable = not redirected.readable or hides_its_programs(looked_at) or runs_a_hidden_script(looked_at, runs)
        mentioned = admin.mention_reason(decoded) if unreadable else ""
        if mentioned:
            return mentioned
        hides_program = redirected.readable and names_a_program_by_variable(looked_at)
        return elevation.UNKNOWN_PROGRAM if hides_program else ""

    def is_written_here(self, place: Path, written: set[Path]) -> bool:
        return admin.compared(place) in written or (
            not place.exists() and admin.compared(place.parent / admin.ANY_FILE) in written)

    def own_settings_reason(self, command: str, runs: list[list[str]]) -> str:
        if all(program_name(words[0]) in READ_ONLY_PROGRAMS and not option_runs_or_writes(words) for words in runs):
            return ""
        return admin.own_settings_named(command, self.own_settings(), Path.home())

    def login_reason(self, runs: list[list[str]]) -> str:
        for words in runs:
            program = program_name(words[0])
            users = login_users(program, words[1:], plainly_shown)
            if UNKNOWN_USER in users:
                return LOGIN_USER_UNKNOWN.format(program=program)
            if admin.ROOT_NAME in users:
                return admin.ROOT_LOGIN.format(program=program)
        return ""

    def shim_reason(self, command: str, runs: list[list[str]], folder: Path) -> str:
        places = self.written_places(runs, folder, admin.written_paths)
        return elevation.shim_definition_reason(command) or elevation.shim_place_reason(places, Path.home())

    def elevation_in_scripts(self, command: str, runs: list[list[str]], folder: Path) -> str:
        written = {admin.compared(place) for place in self.written_places(runs, folder, admin.content_written_paths)}
        downloads = any(program_name(words[0]) in elevation.DOWNLOADING_PROGRAMS for words in runs)
        for path, shell in scripts_run(command):
            place = admin.lexical_place(path, folder)
            if place is not None and self.is_written_here(place, written) and (
                    downloads or elevation.mentions_elevation_loosely(command)):
                return (elevation.DOWNLOADED_AND_RUN if downloads else admin.SCRIPT_WRITTEN).format(path=path)
            content = script_text(place) if place is not None else None
            reason = self.elevation_in_script(content, shell) if content is not None else ""
            if reason:
                return admin.IN_SCRIPT.format(reason=reason, path=path)
        return ""

    def elevation_in_script(self, content: str, shell: bool) -> str:
        found = elevation.escalation_in_text(content) or admin.code_reason(content, elevation.names_elevating_program)
        if found or not reads_as_shell(content, shell):
            return found
        runs = auto_runs(without_comment_lines(content))
        return elevation_in_runs(runs) or hidden_elevation_reason(runs)

    def written_places(self, runs: list[list[str]], folder: Path, finding) -> list[Path]:
        folders, found = [folder], []
        for words in runs:
            program, arguments = program_name(words[0]), words[1:]
            folders = folders_after(folders, admin.directory_after(program, arguments))
            for path in finding(program, arguments):
                found += [place for place in (admin.lexical_place(path, base) for base in folders) if place]
        return found

    def check_looking(self, command: str, folder: Path) -> str | None:
        if command in self.always:
            return None
        pieces = [text for _joiner, text in command_pieces(command)]
        if any(has_bash_only_wildcard(text) or any(self.reaches_outside(path, folder) for path in named_paths(text))
               for text in pieces):
            return self.confirm_reaching_out(f"Look outside the project: {command}?", remember=command,
                                             rule=self.command_rule(command))
        return self.check_git_settings(command, folder)

    def check_git_settings(self, command: str, folder: Path) -> str | None:
        pieces = [text for _joiner, text in command_pieces(command)]
        runs_git = any(words_of(text)[0].lower() in PROGRAMS_RUNNING_GIT for text in pieces)
        if runs_git and git_settings_run_programs(folder):
            return self.confirm_reaching_out(
                f"This repository's git settings name a program that git would run. Run: {command}?",
                remember=command, rule=self.command_rule(command))
        return None
