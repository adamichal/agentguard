"""Chrome Native Messaging framing: 4-byte native-endian length + UTF-8 JSON."""
from __future__ import annotations

import json
import struct
from typing import BinaryIO

MAX_FROM_EXTENSION = 64 * 1024 * 1024   # sanity bound; Chrome allows far more, we never need it


class FrameError(Exception):
    pass


def read_frame(stream: BinaryIO) -> bytes | None:
    """Next raw JSON payload, or None at a clean end of input."""
    head = stream.read(4)
    if not head:
        return None
    if len(head) < 4:
        raise FrameError("truncated length prefix")
    (length,) = struct.unpack("=I", head)
    if length > MAX_FROM_EXTENSION:
        raise FrameError("frame too large")
    body = stream.read(length)
    if len(body) < length:
        raise FrameError("truncated frame")
    return body


def encode_frame(payload: bytes) -> bytes:
    return struct.pack("=I", len(payload)) + payload


def dumps(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
