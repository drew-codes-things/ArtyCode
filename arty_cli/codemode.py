import ast
import json
import operator
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from arty_cli import tools

TOOL = "run_tools"
SCRIPT_KEY = "script"
SCRIPT_ALIASES = ("code", "source", "program")
BY_NAME = "use_tool"
STEP_LABEL = "Run a tool script"
SHOWN_SCRIPT_LINES = 30
CHARS_PER_STEP = 16
FORMAT_SPEC = re.compile(r"[<>^=]?[+\- ]?#?0?\d{0,3}[,_]?(?:\.\d{1,2})?[bcdeEfFgGnosxX%]?")
NOTHING_RETURNED = "The script finished without returning anything."
RETURNED_LEAD = "Returned:"
PRINTED_LEAD = "Printed:"
CALLS_LEAD = "Tool calls ({count}):"
NO_CALLS = "Tool calls: none."
CALLS_COUNT = re.compile(r"^Tool calls \((\d+)\):$", re.M)
STOPPED_ERROR = "Error: the script stopped at line {line}: {problem}"
STOPPED_REFUSED = "[The script stopped at line {line}: {call} was not allowed, so nothing after it ran.]"
PRINTED_CUT = "... (more was printed and cut)"
DESCRIPTION = (
    "Run a short script that calls several tools and gives back only its answer, instead of calling the tools one by "
    "one. The script is a small part of Python: variables, if, for and while, lists, dicts, text methods, f-strings, "
    "len, range, sorted, min, max, sum, enumerate, zip, str, int, print and return. Each tool is a function with its "
    "own name and arguments, by name or in order, e.g. text = read_file(path=\"app.py\") or read_file(\"app.py\"); "
    "it returns the tool's result as text. No import, def, class, try or attributes other than text, list and dict "
    "methods. Every call is checked and asked about exactly as if you had made it yourself, and one that isn't "
    "allowed stops the script. Only what the script returns or prints comes back, with a short list of its calls. "
    "Example:\nfound = []\nfor path in [\"a.py\", \"b.py\"]:\n    if \"TODO\" in read_file(path):\n"
    "        found.append(path)\nreturn found")
DEFINITION = tools.function(TOOL, DESCRIPTION, {SCRIPT_KEY: {**tools.TEXT, "description": "the script"}},
                            [SCRIPT_KEY])
PLAIN_CONSTANTS = (str, int, float, bool, type(None))
SCALARS = (str, int, float, bool, type(None))
NUMBERS = (int, float, bool)
HASH_MODULUS = sys.hash_info.modulus
PYTHON_HINT = re.compile(r";\s*use sys\..*$")
TEXT_METHODS = frozenset({"lower", "upper", "strip", "lstrip", "rstrip", "split", "rsplit", "splitlines",
                          "startswith", "endswith", "find", "rfind", "index", "rindex", "count", "replace", "join",
                          "isdigit", "isalpha", "isalnum", "isspace", "isupper", "islower", "title", "capitalize",
                          "partition", "rpartition", "removeprefix", "removesuffix"})
LIST_METHODS = frozenset({"append", "extend", "insert", "pop", "index", "count", "reverse", "sort", "copy", "clear",
                          "remove"})
DICT_METHODS = frozenset({"get", "keys", "values", "items", "pop", "setdefault", "update", "copy", "clear"})
METHODS = {str: TEXT_METHODS, list: LIST_METHODS, dict: DICT_METHODS}
ALL_METHODS = TEXT_METHODS | LIST_METHODS | DICT_METHODS
METHOD_HINTS = {"format": "; use an f-string", "format_map": "; use an f-string"}
COMPARING_METHODS = {(list, "index"), (list, "count"), (list, "sort"), (list, "remove")}
ALLOWED_SYNTAX = (
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.If, ast.For, ast.While, ast.Break, ast.Continue, ast.Return,
    ast.Pass, ast.Name, ast.Load, ast.Store, ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.BinOp, ast.UnaryOp,
    ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.keyword, ast.Attribute, ast.Subscript, ast.Slice,
    ast.JoinedStr, ast.FormattedValue, ast.ListComp, ast.DictComp, ast.comprehension,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot)
TARGETS = (ast.Name, ast.Subscript, ast.Tuple, ast.List)
CONVERSIONS = (-1, ord("s"), ord("r"))
BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
          ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
COMPARING = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
             ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Is: operator.is_, ast.IsNot: operator.is_not,
             ast.In: lambda left, right: left in right, ast.NotIn: lambda left, right: left not in right}
PYTHON_PROBLEMS = (TypeError, ValueError, KeyError, IndexError, ZeroDivisionError, OverflowError, MemoryError,
                   RecursionError, AttributeError)
