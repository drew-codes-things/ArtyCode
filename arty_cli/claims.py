import fnmatch
import logging
import ntpath
import posixpath
import re
import threading
from dataclasses import dataclass, field

import dataclasses
from urllib.parse import urlsplit

from arty_cli import finish, receipts, tools

log = logging.getLogger(__name__)

COMMAND_TOOL, JOB_OUTPUT_TOOL = "run_command", "command_output"
COMMAND_TOOLS = (COMMAND_TOOL, JOB_OUTPUT_TOOL)
WEB_SEARCH, WEB_FETCH, PROJECT_SEARCH, READ_FILE = "web_search", "web_fetch", "search", "read_file"
CODE_SEARCH, IMPACT = "search_code", "impact"
FILE, TESTS, ACTION = "file", "tests", "action"
ERROR_LEAD = "Error"
TIMED_OUT_LEAD = tools.STOPPED_LEAD
BACKGROUND_STARTED = re.compile(r"^Job \S+ started in the background")
NOT_RUN_EXIT_CODES = (126, 127)
MAX_ACTIONS = 500
OUTCOME_CHARS = 120
CLAIM_CHARS = 90
TARGET_KEYS = {COMMAND_TOOL: "command", WEB_FETCH: "url", WEB_SEARCH: "query", PROJECT_SEARCH: "pattern",
               CODE_SEARCH: "query", IMPACT: "target"}
WHOLE_SUITE = "the whole suite"
WHOLE_SUITE_SELECTORS = {".", "./...", "...", "test", "tests", "spec", "specs", "test/", "tests/", "spec/", "specs/",
                         "run"}
WHOLE_SUITE_TASKS = {"test", "check"}
SUBCOMMAND_PROGRAMS = finish.TEST_TASK_RUNNERS | {"git", "docker", "podman", "pip", "pip3", "apt", "apt-get", "brew",
                                                 "systemctl", "kubectl", "terraform"}
ZERO_TESTS = re.compile(r"\[no test files\]|\[no tests to run\]|\bRan 0 tests?\b|\brunning 0 tests\b|"
                        r"\bno tests? (?:found|ran|collected|to run|specified)\b|\bnothing to be done\b|\bNO-SOURCE\b|"
                        r"\bTests run: 0,", re.I)
DOCUMENT_SUFFIXES = (".md", ".rst", ".txt")
CODE_FOLDERS = {"tests", "test", "spec", "specs", "src", "lib", "app", "fixtures", "data", "templates", "assets",
                "testdata", "__tests__", "cmd", "pkg"}
DIFFERENT_FLAGS = {"--dry-run", "--dryrun", "--dry_run", "--plan", "--check", "--simulate", "--what-if", "--noop", "--no-act"}
DRY_RUN_SHORT_FLAG_PROGRAMS = {"git", "rsync", "make"}
DRY_RUN_SETTING = re.compile(r"^(?:DRY_?RUN)=", re.I)
MANIFEST_NAMES = {"package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "pyproject.toml", "poetry.lock",
                   "uv.lock", "cargo.toml", "cargo.lock", "go.mod", "go.sum"}
REQUIREMENTS_FILE = re.compile(r"requirements[\w.-]*\.txt$", re.I)
OUTSIDE_THE_WORKSPACE_ERRORS = (tools.ToolError, OSError, ValueError, RuntimeError)
RAN_SOMETHING = re.compile(r"\b[1-9]\d* (?:tests? )?passed\b|\bRan [1-9]\d* tests?\b|^--- PASS|\bTests run: [1-9]|"
                           r"^ok\s+\S+\s+[\d.]+s\b", re.I | re.M)
SELECTION_FLAGS = {"-k", "-m", "-t", "-run", "--run", "-g", "--grep", "--testNamePattern", "--filter"}
VALUE_FLAGS = {"--tb", "-n", "-p", "-c", "--maxfail", "--timeout", "--rootdir", "--cov", "--durations", "-W",
               "--junitxml", "--log-level", "--reporter", "--config", "--workers", "-j", "--parallel"}
SKIPPED_COUNT = re.compile(r"\b(\d+) skipped\b|\bskipped=(\d+)", re.I)
SKIPPED_NAMES = (re.compile(r"^(\S+::\S+) SKIPPED\b"), re.compile(r"^(\w+) \([\w.]+\) \.\.\. skipped\b"),
                 re.compile(r"^\s*--- SKIP: (\S+)"))

URL = re.compile(r"https?://(?:[^\s`'\")<>()]|\([^\s()]*\))+")
BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
EMPHASIS = re.compile(r"\*\*|__")
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bvs\.)\s+")
PARENTHESES = re.compile(r"\([^()]*\)")
CLAUSE_BREAK = re.compile(r";\s+|,?\s+\bbut\b\s+|,?\s+\bhowever\b,?\s+|,?\s+\bwhile\b\s+|,?\s+\balthough\b\s+", re.I)
SECTION_LINE = re.compile(r"^[\s#>*_-]*([A-Za-z][A-Za-z ]{1,30}?)\s*:\s*(.*)$|^\s*#+\s+([A-Za-z][A-Za-z ]{1,30}?)\W*$")
CHANGED_SECTION = re.compile(r"^(?:files?\s+)?chang(?:ed|es)(?:\s+files?)?$", re.I)
REPORT_SECTION = re.compile(r"^(?:outcome|verification|verified|tests?|testing|assumptions|open items|notes?|summary|"
                            r"next steps|status|results?|checks?|(?:files?\s+)?chang(?:ed|es)(?:\s+files?)?)$", re.I)
FILE_REF = re.compile(r"(?<![\w/.:@-])`?((?:~?/|\.{1,2}/)?(?:[\w.-]+/)*[\w-]+(?:\.[\w-]+)*\.[A-Za-z0-9]{1,10})`?(?![\w/-])")
NOT_FILES = {"e.g", "i.e", "a.m", "p.m", "vs", "etc"}
PAST_CHANGE = (r"updated|edited|changed|modified|wrote|written|rewrote|rewritten|created|added|fixed|removed|deleted|"
               r"renamed|refactored|patched|moved|replaced|implemented|saved|applied|tidied|cleaned up|adjusted|tweaked|"
               r"amended|reworked|revised|corrected|improved|extended|inserted|appended")
BASE_CHANGE = r"update|edit|change|modify|write|rewrite|create|add|fix|remove|delete|rename|refactor|patch|replace"
MADE_CHANGES = r"made (?:\w+ )?(?:changes?|edits?) (?:to|in)"
CHANGE_VERB = re.compile(rf"\b(?:{PAST_CHANGE}|{BASE_CHANGE}|{MADE_CHANGES})\b", re.I)
PAST_CHANGE_VERB = re.compile(rf"\b(?:{PAST_CHANGE}|{MADE_CHANGES})\b", re.I)
INFINITIVE = re.compile(r"\bto\s+(?:\w+\s+)?$", re.I)
REPORTED_BASE = re.compile(r"\b(?:able to|managed to|used \S+ to|went ahead and|proceeded to)\s+$", re.I)
GOVERNING_VERBS = (r"says?|said|suggests?|recommends?|asks?|tells?|instructs?|requires?|mentions?|states?|explains?|"
                   r"notes?")
THIRD_PARTY_GOVERNS = re.compile(
    rf"\b(?:{GOVERNING_VERBS})\b(?:(?:\s+(?:you|us|me|him|her|them))?\s+to\s+|\s*:?\s*[\"'\u201c])$|"
    r"\b(?:message|title|subject|summary|entry)\s+(?:is|was|reads|says)\b\s*:?\s*[\"'\u201c]$", re.I)
HISTORY_SUBJECT = re.compile(
    r"^\W*(?:you|someone|somebody|upstream|(?:the\s+)?maintainers|commit\s+\S+|version\s+\S+|in\s+[0-9a-f]{6,}(?:\s+you)?|"
    r"(?:(?:the|your|this)\s+)?(?:git log|log|history|changelog|release notes?)(?:\s+(?:shows?|lists?|says?|reads?))?)"
    r"(?:\s+(?:already|also|previously|last))?\s*:?\s*$", re.I)
