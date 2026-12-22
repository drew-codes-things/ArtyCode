import os
import re
import shlex
import subprocess
import sys

from arty_cli import link_safety

LIST_SECONDS = 10
SETTING_LISTING = ("config", "--list", "--show-origin", "--show-scope", "--includes", "--null")
PLACE_LISTING = ("rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel")
FILE_ORIGIN = "file:"
UTF8_ON_WINDOWS = {"encoding": "utf-8"} if sys.platform == "win32" else {}
PLANTED_SCOPE = "planted"
OWN_HOME_CONFIG = ".gitconfig"
PSEUDO_FOLDERS = ("/proc", "/dev")
INHERITED_PREFIX = "GIT_"
KEPT_FROM_USER = frozenset({"GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME",
                            "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE", "GIT_SSH_COMMAND", "GIT_SSH",
                            "GIT_SSH_VARIANT", "GIT_SSL_CAINFO", "GIT_SSL_CAPATH", "GIT_SSL_NO_VERIFY",
                            "GIT_PROXY_COMMAND", "GIT_PROXY_SSL_CERT", "GIT_PROXY_SSL_KEY",
                            "GIT_PROXY_SSL_CERT_PASSWORD_PROTECTED", "GIT_PROXY_SSL_CAINFO", "GIT_CONFIG_GLOBAL",
                            "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM"})
QUIET_ENVIRONMENT = {"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "GIT_EDITOR": ":", "GIT_SEQUENCE_EDITOR": ":",
                     "GIT_NO_LAZY_FETCH": "1"}
TRUSTED_SCOPES = frozenset({"system", "global"})
CHANGE_FOLDER = "-C"
IMPLIED_VALUE = "true"
NO_PROGRAM, OFF = "", "false"
ALWAYS_SET = {"core.hooksPath": os.devnull, "gc.auto": "0", "maintenance.auto": OFF, "submodule.recurse": OFF,
              "protocol.ext.allow": "never"}
FIXED_PROGRAMS = {"core.fsmonitor": OFF, "core.sshcommand": "ssh", "core.askpass": NO_PROGRAM, "core.pager": "cat",
                  "core.editor": ":", "sequence.editor": ":", "diff.external": NO_PROGRAM,
                  "core.alternaterefscommand": NO_PROGRAM, "gpg.program": "gpg", "gpg.openpgp.program": "gpg",
                  "gpg.x509.program": "gpgsm", "gpg.ssh.program": "ssh-keygen"}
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
    (r"imap\.tunnel", NO_PROGRAM),
    (r"sendemail\.(.+\.)?(sendmailcmd|tocmd|cccmd|headercmd)", NO_PROGRAM),
    (r"(browser|man)\..+\.(cmd|path)|guitool\..+\.cmd", NO_PROGRAM),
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
LOOKING_AT_WORK_TREES = frozenset({"status", "diff-index", "diff-files"})
NO_SUBMODULES = "--ignore-submodules=all"
ADDED_WORDS = {
    **{name: ("--no-ext-diff", "--no-textconv", NO_SUBMODULES) for name in SHOWING_DIFFS},
    **{name: ("--no-textconv",) for name in SHOWING_TEXT},
    **{name: ("--no-recurse-submodules",) for name in RECURSING},
    **{name: (NO_SUBMODULES,) for name in LOOKING_AT_WORK_TREES},
}
NO_VALUE_GLOBAL_OPTIONS = frozenset({"-p", "--paginate", "-P", "--no-pager", "--bare", "--no-replace-objects",
                                     "--no-lazy-fetch", "--no-optional-locks", "--no-advice", "--literal-pathspecs",
                                     "--no-literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs",
                                     "--icase-pathspecs"})
VALUED_GLOBAL_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env",
                                   "--attr-source", "--shallow-file"})
LONG_OPTION = "--"
OVERRIDING_OPTIONS = frozenset({"-c", "--config-env", "--exec-path"})
PLACE_CHANGING_OPTIONS = frozenset({"-C", "--git-dir", "--bare"})
HELP_OPTIONS = frozenset({"-h", "--help"})
OPTION_REFUSED = "ArtyCode did not run git: {reason}"
OVERRIDING_REASON = "{option} before the subcommand would undo the settings ArtyCode switches off."
PLACE_CHANGING_REASON = ("{option} belongs with the git program ArtyCode starts, not in the words, so the settings it "
                         "reads are the ones git uses.")