NODE_WORDS = {ast.Import: "import", ast.ImportFrom: "import", ast.FunctionDef: "def", ast.AsyncFunctionDef: "def",
              ast.ClassDef: "class", ast.Lambda: "lambda", ast.Try: "try", ast.With: "with", ast.Raise: "raise",
              ast.Global: "global", ast.Nonlocal: "nonlocal", ast.Delete: "del", ast.Assert: "assert",
              ast.NamedExpr: ":=", ast.Starred: "* unpacking", ast.Set: "a set", ast.SetComp: "a set",
              ast.GeneratorExp: "a generator expression", ast.Yield: "yield", ast.Await: "await",
              ast.LShift: "<<", ast.RShift: ">>", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^", ast.Invert: "~",
              ast.MatMult: "@"}


@dataclass(frozen=True)
class Limits:
    source_chars: int = 8_000
    syntax_nodes: int = 2_000
    syntax_depth: int = 40
    steps: int = 1_000_000
    loop_rounds: int = 10_000
    tool_calls: int = 30
    own_seconds: float = 5.0
    text_chars: int = 500_000
    items: int = 50_000
    walk_nodes: int = 100_000
    walk_chars: int = 2_000_000
    int_bits: int = 256
    nesting: int = 50
    round_digits: int = 20
    printed_chars: int = 4_000


@dataclass
class Outcome:
    value: object = None
    returned: bool = False
    printed: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    problem: str = ""
    refusal: str = ""
    refused_call: str = ""
    line: int = 0


class ScriptError(Exception):
    def __init__(self, problem: str, line: int = 0):
        super().__init__(problem)
        self.problem = problem
        self.line = line


class ScriptRefused(Exception):
    def __init__(self, refusal: str, call: str):
        super().__init__(refusal)
        self.refusal = refusal
        self.call = call


class Breaking(Exception):
    pass


class Continuing(Exception):
    pass


class Returning(Exception):
    def __init__(self, value):
        super().__init__()
        self.value = value


def script_of(arguments: dict) -> str:
    for key in (SCRIPT_KEY, *SCRIPT_ALIASES):
        if key in arguments:
            found = arguments[key]
            if not isinstance(found, str):
                raise ScriptError(f"{SCRIPT_KEY} should be text")
            return found
    raise ScriptError(f"{TOOL} needs a {SCRIPT_KEY}")


def node_word(node: ast.AST) -> str:
    return NODE_WORDS.get(type(node), type(node).__name__)


def refuse_syntax(line: int, problem: str) -> None:
    raise ScriptError(problem, line)


def check_node(node: ast.AST, method_calls: set[int], line: int) -> None:
    if not isinstance(node, ALLOWED_SYNTAX):
        refuse_syntax(line, f"{node_word(node)} isn't allowed in a script")
    if isinstance(node, ast.Name) and node.id.startswith("_"):
        refuse_syntax(line, "names starting with _ aren't allowed in a script")
    if isinstance(node, ast.Attribute) and (id(node) not in method_calls or node.attr not in ALL_METHODS):
        refuse_syntax(line, f"only text, list and dict methods can follow a dot, not .{node.attr}"
                            f"{METHOD_HINTS.get(node.attr, '')}")
    if isinstance(node, ast.Constant) and type(node.value) not in PLAIN_CONSTANTS:
        refuse_syntax(line, f"{type(node.value).__name__} values aren't allowed in a script")
    if isinstance(node, ast.Call) and not isinstance(node.func, (ast.Name, ast.Attribute)):
        refuse_syntax(line, "only functions and tools can be called, by their names")
    if isinstance(node, ast.keyword) and node.arg is None:
        refuse_syntax(line, "** unpacking isn't allowed in a script")
    if isinstance(node, ast.Dict) and any(key is None for key in node.keys):
        refuse_syntax(line, "** unpacking isn't allowed in a script")
    if isinstance(node, (ast.For, ast.While)) and node.orelse:
        refuse_syntax(line, "else after a loop isn't allowed in a script")
    if isinstance(node, ast.comprehension) and node.is_async:
        refuse_syntax(line, "async isn't allowed in a script")
    if isinstance(node, ast.FormattedValue) and node.conversion not in CONVERSIONS:
        refuse_syntax(line, "only !s and !r conversions are allowed in an f-string")
    if isinstance(node, ast.Assign) and not all(isinstance(target, TARGETS) for target in node.targets):
        refuse_syntax(line, "only names, items and lists of names can be assigned to")
    if isinstance(node, ast.AugAssign) and not isinstance(node.target, (ast.Name, ast.Subscript)):
        refuse_syntax(line, "only a name or an item can be changed with an operator")


def checked_tree(tree: ast.Module, limits: Limits) -> ast.Module:
    method_calls: set[int] = set()
    waiting, counted = [(tree, 1, 0)], 0
    while waiting:
        node, depth, line = waiting.pop()
        line = getattr(node, "lineno", line)
        counted += 1
        if counted > limits.syntax_nodes:
            raise ScriptError(f"the script is too long (more than {limits.syntax_nodes} pieces)")
        if depth > limits.syntax_depth:
            refuse_syntax(line, f"the script nests too deeply (more than {limits.syntax_depth} levels)")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            method_calls.add(id(node.func))
        check_node(node, method_calls, line)
        waiting.extend((child, depth + 1, line) for child in reversed(list(ast.iter_child_nodes(node))))
    return tree


