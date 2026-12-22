import math
import os
import re
import threading
from collections import Counter, deque
from dataclasses import dataclass
from pathlib import Path

from arty_cli import own_files, repomap, tools
from arty_cli.secret_files import SECRET_HOME_FOLDERS, is_secret_name

DEFAULT_DEPTH = 2
MAX_DEPTH = 4
MAX_TEST_DEPTH = 6
MAX_REACHED_NODES = 3000
MAX_IMPACT_LINES = 60
MAX_CALLERS_PER_NODE = 12
MAX_FILE_SUMMARY = 40
MAX_SAMPLES_PER_DEFINITION = 3
MAX_TARGETS = 5
MAX_EXACT_MATCHES = 25
MAX_DEFINITION_MATCHES = 10
MAX_MEANING_MATCHES = 12
MAX_SEARCHED_FILES = 20_000
MAX_SHOWN_LINE_CHARS = 160
MAX_DYNAMIC_FILES_NAMED = 3
TEST_WEIGHT = 0.7
BM25_K1 = 1.5
BM25_B = 0.75
NAME_WEIGHT = 3
ANY_FOLDERS = "**"
MAX_RULE_SEGMENTS = 64
MAX_RULES_PER_FILE = 2000
MAX_GITIGNORE_BYTES = 256 * 1024
REGEX_ALTERNATIVE_BUDGET = 40_000_000
GLOB_CHARACTERS = "*?["
MAX_ANCESTORS = 50
MAX_RULE_DOUBLE_STARS = 8
IGNORE_WORK_BUDGET = 200_000
IGNORE_BUDGET_NOTE = ("Some .gitignore rules were too costly to check fully and were skipped, so some ignored files may be "
                      "listed and some files may be missing.")
MODULE_FILE = "<module>"
FILE_AND_LINE = re.compile(r"^(.+):(\d+)$")
IDENTIFIER_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
STOP_WORDS = {"the", "a", "an", "of", "by", "to", "in", "for", "and", "or", "is", "are", "with", "from", "that", "this",
              "it", "on", "at", "as", "be", "how", "what", "where", "which", "do", "does", "when", "my", "me", "all"}
UNSEARCHED_FOLDERS = {".arty", *(name for name in SECRET_HOME_FOLDERS if "/" not in name)}
EXACT = "exact"
LIKELY = "likely"
AMBIGUOUS = "ambiguous"
SURENESS_ORDER = {EXACT: 0, LIKELY: 1, AMBIGUOUS: 2}
REFERENCE_KIND = "r"
CLASS_KIND, METHOD_KIND = "c", "m"
KIND_WORDS = {"c": "class", "m": "method", "f": "function"}
MEANING_METHOD = ("lexical ranking (BM25 over the words in names, paths and docstrings); no embedding model is set up "
                  "in ArtyCode, so none was used")
NOT_BUILT_NOTE = ("The index is partly built: {unread} files were not read yet because the first build stopped after "
                  "{seconds:g} s. Ask again and it continues.")
AMBIGUOUS_TESTS_NOTE = "Tests reached only through ambiguous callers are not followed, so some tests may be missing."
TRUNCATED_NOTE = "Only the first {limit} source files are indexed; the project has more."
HIDDEN_PATH = "{path} is ignored by .gitignore or holds secrets or settings, so {tool} does not look in it"
OUTSIDE_PROJECT = "{path} is outside the project; {tool} only looks inside it"
UNSURE_LABELS = {LIKELY: "[likely]", AMBIGUOUS: "[ambiguous: {count} candidates]"}


@dataclass(frozen=True)
class Definition:
    file: str
    qual: str
    line: int
    end: int
    doc: str
    kind: str

    @property
    def name(self) -> str:
        return self.qual.rpartition(".")[2]

    @property
    def parent(self) -> str:
        return self.qual.rpartition(".")[0]

    def where(self) -> str:
        return f"{self.file}:{self.line}"


@dataclass(frozen=True)
class Site:
    file: str
    kind: str
    name: str
    line: int
    scope: str
    receiver: str
    count: int = 1


@dataclass(frozen=True)
class Caller:
    node: tuple
    site: Site
    sure: str
    candidates: int


@dataclass(frozen=True)
class IgnoreRule:
    segments: tuple
    compiled: tuple
    anchored: bool
    negated: bool
    folders_only: bool
    costly: bool

    def matches(self, inside: str, spend) -> bool:
        if not self.anchored:
            return spend(1) and segment_matches(inside.rpartition("/")[2], self.compiled[0])
        return path_matches(self.compiled, inside.split("/"), spend)


NEVER_MATCHES = re.compile(r"(?!)")


def compiled_segment(pattern: str) -> re.Pattern | None:
    if pattern == ANY_FOLDERS:
        return None
    if has_unterminated_class(pattern):
        return NEVER_MATCHES
    try:
        return re.compile(glob_segment_regex(pattern) + r"\Z")
    except re.error:
        return NEVER_MATCHES


def segment_matches(name: str, expression: re.Pattern) -> bool:
    return expression.match(name) is not None


