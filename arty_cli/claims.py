import re
import threading
from dataclasses import dataclass, field

from arty_cli import finish, tools

COMMAND_TOOL, JOB_OUTPUT_TOOL = "run_command", "command_output"
COMMAND_TOOLS = (COMMAND_TOOL, JOB_OUTPUT_TOOL)
WEB_SEARCH, WEB_FETCH, PROJECT_SEARCH, READ_FILE = "web_search", "web_fetch", "search", "read_file"
FILE, TESTS, ACTION = "file", "tests", "action"
ERROR_LEAD = "Error"
EXIT_CODE = re.compile(r"\[(?:job \S+ finished with )?exit code (-?\d+)\]")
NOT_RUN_EXIT_CODES = (126, 127)
MAX_ACTIONS = 500
OUTCOME_CHARS = 120
CLAIM_CHARS = 90
TARGET_KEYS = {COMMAND_TOOL: "command", WEB_FETCH: "url", WEB_SEARCH: "query", PROJECT_SEARCH: "pattern"}
WHOLE_SUITE = "the whole suite"
WHOLE_SUITE_SELECTORS = {".", "./...", "...", "test", "tests", "spec", "specs", "test/", "tests/", "spec/", "specs/"}
SELECTION_FLAGS = {"-k", "-m", "-t", "-run", "--run", "-g", "--grep", "--testNamePattern", "--filter"}
VALUE_FLAGS = {"--tb", "-n", "-p", "-c", "--maxfail", "--timeout", "--rootdir", "--cov", "--durations", "-W",
               "--junitxml", "--log-level", "--reporter", "--config", "--workers", "-j", "--parallel"}
SKIPPED_COUNT = re.compile(r"\b(\d+) skipped\b|\bskipped=(\d+)", re.I)
SKIPPED_NAMES = (re.compile(r"^(\S+::\S+) SKIPPED\b"), re.compile(r"^(\w+) \([\w.]+\) \.\.\. skipped\b"),
                 re.compile(r"^\s*--- SKIP: (\S+)"))

URL = re.compile(r"https?://[^\s`'\")<>]+")
BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
EMPHASIS = re.compile(r"\*\*|__")
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bvs\.)\s+")
PARENTHESES = re.compile(r"\([^()]*\)")
CLAUSE_BREAK = re.compile(r";\s+|,?\s+\bbut\b\s+|,?\s+\bhowever\b,?\s+|,?\s+\bwhile\b\s+|,?\s+\balthough\b\s+", re.I)
SECTION_LINE = re.compile(r"^[\s#>*_-]*([A-Za-z][A-Za-z ]{1,30}?)\s*:\s*(.*)$|^\s*#+\s+([A-Za-z][A-Za-z ]{1,30}?)\W*$")
CHANGED_SECTION = re.compile(r"^(?:files?\s+)?chang(?:ed|es)(?:\s+files?)?$", re.I)
REPORT_SECTION = re.compile(r"^(?:outcome|verification|verified|tests?|testing|assumptions|open items|notes?|summary|"
                            r"next steps|status|results?|checks?|(?:files?\s+)?chang(?:ed|es)(?:\s+files?)?)$", re.I)
FILE_REF = re.compile(r"(?<![\w/.:@-])`?((?:\.{1,2}/)?(?:[\w.-]+/)*[\w-]+(?:\.[\w-]+)*\.[A-Za-z0-9]{1,10})`?(?![\w/-])")
NOT_FILES = {"e.g", "i.e", "a.m", "p.m", "vs", "etc"}
PAST_CHANGE = (r"updated|edited|changed|modified|wrote|written|rewrote|rewritten|created|added|fixed|removed|deleted|"
               r"renamed|refactored|patched|moved|replaced|implemented|saved|applied|tidied|cleaned up")
BASE_CHANGE = r"update|edit|change|modify|write|rewrite|create|add|fix|remove|delete|rename|refactor|patch|replace"
CHANGE_VERB = re.compile(rf"\b(?:{PAST_CHANGE}|{BASE_CHANGE}|made (?:\w+ )?(?:changes?|edits?) (?:to|in))\b", re.I)
LOOK_VERB = re.compile(r"\b(?:read|reading|looked (?:at|through|in)|checked|inspected|opened|reviewed|searched|viewed|"
                       r"scanned|compared|ran|run|tested|imported|called|fetched|found|kept|left)\b", re.I)
MODAL = re.compile(r"(?:\b(?:will|would|should|could|can|need to|needs to|have to|has to|going to|plan to|want to|still|"
                   r"next)|'ll)\s+"
                   r"(?:\w+\s+)?$", re.I)
PASSIVE_CHANGE = re.compile(rf"^`?\W{{0,3}}(?:was|were|is|are|has been|have been|now)\s+(?:\w+\s+)?(?:{PAST_CHANGE})\b",
                            re.I)
