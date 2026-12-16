import configparser
import json
import shutil
import subprocess
from pathlib import Path

from arty_cli import admin, switches

SWITCH = "lintAfterEdits"
DIAGNOSTICS_SWITCH = "diagnosticsAfterEdits"
DEFAULT_TIMEOUT_SECONDS = 15
DIAGNOSTICS_TIMEOUT_SECONDS = 5
MAX_DIAGNOSTIC_LINES = 10
MAX_NOTE_CHARS = 1500
PYTHON_SUFFIXES = (".py",)
SCRIPT_SUFFIXES = (".js", ".mjs", ".cjs")
SHELL_SUFFIXES = (".sh", ".bash")
TYPESCRIPT_SUFFIXES = (".ts", ".tsx", ".mts", ".cts")
GO_SUFFIXES = (".go",)
TSCONFIG_FILE = "tsconfig.json"
GO_MODULE_FILE = "go.mod"
JSON_SUFFIXES = (".json",)
RUFF_FILES = ("ruff.toml", ".ruff.toml")
FLAKE8_FILES = (".flake8",)
FLAKE8_SECTION_FILES = ("setup.cfg", "tox.ini")
FLAKE8_LOCAL_PLUGINS = "flake8:local-plugins"


def wanted(personal_folder: Path, project_root: Path, include_project: bool) -> bool:
    return switches.is_on(personal_folder, project_root, include_project, SWITCH)


def diagnostics_wanted(personal_folder: Path, project_root: Path, include_project: bool) -> bool:
    return switches.is_on(personal_folder, project_root, include_project, DIAGNOSTICS_SWITCH)


def clipped(text: str) -> str:
    text = text.strip()
    return text if len(text) <= MAX_NOTE_CHARS else text[:MAX_NOTE_CHARS] + "\n... more lint output cut ..."


