"""Chrome Native Messaging framing: 4-byte length (native byte order) + UTF-8 JSON."""
from __future__ import annotations

import json
import struct
from typing import BinaryIO, Optional

HOST_TO_EXTENSION_MAX = 1024 * 1024        # Chrome drops anything larger
EXTENSION_TO_HOST_MAX = 16 * 1024 * 1024   # our own guard; Chrome allows up to 4 GB

_LEN = struct.Struct("=I")


class FramingError(Exception):
    """The byte stream is broken; it cannot be resynchronised, so the host must stop."""


def _read_exact(stream: BinaryIO, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        part = stream.read(n - len(buf))
        if not part:
            break
        buf += part
    return bytes(buf)


def read_message(stream: BinaryIO) -> Optional[dict]:
    """Return the next message, or None on a clean end of stream."""
    head = _read_exact(stream, _LEN.size)
    if not head:
        return None
    if len(head) < _LEN.size:
        raise FramingError("stream ended inside a length prefix")
    (size,) = _LEN.unpack(head)
    if size > EXTENSION_TO_HOST_MAX:
        raise FramingError(f"incoming message of {size} bytes exceeds the limit")
    body = _read_exact(stream, size)
    if len(body) < size:
        raise FramingError("stream ended inside a message body")
    try:
        msg = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FramingError(f"message is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(msg, dict):
        raise FramingError("message is not a JSON object")
    return msg


def encode_message(obj: dict) -> bytes:
    body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > HOST_TO_EXTENSION_MAX:
        raise ValueError(f"outgoing message of {len(body)} bytes exceeds Chrome's 1 MB limit")
    return _LEN.pack(len(body)) + body


def write_message(stream: BinaryIO, obj: dict) -> None:
    stream.write(encode_message(obj))
    stream.flush()