FAILURE_WORDS = re.compile(r"\b(?:failed|fails|couldn't|could not|cannot|can't|unable|didn't|did not|wasn't|was not|"
                           r"weren't|were not|haven't|have not|hasn't|has not|refused|denied|not (?:yet )?(?:been )?"
                           r"(?:changed|updated|edited|written|created|saved|applied|touched)|unchanged|skipped|"
                           r"tried to)\b", re.I)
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
ALL_TESTS = re.compile(r"\b(?:all|every|full|whole|entire|complete)\b", re.I)
OWNS_SKIPS = re.compile(r"\bskip", re.I)
PASSED_COUNT = re.compile(r"\b(\d+)\s+(?:tests?\s+)?passed\b|\ball\s+(\d+)\s+tests?\b", re.I)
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
INSTALL_COMMAND = re.compile(r"\binstall\b|\b(?:npm|yarn|pnpm|bun|poetry|uv|cargo)\s+add\b", re.I)
SEARCHED, FETCHED, INSTALLED = "search", "fetch", "install"
SEARCH_TOOLS, WEB_TOOLS = (WEB_SEARCH, WEB_FETCH, PROJECT_SEARCH), (WEB_SEARCH, WEB_FETCH)
FETCH_TOOLS = (WEB_FETCH, WEB_SEARCH, READ_FILE, PROJECT_SEARCH)

NOTE_LEAD = "ArtyCode check: your reply says these happened, but no step that worked backs them:"
NOTE_ASK = ("Correct your report now: say plainly what did not happen or was not checked, and claim only what the "
            "steps show. If the work can still be done, do it first, then report.")
SENT_BACK = "Receipt check: {count} claim{plural} had no step to back {pronoun}; Arty was asked to correct the report"
BACKED_LINE = "Receipt: {claim} <- {receipt}"
UNBACKED_LINE = "No receipt: {claim} ({receipt})"
NO_STEP = "no step in this conversation did that"
NO_TEST_RUN = "no test run in this conversation"


@dataclass(frozen=True)
class TestScope:
    run: finish.TestRun
    scope: str
    whole_suite: bool
    skipped: int
    skipped_names: tuple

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

    def changes_files(self) -> bool:
        return self.tool in tools.CHANGING_TOOLS

    def ran_to_the_end(self) -> bool:
        return self.exit_code is not None and self.exit_code not in NOT_RUN_EXIT_CODES

    def receipt(self) -> str:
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

    def add(self, tool: str, target: str, result: str, ran: bool = True) -> Action:
        with self.lock:
            self.steps += 1
            action = action_of(self.steps, tool, target, result, ran)
            self.actions = (self.actions + [action])[-MAX_ACTIONS:]
            return action

    def recorded(self) -> list[Action]:
        with self.lock:
            return list(self.actions)


def last_exit_code(result: str) -> tuple[int | None, int]:
    found = list(EXIT_CODE.finditer(result or ""))
    if not found:
        return None, len(result or "")
    return int(found[-1].group(1)), found[-1].end()


def first_line(result: str) -> str:
    line = next((line.strip() for line in str(result).splitlines() if line.strip()), "")
    return line if len(line) <= OUTCOME_CHARS else line[:OUTCOME_CHARS - 3] + "..."


def did_succeed(tool: str, result: str, ran: bool, exit_code: int | None) -> bool:
    if not ran or str(result).startswith(ERROR_LEAD):
        return False
    if tool in COMMAND_TOOLS and exit_code is not None:
        return exit_code == 0
    return True


def action_of(step: int, tool: str, target: str, result: str, ran: bool) -> Action:
    exit_code, end = last_exit_code(result) if tool in COMMAND_TOOLS else (None, 0)
    scope = test_scope(target, result[:end]) if exit_code is not None and ran else None
    outcome = scope.run.summary if scope is not None and scope.run.failed else first_line(result)
    return Action(step, tool, target, did_succeed(tool, result, ran, exit_code), outcome, exit_code, scope)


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
    for piece in finish.PIECE_SEPARATORS.split(command or ""):
        words = finish.without_launchers(finish.command_words(piece))
        if words and finish.runs_tests(words):
            return words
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
        task = rest[1:] if rest[:1] == ["run"] else rest
        return task[1:]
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


def test_scope(command: str, output: str) -> TestScope | None:
    run = finish.test_run_of(command, output)
    if run is None:
        return None
    words = test_words(command)
    chosen = selectors(after_program(words)) if words else []
    lines = [line for line in output.splitlines() if line.strip()]
    return TestScope(run, ", ".join(chosen) or WHOLE_SUITE, not chosen, skipped_count(lines),
                     names_in(lines, SKIPPED_NAMES))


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
    found.add(tool, target_of(workspace, tool, arguments), str(result), ran)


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


def nearest_verb_is_a_change(clause: str, position: int) -> bool:
    before = clause[:position]
    changes = [found for found in CHANGE_VERB.finditer(before)]
    looks = [found for found in LOOK_VERB.finditer(before)]
    last_change = changes[-1] if changes else None
    last_look = looks[-1] if looks else None
    if last_change is None:
        return False
    if last_look is not None and last_look.start() > last_change.start():
        return False
    return not MODAL.search(before[:last_change.start()])