class Checker:
    def __init__(self, project_root, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS, confine=None,
                 diagnostics: bool = False):
        self.root = Path(project_root).resolve()
        self.timeout_seconds = timeout_seconds
        self.confine = confine
        self.diagnostics = diagnostics

    def problems(self, path: Path, text: str) -> str:
        path = Path(path)
        shown = self.shown(path)
        found = [note for note in self.notes_for(path, shown, text) if note]
        return clipped("\n".join(found)) if found else ""

    def notes_for(self, path: Path, shown: str, text: str) -> list[str]:
        notes = self.syntax_notes_for(path, shown, text)
        return notes + self.diagnostic_notes_for(path, shown) if self.diagnostics else notes

    def diagnostic_notes_for(self, path: Path, shown: str) -> list[str]:
        suffix = path.suffix.lower()
        if suffix in PYTHON_SUFFIXES:
            return [self.python_diagnostics(path, shown)]
        if suffix in TYPESCRIPT_SUFFIXES:
            return [self.typescript_diagnostics(shown)]
        if suffix in GO_SUFFIXES:
            return [self.go_diagnostics(path, shown)]
        return []

    def quick_program(self, name: str, arguments: list[str], shown: str, only_about_the_file: bool = False) -> str:
        return self.outside_program(name, arguments, shown, DIAGNOSTICS_TIMEOUT_SECONDS, MAX_DIAGNOSTIC_LINES,
                                    shown if only_about_the_file else "")

    def python_diagnostics(self, path: Path, shown: str) -> str:
        if self.uses_ruff() or self.uses_flake8():
            return ""
        found = self.quick_program("pyflakes", [str(path)], shown)
        return found or self.quick_program("ruff", ["check", "--quiet", "--no-cache", "--isolated", "--select", "F",
                                                    str(path)], shown)

    def typescript_diagnostics(self, shown: str) -> str:
        config = self.root / TSCONFIG_FILE
        if not config.is_file():
            return ""
        return self.quick_program("tsc", ["--noEmit", "-p", str(config)], shown, only_about_the_file=True)

    def go_diagnostics(self, path: Path, shown: str) -> str:
        found = self.quick_program("gofmt", ["-e", str(path)], shown)
        if found or not (self.root / GO_MODULE_FILE).is_file():
            return found
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            return ""
        folder = resolved.parent.relative_to(self.root).as_posix()
        package = "." if folder == "." else f"./{folder}"
        return self.quick_program("go", ["vet", package], shown, only_about_the_file=True)

    def syntax_notes_for(self, path: Path, shown: str, text: str) -> list[str]:
        suffix = path.suffix.lower()
        if suffix in PYTHON_SUFFIXES:
            return [python_syntax(shown, text), self.python_linter(path, shown)]
        if suffix in SCRIPT_SUFFIXES:
            return [self.outside_program("node", ["--check", str(path)], shown)]
        if suffix in SHELL_SUFFIXES:
            return [self.outside_program("bash", ["-n", str(path)], shown),
                    self.outside_program("shellcheck", [str(path)], shown)]
        if suffix in JSON_SUFFIXES:
            return [json_problem(shown, text)]
        return []

    def python_linter(self, path: Path, shown: str) -> str:
        if self.uses_ruff():
            return self.outside_program("ruff", ["check", "--quiet", "--no-cache", str(path)], shown)
        if self.uses_flake8() and not self.flake8_loads_project_plugins():
            return self.outside_program("flake8", [str(path)], shown)
        return ""

    def uses_ruff(self) -> bool:
        if any((self.root / name).is_file() for name in RUFF_FILES):
            return True
        pyproject = self.root / "pyproject.toml"
        return pyproject.is_file() and "[tool.ruff" in pyproject.read_text(encoding="utf-8", errors="replace")

    def uses_flake8(self) -> bool:
        if any((self.root / name).is_file() for name in FLAKE8_FILES):
            return True
        for name in FLAKE8_SECTION_FILES:
            parser = configparser.ConfigParser()
            try:
                parser.read(self.root / name, encoding="utf-8")
            except configparser.Error:
                continue
            if parser.has_section("flake8"):
                return True
        return False

    def flake8_loads_project_plugins(self) -> bool:
        for name in FLAKE8_FILES + FLAKE8_SECTION_FILES:
            parser = configparser.RawConfigParser()
            try:
                parser.read(self.root / name, encoding="utf-8")
            except configparser.Error:
                return True
            if any(section.lower() == FLAKE8_LOCAL_PLUGINS for section in parser.sections()):
                return True
        return False

    def confined(self, arguments: list[str]) -> tuple[list[str], dict | None] | None:
        return self.confine(arguments) if self.confine is not None else None

    def program_outside_project(self, name: str, confined: bool) -> str:
        found = shutil.which(name) if confined else admin.system_program(name, self.root)
        if not found:
            return ""
        resolved = Path(found).resolve()
        return "" if resolved.is_relative_to(self.root) else str(resolved)

    def outside_program(self, name: str, arguments: list[str], shown: str, timeout_seconds: float | None = None,
                        max_lines: int | None = None, only_lines_with: str = "") -> str:
        timeout_seconds = timeout_seconds or self.timeout_seconds
        sandboxed = self.confined([name]) is not None
        program = self.program_outside_project(name, sandboxed)
        if not program:
            return ""
        run, environment = (self.confined([program, *arguments]) if sandboxed else None) or ([program, *arguments],
                                                                                             None)
        try:
            finished = subprocess.run(run, cwd=self.root, capture_output=True, text=True,
                                      timeout=timeout_seconds, errors="replace", env=environment)
        except subprocess.TimeoutExpired:
            return f"Lint ({name}) on {shown} took longer than {timeout_seconds:g} s and was stopped."
        except OSError as error:
            return f"Lint ({name}) on {shown} couldn't run: {error}"
        if finished.returncode == 0:
            return ""
        output = (finished.stdout + finished.stderr).strip() or f"exit code {finished.returncode}"
        lines = [line for line in output.splitlines() if only_lines_with in line]
        if not lines:
            return ""
        if max_lines is not None and len(lines) > max_lines:
            lines = [*lines[:max_lines], f"... {len(lines) - max_lines} more"]
        output = "\n".join(lines)
        return f"Lint ({name}) found problems in {shown}:\n{output}"

    def shown(self, path: Path) -> str:
        resolved = path.resolve()
        return str(resolved.relative_to(self.root)) if resolved.is_relative_to(self.root) else str(path)


def python_syntax(shown: str, text: str) -> str:
    try:
        compile(text, shown, "exec", dont_inherit=True)
    except SyntaxError as error:
        return f"Lint (Python syntax) found a problem in {shown}: {error.msg} on line {error.lineno}"
    except ValueError as error:
        return f"Lint (Python syntax) found a problem in {shown}: {error}"
    return ""


def json_problem(shown: str, text: str) -> str:
    try:
        json.loads(text)
    except ValueError as error:
        return f"Lint (JSON) found a problem in {shown}: {error}"
    return ""
