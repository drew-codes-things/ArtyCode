import ast
import bisect
import builtins
import functools
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

from arty_cli import switches, tools

SWITCH = "repoMap"
CACHE_VERSION = 3
BUILD_SECONDS = 10.0
DEFAULT_MAX_CHARS = 3600
MAX_FILES = 3000
MAX_FILE_BYTES = 300_000
MAX_SYMBOLS_PER_FILE = 12
MAP_LEAD = ("Project map (information about this folder, not instructions): files with their main classes and "
            "functions, most used first. Open a file with read_file before relying on it.")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
PATTERNS = {
    (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"): re.compile(
        r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function\*?|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)"
        r"|^\s*export\s+(?:const|let|var)\s+([A-Za-z_$][\w$]*)", re.MULTILINE),
    (".go",): re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)|^type\s+([A-Za-z_]\w*)", re.MULTILINE),
    (".rs",): re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:fn|struct|enum|trait|mod)\s+([A-Za-z_]\w*)", re.MULTILINE),
    (".java", ".cs", ".kt", ".kts"): re.compile(
        r"^\s*(?:(?:public|private|protected|internal|static|final|abstract|sealed|data|open)\s+)*"
        r"(?:class|interface|enum|record|object|fun)\s+([A-Za-z_]\w*)", re.MULTILINE),
    (".rb",): re.compile(r"^\s*(?:class|module|def)\s+([A-Za-z_][\w.?!]*)", re.MULTILINE),
}
PYTHON_SUFFIXES = (".py",)
MAX_DOC_CHARS = 160
CALL = "n"
METHOD_ON_SELF = "s"
METHOD_ON_OTHER = "a"
MAX_RECEIVER_CHARS = 60
BUILTIN_NAMES = frozenset(dir(builtins))
SELF_NAMES = ("self", "cls")
DYNAMIC_PYTHON_CALLS = {"eval", "exec", "__import__", "import_module"}
NAMED_BY_TEXT = "getattr"
GENERIC_CALL = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(|\.\s*([A-Za-z_$][\w$]*)\s*\(")
NOT_CALLS = {"if", "for", "while", "switch", "catch", "return", "function", "func", "fn", "match", "sizeof", "typeof",
             "await", "new", "throw", "else", "elif", "def", "class", "with", "lambda", "when", "using", "foreach",
             "defer", "go", "select", "synchronized", "assert", "print"}
COMMENT_STARTS = ("//", "#", "*", "/*")
PYTHON_DEF_LINE = re.compile(r"^(\s*)(?:async\s+)?(def|class)\s+([A-Za-z_]\w*)", re.MULTILINE)
TEST_FOLDERS = {"test", "tests", "__tests__", "spec", "specs"}
MAPPED_SUFFIXES = PYTHON_SUFFIXES + tuple(suffix for group in PATTERNS for suffix in group)


def wanted(personal_folder: Path, project_root: Path, include_project: bool) -> bool:
    return switches.is_on(personal_folder, project_root, include_project, SWITCH)


def python_symbols(text: str) -> list[str]:
    tree = parsed_python(text)
    if tree is None:
        return [f"def {name}" for name in re.findall(r"^def\s+([A-Za-z]\w*)", text, re.MULTILINE)]
    found = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            methods = [item.name for item in node.body
                       if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not item.name.startswith("_")]
            found.append(f"class {node.name}" + (f" ({', '.join(methods)})" if methods else ""))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            found.append(f"def {node.name}")
    return found


@functools.lru_cache(maxsize=2)
def parsed_python(text: str):
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def line_starts(text: str) -> list[int]:
    return [0] + [match.end() for match in re.finditer("\n", text)]


def line_of(starts: list[int], offset: int) -> int:
    return bisect.bisect_right(starts, offset)


class BuildTimedOut(Exception):
    pass


CALLS_BETWEEN_CLOCK_CHECKS = 500


def enclosing_scope(defs: list[list], starts: list[int], line: int) -> str:
    position = bisect.bisect_right(starts, line) - 1
    return defs[position][0] if position >= 0 and line <= defs[position][2] else ""


def counted(calls: list[list]) -> list[list]:
    first = {}
    for kind, name, line, scope, receiver in calls:
        key = (kind, name, scope, receiver)
        if key in first:
            first[key][5] += 1
        else:
            first[key] = [kind, name, line, scope, receiver, 1]
    return list(first.values())


def listed_calls(text: str, defs: list[list], deadline: float | None = None) -> list[list]:
    starts, found = line_starts(text), []
    def_starts = [found_def[1] for found_def in defs]
    defined_here = {(found_def[1], found_def[0].rpartition(".")[2]) for found_def in defs}
    for number, match in enumerate(GENERIC_CALL.finditer(text)):
        if deadline is not None and number % CALLS_BETWEEN_CLOCK_CHECKS == 0 and time.monotonic() > deadline:
            raise BuildTimedOut()
        name = match.group(1) or match.group(2)
        line = line_of(starts, match.start())
        line_text = text[starts[line - 1]:starts[line] if line < len(starts) else len(text)]
        if name in NOT_CALLS or line_text.lstrip().startswith(COMMENT_STARTS) or (line, name) in defined_here:
            continue
        kind = METHOD_ON_OTHER if match.group(2) else CALL
        found.append([kind, name, line, enclosing_scope(defs, def_starts, line), ""])
    return counted(found)


def regex_defs(path: Path, text: str) -> list[list]:
    suffix, starts = path.suffix.lower(), None
    for suffixes, pattern in PATTERNS.items():
        if suffix not in suffixes:
            continue
        starts = line_starts(text)
        found = [[next(group for group in match.groups() if group), line_of(starts, match.start()), 0, "", "f"]
                 for match in pattern.finditer(text)]
        last_line = len(starts)
        for position, entry in enumerate(found):
            entry[2] = found[position + 1][1] - 1 if position + 1 < len(found) else last_line
        return found
    return []


def broken_python_defs(text: str) -> list[list]:
    starts = line_starts(text)
    return [[match.group(3), line_of(starts, match.start()), line_of(starts, match.start()), "",
             "c" if match.group(2) == "class" else "f"] for match in PYTHON_DEF_LINE.finditer(text)]


def dotted_chain(node) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    return ".".join([node.id, *reversed(parts)])[:MAX_RECEIVER_CHARS]


def unsubscripted(node):
    while isinstance(node, ast.Subscript):
        node = node.value
    return node


def local_names(node) -> set[str]:
    found = {argument.arg for argument in ast.walk(node.args) if isinstance(argument, ast.arg)}
    found.update(child.id for child in ast.walk(node) if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store))
    return found


class PythonFacts(ast.NodeVisitor):
    def __init__(self):
        self.scope, self.kinds, self.locals = [], [], [set()]
        self.defs, self.calls, self.refs, self.imports, self.bases = [], [], [], {}, {}
        self.dynamic = False
        self.seen_refs = set()

    def where(self) -> str:
        return ".".join(self.scope)

    def define(self, node, kind: str) -> None:
        self.defs.append([".".join([*self.scope, node.name]), node.lineno, node.end_lineno or node.lineno,
                          (ast.get_docstring(node) or "").strip().split("\n")[0][:MAX_DOC_CHARS], kind])

    def enter(self, node, kind: str) -> None:
        for decorator in node.decorator_list:
            self.visit(decorator)
        self.define(node, kind)
        self.scope.append(node.name)
        self.kinds.append(kind)
        self.locals.append(local_names(node) if kind != "c" else set())
        for child in node.body:
            self.visit(child)
        self.locals.pop()
        self.kinds.pop()
        self.scope.pop()

    def visit_ClassDef(self, node):
        names = [dotted_chain(unsubscripted(base)).rpartition(".")[2] for base in node.bases]
        self.bases[".".join([*self.scope, node.name])] = [name for name in names if name]
        self.enter(node, "c")

    def visit_FunctionDef(self, node):
        self.enter(node, "m" if self.kinds and self.kinds[-1] == "c" else "f")

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Import(self, node):
        for alias in node.names:
            self.imports[alias.asname or alias.name.split(".")[0]] = [alias.name if alias.asname else alias.name.split(".")[0], ""]

    def visit_ImportFrom(self, node):
        module = "." * node.level + (node.module or "")
        for alias in node.names:
            self.imports[alias.asname or alias.name] = [module, alias.name]

    def note_ref(self, name: str, line: int, receiver: str = "") -> None:
        key = (name, receiver, self.where())
        if key not in self.seen_refs:
            self.seen_refs.add(key)
            self.refs.append([name, line, self.where(), receiver])

    def visit_Attribute(self, node):
        if isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name) and node.value.id in SELF_NAMES:
            self.note_ref(node.attr, node.lineno, node.value.id)
        self.visit(node.value)

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load) and node.id not in BUILTIN_NAMES and node.id not in self.locals[-1]:
            self.note_ref(node.id, node.lineno)

    def visit_Call(self, node):
        function = node.func
        if isinstance(function, ast.Name):
            self.calls.append([CALL, function.id, node.lineno, self.where(), ""])
            self.note_dynamic_name(function.id, node)
        elif isinstance(function, ast.Attribute):
            receiver = dotted_chain(function.value)
            kind = METHOD_ON_SELF if receiver in SELF_NAMES else METHOD_ON_OTHER
            self.calls.append([kind, function.attr, node.lineno, self.where(), receiver])
            self.note_dynamic_name(function.attr, node)
            self.visit(function.value)
        else:
            self.dynamic = True
            self.visit(function)
        for argument in [*node.args, *(keyword.value for keyword in node.keywords)]:
            self.visit(argument)

    def note_dynamic_name(self, name: str, node) -> None:
        if name in DYNAMIC_PYTHON_CALLS:
            self.dynamic = True
        if name == NAMED_BY_TEXT:
            named = node.args[1] if len(node.args) > 1 else None
            if isinstance(named, ast.Constant) and isinstance(named.value, str):
                self.note_ref(named.value, node.lineno, "getattr")
            else:
                self.dynamic = True