PERSON_SUBJECT = re.compile(r"^\W*(?:you|someone|somebody|upstream|(?:the\s+)?maintainers)(?:\s+(?:already|also|previously|last))?\s*$", re.I)
QUOTED_SOURCE = re.compile(r"\b(?:changelog|readme|docs|documentation|issue|ticket|release notes)\b", re.I)
SOURCE_IDENTIFIER = re.compile(r"[0-9a-f]{6,}|\d+(?:\.\d+)+", re.I)
REPORTED_PASSIVE_LEAD = re.compile(rf"\b(?:{GOVERNING_VERBS}|reports?|shows?|lists?|according to [^,]+)\b[\s:,]*(?:that\s+)?$", re.I)
CODE_FENCE = re.compile(r"^\s*(?:```|~~~)")
CREATION_VERBS = {"written", "wrote", "created", "added", "implemented", "saved"}
NOT_AGENT_NAMES = (r"I|Me|Us|Arty|Hand|The|A|An|This|That|Our|My|His|Her|Its|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|January|February|March|April|May|"
                   r"June|July|August|September|October|November|December|Python|Java|JavaScript|TypeScript|Go|Rust|Ruby|"
                   r"Django|Flask|React|Docker|Linux|Windows|Git|GitHub|Node|Postgres|SQL")
NOUNS_AFTER_A_NAME = r"pattern|rules?|approach|method|fix|trick|convention|style|logic|format|guard|spec|way|idea|syntax"
AGENT_AFTER_BY = (rf"(?:(?!(?:{NOT_AGENT_NAMES})\b)[A-Z][a-z]+(?<!ing)\b(?!'s)(?!\s+(?:{NOUNS_AFTER_A_NAME})\b)|"
                  r"(?i:the\s+(?:previous|original|former)\s+(?:author|maintainer|developer|team)s?|the\s+(?:team|maintainers?)|"
                  r"someone|somebody|another\s+(?:person|developer|agent)|upstream|a\s+colleague)(?![\w'-])(?!'s)|"
                  r"(?i:(?:(?:the|a)\s+(?:generator|bot|pipeline)|(?:the\s+)?CI|dependabot|renovate|github-actions)"
                  r"(?![\w'-])(?!\s+\w)))")
BY_SOMEONE = re.compile(rf"\s+by\s+{AGENT_AFTER_BY}")
PASSIVE_BY_SOMEONE = re.compile(rf"^\s*(?:(?:originally|last|first|also|later|previously)\s+)?(?:in\s+[0-9a-f]{{6,}}\s+)?by\s+{AGENT_AFTER_BY}")
INSTRUCTION_CONTEXT = re.compile(r"^\W*(?:once|if|after you|before you|when you|until|unless)\b", re.I)
TEST_INSTRUCTION = re.compile(r"^\W*(?:then\s+|and\s+)?(?:run|rerun|re-run|make sure|ensure|check|verify|confirm|see)\b|"
                              r"\b(?:make sure|ensure|checks? that|verify that|so that|before you|if you|until|unless)\b",
                              re.I)
EXCEPTING = re.compile(r"\b(?:except(?: for)?|apart from|other than|besides|aside from)\b", re.I)
LOOK_VERB = re.compile(r"\b(?:read|reading|looked (?:at|through|in)|checked|inspected|opened|reviewed|searched|viewed|"
                       r"scanned|compared|ran|run|tested|imported|called|fetched|found|kept|left)\b", re.I)
MODAL = re.compile(r"(?:\b(?:will|would|should|could|can|need to|needs to|have to|has to|going to|plan to|want to|still|"
                   r"next)|'ll)\s+"
                   r"(?:\w+\s+)?$", re.I)
PASSIVE_CHANGE = re.compile(rf"^`?\W{{0,3}}(?:was|were|is|are|has been|have been|now)\s+(?:\w+\s+)?"
                            rf"(?P<verb>{PAST_CHANGE})\b(?!\s+in\s+\d{{4}}\b)", re.I)
FAILURE_WORDS = re.compile(r"\b(?:failed|fails|couldn't|could not|cannot|can't|unable|didn't|did not|wasn't|was not|"
                           r"weren't|were not|haven't|have not|hasn't|has not|refused|denied|not (?:yet )?(?:been )?"
                           r"(?:changed|updated|edited|written|created|saved|applied|touched)|unchanged|skipped|"
                           r"tried to|nothing)\b", re.I)
PASS_WORDS = r"(?:pass(?:es|ed|ing)?|green|succeed(?:s|ed)?)"
TEST_SUBJECT = r"(?:tests?|test suite|suite|specs?|test_\w+|Test[A-Z]\w*|\S+::\S+)"
TESTS_PASS = re.compile(rf"\b{TEST_SUBJECT}\b[^.;]{{0,60}}?\b{PASS_WORDS}\b|\b\d+\s+(?:tests?\s+)?passed\b|"
                        rf"\b{PASS_WORDS}\b[^.;]{{0,20}}\btests?\b", re.I)
NO_FAILURES = re.compile(r"\b(?:0|no|zero|none) (?:tests? )?(?:failed|failures?|errors?)\b|\bwithout (?:any )?failures?\b",
                         re.I)
TESTS_NOT_PASSING = re.compile(r"\b(?:[1-9]\d* (?:tests? )?(?:failed|failures?|errors?)|fail(?:s|ed|ing|ures?)?\b(?! "
                               r"(?:before|earlier|previously))|not (?:all )?(?:\w+ )?pass|didn't pass|did not pass|"
                               r"(?:couldn't|could not|didn't|did not|haven't|have not|wasn't|weren't) (?:\w+ )?run|"
                               r"not run|not all|would pass|should pass)", re.I)
PAST_FAILURES = re.compile(r"\b(?:(?:previously|formerly|earlier|originally|initially)\s+fail\w*|"
                           r"(?:the|a|that|those|this|these|each|every|any|one)\s+(?:\w+\s+){0,2}?fail(?:ing|ed)\s+"
                           r"(?:tests?|one|ones|cases?|specs?|assertions?|checks?)|"
                           r"fix(?:ed|es|ing)?\s+(?:the\s+)?(?:\w+\s+)?fail\w*|(?:which|that) (?:had )?failed)", re.I)
NEGATION_BREAK = re.compile(r"[,;:(]|\s[-\u2013]\s|\b(?:and|so|then|because|since)\b", re.I)
AFTER_BREAK_LISTED = (r",|;|\(|\s[-\u2013]\s|\band\b|\b(?:which|where|when|whenever|whose|who|so|that|because|since|as|if|"
                      r"after|before|although|what|to)\b")
AFTER_BREAK = re.compile(AFTER_BREAK_LISTED + "|:", re.I)
AFTER_BREAK_KEEPING_COLON = re.compile(AFTER_BREAK_LISTED, re.I)
LEADING_SUBORDINATE = re.compile(r"\s*(?:when|after|once|since|because|if|as|although|though|before|until|while)\b"
                                 r".*?(?=\b(?:I|we)\b)", re.I)
SUBORDINATE = re.compile(r"\b(?:which|where|when|whenever|whose|who|so that|because|since|if)\b", re.I)
NEGATION_REACH_WORDS = 4
STATUS_BREAKS = {"(", "-", "\u2013", ":"}
STATUS_REACH_WORDS = 3
NEW_SUBJECT = re.compile(r"^\W*(?:it|the|this|that|they|he|she|we|i|tests?|which|nothing|no|none)\b", re.I)
ALL_TESTS = re.compile(r"\b(?:all|every|full|whole|entire|complete)\b", re.I)
OWNS_SKIPS = re.compile(r"\bskip", re.I)
PASSED_COUNT = re.compile(r"\b(\d{1,6})\s+(?:tests?\s+)?passed\b|\ball\s+(\d{1,6})\s+tests?\b", re.I)
NAMED_TEST = re.compile(r"(\S+::\S+|\btest_\w+|\bTest[A-Z]\w*)")
I_DID = r"(?:^\W*|\bI(?:['’]ve| have)?\s+(?:also\s+|first\s+|then\s+)?)"
SEARCH_CLAIM = re.compile(rf"{I_DID}(?:searched|looked up|googled|researched|did an? (?:web |online |quick )?search)\b",
                          re.I)