def path_matches(pattern: tuple, parts: list[str], spend) -> bool:
    memo = {}

    def at(slot: int, place: int) -> bool:
        key = (slot, place)
        if key not in memo:
            if not spend(1):
                memo[key] = False
            elif slot == len(pattern):
                memo[key] = place == len(parts)
            elif pattern[slot] is None:
                last = slot == len(pattern) - 1
                memo[key] = place < len(parts) if last else any(at(slot + 1, step) for step in range(place, len(parts) + 1))
            else:
                memo[key] = place < len(parts) and segment_matches(parts[place], pattern[slot]) and at(slot + 1, place + 1)
        return memo[key]

    return at(0, 0)


def ignore_rule(line: str) -> IgnoreRule | None:
    text = line.rstrip("\n").rstrip()
    if not text or text.startswith("#"):
        return None
    negated = text.startswith("!")
    text = text[1:] if negated else text
    folders_only = text.endswith("/")
    text = text.rstrip("/").removeprefix("\\")
    segments = collapsed_segments(part for part in text.split("/") if part)
    if not segments or len(segments) > MAX_RULE_SEGMENTS or segments.count(ANY_FOLDERS) > MAX_RULE_DOUBLE_STARS:
        return None
    return IgnoreRule(segments, tuple(map(compiled_segment, segments)), "/" in text or ANY_FOLDERS in segments,
                      negated, folders_only,
                      ANY_FOLDERS in segments)


def collapsed_segments(parts) -> tuple:
    kept = []
    for part in parts:
        if part == ANY_FOLDERS and kept and kept[-1] == ANY_FOLDERS:
            continue
        kept.append(negated_classes(part))
    return tuple(kept)


def negated_classes(segment: str) -> str:
    out, position = [], 0
    while position < len(segment):
        if segment[position] != "[":
            out.append(segment[position])
            position += 1
            continue
        start = position + 1
        negation = start < len(segment) and segment[start] in "!^"
        inside = start + 1 if negation else start
        close = segment.find("]", inside + 1)
        if close == -1:
            out.append(segment[position:])
            break
        out.append("[" + ("!" if negation else "") + segment[inside:close + 1])
        position = close + 1
    return "".join(out)


ABSENT = "absent"


def file_stamp(place: Path) -> tuple:
    try:
        if place.is_symlink() or not place.is_file():
            return (ABSENT,)
        info = place.stat()
    except OSError:
        return (ABSENT,)
    return (info.st_mtime_ns, info.st_size, info.st_ino, info.st_ctime_ns)


def class_close(segment: str, position: int) -> int:
    inside = position + 1
    if inside < len(segment) and segment[inside] in "!^":
        inside += 1
    return segment.find("]", inside + 1)


def has_unterminated_class(segment: str) -> bool:
    position = 0
    while position < len(segment):
        if segment[position] == "[":
            close = class_close(segment, position)
            if close == -1:
                return True
            position = close
        position += 1
    return False


def escape_in_class(character: str) -> str:
    return "\\" + character if character in "\\[]^-" else character


def class_items(body: str) -> str:
    out, position = [], 0
    while position < len(body):
        is_range = position + 2 < len(body) and body[position + 1] == "-"
        if is_range and body[position] <= body[position + 2]:
            out.append(escape_in_class(body[position]) + "-" + escape_in_class(body[position + 2]))
            position += 3
        elif is_range:
            out.append(escape_in_class(body[position]))
            position += 3
        else:
            out.append(escape_in_class(body[position]))
            position += 1
    return "".join(out)


def class_token(body: str) -> str:
    negation = body.startswith(("!", "^"))
    items = class_items(body[1:] if negation else body)
    return "(?!/)[" + ("^" if negation else "") + items + "]"


def glob_tokens(segment: str) -> list[str]:
    tokens, position = [], 0
    while position < len(segment):
        character = segment[position]
        if character == "*":
            if not tokens or tokens[-1] != "*":
                tokens.append("*")
        elif character == "?":
            tokens.append("[^/]")
        elif character == "[":
            close = class_close(segment, position)
            if close == -1:
                tokens.append(re.escape(character))
            else:
                tokens.append(class_token(segment[position + 1:close]))
                position = close
        else:
            tokens.append(re.escape(character))
        position += 1
    return tokens


def glob_segment_regex(segment: str) -> str:
    if has_unterminated_class(segment):
        return "(?!)"
    tokens = glob_tokens(segment)
    last_star = max((index for index, token in enumerate(tokens) if token == "*"), default=-1)
    out, index = [], 0
    while index < len(tokens):
        if tokens[index] != "*":
            out.append(tokens[index])
            index += 1
        elif index == last_star:
            out.append("[^/]*")
            index += 1
        else:
            end = index + 1
            while end < len(tokens) and tokens[end] != "*":
                end += 1
            out.append("(?>[^/]*?" + "".join(tokens[index + 1:end]) + ")")
            index = end
    return "".join(out)


def has_glob(text: str) -> bool:
    return any(character in text for character in GLOB_CHARACTERS)