def file_claims(clause: str, in_changed_section: bool) -> list[Claim]:
    if FAILURE_WORDS.search(clause):
        return []
    found = []
    for ref in file_refs(clause):
        after = clause[ref.end():]
        claimed = (nearest_verb_is_a_change(clause, ref.start()) or bool(PASSIVE_CHANGE.match(after))
                   or (in_changed_section and not LOOK_VERB.search(clause[:ref.start()])))
        if claimed:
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
    if not TESTS_PASS.search(clause):
        return []
    if TESTS_NOT_PASSING.search(NO_FAILURES.sub(" ", PARENTHESES.sub(" ", clause))):
        return []
    counted = PASSED_COUNT.search(clause)
    count = int(counted.group(1) or counted.group(2)) if counted else None
    said_to_pass = PARENTHESES.sub(lambda found: " " if is_an_aside_about_not_passing(found.group(0)) else found.group(0),
                                   clause)
    named = tuple(dict.fromkeys(name.strip("`'\"").rstrip(".,:;)`'\"") for name in NAMED_TEST.findall(said_to_pass)))
    return [Claim(TESTS, clause.strip(), all_tests=bool(ALL_TESTS.search(clause)),
                  owns_skips=bool(OWNS_SKIPS.search(sentence)), count=count, named_tests=named)]


def action_claims(clause: str) -> list[Claim]:
    if FAILURE_WORDS.search(clause):
        return []
    found = []
    url = URL.search(clause)
    shown_url = url.group(0).rstrip(".,;:") if url else ""
    if SEARCH_CLAIM.search(clause):
        found.append(Claim(ACTION, clause.strip(), SEARCHED,
                           WEB_TOOLS if WEB_ONLY.search(clause) else SEARCH_TOOLS, url=shown_url))
    elif FETCH_CLAIM.search(clause):
        found.append(Claim(ACTION, clause.strip(), FETCHED,
                           WEB_TOOLS if WEB_ONLY.search(clause) else FETCH_TOOLS, url=shown_url))
    ran = RAN_CLAIM.search(clause)
    if ran:
        found.append(Claim(ACTION, clause.strip(), " ".join(ran.group(1).split()), COMMAND_TOOLS))
    elif INSTALL_CLAIM.search(clause):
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


def claims_in(reply: str) -> list[Claim]:
    found, in_changed = [], False
    for line in (reply or "").splitlines():
        label, line = section_of(line)
        if label is not None:
            in_changed = bool(CHANGED_SECTION.match(label))
        for clause, sentence in clauses_of(line):
            found += file_claims(clause, in_changed) + tests_claim(clause, sentence) + action_claims(clause)
    return list(dict.fromkeys(found))


def paths_match(first: str, second: str) -> bool:
    return first == second or first.endswith("/" + second) or second.endswith("/" + first)


def mentions(command: str, path: str) -> bool:
    name = path.split("/")[-1]
    return bool(re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", command))


def checked_file(claim: Claim, actions: list[Action]) -> Checked:
    changes = [action for action in actions if action.changes_files() and paths_match(action.target, claim.target)]
    targets = dict.fromkeys(action.target for action in changes)
    if targets:
        unbacked = [target for target in targets
                    if not any(action.succeeded for action in changes if action.target == target)]
        if not unbacked:
            return Checked(claim, True, last_of([action for action in changes if action.succeeded]).receipt())
        return Checked(claim, False, last_of([action for action in changes if action.target in unbacked]).receipt())
    commands = [action for action in actions if action.tool in COMMAND_TOOLS and mentions(action.target, claim.target)]
    worked = [action for action in commands if action.succeeded]
    if worked:
        return Checked(claim, True, last_of(worked).receipt())
    return Checked(claim, False, last_of(commands).receipt() if commands else f"{NO_STEP} to {claim.target}")


def last_of(actions: list[Action]) -> Action:
    return actions[-1]


def last_change_step(actions: list[Action]) -> int:
    return max((action.step for action in actions if action.changes_files() and action.succeeded), default=0)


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


def test_problems(claim: Claim, run: Action, actions: list[Action]) -> list[str]:
    scope = run.tests
    problems = []
    if run.step < last_change_step(actions):
        problems.append(f"files changed after this run (step {last_change_step(actions)})")
    if scope.run.failed:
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


def is_the_claimed_target(claim: Claim, action: Action) -> bool:
    if claim.url:
        return action.target.startswith(claim.url) or claim.url.startswith(action.target)
    if action.tool not in COMMAND_TOOLS or claim.target in (SEARCHED, FETCHED):
        return True
    if claim.target == INSTALLED:
        return bool(INSTALL_COMMAND.search(action.target))
    return claim.target in " ".join(action.target.split())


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


def check_reply(reply: str, actions: list[Action]) -> list[Checked]:
    return [checked(claim, actions) for claim in claims_in(reply)]


def shortened(text: str) -> str:
    flat = " ".join(text.split())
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
    found = check_reply(reply, found_check.recorded())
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