FETCH_CLAIM = re.compile(rf"{I_DID}(?:fetched|downloaded|visited|browsed|consulted|read|checked|opened|looked at)\b"
                         r"[^.;]{0,40}?(?:https?://|\b(?:web ?page|website|site|url|link|online|docs|documentation|"
                         r"release notes|changelog)\b)", re.I)
RAN_CLAIM = re.compile(rf"{I_DID}(?:ran|executed)\s+`([^`]+)`", re.I)
INSTALL_CLAIM = re.compile(rf"{I_DID}installed\b", re.I)
WEB_ONLY = re.compile(r"\b(?:web|online|internet|google|website|url)\b|https?://", re.I)
INSTALL_SUBCOMMANDS = {"install", "i", "add", "get"}
NO_RUN_FLAGS = {"--dry-run", "--dryrun", "--dry_run", "--plan", "--check", "--simulate", "--what-if", "--noop", "--no-act",
                "--collect-only", "--co", "--no-run", "--listTests", "--list-tests", "--version", "--help", "-h"}
GLOBAL_FLAGS = {"-g", "--global", "--location=global"}
NODE_LOCKFILES = {"npm": "package-lock.json", "yarn": "yarn.lock", "pnpm": "pnpm-lock.yaml", "bun": None}
NODE_SUBCOMMANDS = ("install", "i", "add", "uninstall", "remove", "rm", "un")
REMOVE_SUBCOMMANDS = {"uninstall", "remove", "rm", "un", "tidy"}
INSTALLERS = {"npm", "yarn", "pnpm", "bun", "pip", "poetry", "uv", "cargo", "go", "brew", "apt", "apt-get", "apk", "dnf", "yum",
              "gem", "composer", "conda", "pacman", "choco", "winget", "snap", "pipx", "pre-commit", "bundle", "make", "dotnet"}
MANAGER_FILES = {
    **{(tool, sub): tuple(name for name in ("package.json", lock) if name)
       for tool, lock in NODE_LOCKFILES.items() for sub in NODE_SUBCOMMANDS},
    ("poetry", "add"): ("pyproject.toml", "poetry.lock"), ("poetry", "remove"): ("pyproject.toml", "poetry.lock"),
    ("uv", "add"): ("pyproject.toml", "uv.lock"), ("uv", "remove"): ("pyproject.toml", "uv.lock"),
    ("cargo", "add"): ("Cargo.toml", "Cargo.lock"), ("cargo", "remove"): ("Cargo.toml", "Cargo.lock"),
    ("go", "get"): ("go.mod", "go.sum"), ("go", "tidy"): ("go.mod", "go.sum"),
    ("dotnet", "add"): ("*.csproj",), ("dotnet", "remove"): ("*.csproj",),
}
LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "cargo.lock", "go.sum"}
SEARCHED, FETCHED, INSTALLED = "search", "fetch", "install"
SEARCH_TOOLS, WEB_TOOLS = (WEB_SEARCH, WEB_FETCH, PROJECT_SEARCH, CODE_SEARCH, IMPACT), (WEB_SEARCH, WEB_FETCH)
FETCH_TOOLS = (WEB_FETCH, WEB_SEARCH, READ_FILE, PROJECT_SEARCH, CODE_SEARCH)

NOTE_LEAD = "ArtyCode check: your reply says these happened, but no step that worked backs them:"
NOTE_ASK = ("Correct your report now: say plainly what did not happen or was not checked, and claim only what the "
            "steps show. If the work can still be done, do it first, then report.")
SENT_BACK = "Receipt check: {count} claim{plural} had no step to back {pronoun}; Arty was asked to correct the report"
BACKED_LINE = "Receipt: {claim} <- {receipt}"
UNBACKED_LINE = "No receipt: {claim} ({receipt})"
CHECK_SKIPPED_LINE = "Receipt check skipped for this reply: the check failed (see the log)."
NO_STEP = "no step in this conversation did that"
NO_TEST_RUN = "no test run in this conversation"


@dataclass(frozen=True)
class TestScope:
    run: finish.TestRun
    scope: str
    whole_suite: bool
    skipped: int
    skipped_names: tuple
    ran_nothing: bool = False

    def counts(self) -> str:
        counted = f"{self.run.failures or 0} failed, {self.run.passed or 0} passed"
        if self.run.failures is None and self.run.passed is None:
            counted = self.run.summary or "no counts shown"
        return counted + (f", {self.skipped} skipped" if self.skipped else "")


@dataclass(frozen=True)
class Action:
    step: int
    tool: str
    target: str
    succeeded: bool
    outcome: str
    exit_code: int | None = None
    tests: TestScope | None = None
    links: tuple = ()
    root: str = ""

    def changes_files(self) -> bool:
        return self.tool in tools.CHANGING_TOOLS

    def changes_code(self) -> bool:
        return self.changes_files() and not is_a_document(self.target)

    def ran_to_the_end(self) -> bool:
        return self.exit_code is not None and self.exit_code not in NOT_RUN_EXIT_CODES

    def receipt(self) -> str:
        return receipts.scrubbed(self.receipt_text())

    def receipt_text(self) -> str:
        if self.tests is not None:
            return (f"`{self.target}` exit code {self.exit_code}, scope: {self.tests.scope}, {self.tests.counts()}, "
                    f"step {self.step}")
        state = "worked" if self.succeeded else "failed"
        code = f", exit code {self.exit_code}" if self.exit_code is not None else ""
        return f"{self.tool} {self.target}{code} {state}, step {self.step}: {self.outcome}"


@dataclass(frozen=True)
class Claim:
    kind: str
    text: str
    target: str = ""
    families: tuple = ()
    all_tests: bool = False
    owns_skips: bool = False
    count: int | None = None
    named_tests: tuple = ()
    url: str = ""
    partial: bool = False
    excepted: str = ""


@dataclass(frozen=True)
class Checked:
    claim: Claim
    backed: bool
    receipt: str


@dataclass
class ClaimCheck:
    enabled: bool = True
    actions: list = field(default_factory=list)
    asked_to_correct: bool = False
    steps: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def start_request(self) -> None:
        with self.lock:
            self.asked_to_correct = False

    def add(self, tool: str, target: str, result: str, ran: bool = True, root: str = "") -> Action:
        with self.lock:
            self.steps += 1
            action = dataclasses.replace(action_of(self.steps, tool, target, result, ran), root=root)
            self.actions = with_earlier_changes_kept(self.actions + [action])
            return action

    def forget(self) -> None:
        with self.lock:
            self.actions = []

    def forget_after(self, steps: int) -> None:
        with self.lock:
            self.actions = [action for action in self.actions if action.step <= steps]

    def recorded(self) -> list[Action]:
        with self.lock:
            return list(self.actions)


def is_a_document(target: str) -> bool:
    path = target.lower().replace("\\", "/")
    name = path.rsplit("/", 1)[-1]
    inside_code = bool(set(path.split("/")[:-1]) & CODE_FOLDERS)
    return name.endswith(DOCUMENT_SUFFIXES) and not REQUIREMENTS_FILE.match(name) and not inside_code


def with_earlier_changes_kept(actions: list) -> list:
    if len(actions) <= MAX_ACTIONS:
        return actions
    older, recent = actions[:-MAX_ACTIONS], actions[-MAX_ACTIONS:]
    changes = {action.target: action for action in older if action.changes_files() and action.succeeded}
    return list(changes.values())[-MAX_ACTIONS:] + recent


