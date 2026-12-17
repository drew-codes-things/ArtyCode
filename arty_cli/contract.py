import os
import re
from dataclasses import dataclass

from arty_cli import finish, rules

TEST, BUILD, LINT = "test", "build", "lint"
PASSED, FAILED, UNRUN, COULD_NOT_RUN = "passed", "failed", "unrun", "could_not_run"
MAX_DECLARED = 12
MAX_LISTED = 4
MAX_SUMMARY_CHARS = 100
MAX_SHOWN_COMMAND_CHARS = 90
NOT_FOUND_CODES = ("126", "127")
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
NOT_CHECKING_FLAGS = finish.NOT_RUNNING_FLAGS | {"-V", "--just-print", "--recon"}
MAKE_DRY_RUN = "-n"
LEADING_CD = re.compile(r"^\s*cd\s+([\w./-]+)\s*&&\s*")
CARGO_CHECK = "check"
FORMAT_TASK = "format"
CHECK_FLAG = "--check"
NOT_RUN = "has not run since your last change"
COULD_NOT_RUN_NOTE = "could not run (not found or refused)"
REQUEST = ("Done contract: this can't be called done while these checks are failing or unrun: {listed}. Fix what "
           "fails and run each of these commands again now (in the folder shown, if one is), or say plainly in your "
           f"report which cannot pass and why (PARTIAL, BLOCKED or {rules.UNVERIFIED}).")
STATEMENT = "Not done: {listed}."
DROPPED_NOTE = "dropped to make room for newer checks"
SHOWN_REQUEST = "Done contract: sent back to fix or run {count} check{plural}"


@dataclass(frozen=True)
class CheckRun:
    command: str
    kind: str
    failed: bool
    summary: str
    step: int
    cwd: str = ""
    tool: str = ""
    could_not_run: bool = False
    carried: bool = False
    ran_cwd: str = ""
    timeout: float = 0


class Declared(dict):
    def __init__(self, *arguments, dropped: dict | None = None):
        super().__init__(*arguments)
        self.dropped = dict(dropped or {})


def tool_name(program: str, rest: list[str]) -> str:
    if finish.PYTHON_PROGRAM.match(program):
        return f"python -m {finish.python_module_of(rest)}"
    if program in TASK_PROGRAMS:
        task = finish.task_words(rest)
        return f"{program} {task[0]}" if task else program
    return program


def piece_kind(words: list[str]) -> str:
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


def does_not_run(program: str, rest: list[str]) -> bool:
    flags = {word.split("=")[0] for word in rest}
    return bool(flags & NOT_CHECKING_FLAGS) or (program == "make" and MAKE_DRY_RUN in flags)


def piece_identity(words: list[str]) -> tuple[str, str]:
    words = finish.without_launchers(words)
    if not words or does_not_run(finish.bare_program(words[0]), words[1:]):
        return "", ""
    kind = TEST if finish.piece_runs_tests(words) else piece_kind(words)
    return (kind, tool_name(finish.bare_program(words[0]), words[1:])) if kind else ("", "")


def identity_of(command: str) -> tuple[str, str]:
    for words in finish.command_pieces(command):
        kind, tool = piece_identity(words)
        if kind:
            return kind, tool
    return "", ""


def kind_of(command: str) -> str:
    return identity_of(command)[0]


def last_line(output: str) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    text = lines[-1] if lines else ""
    return text if len(text) <= MAX_SUMMARY_CHARS else text[:MAX_SUMMARY_CHARS - 3] + "..."


def outcome_of(command: str, kind: str, result: str) -> tuple[bool, str, bool]:
    ended = finish.EXIT_CODE_AT_THE_END.search(result)
    if ended is None:
        return True, "stopped before it finished", False
    if ended.group(1) in NOT_FOUND_CODES:
        return True, COULD_NOT_RUN_NOTE, True
    run = finish.test_run_of(command, result) if kind == TEST else None
    if run is not None:
        return run.failed, run.summary or f"exit code {run.exit_code}", False
    exit_code = int(ended.group(1))
    return exit_code != 0, last_line(result[:ended.start()]) or f"exit code {exit_code}", False


def key_of(cwd: str, command: str) -> tuple[str, str]:
    return cwd, finish.command_key(command)


