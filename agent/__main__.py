"""python -m agent [--mock] [--headless]

  --mock      use the mock detector/planner/adapters (no vault on disk)
  --headless  approve everything without a window (development only; never in production)
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading

from agent.pipeline import config
from agent.pipeline.assembly import build_service
from agent.pipeline.pipe_server import PipeServer


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="agent")
    p.add_argument("--mock", action="store_true")
    p.add_argument("--headless", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")   # never logs content

    service = build_service(use_mock=args.mock, headless=args.headless)
    try:
        server = PipeServer(service, config.pipe_address(), config.pipe_family(), config.pipe_authkey())
    except OSError:
        print("AgentGuard is already running for this user.", file=sys.stderr)
        return 2
    service.policies.start()
    server.start()
    logging.info("AgentGuard agent listening on %s (policy source: %s)",
                 config.pipe_address(), service.policies.source)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        service.policies.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