class PlainMatcher:
    def __init__(self, indexed: list):
        self.names, self.suffixes, self.paths, self.negated = {}, {}, {}, {}
        self.degraded = False
        basename_bodies, path_bodies = [], []
        for index, rule in indexed:
            self.negated[index] = rule.negated
            if rule.anchored:
                self.add_path_rule(index, rule, path_bodies)
            else:
                self.add_name_rule(index, rule.segments[0], basename_bodies)
        self.basename = self.alternation(basename_bodies)
        self.path = self.alternation(path_bodies)

    def add_name_rule(self, index: int, segment: str, bodies: list) -> None:
        if not has_glob(segment):
            self.names[segment] = index
        elif segment.startswith("*") and not has_glob(segment[1:]):
            self.suffixes[segment[1:]] = index
        else:
            bodies.append((index, glob_segment_regex(segment)))

    def add_path_rule(self, index: int, rule: IgnoreRule, bodies: list) -> None:
        if not any(has_glob(part) for part in rule.segments):
            self.paths["/".join(rule.segments)] = index
        else:
            bodies.append((index, "/".join(glob_segment_regex(part) for part in rule.segments)))

    def alternation(self, bodies: list):
        if not bodies:
            return None
        text = "|".join(f"(?P<r{index}>{body})" for index, body in reversed(bodies))
        try:
            return re.compile(text), len(bodies)
        except re.error:
            kept = [(index, body) for index, body in bodies if self.compiles(body)]
            self.degraded = self.degraded or len(kept) == len(bodies)
            return self.alternation(kept) if len(kept) < len(bodies) else None

    @staticmethod
    def compiles(body: str) -> bool:
        try:
            re.compile(body)
        except re.error:
            return False
        return True

    def lookup(self, inside: str, name: str, ignores: "Ignores") -> int | None:
        best = max(self.names.get(name, -1), self.paths.get(inside, -1))
        if self.suffixes:
            for start in range(len(name) + 1):
                best = max(best, self.suffixes.get(name[start:], -1))
        for compiled, text in ((self.basename, name), (self.path, inside)):
            if compiled is not None and ignores.spend_alternatives(compiled[1]):
                found = compiled[0].fullmatch(text)
                if found:
                    best = max(best, int(found.lastgroup[1:]))
        return best if best >= 0 else None


class RuleSet:
    def __init__(self, rules: list):
        everywhere, folders, self.costly = [], [], []
        self.negated = {}
        for index, rule in enumerate(rules):
            self.negated[index] = rule.negated
            if rule.costly:
                self.costly.append((index, rule))
            else:
                (folders if rule.folders_only else everywhere).append((index, rule))
        self.costly.reverse()
        self.everywhere, self.folders = PlainMatcher(everywhere), PlainMatcher(folders)
        self.degraded = self.everywhere.degraded or self.folders.degraded

    def last_negation(self, inside: str, is_folder: bool, ignores: "Ignores") -> bool | None:
        name = inside.rpartition("/")[2]
        best = self.everywhere.lookup(inside, name, ignores)
        if is_folder:
            other = self.folders.lookup(inside, name, ignores)
            best = other if other is not None and (best is None or other > best) else best
        floor = -1 if best is None else best
        for index, rule in self.costly:
            if index < floor or ignores.exhausted:
                break
            if (is_folder or not rule.folders_only) and rule.matches(inside, ignores.spend):
                return rule.negated
        return None if best is None else self.negated[best]


class Ignores:
    def __init__(self, root: Path, store: dict | None = None, lock=None):
        self.root = root
        self.rules = {}
        self.verdicts = {}
        self.store = store if store is not None else {}
        self.lock = lock if lock is not None else threading.Lock()
        self.work_left = IGNORE_WORK_BUDGET
        self.plain_left = REGEX_ALTERNATIVE_BUDGET
        self.exhausted = False
        self.plain_exhausted = False
        self.dropped_rules = False

    @property
    def limited(self) -> bool:
        return self.exhausted or self.plain_exhausted or self.dropped_rules

    def spend(self, steps: int) -> bool:
        if self.work_left < steps:
            self.exhausted = True
            return False
        self.work_left -= steps
        return True

    def spend_alternatives(self, count: int) -> bool:
        if self.plain_left < count:
            self.plain_exhausted = True
            return False
        self.plain_left -= count
        return True

    def gitignore_place(self, folder: str) -> Path:
        return self.root / folder / ".gitignore" if folder else self.root / ".gitignore"

    def signature(self) -> tuple:
        with self.lock:
            places = list(self.store)
        return tuple(sorted((place, file_stamp(Path(place))) for place in places))

    def rules_in(self, folder: str) -> RuleSet:
        if folder not in self.rules:
            place = self.gitignore_place(folder)
            stamp = file_stamp(place)
            with self.lock:
                kept = self.store.get(str(place))
            if kept is None or kept[0] != stamp:
                kept = (stamp, *self.parsed_rules(place, stamp))
                with self.lock:
                    self.store[str(place)] = kept
            self.rules[folder] = kept[1]
            self.dropped_rules = self.dropped_rules or kept[2]
        return self.rules[folder]

    def parsed_rules(self, place: Path, stamp) -> tuple[RuleSet, bool]:
        if stamp[0] == ABSENT:
            return RuleSet([]), False
        try:
            if stamp[1] > MAX_GITIGNORE_BYTES:
                with place.open("rb") as handle:
                    text = handle.read(MAX_GITIGNORE_BYTES).decode("utf-8", errors="replace")
                lines, cut = text.splitlines()[:-1], True
            else:
                lines, cut = tools.read_text(place).splitlines(), False
        except OSError:
            return RuleSet([]), False
        rules = RuleSet([rule for rule in map(ignore_rule, lines[:MAX_RULES_PER_FILE]) if rule])
        return rules, cut or len(lines) > MAX_RULES_PER_FILE or rules.degraded

    def matches(self, relative: str, is_folder: bool) -> bool:
        key = (relative, is_folder)
        if key in self.verdicts:
            return self.verdicts[key]
        parts, verdict = relative.split("/"), False
        for depth in range(len(parts)):
            folder = "/".join(parts[:depth])
            inside = "/".join(parts[depth:])
            negated = self.rules_in(folder).last_negation(inside, is_folder, self)
            if negated is not None:
                verdict = not negated
        self.verdicts[key] = verdict
        return verdict

    def is_ignored(self, relative: str) -> bool:
        parts = relative.split("/")
        return any(self.matches("/".join(parts[:depth]), depth < len(parts)) for depth in range(1, len(parts) + 1))

    def is_folder_ignored(self, relative: str) -> bool:
        parts = relative.split("/")
        return any(self.matches("/".join(parts[:depth]), True) for depth in range(1, len(parts) + 1))


