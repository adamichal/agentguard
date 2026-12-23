"""Passwords, tokens, TOTP. Nothing secret is stored in the clear: tokens and enrollment codes as sha256, passwords with argon2."""
from __future__ import annotations

import hashlib
import secrets

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()
# Checked when the username does not exist, so a login for an unknown user costs the same argon2 time as a wrong password
# for a known one (otherwise the response time would tell which usernames exist).
_DUMMY_HASH = _hasher.hash("not-a-real-password")
_DUMMY_TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O/1/I: the code is typed by hand


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def new_enroll_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))


def normalize_code(code: str) -> str:
    return code.strip().upper()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def verify_unknown_user(password: str, code: str) -> None:
    """Do the work of a real check for a username that does not exist. Always ends in a failed login."""
    verify_password(_DUMMY_HASH, password)
    verify_totp(_DUMMY_TOTP_SECRET, code)


def verify_totp(secret: str, code: str) -> bool:
    return pyotp.TOTP(secret).verify(code.strip(), valid_window=1)
