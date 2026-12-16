"""The Native Messaging host Chrome starts (`com.agentguard.agent`): a thin stdin/stdout <-> pipe bridge.

It understands only enough to stay fail-safe:
- agent not running  -> answer agent_error "agent_unavailable" (the extension then does NOT send);
- reply over 1 MB     -> answer agent_error "response_too_large" (Chrome would drop the message);
- bad frame           -> exit (Chrome shows the port as disconnected).
"""
from __future__ import annotations

import json
import sys
import threading
from multiprocessing.connection import Client
from typing import BinaryIO

from agent.pipeline import config

from . import protocol as P
from .framing import FrameError, dumps, encode_frame, read_frame


def _req_id(raw: bytes) -> str:
    try:
        value = json.loads(raw).get("req_id", "")
        return value if isinstance(value, str) else ""
    except (ValueError, AttributeError):
        return ""


class Relay:
    def __init__(self, stdin: BinaryIO, stdout: BinaryIO, address: str, family: str, authkey: bytes):
        self.stdin, self.stdout = stdin, stdout
        self.address, self.family, self.authkey = address, family, authkey
        self._conn = None
        self._conn_lock = threading.Lock()
        self._out_lock = threading.Lock()

    # -- to Chrome
    def _write(self, payload: bytes) -> None:
        if len(payload) > P.HOST_TO_EXTENSION_LIMIT:
            payload = dumps(P.error(_req_id(payload), "response_too_large",
                                    "The reply is larger than the 1 MB Native Messaging limit.").model_dump())
        with self._out_lock:
            self.stdout.write(encode_frame(payload))
            self.stdout.flush()

    def _error(self, raw: bytes, code: str, message: str) -> None:
        self._write(dumps(P.error(_req_id(raw), code, message).model_dump()))

    # -- to the agent
    def _connect(self):
        conn = Client(self.address, family=self.family, authkey=self.authkey)
        threading.Thread(target=self._pump_replies, args=(conn,), daemon=True).start()
        return conn

    def _pump_replies(self, conn) -> None:
        try:
            while True:
                self._write(conn.recv_bytes())
        except (EOFError, OSError):
            with self._conn_lock:
                if self._conn is conn:
                    self._conn = None

    def _forward(self, raw: bytes) -> None:
        for attempt in (1, 2):
            try:
                with self._conn_lock:
                    if self._conn is None:
                        self._conn = self._connect()
                    self._conn.send_bytes(raw)
                return
            except (OSError, EOFError, ConnectionError):
                with self._conn_lock:
                    self._conn = None
            except Exception:  # noqa: BLE001 - e.g. AuthenticationError: do not retry, do not hang
                break
        self._error(raw, "agent_unavailable", "The AgentGuard agent is not running.")

    def run(self) -> int:
        while True:
            try:
                raw = read_frame(self.stdin)
            except FrameError:
                return 1
            if raw is None:
                return 0
            self._forward(raw)


def main() -> int:
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    if sys.platform == "win32":                    # binary mode, or Windows rewrites \n and breaks frames
        import msvcrt, os
        msvcrt.setmode(os.fileno(sys.stdin.buffer), os.O_BINARY)
        msvcrt.setmode(os.fileno(sys.stdout.buffer), os.O_BINARY)
    return Relay(stdin, stdout, config.pipe_address(), config.pipe_family(), config.pipe_authkey()).run()


if __name__ == "__main__":
    raise SystemExit(main())
