"""Where the vault's master key lives.

The key is 32 random bytes made on first use. It never sits on disk in the clear:
- Windows: protected with DPAPI (CryptProtectData, current user). Only this Windows user on
  this computer can unprotect it, so a copied vault.db + vault.key is useless elsewhere.
- Elsewhere (Linux CI, the tests): PlainFileKeyStore, a 0600 file. For development only;
  the agent refuses it unless told explicitly (allow_insecure=True).
"""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path
from typing import Protocol

KEY_BYTES = 32
_ENTROPY = b"AgentGuard vault v1"          # extra DPAPI input: another app's blob won't open


class KeyStore(Protocol):
    def load_or_create(self) -> bytes: ...


class VaultKeyError(Exception):
    """The key exists but cannot be read (other user, other computer, damaged file)."""


def _write_new(path: Path, blob: bytes) -> None:
    """Create `path` with `blob`, complete or not at all. If another process created it first,
    keep theirs: replacing a key that already sealed values would lose them for good."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
        if sys.platform == "win32":
            os.rename(tmp, path)          # on Windows this fails if path exists
        else:
            os.link(tmp, path)            # so does this elsewhere; rename would overwrite
    except FileExistsError:
        pass
    finally:
        tmp.unlink(missing_ok=True)


class PlainFileKeyStore:
    """Development / tests only: the key is stored as is."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load_or_create(self) -> bytes:
        if not self.path.exists():
            _write_new(self.path, secrets.token_bytes(KEY_BYTES))
        key = self.path.read_bytes()      # always the stored one: another process may have won
        if len(key) != KEY_BYTES:
            raise VaultKeyError(f"{self.path} is not a vault key")
        return key


class DpapiKeyStore:
    """Windows: key protected with DPAPI for the current user."""

    def __init__(self, path: Path):
        if sys.platform != "win32":
            raise OSError("DPAPI exists only on Windows")
        self.path = Path(path)

    def load_or_create(self) -> bytes:
        if not self.path.exists():
            _write_new(self.path, dpapi_protect(secrets.token_bytes(KEY_BYTES)))
        try:                              # always the stored one: another process may have won
            key = dpapi_unprotect(self.path.read_bytes())
        except OSError as e:
            raise VaultKeyError(f"cannot unprotect {self.path}: {e}") from e
        if len(key) != KEY_BYTES:
            raise VaultKeyError(f"{self.path} is not a vault key")
        return key


def default_key_store(path: Path, allow_insecure: bool = False) -> KeyStore:
    if sys.platform == "win32":
        return DpapiKeyStore(path)
    if allow_insecure:
        return PlainFileKeyStore(path)
    raise OSError("no protected key store on this platform; pass allow_insecure=True for development")


# ------------------------------------------------------------------ DPAPI through ctypes
if sys.platform == "win32":  # pragma: no cover - runs on Windows only
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _CRYPTPROTECT_UI_FORBIDDEN = 0x1
    for _fn in (_crypt32.CryptProtectData, _crypt32.CryptUnprotectData):
        _fn.argtypes = [ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob), ctypes.c_void_p,
                        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
        _fn.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(data: bytes) -> tuple[_Blob, ctypes.Array]:
        buf = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _call(fn, data: bytes, describe: bool) -> bytes:
        inp, _b1 = _blob(data)
        ent, _b2 = _blob(_ENTROPY)
        out = _Blob()
        desc = "AgentGuard vault key" if describe else None
        if not fn(ctypes.byref(inp), desc, ctypes.byref(ent), None, None,
                  _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(out.pbData)

    def dpapi_protect(data: bytes) -> bytes:
        return _call(_crypt32.CryptProtectData, data, True)

    def dpapi_unprotect(blob: bytes) -> bytes:
        return _call(_crypt32.CryptUnprotectData, blob, False)
else:
    def dpapi_protect(data: bytes) -> bytes:
        raise OSError("DPAPI exists only on Windows")

    def dpapi_unprotect(blob: bytes) -> bytes:
        raise OSError("DPAPI exists only on Windows")
