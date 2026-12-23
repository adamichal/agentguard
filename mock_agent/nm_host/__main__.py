"""Entry point Chrome launches: `python -m mock_agent.nm_host` (stdin/stdout carry the protocol)."""
from __future__ import annotations

import logging
import os
import sys

from .framing import FramingError, read_message, write_message
from .host import Host
from .scanner import MockScanner


def serve(stdin, stdout, scanner=None) -> int:
    host = Host(scanner or MockScanner(), lambda m: write_message(stdout, m.model_dump(mode="json")))
    while True:
        try:
            raw = read_message(stdin)
        except FramingError as exc:
            logging.getLogger("agentguard.nm_host").error("framing error: %s", exc)
            return 1
        if raw is None:
            return 0
        host.handle(raw)


def main() -> int:
    # stdout is the protocol channel: any stray print() would corrupt it.
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr
    if sys.platform == "win32":
        import msvcrt
        msvcrt.setmode(stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(stdout.fileno(), os.O_BINARY)
    handlers = [logging.StreamHandler(sys.stderr)]
    if os.environ.get("AGENTGUARD_LOG"):
        handlers.append(logging.FileHandler(os.environ["AGENTGUARD_LOG"], encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return serve(stdin, stdout, MockScanner(int(os.environ.get("AGENTGUARD_MOCK_DELAY_MS", "0") or 0)))


if __name__ == "__main__":
    sys.exit(main())