def is_hidden_from_search(relative: str, ignores: Ignores) -> bool:
    parts = relative.split("/")
    return (is_secret_name(parts[-1]) or any(part in UNSEARCHED_FOLDERS for part in parts[:-1])
            or ignores.is_ignored(relative))


def is_folder_hidden_from_search(relative: str, ignores: Ignores) -> bool:
    return any(part in UNSEARCHED_FOLDERS for part in relative.split("/")) or ignores.is_folder_ignored(relative)


def mapper_for(workspace) -> repomap.RepoMap:
    if workspace.repo_map is not None:
        return workspace.repo_map
    if workspace.code_map is None:
        workspace.code_map = repomap.RepoMap(workspace.root, None)
    return workspace.code_map


def module_matches(module: str, file: str) -> bool:
    dotted = file.rsplit(".", 1)[0].replace("/", ".").removesuffix(".__init__")
    bare = module.lstrip(".")
    if not bare:
        return False
    if dotted == bare or dotted.endswith("." + bare) or bare.endswith("." + dotted):
        return True
    return module.startswith(".") and dotted.rpartition(".")[2] == bare.rpartition(".")[2]


def class_word(found: "Definition") -> str:
    return found.parent.rpartition(".")[2].replace("_", "").lower()


def receiver_word(site: "Site") -> str:
    return site.receiver.rpartition(".")[2].replace("_", "").lower()


def is_python(file: str) -> bool:
    return file.endswith(repomap.PYTHON_SUFFIXES)


