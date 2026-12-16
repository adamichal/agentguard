"""Wires the real parts together. Anything not in main yet falls back to a mock and says so.

Agam's detector/planner (engine/detect, engine/plan) and xlsx adapter are not in main as of 16.12:
when they land, replace the marked lines. The rest is real: Michal's pdf/docx adapters and the
encrypted vault.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from agentguard_contracts import FileType

from . import config
from .enroll import load_device_token
from .engine import RealEngine
from .policy import PolicyStore, http_fetch
from .reporter import JsonlReporter
from .service import AgentService
from .worker import AutoApproveWorker, SubprocessWorker

log = logging.getLogger("agentguard")


def build_engine(work: Path, use_mock: bool) -> RealEngine:
    if use_mock:
        from mocks.mock_engine import MockEngine
        return MockEngine(work_dir=work)
    from engine.adapters.docx import DocxAdapter
    from engine.adapters.pdf import PdfAdapter
    from engine.vault import EncryptedVault
    from engine.vault.encrypted import default_key_store   # noqa: F401  (DPAPI on Windows)

    adapters = {FileType.DOCX: DocxAdapter(), FileType.PDF: PdfAdapter()}
    try:                                                   # TODO(Agam): xlsx adapter
        from engine.adapters.xlsx import XlsxAdapter       # type: ignore[attr-defined]
        adapters[FileType.XLSX] = XlsxAdapter()
    except ImportError:
        log.warning("xlsx adapter not available yet: Excel files are reported as not scanned")
    try:                                                   # TODO(Agam): detector + planner
        from engine.detect import make_detector            # type: ignore[attr-defined]
        from engine.plan import make_planner               # type: ignore[attr-defined]
        detector, planner = make_detector(), make_planner()
    except ImportError:
        log.warning("engine.detect / engine.plan not in main yet: using the MOCK detector and planner")
        from mocks.mock_engine import MockDetector, MockPlanner
        detector, planner = MockDetector(), MockPlanner()
    policy_days = 7
    vault = EncryptedVault(config.data_dir() / "vault.db", retention_days=policy_days)
    return RealEngine(adapters, detector, planner, vault, work)


def build_service(use_mock: bool = False, headless: bool = False) -> AgentService:
    ident = config.load_identity()
    work = config.work_dir()
    fetch = (http_fetch(ident["server_url"], load_device_token(ident))
             if ident.get("server_url") else None)
    policies = PolicyStore(config.data_dir(), fetch)
    worker = AutoApproveWorker() if headless else SubprocessWorker()
    return AgentService(build_engine(work, use_mock), policies, worker,
                        JsonlReporter(config.data_dir() / "events.jsonl"), work,
                        ident["device_id"], ident["employee_id"])