def parsed(source: str, limits: Limits) -> ast.Module:
    if not source.strip():
        raise ScriptError("the script is empty")
    if len(source) > limits.source_chars:
        raise ScriptError(f"the script is longer than {limits.source_chars} characters")
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as error:
        raise ScriptError(f"it isn't valid ({error.msg})", error.lineno or 0) from None
    except (ValueError, RecursionError, MemoryError) as error:
        raise ScriptError(f"it couldn't be read ({error})") from None
    return checked_tree(tree, limits)


def as_plain(value):
    if isinstance(value, tuple):
        return list(value)
    return value


def json_safe(value):
    return json.loads(json.dumps(value))


def check_key(key) -> None:
    if not isinstance(key, SCALARS):
        raise ScriptError("dict keys must be text, numbers, true, false or None")
    if isinstance(key, int) and abs(key) >= HASH_MODULUS:
        raise ScriptError(f"a whole number this big can't be a dict key (it must be under {HASH_MODULUS})")


def bound_names(generators: list[ast.comprehension]) -> set[str]:
    return {node.id for generator in generators for node in ast.walk(generator.target)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}


def first_chars(pieces, room: int) -> tuple[str, bool]:
    kept, left = [], room
    for piece in pieces:
        if len(piece) > left:
            kept.append(piece[:left])
            return "".join(kept), True
        kept.append(piece)
        left -= len(piece)
    return "".join(kept), False


