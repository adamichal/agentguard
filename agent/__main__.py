"""python -m agent [--mock] [--headless]

  --mock      use the mock detector/planner/adapters (no vault on disk)
  --headless  approve everything without a window (development only; never in production)
  --no-capture  do not start the desktop capture (Claude / ChatGPT Windows apps)
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading

from agent.pipeline import config
from agent.pipeline.assembly import build_service
from agent.desktop.supervisor import CaptureSupervisor
from agent.pipeline.pipe_server import PipeServer


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="agent")
    p.add_argument("--mock", action="store_true")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--no-capture", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")   # never logs content

    service = build_service(use_mock=args.mock, headless=args.headless)
    try:
        server = PipeServer(service, config.pipe_address(), config.pipe_family(), config.pipe_authkey())
    except OSError:
        print("AgentGuard is already running for this user.", file=sys.stderr)
        return 2
    service.policies.start()
    service.purge_expired_clean_copies()

    def hourly_purge():
        service.purge_expired_clean_copies()
        timer = threading.Timer(3600, hourly_purge)
        timer.daemon = True
        timer.start()
    first = threading.Timer(3600, hourly_purge)
    first.daemon = True
    first.start()
    server.start()
    logging.info("AgentGuard agent listening on %s (policy source: %s)",
                 config.pipe_address(), service.policies.source)
    capture = None
    if not args.no_capture:
        capture = CaptureSupervisor(on_status=lambda st: logging.warning("desktop capture: %s", st)).start()
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        if capture:
            capture.stop()
        server.stop()
        service.policies.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
