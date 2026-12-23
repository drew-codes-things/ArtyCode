import contextlib
import ctypes
import errno
import os
from ctypes import wintypes
from pathlib import Path

from arty_cli import link_safety

LIST_FOLDER = 0x0001
READ_ATTRIBUTES = 0x0080
DELETE = 0x00010000
GENERIC_WRITE = 0x40000000
SHARE_READ, SHARE_WRITE, SHARE_DELETE = 0x1, 0x2, 0x4
CREATE_NEW, OPEN_EXISTING = 1, 3
OPEN_THE_LINK_ITSELF = 0x00200000
ALLOW_FOLDERS = 0x02000000
NORMAL_FILE = 0x80
ATTRIBUTE_TAG_INFORMATION = 9
DISPOSITION_INFORMATION = 4
FOLDER_ATTRIBUTE = 0x10
REPARSE_ATTRIBUTE = 0x400
NAME_SURROGATE_BIT = 0x20000000
INVALID_HANDLE = ctypes.c_void_p(-1).value
WRITE_BYTES = 1 << 20
STREAM_MARK = ":"
ANY_FOLDER = "C:\\"
LINKED = "a folder on the way is a link or changed"
NOT_A_WINDOWS_NAME = "is not a file name Windows keeps as written"


class LinkedFolder(OSError):
    pass


class AttributeTag(ctypes.Structure):
    _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]


class Disposition(ctypes.Structure):
    _fields_ = [("DeleteFile", wintypes.BOOLEAN)]


def failure(path: str) -> OSError:
    code = ctypes.get_last_error()
    return OSError(None, ctypes.FormatError(code).strip(), link_safety.without_long_lead(path), code)


class FileApi:
    def __init__(self):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.create_file = kernel32.CreateFileW
        self.create_file.restype = wintypes.HANDLE
        self.create_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                     wintypes.DWORD, wintypes.HANDLE]
        self.close_handle = kernel32.CloseHandle
        self.close_handle.argtypes = [wintypes.HANDLE]
        self.write_file = kernel32.WriteFile
        self.write_file.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                    ctypes.c_void_p]
        self.information = kernel32.GetFileInformationByHandleEx
        self.information.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.set_information = kernel32.SetFileInformationByHandle
        self.set_information.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.final_path = kernel32.GetFinalPathNameByHandleW
        self.final_path.restype = wintypes.DWORD
        self.final_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]

    def opened(self, path: str, access: int, share: int, creation: int, options: int, security=None) -> int:
        handle = self.create_file(path, access, share, security, creation, options, None)
        if handle is None or handle == INVALID_HANDLE:
            raise failure(path)
        return handle

    def attributes(self, handle: int, path: str) -> AttributeTag:
        found = AttributeTag()
        if not self.information(handle, ATTRIBUTE_TAG_INFORMATION, ctypes.byref(found), ctypes.sizeof(found)):
            raise failure(path)
        return found

    def place_of(self, handle: int, path: str) -> str:
        length = self.final_path(handle, None, 0, 0)
        buffer = ctypes.create_unicode_buffer(length + 1)
        if not length or not 0 < self.final_path(handle, buffer, length + 1, 0) <= length:
            raise failure(path)
        return buffer.value

    def write(self, handle: int, data: bytes, path: str) -> None:
        for start in range(0, len(data), WRITE_BYTES):
            piece = data[start:start + WRITE_BYTES]
            count = wintypes.DWORD()
            if not self.write_file(handle, piece, len(piece), ctypes.byref(count), None) or count.value != len(piece):
                raise failure(path)

    def delete(self, handle: int, path: str) -> None:
        wanted = Disposition(True)
        if not self.set_information(handle, DISPOSITION_INFORMATION, ctypes.byref(wanted), ctypes.sizeof(wanted)):
            raise failure(path)


def compared(place) -> str:
    return os.path.normcase(link_safety.without_long_lead(str(place))).rstrip(os.sep)


def is_same_place(left, right) -> bool:
    return compared(left) == compared(right)


def leads_elsewhere(found: AttributeTag) -> bool:
    return bool(found.FileAttributes & REPARSE_ATTRIBUTE and found.ReparseTag & NAME_SURROGATE_BIT)