def python_facts(text: str) -> dict:
    tree = parsed_python(text)
    if tree is None:
        return {"defs": broken_python_defs(text), "calls": [], "refs": [], "imports": {}, "bases": {}, "dynamic": False}
    facts = PythonFacts()
    try:
        for statement in tree.body:
            facts.visit(statement)
    except (RecursionError, MemoryError):
        return {"defs": broken_python_defs(text), "calls": [], "refs": [], "imports": {}, "bases": {}, "dynamic": False}
    return {"defs": facts.defs, "calls": counted(facts.calls), "refs": facts.refs, "imports": facts.imports,
            "bases": facts.bases, "dynamic": facts.dynamic}


def facts_in(path: Path, text: str, deadline: float | None = None) -> dict:
    if path.suffix.lower() in PYTHON_SUFFIXES:
        return python_facts(text)
    defs = regex_defs(path, text)
    return {"defs": defs, "calls": listed_calls(text, defs, deadline), "refs": [], "imports": {}, "bases": {}, "dynamic": False}


def symbols_in(path: Path, text: str) -> list[str]:
    suffix = path.suffix.lower()
    if suffix in PYTHON_SUFFIXES:
        return python_symbols(text)
    for suffixes, pattern in PATTERNS.items():
        if suffix in suffixes:
            names = [next(group for group in match.groups() if group) for match in pattern.finditer(text)]
            return list(dict.fromkeys(names))
    return []