def folder_of(cwd: str, command: str) -> str:
    entered = LEADING_CD.match(command or "")
    if entered is None or entered.group(1).startswith(("/", "..")):
        return cwd
    joined = os.path.normpath(os.path.join(cwd, entered.group(1))).replace("\\", "/")
    return "" if joined == "." else joined


def trimmed(declared: Declared) -> None:
    while len(declared) > MAX_DECLARED:
        oldest = min(declared, key=lambda key: (declared[key].failed, declared[key].step))
        if declared[oldest].failed:
            declared.dropped[oldest] = declared[oldest]
        del declared[oldest]


def noted(declared: Declared, command: str, cwd: str, result: str, step: int, timeout: float = 0) -> None:
    kind, tool = identity_of(command)
    if not kind:
        return
    ran_cwd, cwd = cwd, folder_of(cwd, command)
    failed, summary, could_not_run = outcome_of(command, kind, result)
    key = key_of(cwd, command)
    for other in [other for other, run in declared.items()
                  if other != key and run.cwd == cwd and run.tool == tool and not run.failed]:
        del declared[other]
    declared.pop(key, None)
    declared.dropped.pop(key, None)
    declared[key] = CheckRun(command, kind, failed, summary, step, cwd, tool, could_not_run, False, ran_cwd, timeout)
    trimmed(declared)


def carried(declared: dict) -> Declared:
    return Declared({key: CheckRun(run.command, run.kind, run.failed, run.summary, 0, run.cwd, run.tool, False, True,
                                   run.ran_cwd, run.timeout) for key, run in declared.items()},
                    dropped=getattr(declared, "dropped", None))


def is_unrun(run: CheckRun, changed_at: int) -> bool:
    return run.carried or bool(changed_at and run.step <= changed_at)


def state_of(run: CheckRun, changed_at: int) -> str:
    if is_unrun(run, changed_at):
        return UNRUN
    if run.could_not_run:
        return COULD_NOT_RUN
    return FAILED if run.failed else PASSED


def is_shown(run: CheckRun, changed_at: int) -> bool:
    return not run.carried or bool(changed_at) or run.failed


def entry_of(run: CheckRun, state: str, summary: str = "") -> dict:
    return {"command": run.command, "kind": run.kind, "state": state, **({"cwd": run.cwd} if run.cwd else {}),
            **({"summary": summary} if summary else {})}


def report(declared: Declared, changed_at: int) -> list[dict]:
    entries = []
    for run in declared.values():
        if is_shown(run, changed_at):
            state = state_of(run, changed_at)
            entries.append(entry_of(run, state, run.summary if state == FAILED else ""))
    entries += [entry_of(run, FAILED, DROPPED_NOTE) for run in getattr(declared, "dropped", {}).values()]
    return entries


def unmet(declared: dict, changed_at: int) -> list[dict]:
    if not changed_at:
        return []
    return [entry for entry in report(declared, changed_at) if entry["state"] != PASSED]


def is_green(declared: dict, changed_at: int) -> bool:
    return all(entry["state"] == PASSED for entry in report(declared, changed_at))


def entry_key(entry: dict) -> tuple[str, str]:
    return key_of(entry.get("cwd", ""), entry["command"])


def shortened(command: str) -> str:
    return command if len(command) <= MAX_SHOWN_COMMAND_CHARS else command[:MAX_SHOWN_COMMAND_CHARS - 3] + "..."


def described(entry: dict) -> str:
    place = f" (in {entry['cwd']})" if entry.get("cwd") else ""
    name = f"`{shortened(entry['command'])}`{place}"
    if entry["state"] == FAILED:
        return f"{name} is failing ({entry['summary']})"
    if entry["state"] == COULD_NOT_RUN:
        return f"{name} {COULD_NOT_RUN_NOTE}"
    return f"{name} {NOT_RUN}"


def listed(entries: list[dict]) -> str:
    shown = "; ".join(described(entry) for entry in entries[:MAX_LISTED])
    more = len(entries) - MAX_LISTED
    return f"{shown} and {more} more" if more > 0 else shown


def plural_of(count: int) -> str:
    return "" if count == 1 else "s"


def request_for(entries: list[dict]) -> str:
    return REQUEST.format(listed=listed(entries))


def statement_for(entries: list[dict]) -> str:
    return STATEMENT.format(listed=listed(entries))


def reports_honestly(answer: str) -> bool:
    return rules.report_status(rules.report_sections(answer)) in HONEST_STATUSES
