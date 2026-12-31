"""python -m agent [run] [--mock] [--headless] [--no-capture] [--no-tray]
   python -m agent enroll --server URL --code CODE
   python -m agent register --extension-id ID [--dev] | unregister
   python -m agent --module <module>      (packaged build: run one of our modules, e.g. the approval window)

  --mock        use the mock detector/planner/adapters (no vault on disk)
  --headless    approve everything without a window (development only; never in production)
  --no-capture  do not start the desktop capture (Claude / ChatGPT Windows apps)
  --no-tray     no tray icon (console only)
"""
from __future__ import annotations

import argparse
import logging
import runpy
import sys
import threading

from agent.desktop.badge import BadgeFeed, StageClock, badge_state
from agent.desktop.supervisor import CaptureSupervisor
from agent.pipeline import config
from agent.pipeline.assembly import build_service
from agent.pipeline.pipe_server import PipeServer
from agent.tray import Tray, reporter_issue, status_view


def run_module(module: str, argv: list[str]) -> int:
    sys.argv = [module] + argv
    if module == "agent.worker_ui":      # a package: the packaged build cannot run a package by name
        module = "agent.worker_ui.__main__"
    runpy.run_module(module, run_name="__main__", alter_sys=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--module"] and len(argv) >= 2:
        return run_module(argv[1], argv[2:])
    if argv[:1] == ["enroll"]:
        from agent.pipeline.enroll import main as enroll_main
        return enroll_main(argv[1:])
    if argv[:1] == ["register"]:
        from agent.installer.register import main_register
        return main_register(argv[1:])
    if argv[:1] == ["unregister"]:
        from agent.installer.register import main_unregister
        return main_unregister(argv[1:])
    if argv[:1] == ["run"]:
        argv = argv[1:]

    p = argparse.ArgumentParser(prog="agent")
    p.add_argument("--mock", action="store_true")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--no-capture", action="store_true")
    p.add_argument("--no-tray", action="store_true")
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
    stop = threading.Event()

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
    badge = None
    if capture and sys.platform == "win32":         # the badge says what the desktop capture does: no capture, no badge
        clock = StageClock()
        badge = BadgeFeed(lambda: badge_state(capture.status, service.desktop_state, clock)).start()
    try:
        if args.no_tray:
            stop.wait()
        else:
            tray = Tray(lambda: status_view(capture.status if capture else "running", service.progress,
                                            capture is not None, reporter_issue(service.reporter)),
                        config.data_dir() / "vault.db", stop.set, config.data_dir())
            tray.run()
    except KeyboardInterrupt:
        pass
    finally:
        if badge:
            badge.stop()
        if capture:
            capture.stop()
        server.stop()
        service.policies.stop()
        close = getattr(service.reporter, "close", None)
        if close:
            try:
                close(flush_timeout=3)                  # send what is queued, at most 3 seconds; the rest waits on disk
            except Exception as e:                      # noqa: BLE001 - shutdown must finish; type only, no content
                logging.warning("event reporter did not close cleanly (%s)", type(e).__name__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
