"""Windows Credential Manager backend (generic credentials) via advapi32 ctypes."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from tmi.vault.base import Vault

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


PCREDENTIALW = ctypes.POINTER(CREDENTIALW)

_advapi = ctypes.WinDLL("advapi32", use_last_error=True)
_CredReadW = _advapi.CredReadW
_CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(PCREDENTIALW)]
_CredReadW.restype = wintypes.BOOL
_CredWriteW = _advapi.CredWriteW
_CredWriteW.argtypes = [PCREDENTIALW, wintypes.DWORD]
_CredWriteW.restype = wintypes.BOOL
_CredDeleteW = _advapi.CredDeleteW
_CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
_CredDeleteW.restype = wintypes.BOOL
_CredEnumerateW = _advapi.CredEnumerateW
_CredEnumerateW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                            ctypes.POINTER(ctypes.POINTER(PCREDENTIALW))]
_CredEnumerateW.restype = wintypes.BOOL
_CredFree = _advapi.CredFree
_CredFree.argtypes = [ctypes.c_void_p]
_CredFree.restype = None


def _fail(op: str) -> OSError:
    code = ctypes.get_last_error()
    return OSError(code, f"Credential Manager {op} failed (error {code})")


class WindowsCredentialBackend(Vault):
    def __init__(self, service: str) -> None:
        self.service = service

    def _target(self, name: str) -> str:
        return f"{self.service}/{name}"

    def get(self, name: str) -> str | None:
        ptr = PCREDENTIALW()
        if not _CredReadW(self._target(name), CRED_TYPE_GENERIC, 0, ctypes.byref(ptr)):
            if ctypes.get_last_error() == ERROR_NOT_FOUND:
                return None
            raise _fail("read")
        try:
            cred = ptr.contents
            return ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize).decode("utf-16-le")
        finally:
            _CredFree(ptr)

    def set(self, name: str, value: str) -> None:
        blob = value.encode("utf-16-le")
        buf = (ctypes.c_ubyte * max(len(blob), 1)).from_buffer_copy(blob or b"\0")
        cred = CREDENTIALW()
        cred.Type = CRED_TYPE_GENERIC
        cred.TargetName = self._target(name)
        cred.UserName = name
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = CRED_PERSIST_LOCAL_MACHINE
        if not _CredWriteW(ctypes.byref(cred), 0):
            raise _fail("write")

    def delete(self, name: str) -> None:
        if not _CredDeleteW(self._target(name), CRED_TYPE_GENERIC, 0):
            if ctypes.get_last_error() != ERROR_NOT_FOUND:
                raise _fail("delete")

    def list_names(self) -> list[str]:
        count = wintypes.DWORD()
        creds = ctypes.POINTER(PCREDENTIALW)()
        prefix = f"{self.service}/"
        if not _CredEnumerateW(prefix + "*", 0, ctypes.byref(count), ctypes.byref(creds)):
            if ctypes.get_last_error() == ERROR_NOT_FOUND:
                return []
            raise _fail("enumerate")
        try:
            return sorted(creds[i].contents.TargetName[len(prefix):] for i in range(count.value))
        finally:
            _CredFree(creds)