def final_exit_code(tool: str, result: str) -> tuple[int | None, int]:
    result = str(result or "")
    if tool not in COMMAND_TOOLS or result.startswith(TIMED_OUT_LEAD):
        return None, 0
    ended = finish.EXIT_CODE_AT_THE_END.search(result)
    return (int(ended.group(1)), ended.end()) if ended else (None, 0)


def first_line(result: str) -> str:
    line = next((line.strip() for line in str(result).splitlines() if line.strip()), "")
    return line if len(line) <= OUTCOME_CHARS else line[:OUTCOME_CHARS - 3] + "..."


def did_succeed(tool: str, result: str, ran: bool, exit_code: int | None) -> bool:
    if not ran or str(result).startswith(ERROR_LEAD):
        return False
    if tool in COMMAND_TOOLS and exit_code is not None:
        return exit_code == 0
    if tool in COMMAND_TOOLS:
        return tool == COMMAND_TOOL and bool(BACKGROUND_STARTED.match(str(result)))
    return True


def action_of(step: int, tool: str, target: str, result: str, ran: bool) -> Action:
    exit_code, end = final_exit_code(tool, result)
    scope = test_scope(target, result[:end]) if exit_code is not None and ran else None
    outcome = scope.run.summary if scope is not None and scope.run.failed else first_line(result)
    succeeded = did_succeed(tool, result, ran, exit_code)
    links = tuple(found.group(0).rstrip(".,;:") for found in URL.finditer(str(result))) if tool == WEB_SEARCH and succeeded else ()
    return Action(step, tool, target, succeeded, outcome, exit_code, scope, links=links)


def names_in(lines: list[str], patterns: tuple) -> tuple:
    names = []
    for line in lines:
        found = next((match for pattern in patterns for match in [pattern.match(line)] if match), None)
        if found and found.group(1) not in names:
            names.append(found.group(1))
    return tuple(names)


def skipped_count(lines: list[str]) -> int:
    for line in reversed(lines):
        found = SKIPPED_COUNT.search(line)
        if found:
            return int(found.group(1) or found.group(2))
    return 0


def test_words(command: str) -> list[str]:
    for pieces in finish.command_pieces(command):
        words = finish.without_launchers(pieces)
        script = finish.shell_script_of(words)
        found = test_words(script) if script else words if words and finish.runs_tests(words) else []
        if found:
            return found
    return []


def after_program(words: list[str]) -> list[str]:
    program, rest = finish.bare_program(words[0]), words[1:]
    if finish.PYTHON_PROGRAM.match(program):
        for index, word in enumerate(rest):
            if word == "-m":
                return rest[index + 2:]
            if word.startswith("-m"):
                return rest[index + 1:]
        return rest
    if program in finish.TEST_TASK_RUNNERS:
        task = finish.task_words(rest)
        if task[:1] and (finish.bare_program(task[0]) in finish.TEST_PROGRAMS or task[0] in WHOLE_SUITE_TASKS):
            return task[1:]
        return task
    if program in finish.SHELLS:
        return finish.without_leading_flags(rest)[1:]
    return rest


def selectors(rest: list[str]) -> list[str]:
    chosen, index = [], 0
    while index < len(rest):
        word = rest[index]
        flag = word.split("=", 1)[0]
        if flag in SELECTION_FLAGS:
            value = word.split("=", 1)[1] if "=" in word else (rest[index + 1] if index + 1 < len(rest) else "")
            chosen.append(f"{flag} {value}".strip())
            index += 1 if "=" in word else 2
            continue
        if flag in VALUE_FLAGS:
            index += 1 if "=" in word else 2
            continue
        is_selector = not (word.startswith("-") or word.isdigit() or "<" in word or ">" in word)
        if is_selector and word not in WHOLE_SUITE_SELECTORS:
            chosen.append(word)
        index += 1
    return chosen


def ran_no_tests(output: str) -> bool:
    return bool(ZERO_TESTS.search(output)) and not RAN_SOMETHING.search(output)


def test_scope(command: str, output: str) -> TestScope | None:
    run = finish.test_run_of(command, output)
    if run is None:
        return None
    words = test_words(command)
    chosen = selectors(after_program(words)) if words else []
    lines = [line for line in output.splitlines() if line.strip()]
    return TestScope(run, ", ".join(chosen) or WHOLE_SUITE, not chosen, skipped_count(lines),
                     names_in(lines, SKIPPED_NAMES), ran_no_tests(output))


def target_of(workspace, tool: str, arguments: dict) -> str:
    if tool == JOB_OUTPUT_TOOL:
        job = workspace.jobs.get(str(arguments.get("job")))
        return job.command if job is not None else str(arguments.get("job") or "")
    if tool in TARGET_KEYS:
        return str(arguments.get(TARGET_KEYS[tool]) or "")
    path = str(arguments.get("path") or "")
    if not path:
        return ""
    try:
        return workspace.shown(workspace.resolve(path))
    except (tools.ToolError, OSError, ValueError):
        return path


def check_of(workspace) -> ClaimCheck | None:
    found = getattr(workspace, "claim_check", None)
    return found if isinstance(found, ClaimCheck) else None


def record(workspace, tool: str, arguments: dict, result: str, ran: bool = True) -> None:
    found = check_of(workspace)
    if found is None:
        return
    found.add(tool, target_of(workspace, tool, arguments), str(result), ran, str(getattr(workspace, "root", "")))


def forget(workspace) -> None:
    found = check_of(workspace)
    if found is not None:
        found.forget()


def steps_so_far(workspace) -> int:
    found = check_of(workspace)
    return found.steps if found is not None else 0


def forget_after(workspace, steps: int) -> None:
    found = check_of(workspace)
    if found is not None:
        found.forget_after(steps)


def start_request(workspace) -> None:
    found = check_of(workspace)
    if found is not None:
        found.start_request()


def without_urls(text: str) -> str:
    return URL.sub(lambda found: " " * len(found.group(0)), text)


def is_file_name(found: str) -> bool:
    stem = found.rsplit(".", 1)[0].split("/")[-1]
    return found.lower() not in NOT_FILES and bool(re.search(r"[A-Za-z_]", stem))


def file_refs(clause: str) -> list[re.Match]:
    return [found for found in FILE_REF.finditer(without_urls(clause)) if is_file_name(found.group(1))]


def is_reported_verb(clause: str, found: re.Match, in_changed_section: bool) -> bool:
    said_before = clause[:found.start()]
    if MODAL.search(said_before) or THIRD_PARTY_GOVERNS.search(said_before):
        return False
    after_able = bool(REPORTED_BASE.search(said_before))
    if PAST_CHANGE_VERB.fullmatch(found.group(0)):
        return after_able or not INFINITIVE.search(said_before)
    return after_able or (in_changed_section and not INFINITIVE.search(said_before))


def nearest_change_verb(clause: str, position: int, in_changed_section: bool) -> re.Match | None:
    before = clause[:position]
    changes = [found for found in CHANGE_VERB.finditer(before) if is_reported_verb(clause, found, in_changed_section)]
    looks = list(LOOK_VERB.finditer(before))
    last_change = changes[-1] if changes else None
    if last_change is None:
        return None
    if looks and looks[-1].start() > last_change.start():
        return None
    return last_change


def last_verb_start(clause: str, position: int) -> int:
    verbs = list(CHANGE_VERB.finditer(clause[:position]))
    return verbs[-1].start() if verbs else position


def main_clause_before(text: str) -> str:
    leading = LEADING_SUBORDINATE.match(text)
    return text[leading.end():] if leading else text


def failure_straight_after_the_break(after: str, breaks: re.Pattern) -> bool:
    found = breaks.search(after)
    if found is None or found.group(0).strip() not in STATUS_BREAKS:
        return False
    first_words = " ".join(after[found.end():].split()[:STATUS_REACH_WORDS])
    return bool(FAILURE_WORDS.search(first_words)) and not NEW_SUBJECT.match(first_words)


