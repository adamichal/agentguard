"""In-memory Vault (also the mock in mocks/mock_vault.py). The encrypted, persistent vault
(encrypted.py) shares this logic (normalize, prefixes, restore_text) and only adds storage.

Guarantees:
- same value + same category + same scope -> same token, every time (consistent fake identity)
- different scopes never share tokens' meaning (a token from scope A is unknown in scope B)
- tokens match agentguard_contracts.TOKEN_REGEX
- restore() finds tokens even when Hebrew prefixes are glued to them ("לPERSON_001", "וORG_002")
"""
from __future__ import annotations

import re
import threading
import unicodedata

from agentguard_contracts import TOKEN_REGEX, Category, RestoreResult

# Category -> token prefix. Proposed as a contract constant (CONTRACT_NOTES.md, item 1).
TOKEN_PREFIX: dict[Category, str] = {
    Category.PERSON: "PERSON",
    Category.ORG: "ORG",
    Category.LOCATION: "LOC",
    Category.PROJECT: "PROJECT",
    Category.NATIONAL_ID: "ID",
    Category.CREDIT_CARD: "CARD",
    Category.IBAN: "IBAN",
    Category.BANK_ACCOUNT: "ACCOUNT",
    Category.PHONE: "PHONE",
    Category.EMAIL: "EMAIL",
    Category.ORG_TERM: "TERM",
}

# gershayim / geresh / typographic quotes -> ASCII, so נדל"ן and נדל״ן share a token
_QUOTES = str.maketrans({"\u05f4": '"', "\u201c": '"', "\u201d": '"', "\u201e": '"',
                         "\u05f3": "'", "\u2018": "'", "\u2019": "'"})

_DIGITS_ONLY = {Category.NATIONAL_ID, Category.CREDIT_CARD, Category.PHONE, Category.BANK_ACCOUNT}

# Our own boundaries instead of \b: in Python a Hebrew letter is a word character, so
# r"\bPERSON_001" would NOT match inside "לPERSON_001".
# An AI answer may also escape the underscore (Markdown: PERSON\_001) or change the letter case.
# It may also write the separator as a space or a hyphen (PERSON 001, PERSON-001).
_RESTORE_RE = re.compile(rf"(?<![A-Za-z0-9])({TOKEN_REGEX.replace('_', r'(?:\\?_|[ \u00a0-])')})(?![0-9])",
                         re.IGNORECASE)


def _canonical(m: re.Match[str]) -> str | None:
    """The token as the vault stores it. None for code such as user_id_001: not ours."""
    tok = m.group(1).replace("\\", "")
    if tok != tok.upper() and m.string[max(0, m.start() - 1):m.start()] == "_":
        return None
    return re.sub(r"[ \u00a0-]", "_", tok).upper()


def tokens_in(text: str) -> set[str]:
    return {tok for m in _RESTORE_RE.finditer(text) if (tok := _canonical(m))}


def restore_text(text: str, lookup) -> RestoreResult:
    """Replace every token in `text` by lookup(token) (None = not ours). Shared by all vaults."""
    replaced = 0
    unknown: list[str] = []

    def sub(m: re.Match[str]) -> str:
        nonlocal replaced
        tok = _canonical(m)
        original = lookup(tok) if tok else None
        if original is None:
            # report only what is spelled like our tokens; lower case is probably ordinary text
            if tok and tok in m.group(0).replace("\\", "") and tok not in unknown:
                unknown.append(tok)
            return m.group(0)
        replaced += 1
        return original

    return RestoreResult(text=_RESTORE_RE.sub(sub, text), replaced=replaced, unknown_tokens=unknown)


def prefix_for(category: Category) -> str:
    prefix = TOKEN_PREFIX.get(Category(category))
    if prefix is None:
        raise ValueError(f"category {Category(category).value} is not pseudonymized (use generalize/redact)")
    return prefix


def normalize(value: str, category: Category) -> str:
    """Key under which a value is remembered: spelling variants of one value share a token."""
    v = unicodedata.normalize("NFC", value).translate(_QUOTES)
    v = "".join(ch for ch in v if unicodedata.category(ch) != "Mn")  # drop niqqud
    v = " ".join(v.split()).strip(" \"'״׳.,;:()[]")
    if category in _DIGITS_ONLY:
        return re.sub(r"\D", "", v)
    if category == Category.IBAN:
        return re.sub(r"\s", "", v).upper()
    if category == Category.EMAIL:
        return v.lower()
    return v.casefold()


class InMemoryVault:
    """Implements agentguard_contracts.interfaces.Vault."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_key: dict[tuple[str, Category, str], str] = {}  # (scope, category, norm) -> token
        self._by_token: dict[tuple[str, str], str] = {}          # (scope, token) -> original value
        self._counters: dict[tuple[str, str], int] = {}          # (scope, prefix) -> last n

    # -- Vault protocol -------------------------------------------------
    def pseudonym(self, value: str, category: Category, scope_id: str) -> str:
        category = Category(category)
        prefix = prefix_for(category)
        key = (scope_id, category, normalize(value, category))
        if not key[2]:
            raise ValueError("empty value")
        with self._lock:
            token = self._by_key.get(key)
            if token is None:
                n = self._counters.get((scope_id, prefix), 0) + 1
                self._counters[(scope_id, prefix)] = n
                token = f"{prefix}_{n:03d}"
                self._by_key[key] = token
                self._by_token[(scope_id, token)] = value.strip()
            return token

    def restore(self, text: str, scope_id: str) -> RestoreResult:
        return restore_text(text, lambda tok: self._by_token.get((scope_id, tok)))

    # -- extras (not in the protocol) -----------------------------------
    def size(self, scope_id: str | None = None) -> int:
        return sum(1 for (s, _) in self._by_token if scope_id is None or s == scope_id)
