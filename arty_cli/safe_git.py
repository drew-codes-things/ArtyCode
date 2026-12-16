import os
import re
import subprocess

LIST_SECONDS = 10
SETTING_NAMES = ("config", "--list", "--name-only", "--includes", "--null")
INHERITED_PREFIX = "GIT_"
KEPT_IDENTITY = frozenset({"GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME",
                           "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE"})
QUIET_ENVIRONMENT = {"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "GIT_EDITOR": ":", "GIT_SEQUENCE_EDITOR": ":",
                     "GIT_ASKPASS": "", "GIT_NO_LAZY_FETCH": "1"}
ALWAYS_SET = {"core.hooksPath": os.devnull, "protocol.ext.allow": "never", "gc.auto": "0", "maintenance.auto": "false",
              "submodule.recurse": "false", "core.fsmonitor": "false", "core.sshCommand": "ssh", "core.askPass": "",
              "core.pager": "cat", "core.editor": ":", "sequence.editor": ":", "diff.external": "",
              "core.alternateRefsCommand": "", "gpg.program": "gpg", "gpg.openpgp.program": "gpg",
              "gpg.x509.program": "gpgsm", "gpg.ssh.program": "ssh-keygen"}
NO_PROGRAM, OFF = "", "false"
NEUTRAL_VALUES = tuple((re.compile(pattern, re.IGNORECASE | re.DOTALL), value) for pattern, value in (
    (r"core\.fsmonitor", OFF),
    (r"core\.sshcommand", "ssh"),
    (r"core\.(askpass|alternaterefscommand)", NO_PROGRAM),
    (r"core\.pager", "cat"),
    (r"(core|sequence)\.editor", ":"),
    (r"pager\..+", OFF),
    (r"diff\.external", NO_PROGRAM),
    (r"diff\..+\.(textconv|command)", NO_PROGRAM),
    (r"filter\..+\.(clean|smudge|process)", NO_PROGRAM),
    (r"filter\..+\.required", OFF),
    (r"merge\..+\.driver", NO_PROGRAM),
    (r"(diff|merge)tool\..+\.(cmd|path)", NO_PROGRAM),
    (r"credential(\..+)?\.helper", NO_PROGRAM),
    (r"uploadpack\.packobjectshook", NO_PROGRAM),
    (r"hook\..+\.(command|cmd|event)", NO_PROGRAM),
    (r"gpg(\.openpgp)?\.program", "gpg"),
    (r"gpg\.x509\.program", "gpgsm"),
    (r"gpg\.ssh\.program", "ssh-keygen"),
    (r"gpg\.ssh\.defaultkeycommand", NO_PROGRAM),
    (r"(log\.showsignature|merge\.verifysignatures|(commit|tag|push)\.gpgsign)", OFF),
    (r"interactive\.difffilter", NO_PROGRAM),
    (r"submodule\..+\.update", "none"),
    (r"trailer\..+\.(command|cmd)", NO_PROGRAM),
    (r"tar\..+\.command", NO_PROGRAM),
    (r"(sendemail\.sendmailcmd|imap\.tunnel|browser\..+\.cmd)", NO_PROGRAM),
))
UNSWITCHABLE = re.compile(r"remote\..+\.(uploadpack|receivepack|vcs)|core\.gitproxy|gc\.recentobjectshook",
                          re.IGNORECASE | re.DOTALL)
PARTIAL_CLONE = re.compile(r"extensions\.partialclone|remote\..+\.promisor", re.IGNORECASE | re.DOTALL)
NO_LAZY_FETCH = "--no-lazy-fetch"
REFUSED = ("ArtyCode did not run git {subcommand}: this project's git setting {name} names a program that git "
           "would run and that ArtyCode cannot switch off.")
SHOWING_DIFFS = frozenset({"diff", "log", "show", "whatchanged"})
SHOWING_TEXT = frozenset({"blame", "annotate"})
RECURSING = frozenset({"fetch", "pull", "checkout", "switch", "reset"})
NO_SUBMODULES = "--ignore-submodules=all"
ADDED_WORDS = {
    **{name: ("--no-ext-diff", "--no-textconv", NO_SUBMODULES) for name in SHOWING_DIFFS},
    **{name: ("--no-textconv",) for name in SHOWING_TEXT},
    **{name: ("--no-recurse-submodules",) for name in RECURSING},
    "status": (NO_SUBMODULES,),
}


def environment(environ=os.environ) -> dict:
    kept = {name: value for name, value in environ.items()
            if not name.upper().startswith(INHERITED_PREFIX) or name.upper() in KEPT_IDENTITY}
    return {**kept, **QUIET_ENVIRONMENT}


def neutral_value(name: str) -> str | None:
    return next((value for pattern, value in NEUTRAL_VALUES if pattern.fullmatch(name)), None)


def neutral_settings(names) -> dict:
    found = {name: neutral_value(name) for name in names}
    return {**{name: value for name, value in found.items() if value is not None}, **ALWAYS_SET}


def settings_environment(settings: dict) -> dict:
    pairs = list(settings.items())
    named = {f"GIT_CONFIG_KEY_{index}": name for index, (name, _) in enumerate(pairs)}
    valued = {f"GIT_CONFIG_VALUE_{index}": value for index, (_, value) in enumerate(pairs)}
    return {"GIT_CONFIG_COUNT": str(len(pairs)), **named, **valued}


def without_programs(words) -> list[str]:
    if not words:
        return []
    subcommand, rest = words[0], list(words[1:])
    return [subcommand, *ADDED_WORDS.get(subcommand, ()), *rest]


def setting_names(listed: str) -> list[str]:
    return [name for name in listed.split("\0") if name]


def unswitchable_setting(names) -> str:
    return next((name for name in names if UNSWITCHABLE.fullmatch(name)), "")


def is_partial_clone(names) -> bool:
    return any(PARTIAL_CLONE.fullmatch(name) for name in names)


def run(start: list[str], words, run=subprocess.run, environ=os.environ, **options) -> subprocess.CompletedProcess:
    quiet = environment(environ)
    listed = run([*start, *SETTING_NAMES], cwd=options.get("cwd"), env=quiet, capture_output=True, text=True,
                 errors="surrogateescape", timeout=LIST_SECONDS, stdin=subprocess.DEVNULL)
    if listed.returncode != 0:
        return listed
    names = setting_names(listed.stdout or "")
    blocked = unswitchable_setting(names)
    if blocked:
        subcommand = words[0] if words else ""
        return subprocess.CompletedProcess([*start, *words], 1, "", REFUSED.format(subcommand=subcommand, name=blocked))
    lazy = [NO_LAZY_FETCH] if is_partial_clone(names) else []
    overrides = settings_environment(neutral_settings(names))
    if "input" not in options:
        options.setdefault("stdin", subprocess.DEVNULL)
    return run([*start, *lazy, *without_programs(words)], env={**quiet, **overrides}, **options)