HELP_REASON = "{option} asks git for help instead of running a subcommand."
UNKNOWN_REASON = "{option} is not a git option ArtyCode knows, so it can't tell where the subcommand starts."


def environment(environ=os.environ) -> dict:
    kept = {name: value for name, value in environ.items()
            if not name.upper().startswith(INHERITED_PREFIX) or name.upper() in KEPT_FROM_USER}
    return {**kept, **QUIET_ENVIRONMENT}


def canonical(name: str) -> str:
    section, _, rest = name.partition(".")
    middle, _, variable = rest.rpartition(".")
    return ".".join(part for part in (section.lower(), middle, variable.lower()) if part) if variable else name.lower()


def neutral_value(name: str) -> str | None:
    return next((value for pattern, value in NEUTRAL_VALUES if pattern.fullmatch(name)), None)


def setting_entries(listed: str, is_planted=lambda origin: False) -> list[tuple[str, str, str]]:
    fields = listed.split("\0")
    records = [(scope, origin, *record.partition("\n"))
               for scope, origin, record in zip(fields[0::3], fields[1::3], fields[2::3])]
    tainted = {scope for scope, origin, *_ in records if scope in TRUSTED_SCOPES and is_planted(origin)}
    return [(PLANTED_SCOPE if scope in tainted else scope, canonical(name), value if has_value else IMPLIED_VALUE)
            for scope, _, name, has_value, value in records if name]


def comparable(path: str) -> str:
    return os.path.normcase(link_safety.without_long_lead(path) if os.name == "nt" else path)


def is_under(path: str, folder: str) -> bool:
    found, place = comparable(path), comparable(folder)
    try:
        return os.path.commonpath([found, place]) == os.path.commonpath([place])
    except ValueError:
        return False


def is_inside(path: str, folder: str) -> bool:
    return is_under(os.path.realpath(path), os.path.realpath(folder))


def is_pseudo_file(named: str) -> bool:
    written = os.path.normpath(named)
    return os.path.isabs(written) and any(is_under(written, folder) for folder in PSEUDO_FOLDERS)


def own_home_config(environ) -> str:
    home = environ.get("HOME")
    return os.path.realpath(os.path.join(home, OWN_HOME_CONFIG)) if home else ""


def origin_is_planted(origin: str, places: list[str], environ) -> bool:
    if not origin.startswith(FILE_ORIGIN):
        return False
    named = origin[len(FILE_ORIGIN):]
    if is_pseudo_file(named):
        return True
    found = {os.path.realpath(os.path.join(place, named)) for place in places}
    if own_home_config(environ) in found:
        return False
    return any(is_inside(path, place) for path in found for place in places)


def project_places(start: list[str], run, environ, options: dict) -> list[str] | None:
    found = run([*start, *PLACE_LISTING], cwd=options.get("cwd"), env=environ, capture_output=True, text=True,
                errors="surrogateescape", timeout=LIST_SECONDS, stdin=subprocess.DEVNULL, **UTF8_ON_WINDOWS)
    printed = [line for line in (found.stdout or "").splitlines() if line]
    found_nothing = found.returncode != 0 and not printed
    if found_nothing or not all(os.path.isabs(line) for line in printed):
        return None
    return [working_folder(start, options), *printed]


def planted_test(places: list[str] | None, environ):
    if places is None:
        return lambda origin: True
    return lambda origin: origin_is_planted(origin, places, environ)


def working_folder(start: list[str], options: dict) -> str:
    base = options.get("cwd") or os.getcwd()
    if CHANGE_FOLDER in start[:-1]:
        return os.path.join(base, start[start.index(CHANGE_FOLDER) + 1])
    return str(base)


def harmless_programs(environ) -> dict:
    own_ssh = environ.get("GIT_SSH")
    return {**FIXED_PROGRAMS, "core.sshcommand": shlex.quote(own_ssh)} if own_ssh else dict(FIXED_PROGRAMS)


