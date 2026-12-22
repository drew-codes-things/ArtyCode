import ctypes
import errno
import hashlib
import os
import re
import stat
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from arty_cli import secret_files

OUTSIDE = "{name} was left out: it is a link to a place outside the project"
SECRET = "{name} was left out: it is a link to a file that can hold secrets"
SWAPPED = "{name} was left out: it changed while it was being read"
NOT_A_FILE = "{name} was left out: it is not an ordinary file"
LINK_LOOP = "{name} was left out: its links go round in a circle"
UNREADABLE = "Couldn't read {name}: {reason}, so it was left out"
LOCKED = "{name} can't be read, so it was left out"
NOT_APPROVED = ("{name} was left out: it is new or changed since you trusted this folder. Start ArtyCode here again to "
                "be asked about it")
LINKED_TO = "a link to {place}"
SHARED_NAME = "the same file also has another name on this disk"
SHARED_MARK = "//shared"
UNSEEN_MARK = "//unseen"
PLAIN_NAME = re.compile(r"[\w./@+,=:~#%-]+", re.ASCII)
QUOTE = '"'
LONG_START, LONG_SHARE_START, SHARE_START = "\\\\?\\", "\\\\?\\UNC\\", "\\\\"
LONGEST_WINDOWS_PATH = 32_768
FOLDER_FLAGS = getattr(os, "O_PATH", os.O_RDONLY) | getattr(os, "O_DIRECTORY", 0)
NO_LINK = getattr(os, "O_NOFOLLOW", 0)
FILE_FLAGS = (os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_CLOEXEC", 0)
              | getattr(os, "O_NOINHERIT", 0))
LINK_ERRORS = (errno.ELOOP, errno.ENOTDIR)
OPENS_BENEATH = bool(NO_LINK) and os.open in os.supports_dir_fd


class Refused(OSError):
    pass


class Unreadable(Refused):
    pass


class Locked(Unreadable, PermissionError):
    pass


@dataclass(frozen=True)
class OwnFile:
    name: str
    place: str
    linked: bool
    shared: bool
    data: bytes

    @property
    def text(self) -> str:
        return self.data.decode("utf-8", errors="replace")

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    def link_mark(self) -> str:
        return (f"link:{self.place}" if self.linked else "") + (SHARED_MARK if self.shared else "")

    def content_mark(self) -> str:
        return f"{self.digest}{self.link_mark()}"

    def leads_elsewhere(self) -> bool:
        return self.linked or self.shared

    def described(self) -> str:
        said = ([LINKED_TO.format(place=shown_name(self.place))] if self.linked else []) + ([SHARED_NAME] if self.shared else [])
        return f"{shown_name(self.name)} ({'; '.join(said)})" if said else shown_name(self.name)


def is_locked(path: Path) -> bool:
    try:
        kind = os.stat(path).st_mode
        if stat.S_ISDIR(kind):
            with os.scandir(path):
                pass
        elif stat.S_ISREG(kind):
            os.close(os.open(path, FILE_FLAGS))
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True
    return False


def is_there_file(path: Path) -> bool:
    return is_locked(path) or Path(path).is_file()


def mode_at(path: Path) -> int:
    try:
        return os.stat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return 0
    except PermissionError:
        raise
    except (OSError, ValueError) as error:
        raise PermissionError(f"{path} can't be looked at: {error}") from error


def is_file(path: Path) -> bool:
    return stat.S_ISREG(mode_at(path))


def is_there(path: Path) -> bool:
    return bool(mode_at(path))


def shown_character(character: str) -> str:
    if character == QUOTE:
        return f"\\{QUOTE}"
    return character.encode("unicode_escape").decode() if character == "\\" or not character.isprintable() else character


def shown_name(name: str) -> str:
    return name if PLAIN_NAME.fullmatch(name) else f"{QUOTE}{''.join(map(shown_character, name))}{QUOTE}"


def name_of(root: Path, path: Path) -> str:
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return str(path)


def checked_place(root: Path, path: Path) -> tuple[Path, bool]:
    name, real_root = name_of(root, path), Path(root).resolve()
    shown = shown_name(name)
    try:
        real = Path(path).resolve()
    except RuntimeError:
        raise Refused(LINK_LOOP.format(name=shown)) from None
    try:
        inside = real.relative_to(real_root)
    except ValueError:
        raise Refused(OUTSIDE.format(name=shown)) from None
    linked = real != real_root / name
    if linked and secret_files.is_secret_place(inside):
        raise Refused(SECRET.format(name=shown))
    return real, linked


def opened_beneath(root: Path, inside: Path) -> int:
    held = os.open(root, FOLDER_FLAGS)
    try:
        for part in inside.parts[:-1]:
            inner = os.open(part, FOLDER_FLAGS | NO_LINK, dir_fd=held)
            os.close(held)
            held = inner
        return os.open(inside.name, FILE_FLAGS | NO_LINK, dir_fd=held)
    finally:
        os.close(held)


