"""The seam between the transport and the real security engine.

The host only knows this interface. The real engine (detect / plan / adapters /
vault) replaces MockScanner without any change to the protocol code.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Literal, Optional, Protocol

from agentguard_contracts import FileType


@dataclass
class InFile:
    name: str
    mime: str
    file_type: FileType
    data: bytes


@dataclass
class OutFile:
    name: str
    mime: str
    file_type: FileType
    data: bytes


@dataclass
class Outcome:
    decision: Literal["release", "cancel"]
    text: Optional[str] = None
    files: list[OutFile] = field(default_factory=list)


class Scanner(Protocol):
    def scan(self, app: str, text: Optional[str], files: list[InFile]) -> Outcome: ...

    def restore(self, text: str) -> tuple[str, int]:
        """Put the original values back into a model reply. Returns (text, replaced)."""
        ...


class MockScanner:
    """Minimal stand-in: digits become X in text and plain-text files; binary files
    pass through unchanged under a clean_ name. Demonstrates the round trip only."""

    _DIGITS = re.compile(r"\d")

    def __init__(self, delay_ms: int = 0):
        self._delay = max(0, delay_ms) / 1000   # simulates a slow engine, to see the extension wait

    def _mask(self, text: str) -> str:
        return self._DIGITS.sub("X", text)

    def scan(self, app: str, text: Optional[str], files: list[InFile]) -> Outcome:
        time.sleep(self._delay)
        out = []
        for f in files:
            data = f.data
            if f.file_type == FileType.TEXT or f.mime.startswith("text/"):
                data = self._mask(data.decode("utf-8", errors="replace")).encode("utf-8")
            name = f.name if f.name.startswith("clean_") else f"clean_{f.name}"
            out.append(OutFile(name=name, mime=f.mime, file_type=f.file_type, data=data))
        return Outcome("release", None if text is None else self._mask(text), out)

    def restore(self, text: str) -> tuple[str, int]:
        return text, 0   # the mock keeps no mapping, so there is nothing to restore