class Index:
    def __init__(self, entries: dict, unread: int, ignores: Ignores, truncated: bool = False):
        self.unread = unread
        self.truncated = truncated
        self.ignores = ignores
        self.entries = {file: entry for file, entry in entries.items() if not is_hidden_from_search(file, ignores)}
        self.defs, self.by_name, self.sites, self.bases = {}, {}, {}, {}
        self.dynamic_files = []
        for file, entry in self.entries.items():
            for qual, line, end, doc, kind in entry.get("defs", []):
                found = Definition(file, qual, line, end, doc, kind)
                self.defs[(file, qual)] = found
                self.by_name.setdefault(found.name, []).append(found)
            for owner, names in entry.get("bases", {}).items():
                self.bases[(file, owner)] = names
            self.add_sites(file, entry)
            if entry.get("dynamic"):
                self.dynamic_files.append(file)

    def add_sites(self, file: str, entry: dict) -> None:
        imports = entry.get("imports", {})
        for kind, name, line, scope, receiver, count in entry.get("calls", []):
            self.add_site(Site(file, kind, name, line, scope, receiver, count), imports)
        for name, line, scope, receiver in entry.get("refs", []):
            self.add_site(Site(file, REFERENCE_KIND, name, line, scope, receiver), imports)

    def add_site(self, site: Site, imports: dict) -> None:
        imported = imports.get(site.name)
        original = imported[1] if imported and site.kind in (repomap.CALL, REFERENCE_KIND) else ""
        self.sites.setdefault(original or site.name, []).append(site)

    def has_dynamic_files(self) -> bool:
        return bool(self.dynamic_files)

    def class_around(self, file: str, scope: str) -> str:
        parts = scope.split(".") if scope else []
        for depth in range(len(parts), 0, -1):
            found = self.defs.get((file, ".".join(parts[:depth])))
            if found and found.kind == CLASS_KIND:
                return found.qual
        return ""

    def imports_of(self, file: str) -> dict:
        return self.entries[file].get("imports", {})

    def defines_here(self, file: str, qual: str) -> bool:
        return (file, qual) in self.defs

    def candidates(self, name: str, *, methods: bool | None) -> list[Definition]:
        found = self.by_name.get(name, [])
        if methods is None:
            return found
        return [candidate for candidate in found if (candidate.kind == METHOD_KIND) == methods]

    def judge(self, site: Site, target: Definition) -> tuple[str, int] | None:
        if is_python(site.file) and is_python(target.file):
            return self.judge_python(site, target)
        pool = self.candidates(target.name, methods=None)
        return (LIKELY, 1) if len(pool) == 1 else (AMBIGUOUS, len(pool))

    def by_count(self, pool: list[Definition], target: Definition) -> tuple[str, int] | None:
        if target not in pool:
            return None
        return (LIKELY, 1) if len(pool) == 1 else (AMBIGUOUS, len(pool))

    def judge_python(self, site: Site, target: Definition) -> tuple[str, int] | None:
        if site.kind == repomap.METHOD_ON_SELF:
            return self.judge_own_method(site, target)
        if site.kind == REFERENCE_KIND and site.receiver in repomap.SELF_NAMES:
            return self.judge_own_reference(site, target)
        if site.kind == repomap.METHOD_ON_OTHER:
            return self.judge_other_method(site, target)
        return self.judge_plain_name(site, target)

    def judge_own_method(self, site: Site, target: Definition) -> tuple[str, int] | None:
        owner = self.class_around(site.file, site.scope)
        wanted = f"{owner}.{site.name}" if owner else ""
        if wanted and self.defines_here(site.file, wanted):
            return (EXACT, 1) if (target.file, target.qual) == (site.file, wanted) else None
        return self.by_count(self.candidates(site.name, methods=True), target)

    def ancestor_names(self, file: str, owner: str) -> set[str]:
        found, waiting = set(), list(self.bases.get((file, owner), []))
        while waiting and len(found) < MAX_ANCESTORS:
            name = waiting.pop()
            if name in found:
                continue
            found.add(name)
            for parent in self.by_name.get(name, []):
                waiting.extend(self.bases.get((parent.file, parent.qual), []))
        return found

    def judge_own_reference(self, site: Site, target: Definition) -> tuple[str, int] | None:
        owner = self.class_around(site.file, site.scope)
        wanted = f"{owner}.{site.name}" if owner else ""
        if self.defines_here(site.file, wanted):
            return (EXACT, 1) if (target.file, target.qual) == (site.file, wanted) else None
        inherited = owner and target.kind == METHOD_KIND and target.parent.rpartition(".")[2] in self.ancestor_names(
            site.file, owner)
        return (LIKELY, 1) if inherited else None

    def judge_other_method(self, site: Site, target: Definition) -> tuple[str, int] | None:
        imported = self.imports_of(site.file).get(site.receiver) if "." not in site.receiver else None
        if imported:
            module = imported[0] if not imported[1] else f"{imported[0].rstrip('.')}.{imported[1]}"
            return (EXACT, 1) if target.kind != METHOD_KIND and module_matches(module, target.file) else None
        pool = self.candidates(site.name, methods=True)
        named_by_receiver = [found for found in pool if class_word(found) and class_word(found) in receiver_word(site)]
        return self.by_count(named_by_receiver or pool, target)

    def judge_plain_name(self, site: Site, target: Definition) -> tuple[str, int] | None:
        if target.kind == METHOD_KIND:
            return None
        if self.defines_here(site.file, site.name):
            return (EXACT, 1) if (target.file, target.qual) == (site.file, site.name) else None
        imported = self.imports_of(site.file).get(site.name)
        if imported and imported[1]:
            return (EXACT, 1) if module_matches(imported[0], target.file) and target.parent == "" else None
        pool = self.candidates(target.name, methods=False if site.kind == repomap.CALL else None)
        return self.by_count(pool, target)

    def callers_of(self, target: Definition) -> list[Caller]:
        sites_of = list(self.sites.get(target.name, []))
        aimed = target
        if target.name == "__init__" and target.parent:
            aimed = self.defs.get((target.file, target.parent), target)
            sites_of = list(self.sites.get(aimed.name, []))
        found = []
        for site in sites_of:
            verdict = self.judge(site, aimed)
            if verdict is None:
                continue
            found.append(Caller((site.file, site.scope or MODULE_FILE), site, *verdict))
        return found

    def node_definition(self, node: tuple, site: Site) -> Definition:
        found = self.defs.get(node)
        return found or Definition(node[0], node[1], site.line, site.line, "", "f")

    def definitions_in(self, file: str) -> list[Definition]:
        return sorted((found for (name, _), found in self.defs.items() if name == file), key=lambda found: found.line)

    def definition_at(self, file: str, line: int) -> Definition | None:
        inside = [found for found in self.definitions_in(file) if found.line <= line <= found.end]
        return min(inside, key=lambda found: (found.end - found.line, -found.line)) if inside else None


def code_index(workspace) -> Index:
    mapper = mapper_for(workspace)
    ignores = Ignores(workspace.root, workspace.ignore_rules, workspace.ignore_lock)
    with mapper.lock:
        entries = mapper.entries()
        unread, truncated = mapper.unread, mapper.truncated
        remembered = mapper.index_of
    before = ignores.signature()
    if (remembered is not None and remembered[0] is entries and remembered[1].unread == unread
            and remembered[2] == before):
        return remembered[1]
    index = Index(entries, unread, ignores, truncated)
    after = ignores.signature()
    stamps_after = dict(after)
    if all(stamps_after.get(place) == stamp for place, stamp in before):
        with mapper.lock:
            mapper.index_of = (entries, index, after)
    return index


