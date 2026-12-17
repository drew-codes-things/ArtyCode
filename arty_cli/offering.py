import os
import re
from collections import Counter
from pathlib import Path

from arty_cli import docked, eyes, pullrequests, repomap, tools

NOTEBOOK_TOOL = "notebook_edit"
PICTURE_TOOLS = (eyes.VIEW_IMAGE, eyes.SCREENSHOT)
CODE_TOOLS = ("search_code", "impact")
SITUATIONAL_TOOLS = (NOTEBOOK_TOOL, *PICTURE_TOOLS, *CODE_TOOLS, tools.TRANSCRIPT_TOOL, pullrequests.TOOL,
                     *docked.TOOL_NAMES)
DROPPABLE_TOOLS = (NOTEBOOK_TOOL, *PICTURE_TOOLS)
MAX_SCANNED_FILES = 5000
MIN_SOURCE_FILES_FOR_CODE_TOOLS = 25
NOTEBOOK_SUFFIXES = {tools.NOTEBOOK_SUFFIX}
PICTURE_SUFFIXES = {".html", ".htm", ".css", ".jsx", ".tsx", ".vue", ".svelte", ".png", ".jpg", ".jpeg", ".gif",
                    ".webp", ".svg"}
NOTEBOOK_WORDS = re.compile(r"\b(notebooks?|jupyter|ipynb)\b", re.I)
PICTURE_WORDS = re.compile(r"\b(pictures?|images?|screenshots?|photos?|web ?pages?|websites?|sites?|html|css|"
                           r"front[- ]?end|ui|layout|browser|png|jpe?g|svg|gif)\b", re.I)
TERMINAL_WORDS = re.compile(r"\b(repl|interactive(?:ly)?|log ?in|logins?|sign ?in|passwords?|passphrases?|2fa|mfa|otp|"
                            r"one[- ]time codes?|terminals?|tty|pty|shells?|ssh|consoles?|wizard|keyboard|irb|ipython|"
                            r"psql|mysql|sqlite3?|gdb|pdb|debugger)\b", re.I)


def suffixes_in(root: Path) -> Counter:
    found, scanned = Counter(), 0
    for current, folders, files in os.walk(root):
        folders[:] = [name for name in folders if name not in tools.SKIPPED_FOLDERS and not name.startswith(".")]
        for name in files:
            found[Path(name).suffix.lower()] += 1
            scanned += 1
            if scanned >= MAX_SCANNED_FILES:
                return found
    return found


def wanted_tools(root: Path, request: str = "", dropped=frozenset()) -> set[str]:
    counts = suffixes_in(root)
    suffixes = set(counts)
    wanted = set()
    if sum(counts[suffix] for suffix in repomap.MAPPED_SUFFIXES) >= MIN_SOURCE_FILES_FOR_CODE_TOOLS:
        wanted.update(CODE_TOOLS)
    if (suffixes & NOTEBOOK_SUFFIXES and NOTEBOOK_TOOL not in dropped) or NOTEBOOK_WORDS.search(request):
        wanted.add(NOTEBOOK_TOOL)
    if (suffixes & PICTURE_SUFFIXES and not set(PICTURE_TOOLS) <= dropped) or PICTURE_WORDS.search(request):
        wanted.update(PICTURE_TOOLS)
    if pullrequests.is_available(root):
        wanted.add(pullrequests.TOOL)
    if TERMINAL_WORDS.search(request):
        wanted.update(docked.TOOL_NAMES)
    return wanted


def kept(definitions: list[dict], situational) -> list[dict]:
    if situational is None:
        return definitions
    return [definition for definition in definitions
            if definition["function"]["name"] not in SITUATIONAL_TOOLS or definition["function"]["name"] in situational]