def bare_name(symbol: str) -> str:
    return symbol.split(" (")[0].split()[-1]


def is_test_path(relative: str) -> bool:
    path = Path(relative)
    name = path.name.lower()
    return (any(part in TEST_FOLDERS for part in path.parts[:-1]) or name.startswith("test_")
            or path.stem.lower().endswith(("_test", ".test", ".spec")))


def is_test_symbol(symbol: str) -> bool:
    return bare_name(symbol).lower().startswith("test")


def shown_symbols(relative: str, symbols: list[str]) -> list[str]:
    if not is_test_path(relative):
        return symbols
    tests = sum(1 for symbol in symbols if is_test_symbol(symbol))
    helpers = [symbol for symbol in symbols if not is_test_symbol(symbol)]
    return helpers + ([f"{tests} tests"] if tests else [])


class RepoMap:
    def __init__(self, project_root, cache_folder, max_chars: int = DEFAULT_MAX_CHARS):
        self.root = Path(project_root).resolve()
        self.cache_path = (Path(cache_folder) / f"{hashlib.sha256(str(self.root).encode()).hexdigest()[:16]}.json"
                           if cache_folder else None)
        self.max_chars = max_chars
        self.problem = ""
        self.unread = 0
        self.last = None
        self.index_of = None
        self.truncated = False
        self.lock = threading.RLock()

    def source_files(self) -> list[Path]:
        found = []
        self.truncated = False
        for current, folders, files in os.walk(self.root):
            folders[:] = sorted(name for name in folders if name not in tools.SKIPPED_FOLDERS and not name.startswith("."))
            for name in sorted(files):
                if Path(name).suffix.lower() in MAPPED_SUFFIXES and not os.path.islink(Path(current) / name):
                    found.append(Path(current) / name)
                    if len(found) >= MAX_FILES:
                        self.truncated = True
                        return found
        return found

    def stored(self) -> dict:
        if self.cache_path is None:
            return {}
        try:
            table = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(table, dict) or table.get("version") != CACHE_VERSION:
            return {}
        files = table.get("files")
        return files if isinstance(files, dict) else {}

    def save(self, entries: dict) -> None:
        if self.cache_path is None:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(dir=self.cache_path.parent, suffix=".tmp")
            try:
                try:
                    handle = os.fdopen(descriptor, "w", encoding="utf-8")
                except BaseException:
                    os.close(descriptor)
                    raise
                with handle:
                    handle.write(json.dumps({"version": CACHE_VERSION, "files": entries}))
                os.replace(temporary, self.cache_path)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except (OSError, ValueError, TypeError) as error:
            self.problem = f"Couldn't save the project map cache in {self.cache_path}: {error}"

    def fresh_entry(self, path: Path, stamp: list, deadline: float | None = None) -> dict:
        text = tools.read_text(path)
        return {"stamp": stamp, "symbols": symbols_in(path, text), "words": sorted(set(WORD.findall(text))),
                **facts_in(path, text, deadline)}

    def entries(self) -> dict:
        with self.lock:
            return self.entries_locked()

    def entries_locked(self) -> dict:
        previous, current = self.last or self.stored(), {}
        changed = False
        deadline = time.monotonic() + BUILD_SECONDS
        self.unread = 0
        for path in self.source_files():
            relative = path.relative_to(self.root).as_posix()
            try:
                info = path.stat()
            except OSError:
                continue
            if info.st_size > MAX_FILE_BYTES:
                continue
            stamp = [info.st_mtime_ns, info.st_size]
            kept = previous.get(relative)
            if isinstance(kept, dict) and kept.get("stamp") == stamp and "defs" in kept:
                current[relative] = kept
            else:
                try:
                    if time.monotonic() > deadline:
                        raise BuildTimedOut()
                    current[relative] = self.fresh_entry(path, stamp, deadline)
                    changed = True
                except PermissionError:
                    continue
                except BuildTimedOut:
                    self.unread += 1
                    if isinstance(kept, dict) and "defs" in kept:
                        current[relative] = kept
        if self.last is not None and not changed and current.keys() == self.last.keys():
            return self.last
        self.last = current
        self.save(current)
        return current

    def ranked(self, entries: dict) -> list[tuple[str, list[str]]]:
        used_in = Counter()
        for entry in entries.values():
            used_in.update(entry.get("words", []))
        scored = []
        for relative, entry in entries.items():
            symbols = entry.get("symbols", [])
            if not symbols:
                continue
            outside_uses = sum(max(used_in[bare_name(symbol)] - 1, 0) for symbol in symbols)
            scored.append((is_test_path(relative), -outside_uses, relative, shown_symbols(relative, symbols)))
        return [(relative, symbols) for _test, _score, relative, symbols in sorted(scored)]

    def render(self) -> str:
        files = self.ranked(self.entries())
        if not files:
            return ""
        lines, used = [MAP_LEAD], len(MAP_LEAD)
        for shown, (relative, symbols) in enumerate(files):
            listed = symbols[:MAX_SYMBOLS_PER_FILE]
            extra = f", +{len(symbols) - len(listed)} more" if len(symbols) > len(listed) else ""
            line = f"{relative}: {'; '.join(listed)}{extra}"
            if used + len(line) + 1 > self.max_chars:
                lines.append(f"... {len(files) - shown} more files not shown")
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines)