def tests_reaching(index: Index, starts: list[Definition]) -> tuple[list[str], bool]:
    seen = {(start.file, start.qual) for start in starts}
    queue = deque((start, 0) for start in starts)
    reached, skipped_ambiguous = set(), False
    while queue and len(seen) < MAX_REACHED_NODES:
        current, depth = queue.popleft()
        if depth >= MAX_TEST_DEPTH:
            continue
        for caller in index.callers_of(current):
            if caller.node in seen:
                continue
            if caller.sure == AMBIGUOUS:
                skipped_ambiguous = True
                continue
            seen.add(caller.node)
            found = index.node_definition(caller.node, caller.site)
            if repomap.is_test_path(found.file) and (found.name.lower().startswith("test") or not is_python(found.file)):
                reached.add(f"{found.file}:{found.line} {found.qual}")
            queue.append((found, depth + 1))
    return sorted(reached), skipped_ambiguous


def candidates_for(index: Index, target: str) -> list[Definition]:
    placed = FILE_AND_LINE.match(target)
    if placed and placed.group(1) in index.entries:
        found = index.definition_at(placed.group(1), int(placed.group(2)))
        return [found] if found else []
    wanted = target.strip()
    return [found for found in index.defs.values() if found.qual == wanted or found.qual.endswith("." + wanted)]


def unsure_label(caller: Caller) -> str:
    if caller.sure == EXACT:
        return ""
    return "  " + UNSURE_LABELS[caller.sure].format(count=caller.candidates)


def caller_line(index: Index, caller: Caller, count: int, depth: int) -> str:
    found = index.node_definition(caller.node, caller.site)
    repeated = f" (+{count - 1} more here)" if count > 1 else ""
    reference = "  (referenced, not called)" if caller.site.kind == REFERENCE_KIND else ""
    test = "  [test]" if repomap.is_test_path(found.file) else ""
    return f"{'  ' * depth}{caller.site.file}:{caller.site.line} {found.qual}{repeated}{reference}{unsure_label(caller)}{test}"


def grouped(callers: list[Caller]) -> list[tuple[Caller, int]]:
    best, counts = {}, Counter()
    for caller in callers:
        counts[caller.node] += caller.site.count
        if caller.node not in best or caller.site.line < best[caller.node].site.line:
            best[caller.node] = caller
    return sorted(((best[node], counts[node]) for node in best),
                  key=lambda pair: (SURENESS_ORDER[pair[0].sure], pair[0].site.file, pair[0].site.line))


class Tree:
    def __init__(self, index: Index, depth: int):
        self.index, self.depth = index, depth
        self.lines, self.seen = [], set()
        self.unsure = False
        self.full = False

    def add(self, target: Definition, level: int = 1) -> None:
        if level > self.depth:
            return
        pairs = grouped(self.index.callers_of(target))
        for position, (caller, count) in enumerate(pairs):
            if position >= MAX_CALLERS_PER_NODE or len(self.lines) >= MAX_IMPACT_LINES:
                self.full = True
                self.lines.append(f"{'  ' * level}... and {len(pairs) - position} more callers")
                return
            self.unsure = self.unsure or caller.sure != EXACT
            known = caller.node in self.seen
            self.lines.append(caller_line(self.index, caller, count, level) + (" (shown above)" if known else ""))
            if known or caller.sure == AMBIGUOUS:
                continue
            self.seen.add(caller.node)
            self.add(self.index.node_definition(caller.node, caller.site), level + 1)


def notes_for(index: Index, tree_unsure: bool, targets: list[Definition], names_clash: list[str]) -> list[str]:
    notes = list(names_clash)
    reasons = []
    if tree_unsure:
        reasons.append("some callers are matched by name only ([likely] has one candidate or is an inherited method "
                       "matched by class name, [ambiguous] has several and is not followed further)")
    if any(not is_python(found.file) for found in targets):
        reasons.append("this language is read with patterns, not a full parser, so calls are matched by name")
    if index.has_dynamic_files():
        named = ", ".join(index.dynamic_files[:MAX_DYNAMIC_FILES_NAMED])
        more = len(index.dynamic_files) - MAX_DYNAMIC_FILES_NAMED
        reasons.append(f"{len(index.dynamic_files)} files make dynamic calls (a computed getattr, eval, an import by "
                       f"name) that cannot be followed: {named}{f' and {more} more' if more > 0 else ''}")
    if reasons:
        notes.append("Approximate: " + "; ".join(reasons) + ".")
    else:
        notes.append("Followed every call and every self or plain-name reference the parser can see in the indexed Python "
                     "files (inherited methods are matched by class name and marked likely); a method handed over "
                     "as some other object's attribute without being called is not seen.")
    notes.extend(index_notes(index))
    return notes


def index_notes(index: Index) -> list[str]:
    notes = []
    if index.unread:
        notes.append(NOT_BUILT_NOTE.format(unread=index.unread, seconds=repomap.BUILD_SECONDS))
    if index.truncated:
        notes.append(TRUNCATED_NOTE.format(limit=repomap.MAX_FILES))
    if index.ignores.limited:
        notes.append(IGNORE_BUDGET_NOTE)
    return notes