def is_negated(clause: str, start: int, end: int, looks_after: bool = True, colon_breaks: bool = True) -> bool:
    before = NEGATION_BREAK.split(main_clause_before(clause[:start]))[-1].split()[-NEGATION_REACH_WORDS:]
    breaks = AFTER_BREAK if colon_breaks else AFTER_BREAK_KEEPING_COLON
    after = breaks.split(clause[end:], 1)[0].split()[:NEGATION_REACH_WORDS] if looks_after else []
    return bool(FAILURE_WORDS.search(" ".join(before + after))) or (
        looks_after and failure_straight_after_the_break(clause[end:], breaks))


def is_passive_change(after: str) -> bool:
    found = PASSIVE_CHANGE.match(after)
    if found is None:
        return False
    rest = after[found.end():]
    for_a_purpose = found.group("verb").lower() in CREATION_VERBS and re.match(r"\s+to\b", rest)
    return not for_a_purpose and not PASSIVE_BY_SOMEONE.match(rest)


def is_history_from_a_source(clause: str, verb: re.Match, known_text: str) -> bool:
    before = clause[:verb.start()]
    if PERSON_SUBJECT.match(before):
        return True
    if not HISTORY_SUBJECT.match(before):
        return False
    identifiers = SOURCE_IDENTIFIER.findall(clause)
    if identifiers:
        return all(identifier.lower() in known_text for identifier in identifiers)
    return squashed(clause[verb.start():]).rstrip(".") in known_text


def file_claims(clause: str, in_changed_section: bool, known_text: str = "") -> list[Claim]:
    found = []
    if INSTRUCTION_CONTEXT.match(clause):
        return found
    for ref in file_refs(clause):
        verb = nearest_change_verb(clause, ref.start(), in_changed_section)
        passive = is_passive_change(clause[ref.end():])
        listed = in_changed_section and not LOOK_VERB.search(clause[:ref.start()])
        if verb is None and not passive and not listed:
            continue
        if verb is None and passive and not listed and REPORTED_PASSIVE_LEAD.search(clause[:ref.start()]):
            continue
        if verb is not None and is_history_from_a_source(clause, verb, known_text):
            continue
        if verb is not None and BY_SOMEONE.match(clause[ref.end():]):
            continue
        starts = last_verb_start(clause, ref.start()) if verb is not None else ref.start()
        inside_subordinate = verb is not None and bool(SUBORDINATE.search(clause[verb.end():ref.start()]))
        if is_negated(clause, starts, ref.end(), not inside_subordinate, verb is not None):
            continue
        found.append(Claim(FILE, clause.strip(), normalised_path(ref.group(1))))
    return found


def normalised_path(path: str) -> str:
    cleaned = path.replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def is_an_aside_about_not_passing(aside: str) -> bool:
    return bool(OWNS_SKIPS.search(aside) or TESTS_NOT_PASSING.search(NO_FAILURES.sub(" ", aside)))


def tests_claim(clause: str, sentence: str) -> list[Claim]:
    if not TESTS_PASS.search(clause) or TEST_INSTRUCTION.search(clause):
        return []
    excepted = EXCEPTING.search(clause)
    stated = clause[:excepted.start()] if excepted else clause
    if TESTS_NOT_PASSING.search(NO_FAILURES.sub(" ", PAST_FAILURES.sub(" ", PARENTHESES.sub(" ", stated)))):
        return []
    counted = PASSED_COUNT.search(stated)
    count = int(counted.group(1) or counted.group(2)) if counted else None
    said_to_pass = PARENTHESES.sub(lambda found: " " if is_an_aside_about_not_passing(found.group(0)) else found.group(0),
                                   stated)
    named = tuple(dict.fromkeys(name.strip("`'\"").rstrip(".,:;)`'\"") for name in NAMED_TEST.findall(said_to_pass)))
    return [Claim(TESTS, clause.strip(), all_tests=bool(ALL_TESTS.search(stated)) and not excepted,
                  owns_skips=bool(OWNS_SKIPS.search(sentence)), count=count, named_tests=named,
                  partial=bool(excepted), excepted=clause[excepted.end():] if excepted else "")]


def is_claimed(clause: str, found: re.Match | None) -> bool:
    return found is not None and not is_negated(clause, found.start(), found.end())


JOINING_WORDS = re.compile(r"^[\s,;]*(?:(?:and(?:\s+then)?|then|or|&|plus|as well as)\s+)?$", re.I)


def objects_of_the_verb(clause: str) -> list[str]:
    urls, previous_end = [], None
    for found in URL.finditer(clause):
        gap = clause[previous_end:found.start()] if previous_end is not None else ""
        if previous_end is not None and not JOINING_WORDS.match(gap):
            break
        urls.append(found.group(0).rstrip(".,;:"))
        previous_end = found.end()
    return urls


def action_claims(clause: str) -> list[Claim]:
    found = []
    shown_urls = objects_of_the_verb(clause) or [""]
    search, fetch = SEARCH_CLAIM.search(clause), FETCH_CLAIM.search(clause)
    if is_claimed(clause, search):
        found += [Claim(ACTION, clause.strip(), SEARCHED, WEB_TOOLS if WEB_ONLY.search(clause) else SEARCH_TOOLS,
                        url=shown_url) for shown_url in shown_urls]
    elif is_claimed(clause, fetch):
        found += [Claim(ACTION, clause.strip(), FETCHED, WEB_TOOLS if WEB_ONLY.search(clause) else FETCH_TOOLS,
                        url=shown_url) for shown_url in shown_urls]
    ran, installed = RAN_CLAIM.search(clause), INSTALL_CLAIM.search(clause)
    if ran:
        if is_claimed(clause, ran):
            found.append(Claim(ACTION, clause.strip(), " ".join(ran.group(1).split()), COMMAND_TOOLS))
    elif is_claimed(clause, installed):
        found.append(Claim(ACTION, clause.strip(), INSTALLED, COMMAND_TOOLS))
    return found


def clauses_of(line: str) -> list[tuple[str, str]]:
    plain = EMPHASIS.sub("", BULLET.sub("", line)).strip()
    return [(clause, sentence) for sentence in SENTENCE_END.split(plain) for clause in CLAUSE_BREAK.split(sentence)
            if clause.strip()]


def section_of(line: str) -> tuple[str | None, str]:
    found = SECTION_LINE.match(EMPHASIS.sub("", line))
    if found is None:
        return None, line
    label = (found.group(1) or found.group(3) or "").strip()
    if not REPORT_SECTION.match(label):
        return None, line
    return label, found.group(2) or ""


def quoted_blocks_skipped(lines: list[str], known_text: str, read_targets: str = "") -> list[str]:
    kept, index = [], 0
    while index < len(lines):
        if not lines[index].lstrip().startswith(">"):
            kept.append(lines[index])
            index += 1
            continue
        end = index
        while end < len(lines) and lines[end].lstrip().startswith(">"):
            end += 1
        block = [line.lstrip().removeprefix(">").strip() for line in lines[index:end]]
        lead = next((line for line in reversed(kept) if line.strip()), "")
        sources = QUOTED_SOURCE.findall(lead.lower()) if lead.rstrip().endswith(":") else []
        if not is_repeated_text(block, known_text) and not any(source in read_targets for source in sources):
            kept += lines[index:end]
        index = end
    return kept


def squashed(text: str) -> str:
    return " ".join(text.lower().split())


def is_repeated_text(block: list[str], known_text: str) -> bool:
    wanted = [squashed(line) for line in block if line.strip()]
    return bool(wanted) and all(line in known_text for line in wanted)