def overrides(entries, environ=os.environ) -> list[tuple[str, str]]:
    trusted, harmless = {}, {}
    for scope, name, value in entries:
        if scope in TRUSTED_SCOPES:
            trusted.setdefault(name, []).append(value)
        elif neutral_value(name) is not None:
            harmless[name] = neutral_value(name)
    harmless.update(harmless_programs(environ))
    pairs = [(name, value) for name, neutral in harmless.items() for value in (neutral, *trusted.get(name, ()))]
    return pairs + list(ALWAYS_SET.items())


def settings_environment(pairs) -> dict:
    pairs = list(pairs)
    named = {f"GIT_CONFIG_KEY_{index}": name for index, (name, _) in enumerate(pairs)}
    valued = {f"GIT_CONFIG_VALUE_{index}": value for index, (_, value) in enumerate(pairs)}
    return {"GIT_CONFIG_COUNT": str(len(pairs)), **named, **valued}


def option_name(word: str) -> str:
    return word.partition("=")[0] if word.startswith(LONG_OPTION) else word


def option_width(word: str) -> int | None:
    if word in NO_VALUE_GLOBAL_OPTIONS:
        return 1
    if word in VALUED_GLOBAL_OPTIONS:
        return 2
    if option_name(word) in VALUED_GLOBAL_OPTIONS and word.startswith(LONG_OPTION):
        return 1
    return None


def leading_options(words: list[str]) -> tuple[list[str], int | None]:
    seen, index = [], 0
    while index < len(words) and words[index].startswith("-"):
        width = option_width(words[index])
        seen.append(words[index])
        if width is None:
            return seen, None
        index += width
    return seen, index if index < len(words) else None


def subcommand_place(words: list[str]) -> int | None:
    return leading_options(words)[1]


def option_reason(word: str) -> str:
    option = option_name(word)
    if option in OVERRIDING_OPTIONS:
        return OVERRIDING_REASON.format(option=option)
    if option in PLACE_CHANGING_OPTIONS:
        return PLACE_CHANGING_REASON.format(option=option)
    if option in HELP_OPTIONS:
        return HELP_REASON.format(option=option)
    return UNKNOWN_REASON.format(option=option) if option_width(word) is None else ""


def refused_option(words) -> str:
    reasons = (option_reason(word) for word in leading_options(list(words))[0])
    reason = next((found for found in reasons if found), "")
    return OPTION_REFUSED.format(reason=reason) if reason else ""


def subcommand_of(words) -> str:
    place = subcommand_place(list(words))
    return words[place] if place is not None else ""


def without_programs(words) -> list[str]:
    words = list(words)
    place = subcommand_place(words)
    if place is None:
        return words
    return [*words[:place + 1], *ADDED_WORDS.get(words[place], ()), *words[place + 1:]]


def unswitchable_setting(entries) -> str:
    return next((name for scope, name, _ in entries if scope not in TRUSTED_SCOPES and UNSWITCHABLE.fullmatch(name)),
                "")


def is_partial_clone(entries) -> bool:
    return any(PARTIAL_CLONE.fullmatch(name) for _, name, _ in entries)


def run(start: list[str], words, run=subprocess.run, environ=os.environ, **options) -> subprocess.CompletedProcess:
    refusal = refused_option(words)
    if refusal:
        return subprocess.CompletedProcess([*start, *words], 1, "", refusal)
    quiet = environment(environ)
    listed = run([*start, *SETTING_LISTING], cwd=options.get("cwd"), env=quiet, capture_output=True, text=True,
                 errors="surrogateescape", timeout=LIST_SECONDS, stdin=subprocess.DEVNULL, **UTF8_ON_WINDOWS)
    if listed.returncode != 0:
        return listed
    places = project_places(start, run, quiet, options)
    entries = setting_entries(listed.stdout or "", planted_test(places, quiet))
    blocked = unswitchable_setting(entries)
    if blocked:
        return subprocess.CompletedProcess([*start, *words], 1, "", REFUSED.format(subcommand=subcommand_of(words),
                                                                                     name=blocked))
    lazy = [NO_LAZY_FETCH] if is_partial_clone(entries) else []
    if "input" not in options:
        options.setdefault("stdin", subprocess.DEVNULL)
    if options.get("text"):
        options = {**UTF8_ON_WINDOWS, **options}
    safe = {**quiet, **settings_environment(overrides(entries, quiet))}
    return run([*start, *lazy, *without_programs(words)], env=safe, **options)