def clash_note(index: Index, targets: list[Definition]) -> list[str]:
    notes = []
    for name in dict.fromkeys(found.name for found in targets):
        same = index.by_name.get(name, [])
        if len(same) > 1:
            places = ", ".join(sorted({found.file for found in same})[:MAX_TARGETS])
            notes.append(f"{len(same)} definitions named {name} in the project ({places}).")
    return notes


def one_definition_report(index: Index, target: Definition, depth: int) -> tuple[list[str], bool]:
    tree = Tree(index, depth)
    tree.add(target)
    head = f"{target.qual} ({KIND_WORDS.get(target.kind, 'function')}) at {target.where()}"
    if not tree.lines:
        return [head, "  no callers found"], False
    return [head + ", callers:", *tree.lines], tree.unsure


def file_report(index: Index, file: str) -> tuple[list[str], list[Definition], bool]:
    rows, unsure = [], False
    own = index.definitions_in(file)
    for found in own:
        outside = [caller for caller in index.callers_of(found) if caller.site.file != file]
        if not outside:
            continue
        unsure = unsure or any(caller.sure != EXACT for caller in outside)
        samples = grouped(outside)
        shown = "; ".join(f"{caller.site.file}:{caller.site.line} {index.node_definition(caller.node, caller.site).qual}"
                          for caller, _ in samples[:MAX_SAMPLES_PER_DEFINITION])
        more = f", +{len(samples) - MAX_SAMPLES_PER_DEFINITION} more" if len(samples) > MAX_SAMPLES_PER_DEFINITION else ""
        rows.append((len(samples), f"{found.qual} (line {found.line}): used from {len(samples)} places: {shown}{more}"))
    rows.sort(key=lambda row: -row[0])
    lines = [line for _, line in rows[:MAX_FILE_SUMMARY]]
    if len(rows) > MAX_FILE_SUMMARY:
        lines.append(f"... and {len(rows) - MAX_FILE_SUMMARY} more definitions used elsewhere")
    return lines, own, unsure


def impact(workspace, target, depth=DEFAULT_DEPTH):
    if not isinstance(target, str) or not target.strip():
        raise tools.ToolError("target should be a function or method name, or file or file:line")
    levels = min(max(int(depth or DEFAULT_DEPTH), 1), MAX_DEPTH)
    index = code_index(workspace)
    wanted = target.strip().replace("\\", "/")
    if wanted in index.entries:
        lines, own, unsure = file_report(index, wanted)
        header = [f"Impact of changing {wanted}: definitions in it that other files use"]
        body = lines or ["  nothing in other files calls anything defined here"]
        targets = own
    else:
        found = candidates_for(index, wanted)
        if not found:
            return "\n".join([f"No definition found for {target} in the indexed files "
                              f"({len(index.entries)} files).", *index_notes(index)])
        targets, body, unsure = found[:MAX_TARGETS], [], False
        header = []
        for each in targets:
            lines, each_unsure = one_definition_report(index, each, levels)
            body.extend(lines)
            unsure = unsure or each_unsure
        if len(found) > MAX_TARGETS:
            body.append(f"... and {len(found) - MAX_TARGETS} more definitions match {target}; give file:line to pick one")
    reached, skipped_ambiguous = tests_reaching(index, targets)
    tests = [f"Tests that reach it ({len(reached)}):", *[f"  {entry}" for entry in reached[:MAX_FILE_SUMMARY]]] if reached else [
        "No test reaches it (within the calls that can be followed)."]
    if len(reached) > MAX_FILE_SUMMARY:
        tests.append(f"  ... and {len(reached) - MAX_FILE_SUMMARY} more tests")
    if skipped_ambiguous:
        tests.append(AMBIGUOUS_TESTS_NOTE)
    notes = notes_for(index, unsure, targets, clash_note(index, targets))
    return tools.clipped("\n".join([*header, *body, *tests, *notes]), workspace.result_chars)


def word_stem(word: str) -> str:
    for ending, replacement in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[:-len(ending)] + replacement
    return word


def words_of(text: str) -> list[str]:
    found = [word_stem(word.lower()) for word in IDENTIFIER_WORDS.findall(text)]
    return [word for word in found if word and word not in STOP_WORDS and not word.isdigit()]


def ranked_by_meaning(index: Index, query: str, scope) -> list[tuple[float, Definition]]:
    wanted = set(words_of(query))
    if not wanted:
        return []
    documents = []
    for found in index.defs.values():
        if scope(found.file):
            words = words_of(found.name) * NAME_WEIGHT + words_of(found.qual) + words_of(found.file) + words_of(found.doc)
            documents.append((found, Counter(words), len(words)))
    if not documents:
        return []
    average = sum(length for _, _, length in documents) / len(documents) or 1
    containing = Counter(word for _, counts, _ in documents for word in wanted if word in counts)
    scored = []
    for found, counts, length in documents:
        score = 0.0
        for word in wanted:
            if word not in counts:
                continue
            idf = math.log(1 + (len(documents) - containing[word] + 0.5) / (containing[word] + 0.5))
            frequency = counts[word]
            score += idf * frequency * (BM25_K1 + 1) / (frequency + BM25_K1 * (1 - BM25_B + BM25_B * length / average))
        if score > 0:
            scored.append((score * (TEST_WEIGHT if repomap.is_test_path(found.file) else 1), found))
    return sorted(scored, key=lambda pair: (-pair[0], pair[1].file, pair[1].line))


