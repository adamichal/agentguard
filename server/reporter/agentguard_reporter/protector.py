"""Encryption of queued events at rest.

The queue holds metadata events (who, when, which kind of risk), which is sensitive even without content,
so every event is protected before it touches the disk. On Windows that is DPAPI in the user scope: only the
same Windows user can read it back, the same protection the device token and the vault key get.
"""
from __future__ import annotations

import sys
from typing import Protocol


class Protector(Protocol):
    def protect(self, data: bytes) -> bytes: ...
    def unprotect(self, blob: bytes) -> bytes: ...


class PlainProtector:
    """NOT encryption. For tests and development off Windows only; never the default."""

    def protect(self, data: bytes) -> bytes:
        return data

    def unprotect(self, blob: bytes) -> bytes:
        return blob


class DpapiProtector:
    """Windows DPAPI, user scope, with an entropy string specific to this library."""

    _ENTROPY = b"AgentGuard EventReporter queue v1"

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("DPAPI exists only on Windows")
        import ctypes
        from ctypes import wintypes

        class _Blob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        blob_p = ctypes.POINTER(_Blob)
        crypt32.CryptProtectData.argtypes = [blob_p, wintypes.LPCWSTR, blob_p, ctypes.c_void_p,
                                             ctypes.c_void_p, wintypes.DWORD, blob_p]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        crypt32.CryptUnprotectData.argtypes = [blob_p, ctypes.POINTER(wintypes.LPWSTR), blob_p, ctypes.c_void_p,
                                               ctypes.c_void_p, wintypes.DWORD, blob_p]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        self._ctypes, self._Blob = ctypes, _Blob
        self._crypt32, self._kernel32 = crypt32, kernel32

    _UI_FORBIDDEN = 0x1

    def _blob(self, data: bytes):
        c = self._ctypes
        buf = c.create_string_buffer(data, len(data))
        return self._Blob(len(data), c.cast(buf, c.POINTER(c.c_char))), buf

    def _call(self, protect: bool, data: bytes) -> bytes:
        c = self._ctypes
        inp, _keep1 = self._blob(data)
        ent, _keep2 = self._blob(self._ENTROPY)
        out = self._Blob()
        if protect:
            ok = self._crypt32.CryptProtectData(c.byref(inp), "AgentGuard event", c.byref(ent), None, None,
                                                self._UI_FORBIDDEN, c.byref(out))
        else:
            ok = self._crypt32.CryptUnprotectData(c.byref(inp), None, c.byref(ent), None, None,
                                                  self._UI_FORBIDDEN, c.byref(out))
        if not ok:
            raise c.WinError(c.get_last_error())
        try:
            return c.string_at(out.pbData, out.cbData)
        finally:
            self._kernel32.LocalFree(out.pbData)

    def protect(self, data: bytes) -> bytes:
        return self._call(True, data)

    def unprotect(self, blob: bytes) -> bytes:
        return self._call(False, blob)


def default_protector() -> Protector:
    """DPAPI on Windows. Anywhere else the caller must pass a protector on purpose."""
    return DpapiProtector()