def refuse_odd_name(name: str) -> None:
    plain = os.path.join(ANY_FOLDER, name)
    if STREAM_MARK in name or os.path.abspath(plain) != plain:
        raise OSError(errno.EINVAL, NOT_A_WINDOWS_NAME, name)


class HeldFolders:
    def __init__(self):
        self.api = FileApi()
        self.handles = []
        self.place = ""

    def start(self, base: Path) -> None:
        self.place = self.hold(str(base), 0)

    def hold(self, path: str, options: int) -> str:
        handle = self.api.opened(path, LIST_FOLDER | READ_ATTRIBUTES, SHARE_READ | SHARE_WRITE, OPEN_EXISTING,
                                 ALLOW_FOLDERS | options)
        self.handles.append(handle)
        found = self.api.attributes(handle, path)
        if not found.FileAttributes & FOLDER_ATTRIBUTE or (options and leads_elsewhere(found)):
            raise LinkedFolder(errno.ELOOP, LINKED, link_safety.without_long_lead(path))
        return self.api.place_of(handle, path)

    def enter(self, part: str, make: bool) -> None:
        refuse_odd_name(part)
        inner = self.inside(part)
        if make:
            with contextlib.suppress(FileExistsError):
                os.mkdir(inner)
        reached = self.hold(inner, OPEN_THE_LINK_ITSELF)
        if not is_same_place(os.path.dirname(reached), self.place):
            raise LinkedFolder(errno.ELOOP, LINKED, link_safety.without_long_lead(inner))
        self.place = reached

    def inside(self, name: str) -> str:
        return os.path.join(self.place, name)

    def refuse_unless_at(self, expected: Path) -> None:
        if not is_same_place(self.place, os.path.realpath(expected)):
            raise LinkedFolder(errno.ELOOP, LINKED, str(expected))

    def refuse_unless_inside(self, handle: int, name: str) -> None:
        if not is_same_place(os.path.dirname(self.api.place_of(handle, name)), self.place):
            raise LinkedFolder(errno.ELOOP, LINKED, name)

    def close(self) -> None:
        for handle in reversed(self.handles):
            self.api.close_handle(handle)
        self.handles = []


@contextlib.contextmanager
def held_parent(base: Path, parts: tuple[str, ...], make: bool):
    folders = HeldFolders()
    try:
        for part in parts:
            refuse_odd_name(part)
        folders.start(base)
        for part in parts[:-1]:
            folders.enter(part, make)
        folders.refuse_unless_at(Path(base, *parts[:-1]))
        yield folders, parts[-1]
    finally:
        folders.close()


def fill_new_file(folders: HeldFolders, name: str, data: bytes) -> None:
    handle = folders.api.opened(folders.inside(name), GENERIC_WRITE | DELETE | READ_ATTRIBUTES, SHARE_READ, CREATE_NEW,
                                NORMAL_FILE | OPEN_THE_LINK_ITSELF)
    try:
        folders.refuse_unless_inside(handle, name)
        folders.api.write(handle, data, name)
    except BaseException:
        folders.api.delete(handle, name)
        raise
    finally:
        folders.api.close_handle(handle)


def write_beneath(base: Path, parts: tuple[str, ...], data: bytes, temporary: str) -> None:
    with held_parent(base, parts, True) as (folders, name):
        target, filled = folders.inside(name), folders.inside(temporary)
        if link_safety.is_link(target):
            raise LinkedFolder(errno.ELOOP, LINKED, link_safety.without_long_lead(target))
        fill_new_file(folders, temporary, data)
        try:
            os.replace(filled, target)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(filled)
            raise


def remove_beneath(base: Path, parts: tuple[str, ...]) -> None:
    with held_parent(base, parts, False) as (folders, name):
        handle = folders.api.opened(folders.inside(name), DELETE | READ_ATTRIBUTES,
                                    SHARE_READ | SHARE_WRITE | SHARE_DELETE, OPEN_EXISTING, OPEN_THE_LINK_ITSELF)
        folders.handles.append(handle)
        folders.refuse_unless_inside(handle, name)
        folders.api.delete(handle, name)
