import ctypes
import os
from ctypes import wintypes
from pathlib import Path

from arty_cli import held_windows

READ_TOKEN = 0x0008
TOKEN_USER = 1
FILE_OBJECT = 1
OWNER_AND_ACCESS = 0x1 | 0x4
SDDL_REVISION = 1
ALLOWED_ENTRY = 0
DENIED_ENTRY = 1
ONLY_FOR_CHILDREN = 0x08
SYSTEM, ADMINISTRATORS, OWNER_RIGHTS = "S-1-5-18", "S-1-5-32-544", "S-1-3-4"
PRIVATE_ACCESS = "O:{user}D:P(A;;FA;;;{user})(A;;FA;;;SY)(A;;FA;;;BA)"
READ_CONTROL = 0x00020000


class SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                ("bInheritHandle", wintypes.BOOL)]


class AccessListHeader(ctypes.Structure):
    _fields_ = [("AclRevision", wintypes.BYTE), ("Sbz1", wintypes.BYTE), ("AclSize", wintypes.WORD),
                ("AceCount", wintypes.WORD), ("Sbz2", wintypes.WORD)]


class AccessEntry(ctypes.Structure):
    _fields_ = [("AceType", ctypes.c_ubyte), ("AceFlags", ctypes.c_ubyte), ("AceSize", wintypes.WORD),
                ("Mask", wintypes.DWORD), ("SidStart", wintypes.DWORD)]


class SecurityApi:
    def __init__(self):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        pointer, handle, dword = ctypes.c_void_p, wintypes.HANDLE, wintypes.DWORD
        self.current_process = kernel32.GetCurrentProcess
        self.current_process.restype = handle
        self.close_handle = kernel32.CloseHandle
        self.close_handle.argtypes = [handle]
        self.local_free = kernel32.LocalFree
        self.local_free.argtypes = [pointer]
        self.open_token = advapi32.OpenProcessToken
        self.open_token.argtypes = [handle, dword, ctypes.POINTER(handle)]
        self.token_information = advapi32.GetTokenInformation
        self.token_information.argtypes = [handle, ctypes.c_int, pointer, dword, ctypes.POINTER(dword)]
        self.sid_to_text = advapi32.ConvertSidToStringSidW
        self.sid_to_text.argtypes = [pointer, ctypes.POINTER(wintypes.LPWSTR)]
        self.text_to_descriptor = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
        self.text_to_descriptor.argtypes = [wintypes.LPCWSTR, dword, ctypes.POINTER(pointer), pointer]
        self.security_of = advapi32.GetSecurityInfo
        self.security_of.argtypes = [handle, ctypes.c_int, dword, ctypes.POINTER(pointer), pointer,
                                     ctypes.POINTER(pointer), pointer, ctypes.POINTER(pointer)]
        self.entry_at = advapi32.GetAce
        self.entry_at.argtypes = [pointer, dword, ctypes.POINTER(pointer)]

    def checked(self, succeeded) -> None:
        if not succeeded:
            raise ctypes.WinError(ctypes.get_last_error())

    def sid_text(self, sid) -> str:
        text = wintypes.LPWSTR()
        self.checked(self.sid_to_text(sid, ctypes.byref(text)))
        try:
            return text.value
        finally:
            self.local_free(ctypes.cast(text, ctypes.c_void_p))

    def user(self) -> str:
        token, needed = wintypes.HANDLE(), wintypes.DWORD()
        self.checked(self.open_token(self.current_process(), READ_TOKEN, ctypes.byref(token)))
        try:
            self.token_information(token, TOKEN_USER, None, 0, ctypes.byref(needed))
            found = ctypes.create_string_buffer(needed.value)
            self.checked(self.token_information(token, TOKEN_USER, found, needed, ctypes.byref(needed)))
            return self.sid_text(ctypes.cast(found, ctypes.POINTER(ctypes.c_void_p)).contents)
        finally:
            self.close_handle(token)

    def entries(self, access_list) -> list[tuple[int, int, int, str]]:
        found = []
        for index in range(ctypes.cast(access_list, ctypes.POINTER(AccessListHeader)).contents.AceCount):
            place = ctypes.c_void_p()
            self.checked(self.entry_at(access_list, index, ctypes.byref(place)))
            entry = ctypes.cast(place, ctypes.POINTER(AccessEntry)).contents
            is_plain = entry.AceType in (ALLOWED_ENTRY, DENIED_ENTRY)
            sid = self.sid_text(place.value + AccessEntry.SidStart.offset) if is_plain else ""
            found.append((entry.AceType, entry.AceFlags, entry.Mask, sid))
        return found

    def owner_and_entries(self, handle: int) -> tuple[str, list | None]:
        owner, access_list, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        code = self.security_of(handle, FILE_OBJECT, OWNER_AND_ACCESS, ctypes.byref(owner), None,
                                ctypes.byref(access_list), None, ctypes.byref(descriptor))
        if code:
            raise ctypes.WinError(code)
        try:
            return self.sid_text(owner), self.entries(access_list) if access_list else None
        finally:
            self.local_free(descriptor)


def lets_others_in(entry: tuple[int, int, int, str], trusted: set[str]) -> bool:
    kind, flags, mask, sid = entry
    if kind == DENIED_ENTRY or flags & ONLY_FOR_CHILDREN or not mask:
        return False
    return kind != ALLOWED_ENTRY or sid not in trusted


def is_private(descriptor: int) -> bool:
    import msvcrt
    api = SecurityApi()
    trusted = {api.user(), SYSTEM, ADMINISTRATORS}
    owner, entries = api.owner_and_entries(msvcrt.get_osfhandle(descriptor))
    if owner not in trusted or entries is None:
        return False
    return not any(lets_others_in(entry, trusted | {OWNER_RIGHTS}) for entry in entries)


def created(path: Path) -> int:
    import msvcrt
    api = SecurityApi()
    descriptor = ctypes.c_void_p()
    wanted = PRIVATE_ACCESS.format(user=api.user())
    api.checked(api.text_to_descriptor(wanted, SDDL_REVISION, ctypes.byref(descriptor), None))
    try:
        security = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        handle = held_windows.FileApi().opened(
            str(path), held_windows.GENERIC_WRITE | READ_CONTROL, held_windows.SHARE_READ, held_windows.CREATE_NEW,
            held_windows.NORMAL_FILE | held_windows.OPEN_THE_LINK_ITSELF, ctypes.byref(security))
    finally:
        api.local_free(descriptor)
    return msvcrt.open_osfhandle(handle, os.O_WRONLY)