def without_long_start(place: str) -> str:
    if place.startswith(LONG_SHARE_START):
        return SHARE_START + place.removeprefix(LONG_SHARE_START)
    return place.removeprefix(LONG_START)


def opened_place(descriptor: int) -> Path | None:
    if sys.platform != "win32":
        return None
    import msvcrt
    final_path = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    final_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    final_path.restype = wintypes.DWORD
    place = ctypes.create_unicode_buffer(LONGEST_WINDOWS_PATH)
    length = final_path(msvcrt.get_osfhandle(descriptor), place, LONGEST_WINDOWS_PATH, 0)
    return Path(without_long_start(place.value)) if 0 < length < LONGEST_WINDOWS_PATH else None


def is_same_open_file(descriptor: int, real: Path) -> bool:
    place = opened_place(descriptor)
    if place is not None:
        return place == Path(without_long_start(str(real)))
    again = os.open(real, FILE_FLAGS)
    try:
        return os.path.sameopenfile(descriptor, again) and real.resolve() == real
    finally:
        os.close(again)


def opened_then_compared(real: Path) -> int | None:
    descriptor = os.open(real, FILE_FLAGS)
    try:
        if is_same_open_file(descriptor, real):
            return descriptor
    except BaseException:
        os.close(descriptor)
        raise
    os.close(descriptor)
    return None


def unreadable(name: str, error: OSError) -> Unreadable:
    kind = Locked if isinstance(error, PermissionError) else Unreadable
    return kind(UNREADABLE.format(name=name, reason=error.strerror or type(error).__name__))


def opened(root: Path, real: Path, name: str) -> int:
    real_root = Path(root).resolve()
    try:
        found = opened_beneath(real_root, real.relative_to(real_root)) if OPENS_BENEATH else opened_then_compared(real)
    except OSError as error:
        if error.errno in LINK_ERRORS:
            raise Refused(SWAPPED.format(name=name)) from None
        raise unreadable(name, error) from None
    if found is None:
        raise Refused(SWAPPED.format(name=name))
    return found


def read(root: Path, path: Path) -> OwnFile:
    name = name_of(root, path)
    shown = shown_name(name)
    real, linked = checked_place(root, path)
    with os.fdopen(opened(root, real, shown), "rb") as handle:
        details = os.fstat(handle.fileno())
        if not stat.S_ISREG(details.st_mode):
            raise Refused(NOT_A_FILE.format(name=shown))
        try:
            data = handle.read()
        except OSError as error:
            raise unreadable(shown, error) from None
    return OwnFile(name, real.relative_to(Path(root).resolve()).as_posix(), linked, details.st_nlink > 1, data)


def settings_text(path: Path, root: Path | None) -> str:
    return Path(path).read_text(encoding="utf-8") if root is None else read(root, path).data.decode("utf-8")


def is_approved(mark: str, approved: str) -> bool:
    return approved != UNSEEN_MARK and (not mark or approved in (mark, mark + SHARED_MARK))


def approved_mark(approved: dict[str, str], name: str) -> str:
    if name in approved:
        return approved[name]
    in_unseen_folder = any(folder.endswith("/") and name.startswith(folder) for folder in approved)
    return UNSEEN_MARK if in_unseen_folder else ""


def leave_out(workspace, problem: str) -> None:
    workspace.left_out.setdefault(problem, False)


def untold(workspace) -> list[str]:
    fresh = [problem for problem, told in workspace.left_out.items() if not told]
    workspace.left_out.update(dict.fromkeys(fresh, True))
    return fresh


def text_for(workspace, path: Path, watch_contents: bool = False) -> str | None:
    try:
        found = read(workspace.root, path)
    except Refused as error:
        leave_out(workspace, str(error))
        return None
    mark = found.content_mark() if watch_contents else found.link_mark()
    approved = workspace.approved_setup
    if approved is not None and not is_approved(mark, approved_mark(approved, found.name)):
        leave_out(workspace, NOT_APPROVED.format(name=shown_name(found.name)))
        return None
    return found.text


def readable(workspace, folder: Path, listed) -> list[Path]:
    places = [folder] if is_locked(folder) else listed(folder)
    for place in filter(is_locked, places):
        leave_out(workspace, LOCKED.format(name=shown_name(str(place))))
    return [place for place in places if not is_locked(place)]


def may_look_in(workspace, folder: Path) -> bool:
    if is_locked(folder):
        place = folder.parent if is_locked(folder.parent) else folder
        leave_out(workspace, LOCKED.format(name=shown_name(name_of(workspace.root, place))))
        return False
    if not folder.is_dir():
        return False
    try:
        checked_place(workspace.root, folder)
    except Refused as error:
        leave_out(workspace, str(error))
        return False
    return True
