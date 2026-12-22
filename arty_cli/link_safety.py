import errno
import functools
import operator
import os
import re
import stat
from pathlib import Path

LONG_PATH_LEAD = "\\\\?\\"
LONG_SHARE_LEAD = "\\\\?\\unc\\"
SHARE_LEAD = "\\\\"
WHOLE_VOLUME = re.compile(r"\\\\\?\\volume\{[0-9a-f-]+\}\\?", re.IGNORECASE)
JUNCTION_TAG = 0xA0000003
MISSING_FLAGS = ("this system has no {names}, which ArtyCode needs here to be sure it doesn't follow a link, so nothing "
                 "was opened")
NOT_A_PLAIN_FILE = "is a link or not a plain file, so it was not opened"
SWAPPED = "changed while it was opened, so it was not read"


class RefusingFlags:
    def __init__(self, missing: list[str]):
        self.missing = missing

    def __or__(self, _other) -> "RefusingFlags":
        return self

    __ror__ = __or__

    def __index__(self) -> int:
        raise OSError(errno.ENOTSUP, MISSING_FLAGS.format(names=", ".join(self.missing)))


def flags(*names: str) -> int | RefusingFlags:
    missing = [name for name in names if not hasattr(os, name)]
    if missing:
        return RefusingFlags(missing)
    return functools.reduce(operator.or_, (getattr(os, name) for name in names))


def without_long_lead(path: str) -> str:
    if path.lower().startswith(LONG_SHARE_LEAD):
        return SHARE_LEAD + path[len(LONG_SHARE_LEAD):]
    return path.removeprefix(LONG_PATH_LEAD)


def is_folder_junction(path) -> bool:
    try:
        tag = getattr(os.lstat(path), "st_reparse_tag", 0)
        return tag == JUNCTION_TAG and not WHOLE_VOLUME.fullmatch(os.readlink(path))
    except OSError:
        return False


def is_link(path) -> bool:
    return os.path.islink(path) or is_folder_junction(path)


def link_target(path) -> str:
    target = os.readlink(path)
    return without_long_lead(target) if os.name == "nt" else target


def opened_after_checking(path: Path) -> int:
    seen = os.lstat(path)
    if not stat.S_ISREG(seen.st_mode):
        raise OSError(errno.ELOOP, NOT_A_PLAIN_FILE, str(path))
    handle = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    if not seen.st_ino or not os.path.samestat(seen, os.fstat(handle)):
        os.close(handle)
        raise OSError(errno.ELOOP, SWAPPED, str(path))
    return handle


def opened_to_read(path: Path, waits: bool = False) -> int:
    if not hasattr(os, "O_NOFOLLOW"):
        return opened_after_checking(path)
    return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | (0 if waits else os.O_NONBLOCK))