class Interpreter:
    def __init__(self, tool_parameters: dict[str, list[str]], call_tool: Callable[[str, dict], tuple[str, bool]],
                 describe: Callable[[str, dict, str], str], blocked: frozenset[str] = frozenset(),
                 limits: Limits = Limits(), clock: Callable[[], float] = time.monotonic):
        self.tool_parameters = tool_parameters
        self.call_tool = call_tool
        self.describe = describe
        self.blocked = blocked
        self.limits = limits
        self.clock = clock
        self.variables: dict[str, object] = {}
        self.outcome = Outcome()
        self.steps = 0
        self.rounds = 0
        self.tool_seconds = 0.0
        self.started = clock()
        self.printed_chars = 0
        self.line = 0
        self.last_value = None
        self.builtins = {"len": self.length, "str": self.text, "int": self.whole, "float": self.fraction,
                         "bool": self.truth, "list": self.listed, "dict": self.mapping, "range": self.numbers,
                         "min": self.smallest, "max": self.largest, "sum": self.total, "sorted": self.in_order,
                         "abs": self.size_of, "round": self.rounded, "enumerate": self.numbered, "zip": self.paired,
                         "any": self.any_true, "all": self.all_true, "print": self.printed,
                         BY_NAME: self.by_name}

    def run(self, source: str) -> Outcome:
        try:
            value, returned = self.finished(parsed(source, self.limits))
            self.walked(value)
            self.outcome.value, self.outcome.returned = value, returned
        except ScriptError as error:
            self.outcome.problem, self.outcome.line = error.problem, error.line or self.line
        except ScriptRefused as refused:
            self.outcome.refusal, self.outcome.refused_call, self.outcome.line = refused.refusal, refused.call, self.line
        return self.outcome

    def finished(self, tree: ast.Module) -> tuple[object, bool]:
        try:
            self.execute(tree.body)
        except Returning as returned:
            return returned.value, True
        except (Breaking, Continuing):
            raise ScriptError("break and continue only work inside a loop", self.line) from None
        ends_with_a_value = bool(tree.body) and isinstance(tree.body[-1], ast.Expr)
        return (self.last_value if ends_with_a_value else None), False

    def tick(self, node: ast.AST) -> None:
        self.line = getattr(node, "lineno", self.line)
        self.charge(1)
        if self.clock() - self.started - self.tool_seconds > self.limits.own_seconds:
            raise ScriptError(f"it ran for more than {self.limits.own_seconds:g} seconds of its own time")

    def charge(self, units: int) -> None:
        self.steps += units
        if self.steps > self.limits.steps:
            raise ScriptError(f"it did more than {self.limits.steps} steps of work")

    def next_round(self) -> None:
        self.rounds += 1
        if self.rounds > self.limits.loop_rounds:
            raise ScriptError(f"its loops ran more than {self.limits.loop_rounds} rounds in all")

    def kept(self, value):
        value = as_plain(value)
        if isinstance(value, str):
            if len(value) > self.limits.text_chars:
                raise ScriptError(f"a text grew past {self.limits.text_chars} characters")
            self.charge(len(value) // CHARS_PER_STEP)
        elif isinstance(value, (list, dict)):
            if len(value) > self.limits.items:
                raise ScriptError(f"a list or dict grew past {self.limits.items} items")
            self.charge(len(value))
        elif isinstance(value, int) and not isinstance(value, bool):
            if value.bit_length() > self.limits.int_bits:
                raise ScriptError(f"a number grew past {self.limits.int_bits} bits")
        elif not isinstance(value, (float, bool, type(None))):
            raise ScriptError(f"a script can't hold a {type(value).__name__}")
        return value

    def walked(self, *values) -> None:
        waiting, nodes, chars = [(value, 1) for value in values], 0, 0
        while waiting:
            item, depth = waiting.pop()
            nodes += 1
            if nodes > self.limits.walk_nodes:
                raise ScriptError(f"a value is too big to use whole (more than {self.limits.walk_nodes} parts, "
                                  "or it holds itself)")
            if depth > self.limits.nesting:
                raise ScriptError(f"a value nests more than {self.limits.nesting} levels deep")
            if isinstance(item, str):
                chars += len(item)
                if chars > self.limits.walk_chars:
                    raise ScriptError(f"a value is too big to use whole (more than {self.limits.walk_chars} "
                                      "characters)")
            elif isinstance(item, (list, dict)):
                inner = [*item.keys(), *item.values()] if isinstance(item, dict) else item
                waiting.extend((part, depth + 1) for part in inner)
        self.charge(nodes + chars // CHARS_PER_STEP)

    def shown(self, value) -> str:
        if isinstance(value, str):
            return value
        self.walked(value)
        return repr(value) if isinstance(value, (list, dict)) else str(value)

    def execute(self, statements: list[ast.stmt]) -> None:
        for statement in statements:
            self.tick(statement)
            self.statement(statement)

    def statement(self, node: ast.stmt) -> None:
        if isinstance(node, ast.Expr):
            self.last_value = self.value_of(node.value)
        elif isinstance(node, ast.Assign):
            value = self.value_of(node.value)
            for target in node.targets:
                self.assign(target, value)
        elif isinstance(node, ast.AugAssign):
            self.changed(node)
        elif isinstance(node, ast.If):
            self.execute(node.body if self.is_true(self.value_of(node.test)) else node.orelse)
        elif isinstance(node, ast.For):
            self.loop_over(node)
        elif isinstance(node, ast.While):
            self.loop_while(node)
        elif isinstance(node, ast.Return):
            raise Returning(self.value_of(node.value) if node.value is not None else None)
        elif isinstance(node, ast.Break):
            raise Breaking()
        elif isinstance(node, ast.Continue):
            raise Continuing()

    def changed(self, node: ast.AugAssign) -> None:
        if isinstance(node.target, ast.Name):
            current = self.named(node.target.id)
            self.store(node.target.id, self.binary(node.op, current, self.value_of(node.value)))
            return
        container = self.value_of(node.target.value)
        if not isinstance(container, (list, dict)) or isinstance(node.target.slice, ast.Slice):
            raise ScriptError("only an item of a list or dict can be changed with an operator")
        key = self.value_of(node.target.slice)
        if isinstance(container, dict):
            check_key(key)
        try:
            current = container[key]
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None
        self.put(container, key, self.binary(node.op, current, self.value_of(node.value)))

    def is_true(self, value) -> bool:
        return bool(value)

    def loop_over(self, node: ast.For) -> None:
        for item in self.iterated(self.value_of(node.iter)):
            self.next_round()
            self.assign(node.target, item)
            try:
                self.execute(node.body)
            except Breaking:
                return
            except Continuing:
                continue

    def loop_while(self, node: ast.While) -> None:
        while self.is_true(self.value_of(node.test)):
            self.next_round()
            try:
                self.execute(node.body)
            except Breaking:
                return
            except Continuing:
                continue

    def iterated(self, value):
        if isinstance(value, str):
            return value
        if isinstance(value, (list, dict)):
            return self.kept(list(value))
        raise ScriptError(f"a {type(value).__name__} can't be looped over")

    def assign(self, target: ast.expr, value) -> None:
        if isinstance(target, ast.Name):
            self.store(target.id, value)
        elif isinstance(target, ast.Subscript):
            self.set_item(target, value)
        else:
            parts = list(self.iterated(value))
            if len(parts) != len(target.elts):
                raise ScriptError(f"{len(parts)} values can't be shared out to {len(target.elts)} names")
            for part_target, part in zip(target.elts, parts):
                self.assign(part_target, part)

    def store(self, name: str, value) -> None:
        if name in self.builtins or name in self.tool_parameters or name in self.blocked:
            raise ScriptError(f"{name} is a function here, so it can't be used as a name")
        self.variables[name] = value

    def set_item(self, target: ast.Subscript, value) -> None:
        container = self.value_of(target.value)
        if not isinstance(container, (list, dict)):
            raise ScriptError(f"items of a {type(container).__name__} can't be set")
        self.put(container, self.value_of(target.slice), value)

    def put(self, container, key, value) -> None:
        if isinstance(container, dict):
            check_key(key)
        try:
            container[key] = value
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None
        self.kept_size(container)

    def kept_size(self, container) -> None:
        if len(container) > self.limits.items:
            raise ScriptError(f"a list or dict grew past {self.limits.items} items")

    def item_of(self, node: ast.Subscript):
        container = self.value_of(node.value)
        if isinstance(node.slice, ast.Slice):
            return self.sliced(container, node.slice)
        key = self.value_of(node.slice)
        if not isinstance(container, (str, list, dict)):
            raise ScriptError(f"a {type(container).__name__} has no items")
        try:
            return container[key]
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def sliced(self, container, part: ast.Slice):
        if not isinstance(container, (str, list)):
            raise ScriptError(f"a {type(container).__name__} can't be sliced")
        bounds = [self.value_of(bound) if bound is not None else None for bound in (part.lower, part.upper, part.step)]
        if not all(bound is None or (isinstance(bound, int) and not isinstance(bound, bool)) for bound in bounds):
            raise ScriptError("slice bounds must be whole numbers")
        try:
            return self.kept(container[slice(*bounds)])
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def value_of(self, node: ast.expr):
        self.tick(node)
        if isinstance(node, ast.Constant):
            return self.kept(node.value)
        if isinstance(node, ast.Name):
            return self.named(node.id)
        if isinstance(node, (ast.List, ast.Tuple)):
            return self.kept([self.value_of(element) for element in node.elts])
        if isinstance(node, ast.Dict):
            return self.dict_of(node)
        if isinstance(node, ast.BinOp):
            return self.binary(node.op, self.value_of(node.left), self.value_of(node.right))
        if isinstance(node, ast.UnaryOp):
            return self.unary(node.op, self.value_of(node.operand))
        if isinstance(node, ast.BoolOp):
            return self.either(node)
        if isinstance(node, ast.Compare):
            return self.compared(node)
        if isinstance(node, ast.IfExp):
            return self.value_of(node.body if self.is_true(self.value_of(node.test)) else node.orelse)
        if isinstance(node, ast.Subscript):
            return self.item_of(node)
        if isinstance(node, ast.Call):
            return self.called(node)
        if isinstance(node, ast.JoinedStr):
            return self.kept(self.joined([self.formatted(part) for part in node.values]))
        if isinstance(node, ast.ListComp):
            return self.list_made(node)
        if isinstance(node, ast.DictComp):
            return self.dict_made(node)
        raise ScriptError(f"{node_word(node)} isn't allowed here")

    def named(self, name: str):
        if name in self.variables:
            return self.variables[name]
        if name in self.builtins or name in self.tool_parameters:
            raise ScriptError(f"{name} is a function: call it with ()")
        raise ScriptError(f"{name} isn't set")

    def dict_of(self, node: ast.Dict) -> dict:
        made = {}
        for key_node, value_node in zip(node.keys, node.values):
            key = self.value_of(key_node)
            self.set_key(made, key, self.value_of(value_node))
        return self.kept(made)

    def set_key(self, made: dict, key, value) -> None:
        check_key(key)
        made[key] = value
        self.kept_size(made)

    def binary(self, op: ast.operator, left, right):
        self.check_growth(op, left, right)
        try:
            return self.kept(BINARY[type(op)](left, right))
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def check_growth(self, op: ast.operator, left, right) -> None:
        if isinstance(op, ast.Add) and type(left) is type(right) and isinstance(left, (str, list)):
            self.check_length(left, len(left) + len(right))
        elif isinstance(op, ast.Mult):
            self.check_repeat(left, right)
            self.check_repeat(right, left)
        elif isinstance(op, ast.Pow):
            self.check_power(left, right)
        elif isinstance(op, ast.Mod) and isinstance(left, str):
            raise ScriptError("% on text isn't allowed in a script; use an f-string")

    def check_length(self, sample, length: int) -> None:
        most = self.limits.text_chars if isinstance(sample, str) else self.limits.items
        if length > most:
            raise ScriptError(f"a {'text' if isinstance(sample, str) else 'list'} would grow past {most} "
                              f"{'characters' if isinstance(sample, str) else 'items'}")

    def check_repeat(self, sequence, count) -> None:
        if isinstance(sequence, (str, list)) and isinstance(count, int):
            self.check_length(sequence, len(sequence) * max(count, 0))

    def check_power(self, base, exponent) -> None:
        if not (isinstance(base, int) and isinstance(exponent, int)) or exponent <= 0 or abs(base) <= 1:
            return
        if exponent > self.limits.int_bits or abs(base).bit_length() * exponent > self.limits.int_bits * 2:
            raise ScriptError(f"a number would grow past {self.limits.int_bits} bits")

    def unary(self, op: ast.unaryop, value):
        if isinstance(op, ast.Not):
            return not self.is_true(value)
        if not isinstance(value, NUMBERS):
            raise ScriptError(f"{'-' if isinstance(op, ast.USub) else '+'} only works on numbers")
        return self.kept(-value if isinstance(op, ast.USub) else +value)

    def either(self, node: ast.BoolOp):
        found = None
        for part in node.values:
            found = self.value_of(part)
            if isinstance(node.op, ast.And) and not self.is_true(found):
                return found
            if isinstance(node.op, ast.Or) and self.is_true(found):
                return found
        return found

    def compared(self, node: ast.Compare) -> bool:
        left = self.value_of(node.left)
        for op, right_node in zip(node.ops, node.comparators):
            right = self.value_of(right_node)
            if not self.holds(op, left, right):
                return False
            left = right
        return True

    def holds(self, op: ast.cmpop, left, right) -> bool:
        if isinstance(left, (list, dict)) or isinstance(right, (list, dict)):
            self.walked(left, right)
        elif isinstance(left, str) and isinstance(right, str):
            self.charge((len(left) + len(right)) // CHARS_PER_STEP)
        try:
            return bool(COMPARING[type(op)](left, right))
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def formatted(self, part: ast.expr) -> str:
        if isinstance(part, ast.Constant):
            return str(part.value)
        value = self.value_of(part.value)
        if part.conversion == ord("r"):
            self.walked(value)
            shown = repr(value)
        else:
            shown = self.shown(value)
        if part.format_spec is None:
            return shown
        spec = self.joined([self.formatted(piece) for piece in part.format_spec.values])
        if not FORMAT_SPEC.fullmatch(spec) or not isinstance(value, SCALARS):
            raise ScriptError(f"the format {spec!r} isn't allowed in a script")
        try:
            return format(value if part.conversion == -1 else shown, spec)
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def joined(self, pieces: list[str]) -> str:
        self.check_length("", sum(len(piece) for piece in pieces))
        return "".join(pieces)

    def in_own_scope(self, generators: list[ast.comprehension], make) -> None:
        names = bound_names(generators)
        outside = {name: self.variables[name] for name in names if name in self.variables}
        try:
            self.comprehended(generators, make)
        finally:
            for name in names:
                self.variables.pop(name, None)
            self.variables.update(outside)

    def comprehended(self, generators: list[ast.comprehension], make) -> None:
        first, rest = generators[0], generators[1:]
        for item in self.iterated(self.value_of(first.iter)):
            self.next_round()
            self.assign(first.target, item)
            if not all(self.is_true(self.value_of(condition)) for condition in first.ifs):
                continue
            if rest:
                self.comprehended(rest, make)
            else:
                make()

    def list_made(self, node: ast.ListComp) -> list:
        made = []

        def add() -> None:
            made.append(self.value_of(node.elt))
            self.kept_size(made)

        self.in_own_scope(node.generators, add)
        return self.kept(made)

    def dict_made(self, node: ast.DictComp) -> dict:
        made = {}

        def add() -> None:
            key = self.value_of(node.key)
            self.set_key(made, key, self.value_of(node.value))

        self.in_own_scope(node.generators, add)
        return self.kept(made)

    def arguments_of(self, node: ast.Call) -> tuple[list, dict]:
        given = [self.value_of(argument) for argument in node.args]
        named = {}
        for keyword in node.keywords:
            if keyword.arg.startswith("_"):
                raise ScriptError("argument names starting with _ aren't allowed")
            named[keyword.arg] = self.value_of(keyword.value)
        return given, named

    def called(self, node: ast.Call):
        if isinstance(node.func, ast.Attribute):
            return self.method_called(node)
        if not isinstance(node.func, ast.Name):
            raise ScriptError("only functions and tools can be called, by their names")
        name = node.func.id
        if name in self.blocked:
            raise ScriptError(f"{name} can't be called from a script")
        if name not in self.builtins and name not in self.tool_parameters:
            raise ScriptError(f"there is no function or tool called {name} here. Tools: "
                              f"{', '.join(sorted(self.tool_parameters)) or 'none'}")
        given, named = self.arguments_of(node)
        if name not in self.builtins:
            return self.used(name, self.tool_arguments(name, given, named))
        try:
            return self.kept(self.builtins[name](*given, **named))
        except TypeError:
            raise ScriptError(f"{name} can't take those arguments") from None
        except PYTHON_PROBLEMS as error:
            raise ScriptError(f"{name}: {problem_text(error)}") from None

    def tool_arguments(self, name: str, given: list, named: dict) -> dict:
        parameters = self.tool_parameters[name]
        if len(given) > len(parameters):
            raise ScriptError(f"{name} takes at most {len(parameters)} arguments in order "
                              f"({', '.join(parameters) or 'none'})")
        arguments = dict(zip(parameters, given))
        for key, value in named.items():
            if key in arguments:
                raise ScriptError(f"{name} got {key} twice")
            arguments[key] = value
        return arguments

    def by_name(self, name, arguments=None, **named):
        if not isinstance(name, str):
            raise ScriptError(f"{BY_NAME} needs a tool name as text")
        if name in self.blocked or name not in self.tool_parameters:
            raise ScriptError(f"{name} can't be called from a script" if name in self.blocked or name == BY_NAME
                              else f"there is no tool called {name} here")
        if arguments is not None and not isinstance(arguments, dict):
            raise ScriptError(f"{BY_NAME} takes the arguments as a dict")
        return self.used(name, {**(arguments or {}), **named})

    def used(self, name: str, arguments: dict) -> str:
        if len(self.outcome.calls) >= self.limits.tool_calls:
            raise ScriptError(f"it called more than {self.limits.tool_calls} tools")
        self.walked(arguments)
        sent = json_safe(arguments)
        began = self.clock()
        try:
            result, refused = self.call_tool(name, sent)
        finally:
            self.tool_seconds += self.clock() - began
        self.outcome.calls.append(self.describe(name, sent, result))
        if refused:
            raise ScriptRefused(result, self.describe(name, sent, None))
        return self.kept(str(result))

    def method_called(self, node: ast.Call):
        receiver = self.value_of(node.func.value)
        name = node.func.attr
        if name not in METHODS.get(type(receiver), ()):
            raise ScriptError(f"a {type(receiver).__name__} has no method {name} here")
        given, named = self.arguments_of(node)
        if isinstance(receiver, dict):
            given, named = self.dict_arguments(name, given, named)
        if (type(receiver), name) in COMPARING_METHODS:
            self.walked(receiver, *given)
        self.check_method_growth(receiver, name, given)
        try:
            result = getattr(receiver, name)(*given, **named)
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None
        if isinstance(receiver, (list, dict)):
            self.kept_size(receiver)
        return self.kept(self.plain_result(receiver, name, result))

    def plain_result(self, receiver, name: str, result):
        if isinstance(receiver, dict) and name in ("keys", "values"):
            return list(result)
        if isinstance(receiver, dict) and name == "items":
            return [[key, value] for key, value in result]
        return as_plain(result)

    def dict_arguments(self, name: str, given: list, named: dict) -> tuple[list, dict]:
        if name in ("get", "pop", "setdefault") and given:
            check_key(given[0])
        if name != "update":
            return given, named
        if len(given) > 1:
            raise ScriptError("update takes one dict or list of [key, value] pairs")
        return [self.mapping(*given, **named)], {}

    def check_method_growth(self, receiver, name: str, given: list) -> None:
        if isinstance(receiver, str) and name == "replace" and len(given) >= 2:
            self.check_replace(receiver, given)
        elif isinstance(receiver, str) and name == "join" and given:
            self.check_join(receiver, given[0])
        elif isinstance(receiver, list) and name in ("append", "insert"):
            self.check_length(receiver, len(receiver) + 1)
        elif isinstance(receiver, list) and name == "extend" and given and isinstance(given[0], (str, list, dict)):
            self.check_length(receiver, len(receiver) + len(given[0]))

    def check_replace(self, text: str, given: list) -> None:
        old, new = given[0], given[1]
        if not isinstance(old, str) or not isinstance(new, str):
            return
        times = text.count(old)
        if len(given) > 2 and isinstance(given[2], int) and given[2] >= 0:
            times = min(times, given[2])
        self.check_length(text, len(text) + times * (len(new) - len(old)))

    def check_join(self, joiner: str, parts) -> None:
        if isinstance(parts, str):
            chars = len(parts)
        elif isinstance(parts, (list, dict)) and all(isinstance(part, str) for part in parts):
            chars = sum(len(part) for part in parts)
        else:
            return
        self.check_length(joiner, chars + len(joiner) * max(len(parts) - 1, 0))

    def length(self, value) -> int:
        if not isinstance(value, (str, list, dict)):
            raise ScriptError(f"a {type(value).__name__} has no length")
        return len(value)

    def text(self, value="") -> str:
        return self.shown(value)

    def whole(self, value=0, base=None) -> int:
        try:
            return int(value) if base is None else int(value, base)
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def fraction(self, value=0.0) -> float:
        try:
            return float(value)
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def truth(self, value=False) -> bool:
        return self.is_true(value)

    def listed(self, value=None) -> list:
        if value is None:
            return []
        if isinstance(value, str):
            self.check_length([], len(value))
        if not isinstance(value, (str, list, dict)):
            raise ScriptError(f"a {type(value).__name__} can't be made into a list")
        return list(value)

    def mapping(self, value=None, /, **named) -> dict:
        if not isinstance(value, (dict, list, type(None))):
            raise ScriptError("dict needs a dict or a list of [key, value] pairs")
        made = {}
        pairs = value.items() if isinstance(value, dict) else value if value is not None else []
        for pair in pairs:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ScriptError("dict needs a dict or a list of [key, value] pairs")
            self.set_key(made, pair[0], pair[1])
        for key, item in named.items():
            self.set_key(made, key, item)
        return made

    def numbers(self, *bounds) -> list:
        if not 1 <= len(bounds) <= 3 or not all(isinstance(bound, int) for bound in bounds):
            raise ScriptError("range takes 1 to 3 whole numbers")
        try:
            span = range(*bounds)
            self.check_length([], len(span))
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None
        return list(span)

    def compared_list(self, given: tuple, name: str) -> list:
        values = given[0] if len(given) == 1 else list(given)
        if not isinstance(values, (str, list, dict)):
            raise ScriptError(f"{name} needs a list")
        self.walked(values)
        return list(values)

    def smallest(self, *given):
        try:
            return min(self.compared_list(given, "min"))
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def largest(self, *given):
        try:
            return max(self.compared_list(given, "max"))
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def total(self, values, start=0):
        if not isinstance(values, list) or not all(isinstance(item, NUMBERS) for item in [*values, start]):
            raise ScriptError("sum adds up a list of numbers")
        found = start
        for item in values:
            found = self.kept(found + item)
        return found

    def in_order(self, values, reverse=False) -> list:
        listed = self.compared_list((values,), "sorted")
        try:
            return sorted(listed, reverse=self.is_true(reverse))
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def size_of(self, value):
        if not isinstance(value, NUMBERS):
            raise ScriptError("abs needs a number")
        return abs(value)

    def rounded(self, value, digits=None):
        if not isinstance(value, NUMBERS) or not (digits is None or isinstance(digits, int)):
            raise ScriptError("round needs a number and whole digits")
        if digits is not None and abs(digits) > self.limits.round_digits:
            raise ScriptError(f"round takes at most {self.limits.round_digits} digits")
        try:
            return round(value) if digits is None else round(value, digits)
        except PYTHON_PROBLEMS as error:
            raise ScriptError(problem_text(error)) from None

    def numbered(self, values, start=0) -> list:
        if not isinstance(start, int):
            raise ScriptError("enumerate starts at a whole number")
        items = self.iterated(values)
        self.check_length([], len(items))
        return [[start + position, item] for position, item in enumerate(items)]

    def paired(self, *lists) -> list:
        each = [self.iterated(one) for one in lists]
        self.check_length([], min((len(one) for one in each), default=0))
        return [list(group) for group in zip(*each)]

    def any_true(self, values) -> bool:
        return any(self.is_true(item) for item in self.iterated(values))

    def all_true(self, values) -> bool:
        return all(self.is_true(item) for item in self.iterated(values))

    def printed(self, *values, sep=" ", end="\n") -> None:
        if not isinstance(sep, str) or not isinstance(end, str):
            raise ScriptError("sep and end should be text")
        room = self.limits.printed_chars - self.printed_chars
        if room <= 0:
            return None
        line, is_cut = first_chars(self.print_pieces(values, sep, end.removesuffix("\n")), room)
        kept = line + "\n" + PRINTED_CUT if is_cut else line
        self.printed_chars += len(kept)
        self.outcome.printed.append(kept)
        return None

    def print_pieces(self, values: tuple, sep: str, end: str):
        for position, value in enumerate(values):
            if position:
                yield sep
            yield self.shown(value)
        yield end


def problem_text(error: BaseException) -> str:
    if isinstance(error, KeyError):
        return f"there is no key {error.args[0]!r}" if error.args else "a key is missing"
    if isinstance(error, RecursionError):
        return "it nested too deeply"
    if isinstance(error, MemoryError):
        return "it ran out of memory"
    if isinstance(error, OverflowError) and len(error.args) == 2 and isinstance(error.args[0], int):
        return "a number grew too big"
    return PYTHON_HINT.sub("", str(error)) or type(error).__name__


def run(source: str, tool_parameters: dict[str, list[str]], call_tool, describe, blocked: frozenset[str] = frozenset(),
        limits: Limits = Limits(), clock=time.monotonic) -> Outcome:
    return Interpreter(tool_parameters, call_tool, describe, blocked, limits, clock).run(source)


def value_text(outcome: Outcome, room: int) -> str:
    if not outcome.returned and outcome.value is None:
        return NOTHING_RETURNED
    value = outcome.value
    shown = value if isinstance(value, str) else repr(value)
    return f"{RETURNED_LEAD}\n{tools.clipped(shown, room)}"


def calls_text(outcome: Outcome) -> str:
    if not outcome.calls:
        return NO_CALLS
    return "\n".join([CALLS_LEAD.format(count=len(outcome.calls)), *(f"- {call}" for call in outcome.calls)])


def result_text(outcome: Outcome, room: int) -> str:
    calls = calls_text(outcome)
    printed = f"{PRINTED_LEAD}\n" + "\n".join(outcome.printed) if outcome.printed else ""
    if outcome.refusal:
        head = f"{outcome.refusal}\n{STOPPED_REFUSED.format(line=outcome.line, call=outcome.refused_call)}"
    elif outcome.problem:
        head = STOPPED_ERROR.format(line=outcome.line, problem=outcome.problem)
    else:
        head = value_text(outcome, max(room - len(calls) - len(printed), room // 2))
    return "\n\n".join(part for part in (head, printed, calls) if part)


def summary_line(result: str) -> str:
    if not result.startswith((RETURNED_LEAD, NOTHING_RETURNED)):
        return next((line.strip() for line in result.splitlines() if line.strip()), "")
    counted = CALLS_COUNT.search(result)
    count = int(counted.group(1)) if counted else 0
    lead = "answered" if result.startswith(RETURNED_LEAD) else "finished"
    return f"{lead} after {count} tool call{'' if count == 1 else 's'}"


def shown_lines(script: str) -> list[str]:
    lines = script.splitlines()
    kept = lines[:SHOWN_SCRIPT_LINES]
    more = len(lines) - len(kept)
    return kept + ([f"... {more} more lines"] if more > 0 else [])