def prose_lines(reply: str, known_text: str = "", read_targets: str = "") -> list[str]:
    lines, kept, index = (reply or "").splitlines(), [], 0
    while index < len(lines):
        if not CODE_FENCE.match(lines[index]):
            kept.append(lines[index])
            index += 1
            continue
        closing = next((number for number in range(index + 1, len(lines)) if CODE_FENCE.match(lines[number])), index)
        index = closing + 1
    return quoted_blocks_skipped(kept, squashed(known_text), read_targets.lower())


def claims_in(reply: str, known_text: str = "", read_targets: str = "") -> list[Claim]:
    found, in_changed, known = [], False, squashed(known_text)
    for line in prose_lines(reply, known_text, read_targets):
        label, line = section_of(line)
        if label is not None:
            in_changed = bool(CHANGED_SECTION.match(label))
        for clause, sentence in clauses_of(line):
            found += file_claims(clause, in_changed, known) + tests_claim(clause, sentence) + action_claims(clause)
    return list(dict.fromkeys(found))


def paths_match(first: str, second: str) -> bool:
    if first.startswith("/") or second.startswith("/"):
        return first == second
    return first == second or first.endswith("/" + second) or second.endswith("/" + first)


def is_command_start(claimed: list[str], words: list[str]) -> bool:
    if not claimed or words[:len(claimed)] != claimed:
        return False
    extra = words[len(claimed):]
    if DIFFERENT_FLAGS & {word.split("=")[0] for word in extra} - set(claimed):
        return False
    if finish.bare_program(words[0]) in DRY_RUN_SHORT_FLAG_PROGRAMS and "-n" in extra and "-n" not in claimed:
        return False
    if not extra or finish.bare_program(words[0]) not in SUBCOMMAND_PROGRAMS:
        return True
    return len(claimed) > 1 or extra[0].startswith("-")


def is_the_command(claimed: str, command: str) -> bool:
    if finish.PIECE_SEPARATORS.search(claimed):
        return bool(re.search(rf"(?<![\w.-]){re.escape(' '.join(claimed.split()))}(?![\w-])", " ".join(command.split())))
    claimed_words = finish.command_words(claimed)
    wanted = finish.without_launchers(claimed_words)
    return any(is_command_start(wanted, finish.without_launchers(words))
               for words in finish.command_pieces(command) if not sets_a_dry_run_unasked(words, claimed_words))


def sets_a_dry_run(words: list[str]) -> bool:
    return any(DRY_RUN_SETTING.match(word) for word in words)


def sets_a_dry_run_unasked(words: list[str], claimed_words: list[str]) -> bool:
    return sets_a_dry_run(words) and not sets_a_dry_run(claimed_words)


