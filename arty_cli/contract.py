from dataclasses import dataclass

from arty_cli import finish, rules

TEST, BUILD, LINT = "test", "build", "lint"
PASSED, FAILED, UNRUN = "passed", "failed", "unrun"
MAX_DECLARED = 12
MAX_SUMMARY_CHARS = 100
HONEST_STATUSES = ("PARTIAL", "BLOCKED", rules.UNVERIFIED)
LINT_PROGRAMS = {"ruff", "flake8", "pylint", "mypy", "pyright", "eslint", "tslint", "shellcheck", "rubocop",
                 "golangci-lint", "stylelint", "hadolint", "yamllint", "ktlint", "swiftlint"}
BUILD_PROGRAMS = {"tsc", "webpack", "rollup", "esbuild", "cmake"}
LINT_MODULES = {"ruff", "flake8", "pylint", "mypy", "pyright"}
BUILD_MODULES = {"build", "compileall"}
TASK_PROGRAMS = {"npm", "yarn", "pnpm", "bun", "make", "cargo", "go", "gradle", "gradlew", "mvn", "dotnet", "swift",
                 "deno"}
TASK_KINDS = {"build": BUILD, "compile": BUILD, "assemble": BUILD, "package": BUILD, "all": BUILD, "lint": LINT,
              "typecheck": LINT, "type-check": LINT, "clippy": LINT, "vet": LINT}
CARGO_CHECK = "check"
FORMAT_TASK = "format"
CHECK_FLAG = "--check"
NOT_RUN = "has not run since your last change"
REQUEST = ("Done contract: this can't be called done while these checks are failing or unrun: {listed}. Fix what "
           "fails and run each of these commands again now, or say plainly in your report which cannot pass and "
           f"why (PARTIAL, BLOCKED or {rules.UNVERIFIED}).")
STATEMENT = "Not done: {listed}."
SHOWN_REQUEST = "Done contract: sent back to fix or run {count} check{plural}"


@dataclass(frozen=True)
class CheckRun:
    command: str
    kind: str
    failed: bool
    summary: str
    step: int


def piece_kind(words: list[str]) -> str:
    words = finish.without_launchers(words)
    if not words:
        return ""
    program, rest = finish.bare_program(words[0]), words[1:]
    if finish.PYTHON_PROGRAM.match(program):
        module = finish.python_module_of(rest)
        return LINT if module in LINT_MODULES else BUILD if module in BUILD_MODULES else ""
    if program in LINT_PROGRAMS:
        return "" if is_formatting_only(program, rest) else LINT
    if program in BUILD_PROGRAMS:
        return BUILD
    if program not in TASK_PROGRAMS:
        return ""
    task = finish.task_words(rest)
    if not task:
        return BUILD if program == "make" else ""
    if program == "cargo" and task[0] == CARGO_CHECK:
        return BUILD
    return TASK_KINDS.get(task[0], "")


def is_formatting_only(program: str, rest: list[str]) -> bool:
    return program == "ruff" and FORMAT_TASK in rest[:1] and CHECK_FLAG not in rest


def kind_of(command: str) -> str:
    if finish.is_test_command(command):
        return TEST
    return next((kind for words in finish.command_pieces(command) for kind in [piece_kind(words)] if kind), "")


def last_line(output: str) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    text = lines[-1] if lines else ""
    return text if len(text) <= MAX_SUMMARY_CHARS else text[:MAX_SUMMARY_CHARS - 3] + "..."


def outcome_of(command: str, kind: str, result: str) -> tuple[bool, str]:
    ended = finish.EXIT_CODE_AT_THE_END.search(result)
    if ended is None:
        return True, "stopped before it finished"
    run = finish.test_run_of(command, result) if kind == TEST else None
    if run is not None:
        return run.failed, run.summary or f"exit code {run.exit_code}"
    exit_code = int(ended.group(1))
    return exit_code != 0, last_line(result[:ended.start()]) or f"exit code {exit_code}"


def noted(declared: dict, command: str, result: str, step: int) -> None:
    kind = kind_of(command)
    key = finish.command_key(command)
    if not kind or (key not in declared and len(declared) >= MAX_DECLARED):
        return
    failed, summary = outcome_of(command, kind, result)
    declared[key] = CheckRun(command, kind, failed, summary, step)


def carried(declared: dict) -> dict:
    return {key: CheckRun(run.command, run.kind, False, "", 0) for key, run in declared.items()}


def state_of(run: CheckRun, changed_at: int) -> str:
    if run.step <= changed_at:
        return UNRUN
    return FAILED if run.failed else PASSED


def report(declared: dict, changed_at: int) -> list[dict]:
    entries = []
    for run in declared.values():
        if not (run.step or changed_at):
            continue
        state = state_of(run, changed_at)
        entries.append({"command": run.command, "kind": run.kind, "state": state,
                        **({"summary": run.summary} if state == FAILED else {})})
    return entries


def unmet(declared: dict, changed_at: int) -> list[dict]:
    if not changed_at:
        return []
    return [entry for entry in report(declared, changed_at) if entry["state"] != PASSED]


def is_green(declared: dict, changed_at: int) -> bool:
    return not unmet(declared, changed_at)


def described(entry: dict) -> str:
    if entry["state"] == FAILED:
        return f"`{entry['command']}` is failing ({entry['summary']})"
    return f"`{entry['command']}` {NOT_RUN}"


def listed(entries: list[dict]) -> str:
    return "; ".join(described(entry) for entry in entries)


def plural_of(count: int) -> str:
    return "" if count == 1 else "s"


def request_for(entries: list[dict]) -> str:
    return REQUEST.format(listed=listed(entries))


def statement_for(entries: list[dict]) -> str:
    return STATEMENT.format(listed=listed(entries))


def reports_honestly(answer: str) -> bool:
    return rules.report_status(rules.report_sections(answer)) in HONEST_STATUSES