def searched_files(workspace, folder: Path, glob: str, ignores: Ignores, unreadable: list) -> list[Path]:
    found = []
    for current, folders, files in os.walk(folder, onerror=unreadable.append):
        folders[:] = sorted(name for name in folders if name not in tools.SKIPPED_FOLDERS
                            and not is_folder_hidden_from_search(
                                (Path(current) / name).relative_to(workspace.root).as_posix(), ignores))
        for name in sorted(files):
            candidate = Path(current) / name
            relative = candidate.relative_to(workspace.root).as_posix()
            if (is_hidden_from_search(relative, ignores) or not tools.matches_glob(name, relative, glob)
                    or os.path.islink(candidate)):
                continue
            if own_files.is_locked(candidate):
                unreadable.append(candidate)
            elif candidate.stat().st_size <= tools.MAX_SEARCHED_FILE_BYTES:
                found.append(candidate)
                if len(found) >= MAX_SEARCHED_FILES:
                    return found
    return found


def unreadable_notes(count: int) -> list[str]:
    what = "file or folder could not be read and was" if count == 1 else "files or folders could not be read and were"
    return [f"{count} {what} not searched."] if count else []


def exact_pattern(query: str) -> str:
    try:
        re.compile(query)
    except re.error:
        return re.escape(query)
    return query


def exact_lines(workspace, query: str, files: list[Path]) -> tuple[list[str], bool, str]:
    found, more, note = [], False, ""
    try:
        for index, number, line in tools.matcher_results(exact_pattern(query), files):
            if len(found) >= MAX_EXACT_MATCHES:
                more = True
                break
            text = line.strip()
            shown = text if len(text) <= MAX_SHOWN_LINE_CHARS else text[:MAX_SHOWN_LINE_CHARS] + "..."
            found.append(f"{workspace.shown(files[index])}:{number}: {shown}")
    except tools.SearchStopped as stopped:
        note = str(stopped)
    return found, more, note


def definition_line(found: Definition) -> str:
    doc = f"  - {found.doc}" if found.doc else ""
    return f"{found.where()} {found.qual} ({KIND_WORDS.get(found.kind, 'function')}){doc}"


def search_code(workspace, query, path=".", glob="*"):
    if not isinstance(query, str) or not query.strip():
        raise tools.ToolError("query should be words, an identifier or a regular expression")
    if not isinstance(glob, str):
        raise tools.wrong_type("glob", "text", glob)
    folder = workspace.resolve(path or ".")
    if not folder.is_relative_to(workspace.root):
        raise tools.ToolError(OUTSIDE_PROJECT.format(path=path, tool="search_code"))
    relative_place = "" if folder == workspace.root else folder.relative_to(workspace.root).as_posix()
    ignores = Ignores(workspace.root, workspace.ignore_rules, workspace.ignore_lock)
    hidden = (relative_place and (is_hidden_from_search(relative_place, ignores) if own_files.is_there_file(folder)
                                  else is_folder_hidden_from_search(relative_place, ignores)))
    if hidden:
        raise tools.ToolError(HIDDEN_PATH.format(path=path, tool="search_code"))
    prefix = "" if folder == workspace.root else folder.relative_to(workspace.root).as_posix() + "/"
    index = code_index(workspace)
    unreadable = []
    if own_files.is_locked(folder):
        unreadable, files = [folder], []
    else:
        files = searched_files(workspace, folder, glob, ignores, unreadable) if folder.is_dir() else [folder]
    texts, more, note = exact_lines(workspace, query, files)
    asked = query.strip()

    def in_scope(file: str) -> bool:
        return file.startswith(prefix) and tools.matches_glob(Path(file).name, file, glob)

    named = [found for found in index.defs.values() if in_scope(found.file)
             and asked.lower() in (found.name.lower(), found.qual.lower())][:MAX_DEFINITION_MATCHES]
    shown_places = {(found.file, found.line) for found in named}
    meaning = [found for _, found in ranked_by_meaning(index, asked, in_scope)
               if (found.file, found.line) not in shown_places][:MAX_MEANING_MATCHES]
    if not (texts or named or meaning):
        return "\n".join([f"No matches for {query} (exact or by meaning).", *unreadable_notes(len(unreadable))])
    out = [f"search_code {asked!r}. Meaning method: {MEANING_METHOD}."]
    if named:
        out += ["Definitions named exactly that:", *[f"  {definition_line(found)}" for found in named]]
    if texts:
        out += ["Exact matches (identifier or regular expression):", *[f"  {line}" for line in texts]]
        if more:
            out.append(f"  ... more exact matches not shown; narrow with path or glob (stopped at {MAX_EXACT_MATCHES})")
    if note:
        out.append(f"  ... {note}")
    if meaning:
        out += ["Related by meaning (names, paths, docstrings):", *[f"  {definition_line(found)}" for found in meaning]]
    out.extend(note for note in index_notes(index))
    out.extend(unreadable_notes(len(unreadable)))
    if ignores.limited and IGNORE_BUDGET_NOTE not in out:
        out.append(IGNORE_BUDGET_NOTE)
    return tools.clipped("\n".join(out), workspace.result_chars)
