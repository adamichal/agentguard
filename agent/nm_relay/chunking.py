"""Splitting files into file_chunk payloads and putting them back together (nm.py: 512 KB raw per chunk).

Same rules as Shai's example host (mock_agent/nm_host/chunking.py), re-implemented here so the agent does not
import from another member's folder: chunks in order from 0, at most CHUNK_BYTES raw, an empty file is ONE empty chunk.
"""
from __future__ import annotations

import base64
import binascii
from typing import Iterator

from agentguard_contracts.nm import CHUNK_BYTES, FileMeta


class ChunkError(Exception):
    pass


def chunk_count(size: int, chunk_bytes: int = CHUNK_BYTES) -> int:
    return max(1, -(-size // chunk_bytes))


def split(data: bytes, chunk_bytes: int = CHUNK_BYTES) -> Iterator[bytes]:
    if not data:
        yield b""
        return
    for i in range(0, len(data), chunk_bytes):
        yield data[i:i + chunk_bytes]


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class FileAssembler:
    def __init__(self, meta: FileMeta):
        if meta.chunks < chunk_count(meta.size):
            raise ChunkError("announced chunks cannot hold the announced size")
        self.meta = meta
        self._parts: list[bytes] = []

    @property
    def received(self) -> int:
        return len(self._parts)

    @property
    def complete(self) -> bool:
        return self.received == self.meta.chunks

    def add(self, seq: int, data_b64: str) -> None:
        if self.complete:
            raise ChunkError("more chunks than announced")
        if seq != self.received:
            raise ChunkError(f"expected chunk {self.received}, got {seq}")
        try:
            data = base64.b64decode(data_b64, validate=True)
        except (binascii.Error, ValueError):
            raise ChunkError(f"chunk {seq} is not valid base64") from None
        if len(data) > CHUNK_BYTES:
            raise ChunkError(f"chunk {seq} is larger than {CHUNK_BYTES} bytes")
        self._parts.append(data)

    def data(self) -> bytes:
        if not self.complete:
            raise ChunkError("file is incomplete")
        data = b"".join(self._parts)
        if len(data) != self.meta.size:
            raise ChunkError(f"announced {self.meta.size} bytes, received {len(data)}")
        return data