def mentions(command: str, path: str) -> bool:
    name = path.split("/")[-1]
    return bool(re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", command))


READ_ONLY_PROGRAMS = {"cat", "less", "more", "head", "tail", "grep", "egrep", "fgrep", "rg", "ag", "ls", "wc", "diff", "file",
                      "stat", "bat", "find", "tree", "nl", "sort", "cut", "md5sum", "sha1sum", "sha256sum", "strings", "xxd",
                      "od", "realpath", "readlink", "test", "echo", "printf", "which", "type", "du", "df", "jq", "column",
                      "uniq", "tac", "rev", "fold", "view", "sed", "awk", "perl", "git"}
READ_ONLY_GIT = {"show", "diff", "log", "status", "blame", "grep", "ls-files", "cat-file", "rev-parse", "describe", "shortlog"}
REDIRECTIONS = {">", ">>", ">|"}


IN_PLACE_BUNDLE = re.compile(r"^-[A-Za-z0-9]*i")
WRITING_FLAGS = {"find": {"-delete", "-exec", "-execdir", "-ok", "-fprint", "-fprintf"}, "sort": {"-o", "--output"}}
GIT_FLAGS_WITH_A_VALUE = {"-C", "-c", "--git-dir", "--work-tree"}


def git_subcommand(words: list[str]) -> str:
    index = 1
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in GIT_FLAGS_WITH_A_VALUE else 1
    return words[index] if index < len(words) else ""


def only_reads(words: list[str]) -> bool:
    program = finish.bare_program(words[0])
    if program not in READ_ONLY_PROGRAMS or REDIRECTIONS & set(words):
        return False
    if program == "git":
        return git_subcommand(words) in READ_ONLY_GIT
    if WRITING_FLAGS.get(program, set()) & {word.split("=")[0] for word in words[1:]}:
        return False
    if program in ("sed", "perl", "awk"):
        return not any(IN_PLACE_BUNDLE.match(word) or word.startswith("--in-place") for word in words[1:])
    return True


REVERTING_GIT = {"checkout", "restore", "reset", "stash", "clean"}


def reverts(words: list[str]) -> bool:
    return finish.bare_program(words[0]) == "git" and git_subcommand(words) in REVERTING_GIT


def might_write(command: str, path: str) -> bool:
    for words in finish.command_pieces(command):
        stripped = finish.without_launchers(words)
        if stripped and mentions(" ".join(words), path) and not only_reads(stripped) and not reverts(stripped):
            return True
    return False


PRIVILEGE_PROGRAMS = {"sudo", "doas"}
PRIVILEGE_VALUE_FLAGS = {"-u", "-g", "-C", "-h", "-p", "-U", "-r", "-t", "-D", "-T", "-R", "-c", "-a", "--user", "--group", "--chdir", "--host", "--command-timeout", "--chroot",
                         "--prompt", "--other-user", "--role", "--type", "--close-from"}
PRIVILEGE_VALUE_LETTERS = "ugChpUrtDTRca"
FOLDER_FLAGS = {"--prefix", "-w", "--workspace", "--filter", "-F", "-C", "--cwd", "--dir"}
PIP_PROGRAM = re.compile(r"^pip\d*(?:\.\d+)?$")
Step = tuple[str, str, list[str], set[str], str]


def next_word_is_the_value(word: str) -> bool:
    if word in PRIVILEGE_VALUE_FLAGS:
        return True
    if word.startswith("--"):
        return False
    letters = word[1:]
    first_value_letter = next((position for position, letter in enumerate(letters) if letter in PRIVILEGE_VALUE_LETTERS), None)
    return first_value_letter is not None and first_value_letter == len(letters) - 1


def without_privilege(words: list[str]) -> list[str]:
    if not words or finish.bare_program(words[0]) not in PRIVILEGE_PROGRAMS:
        return words
    index = 1
    while index < len(words) and words[index].startswith("-"):
        word = words[index]
        index += 1 + next_word_is_the_value(word)
    return finish.without_launchers(words[index:])


UNKNOWN_FOLDER = None


WINDOWS_DRIVE = re.compile(r"^[a-z]:(?:[\\/]|$)", re.IGNORECASE)
CD_PROGRAMS = {"cd", "chdir", "set-location", "sl", "pushd", "push-location"}
CD_PATH_FLAGS = {"-path", "-literalpath"}
CD_SWITCHES_BEFORE_THE_FOLDER = {"--", "-l", "-passthru"}
CD_TO_THE_PARENT = {"cd..", "chdir.."}
GLUED_CD = re.compile(r"^(?:cd|chdir)[./]", re.IGNORECASE)
PERCENT_VARIABLE = re.compile(r"%[^%\s]+%")
POP_PROGRAMS = {"popd", "pop-location"}
DRIVE_RELATIVE = re.compile(r"^[a-z]:(?![\\/])", re.IGNORECASE)


def looks_like_a_windows_path(path: str) -> bool:
    return bool(WINDOWS_DRIVE.match(path)) or path.startswith(("\\\\", "//"))


def windows_folder_after(cwd: str, value: str, root: str):
    joined = ntpath.normpath(ntpath.join(cwd.replace("/", "\\"), value)).lower()
    base = ntpath.normpath(root).lower().rstrip("\\")
    if looks_like_a_windows_path(joined):
        if not base or not (joined == base or joined.startswith(base + "\\")):
            return UNKNOWN_FOLDER
        joined = ntpath.normpath(joined[len(base):].lstrip("\\") or ".")
    if joined.startswith("\\") or joined == ".." or joined.startswith("..\\"):
        return UNKNOWN_FOLDER
    return "" if joined == "." else joined.replace("\\", "/")


def folder_after(cwd, value: str, root: str):
    if cwd is UNKNOWN_FOLDER or not value or value == "-":
        return UNKNOWN_FOLDER
    value = value.lower()
    if value.startswith("~") or is_a_folder_the_checker_cannot_follow(value):
        return UNKNOWN_FOLDER
    if looks_like_a_windows_path(value) or looks_like_a_windows_path(root):
        return windows_folder_after(cwd, value, root)
    joined = posixpath.normpath(posixpath.join(cwd, value))
    if joined.startswith("/"):
        base = root.lower().rstrip("/")
        if not base or not (joined == base or joined.startswith(base + "/")):
            return UNKNOWN_FOLDER
        joined = posixpath.normpath(joined[len(base):].lstrip("/") or ".")
    joined = posixpath.normpath(joined.lstrip("/")) if joined != "." else "."
    if joined == ".." or joined.startswith("../"):
        return UNKNOWN_FOLDER
    return "" if joined == "." else joined


def folder_named_by_cd(words: list[str]) -> str:
    for word in words[1:]:
        lowered = word.lower()
        if lowered in CD_PATH_FLAGS or lowered in CD_SWITCHES_BEFORE_THE_FOLDER:
            continue
        flag, colon, _ = lowered.partition(":")
        if colon and flag in CD_PATH_FLAGS:
            return word[len(flag) + 1:]
        return "" if word.startswith("-") else word
    return ""


def folder_after_glued_cd(cwd, word: str, root: str):
    return folder_after(cwd, "..", root) if word.lower() in CD_TO_THE_PARENT else UNKNOWN_FOLDER


def is_a_folder_the_checker_cannot_follow(value: str) -> bool:
    return "$" in value or bool(DRIVE_RELATIVE.match(value)) or bool(PERCENT_VARIABLE.search(value))


def folder_and_plain_words(words: list[str], cwd, root: str, program: str):
    folder, plain, flags, index = cwd, [], set(), 1
    while index < len(words):
        word, flag = words[index], words[index].split("=")[0]
        if program == "pnpm" and flag in ("-w", "--workspace-root"):
            folder = ""
            index += 1
            continue
        if flag in FOLDER_FLAGS:
            value = word.split("=", 1)[1] if "=" in word else (words[index + 1] if index + 1 < len(words) else "")
            is_a_package_name = flag in ("--filter", "-F") and not value.startswith(".")
            folder = folder_after("" if is_a_package_name else cwd, value, root) if cwd is not UNKNOWN_FOLDER else UNKNOWN_FOLDER
            index += 1 if "=" in word else 2
            continue
        if word.startswith("-"):
            flags.add(flag if word.startswith("--") else word)
        else:
            plain.append(word)
        index += 1
    return folder, plain, flags


def install_steps(command: str, root: str = "") -> list[Step]:
    steps, cwd = [], ""
    for raw in finish.command_pieces(command):
        words = without_privilege(finish.without_launchers(raw))
        if not words:
            continue
        script = finish.shell_script_of(words)
        if script:
            steps += install_steps(script, root)
            continue
        program = "pip" if PIP_PROGRAM.match(finish.bare_program(words[0])) else finish.bare_program(words[0])
        if GLUED_CD.match(words[0]):
            cwd = folder_after_glued_cd(cwd, words[0], root)
            continue
        if program in POP_PROGRAMS:
            cwd = UNKNOWN_FOLDER
            continue
        if program in CD_PROGRAMS:
            cwd = folder_after(cwd, folder_named_by_cd(words), root)
            continue
        folder, plain, flags = folder_and_plain_words(words, cwd, root, program)
        simulating = program.startswith("apt") and "-s" in flags
        if flags & NO_RUN_FLAGS or simulating or sets_a_dry_run(raw):
            continue
        if plain[:1] and PIP_PROGRAM.match(plain[0]):
            program, plain = "pip", plain[1:]
        if program not in INSTALLERS or not plain:
            continue
        if program == "go" and plain[:2] == ["mod", "tidy"]:
            steps.append((program, "tidy", [], flags, folder))
        elif plain[0] in INSTALL_SUBCOMMANDS | REMOVE_SUBCOMMANDS:
            steps.append((program, plain[0], plain[1:], flags, folder))
    return steps


def is_an_install(command: str) -> bool:
    return any(sub in INSTALL_SUBCOMMANDS for _program, sub, _packages, _flags, _folder in install_steps(command))


def files_written_by(command: str, root: str = "") -> set[tuple]:
    written = set()
    for program, sub, packages, flags, folder in install_steps(command, root):
        files = MANAGER_FILES.get((program, sub))
        if not files or flags & GLOBAL_FLAGS:
            continue
        names = {name.lower() for name in files if packages or name.lower() in LOCKFILES or sub == "tidy"}
        written |= {(folder, name) for name in names}
    return written


def is_written_by(command: str, path: str, root: str = "") -> bool:
    folder, _, name = posixpath.normpath(normalised_path(path).lower()).rpartition("/")
    return any((written_folder is UNKNOWN_FOLDER or written_folder == folder) and fnmatch.fnmatch(name, written_name)
               for written_folder, written_name in files_written_by(command, root))


def is_manifest(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    return name in MANIFEST_NAMES or name.endswith(".csproj") or bool(REQUIREMENTS_FILE.match(name))


def checked_file(claim: Claim, actions: list[Action]) -> Checked:
    changes = [action for action in actions if action.changes_files() and paths_match(action.target, claim.target)]
    targets = dict.fromkeys(action.target for action in changes)
    if targets:
        unbacked = [target for target in targets
                    if not any(action.succeeded for action in changes if action.target == target)]
        if not unbacked:
            return Checked(claim, True, last_of([action for action in changes if action.succeeded]).receipt())
        return Checked(claim, False, last_of([action for action in changes if action.target in unbacked]).receipt())
    commands = [action for action in actions if action.tool in COMMAND_TOOLS and might_write(action.target, claim.target)]
    worked = [action for action in commands if action.succeeded]
    installs = [action for action in actions if is_manifest(claim.target) and action.tool == COMMAND_TOOL
                and action.succeeded and action.ran_to_the_end()
                and is_written_by(action.target, claim.target, action.root)]
    if worked or installs:
        return Checked(claim, True, last_of(worked or installs).receipt())
    return Checked(claim, False, last_of(commands).receipt() if commands else f"{NO_STEP} to {claim.target}")


def last_of(actions: list[Action]) -> Action:
    return actions[-1]


def last_change_step(actions: list[Action]) -> int:
    return max((action.step for action in actions if action.changes_code() and action.succeeded), default=0)


def chosen_run(claim: Claim, actions: list[Action]) -> Action | None:
    runs = [action for action in actions if action.tests is not None]
    if not runs:
        return None
    fresh = [action for action in runs if action.step > last_change_step(actions)]
    pool = fresh or runs
    whole = [action for action in pool if action.tests.whole_suite]
    return last_of(whole if claim.all_tests and whole else pool)


def is_named(name: str, listed: tuple) -> bool:
    return any(entry == name or entry.endswith("::" + name) or entry.split("::")[-1].split("[")[0] == name
               for entry in listed)


FAILURE_REFERENCE = re.compile(r"\b(?:fail\w*|flaky|broken|errors?|one|two|three|four|five|\d{1,6})\b", re.I)
IDENTIFIER = re.compile(r"\w+_\w+|\w+::\w+|\b[A-Z][a-z0-9]+[A-Z]\w*")
COUNT_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
EXCEPTED_COUNT = re.compile(
    r"\b(" + "|".join(COUNT_WORDS) + r")\b|\b(\d{1,6})\s+(?:\w+\s+){0,2}(?:tests?|failures?|failed|cases?|specs?|errors?|ones?)\b", re.I)


def failures_excepted(excepted: str) -> int:
    found = EXCEPTED_COUNT.search(excepted)
    if found is None:
        return 1
    return COUNT_WORDS[found.group(1).lower()] if found.group(1) else int(found.group(2))


def is_mentioned(entry: str, text: str) -> bool:
    parts = [entry.split("::")[-1].split("[")[0], entry.split("::")[0].split("/")[-1]]
    return any(re.search(r"(?<![\w])" + re.escape(part) + r"(?![\w])", text) for part in parts if part)


def covers_the_failures(claim: Claim, run: finish.TestRun) -> bool:
    if not claim.partial or not (run.passed or run.passed is None and run.ran_tests):
        return False
    if run.failed_names and IDENTIFIER.search(claim.excepted):
        return all(is_mentioned(name, claim.excepted) for name in run.failed_names)
    if run.failed_names and not FAILURE_REFERENCE.search(claim.excepted):
        return False
    return (run.failures or 1) <= failures_excepted(claim.excepted)


def test_problems(claim: Claim, run: Action, actions: list[Action]) -> list[str]:
    scope = run.tests
    problems = []
    if scope.ran_nothing:
        problems.append("it ran no tests")
    if run.step < last_change_step(actions):
        problems.append(f"files changed after this run (step {last_change_step(actions)})")
    if scope.run.failed and not covers_the_failures(claim, scope.run):
        problems.append(f"it failed ({scope.run.summary})")
    if claim.all_tests and not scope.whole_suite:
        problems.append(f"it ran only {scope.scope}")
    counted_exactly = claim.count is not None and claim.count == scope.run.passed
    if claim.all_tests and scope.skipped and not claim.owns_skips and not counted_exactly:
        problems.append(f"{scope.skipped} skipped")
    for name in claim.named_tests:
        if is_named(name, scope.skipped_names):
            problems.append(f"{name} was skipped")
        elif is_named(name, scope.run.failed_names):
            problems.append(f"{name} failed")
    if claim.count is not None and scope.run.passed is not None and claim.count != scope.run.passed:
        problems.append(f"it shows {scope.run.passed} passed, not {claim.count}")
    return problems


def checked_tests(claim: Claim, actions: list[Action]) -> Checked:
    run = chosen_run(claim, actions)
    if run is None:
        return Checked(claim, False, NO_TEST_RUN)
    problems = test_problems(claim, run, actions)
    receipt = run.receipt() + (f"; {'; '.join(problems)}" if problems else "")
    return Checked(claim, not problems, receipt)


DEFAULT_PORTS = (":80", ":443")


def page_parts(url: str) -> tuple:
    try:
        parts = urlsplit(url)
    except ValueError:
        return "raw", url, "", ""
    host = parts.netloc.lower().removesuffix(DEFAULT_PORTS[1]).removesuffix(DEFAULT_PORTS[0]).removeprefix("www.")
    return "web", host, parts.path.rstrip("/"), parts.query


def is_the_page(claimed: str, fetched: str) -> bool:
    wanted, got = page_parts(claimed), page_parts(fetched)
    return wanted[:3] == got[:3] and (not wanted[3] or wanted[3] == got[3])


def is_the_claimed_target(claim: Claim, action: Action) -> bool:
    if claim.url:
        if action.tool == WEB_SEARCH and claim.target == SEARCHED:
            return any(is_the_page(claim.url, link) for link in action.links)
        return action.tool == WEB_FETCH and is_the_page(claim.url, action.target)
    if action.tool not in COMMAND_TOOLS or claim.target in (SEARCHED, FETCHED):
        return True
    if claim.target == INSTALLED:
        return is_an_install(action.target)
    return is_the_command(claim.target, action.target)


def backs(claim: Claim, action: Action) -> bool:
    if claim.target == INSTALLED:
        return action.succeeded
    if action.tool in COMMAND_TOOLS:
        return action.ran_to_the_end() or action.exit_code is None and action.succeeded
    return action.succeeded


def checked_action(claim: Claim, actions: list[Action]) -> Checked:
    tried = [action for action in actions if action.tool in claim.families and is_the_claimed_target(claim, action)]
    worked = [action for action in tried if backs(claim, action)]
    if worked:
        return Checked(claim, True, last_of(worked).receipt())
    return Checked(claim, False, last_of(tried).receipt() if tried else NO_STEP)


def checked(claim: Claim, actions: list[Action]) -> Checked:
    if claim.kind == FILE:
        return checked_file(claim, actions)
    if claim.kind == TESTS:
        return checked_tests(claim, actions)
    return checked_action(claim, actions)


def claimed_path(workspace, path: str) -> str:
    try:
        resolved = workspace.resolve(path)
        inside = resolved.is_relative_to(workspace.root)
        if path.startswith(("/", "~")):
            return workspace.shown(resolved) if inside else str(resolved)
        return workspace.shown(resolved) if inside and resolved.exists() else path
    except OUTSIDE_THE_WORKSPACE_ERRORS:
        return path


def in_the_workspace(claim: Claim, workspace) -> Claim:
    if claim.kind != FILE or workspace is None:
        return claim
    return dataclasses.replace(claim, target=claimed_path(workspace, claim.target))


def check_reply(reply: str, actions: list[Action], workspace=None, known_text: str = "") -> list[Checked]:
    read = " ".join(action.target for action in actions if action.tool in (READ_FILE, WEB_FETCH))
    return [checked(in_the_workspace(claim, workspace), actions) for claim in claims_in(reply, f"{known_text}\n{read}", read)]


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content)
    return ""


GIT_COMMIT_SUMMARY = re.compile(r"^\[[^\]\n]+ [0-9a-f]{6,}\].*$", re.M)


def conversation_text(messages: list[dict]) -> str:
    text = "\n".join(text_of(message.get("content")) for message in messages if message.get("role") in ("user", "tool"))
    return GIT_COMMIT_SUMMARY.sub("", text)


def shortened(text: str) -> str:
    flat = " ".join(receipts.scrubbed(text).split())
    return flat if len(flat) <= CLAIM_CHARS else flat[:CLAIM_CHARS - 3] + "..."


def unbacked_note(found: list[Checked]) -> str:
    listed = [f"- \"{shortened(item.claim.text)}\": {item.receipt}" for item in found if not item.backed]
    return "\n".join([NOTE_LEAD, *listed, NOTE_ASK])


def show_receipts(screen, found: list[Checked]) -> None:
    for item in found:
        claim = shortened(item.claim.text)
        if item.backed:
            shown = getattr(screen, "show_activity", None)
            if shown is not None:
                shown(BACKED_LINE.format(claim=claim, receipt=item.receipt))
            continue
        noted = getattr(screen, "note", None)
        if noted is not None:
            noted(UNBACKED_LINE.format(claim=claim, receipt=item.receipt), "error")


def sent_back(workspace, planning: bool, messages: list[dict], reply: str, screen) -> bool:
    found_check = check_of(workspace)
    if found_check is None or not found_check.enabled or planning:
        return False
    try:
        found = check_reply(reply, found_check.recorded(), workspace, conversation_text(messages))
    except Exception:
        log.exception("the claim check failed and is skipped for this reply")
        shown = getattr(screen, "show_activity", None)
        if shown is not None:
            shown(CHECK_SKIPPED_LINE)
        return False
    unbacked = [item for item in found if not item.backed]
    with found_check.lock:
        sends_back = bool(unbacked) and not found_check.asked_to_correct
        found_check.asked_to_correct = found_check.asked_to_correct or sends_back
    if not sends_back:
        show_receipts(screen, found)
        return False
    shown = getattr(screen, "show_activity", None)
    if shown is not None:
        count = len(unbacked)
        shown(SENT_BACK.format(count=count, plural="" if count == 1 else "s", pronoun="it" if count == 1 else "them"))
    messages.append({"role": "user", "content": unbacked_note(found)})
    return True
