"""The agent's end of the named pipe. One connection per relay (per browser); one thread per request,
so a second request can queue while a window is open. The pipe is single-instance: a second agent
cannot bind the same name (that doubles as the single-instance lock)."""
from __future__ import annotations

import json
import threading
from multiprocessing.connection import Client, Listener

from agent.nm_relay.session import NM_TYPES, NmSession

from .service import AgentService


class PipeServer:
    def __init__(self, service: AgentService, address: str, family: str, authkey: bytes):
        self.service = service
        self._conn_args = (address, family, authkey)
        self._listener = Listener(address, family=family, authkey=authkey)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._accept_loop, daemon=True, name="agentguard-pipe")

    def start(self) -> "PipeServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():           # wake the accept loop, which is blocked inside accept()
            def wake():
                try:
                    address, family, authkey = self._conn_args
                    Client(address, family=family, authkey=authkey).close()
                except Exception:  # noqa: BLE001
                    pass
            waker = threading.Thread(target=wake, daemon=True)
            waker.start()
            waker.join(timeout=2)             # never hang the shutdown
            self._thread.join(timeout=2)
        try:
            self._listener.close()
        except OSError:
            pass

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn = self._listener.accept()
            except Exception:  # noqa: BLE001 - bad authkey from a stranger must not stop the server
                if self._stop.is_set():
                    return
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn) -> None:
        send_lock = threading.Lock()

        def send(obj: dict) -> None:
            data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            with send_lock:
                conn.send_bytes(data)        # raises OSError when the relay is gone; callers cope

        session = NmSession(self.service, send)

        def answer(message: dict) -> None:           # one request, one reply (desktop capture + legacy messages)
            reply = self.service.handle(message)
            try:
                send(reply)
            except OSError:
                pass                                 # relay is gone (tab closed): nothing is sent, the original stays unsent

        try:
            while True:
                raw = conn.recv_bytes()
                try:
                    message = json.loads(raw)
                except ValueError:
                    message = {}
                if isinstance(message, dict) and message.get("type") in NM_TYPES:
                    session.handle(message)          # never blocks: scans run on their own threads
                else:
                    threading.Thread(target=answer, args=(message,), daemon=True).start()
        except (EOFError, OSError):
            pass
        finally:
            conn.close()
