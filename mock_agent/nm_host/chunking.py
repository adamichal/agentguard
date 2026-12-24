"""Splitting files into file_chunk payloads and putting them back together."""
from __future__ import annotations

import base64
import binascii
from typing import Iterator

from agentguard_contracts.nm import CHUNK_BYTES, FileMeta


class ChunkError(Exception):
    pass


def chunk_count(size: int, chunk_bytes: int = CHUNK_BYTES) -> int:
    """An empty file still travels as one empty chunk, so every file has >= 1."""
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
    """Collects the chunks of one file. Chunks must arrive in order, 0..chunks-1."""

    def __init__(self, meta: FileMeta):
        if meta.chunks < chunk_count(meta.size):
            raise ChunkError(f"{meta.file_id}: {meta.chunks} chunks cannot hold {meta.size} bytes")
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
            raise ChunkError(f"{self.meta.file_id}: more chunks than announced")
        if seq != self.received:
            raise ChunkError(f"{self.meta.file_id}: expected chunk {self.received}, got {seq}")
        try:
            data = base64.b64decode(data_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ChunkError(f"{self.meta.file_id}: chunk {seq} is not valid base64") from exc
        if len(data) > CHUNK_BYTES:
            raise ChunkError(f"{self.meta.file_id}: chunk {seq} is larger than {CHUNK_BYTES} bytes")
        self._parts.append(data)

    def data(self) -> bytes:
        if not self.complete:
            raise ChunkError(f"{self.meta.file_id}: file is incomplete")
        data = b"".join(self._parts)
        if len(data) != self.meta.size:
            raise ChunkError(f"{self.meta.file_id}: announced {self.meta.size} bytes, received {len(data)}")
        return data
