"""Run the C2 test files through the real engine and print one line per file.

    python docs/c2-corpus/check.py                       # demo/ and public/
    python docs/c2-corpus/check.py demo/C2_claim.docx    # only these files
    python docs/c2-corpus/check.py --out out_dir         # also keep the clean copies

The detector runs with rules only. Nothing leaves the computer: the vault and the working copies
live in a temporary folder. For the demo files the clean copy is also searched for the values in
expected.json, which must not be visible in it.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from agentguard_contracts import FileType, ItemDecision, Job, JobFile, WorkerDecision  # noqa: E402

from agent.pipeline.engine import RealEngine  # noqa: E402
from engine.adapters.docx import DocxAdapter  # noqa: E402
from engine.adapters.pdf import PdfAdapter  # noqa: E402
from engine.adapters.xlsx import XlsxAdapter  # noqa: E402
from engine.detect import HybridDetector  # noqa: E402
from engine.detect.hybrid_detector import default_policy  # noqa: E402
from engine.plan import PseudonymPlanner  # noqa: E402
from engine.vault import EncryptedVault  # noqa: E402
from engine.vault.encrypted import default_key_store  # noqa: E402

ADAPTERS = {FileType.DOCX: DocxAdapter(), FileType.PDF: PdfAdapter(), FileType.XLSX: XlsxAdapter()}


def _squash(text: str) -> str:
    return " ".join(text.split())


def _residues(path: Path, file_type: FileType, item, work: Path) -> list[str]:
    """The values that made the engine refuse the file."""
    adapter = ADAPTERS[file_type]
    extract = adapter.extract(path, "f1")
    segments = {s.segment_id: s.text for s in extract.segments}
    plan = item.plan.model_copy(update={"ops": [o for o in item.plan.ops if o.segment_id in segments]})
    ops = {o.op_id: o for o in plan.ops}
    result = adapter.apply(path, extract, plan, work / f"refused{path.suffix}")
    values = {segments[ops[r.op_id].segment_id][ops[r.op_id].start:ops[r.op_id].end]
              for r in result.residues if r.op_id in ops}
    return sorted(values)


def check(path: Path, expected: list[str], work: Path, out: Path | None) -> tuple[str, list[str]]:
    file_type = FileType(path.suffix[1:].lower())
    key_store = default_key_store(work / "vault.key", allow_insecure=True)
    engine = RealEngine(ADAPTERS, HybridDetector(use_ner=False), PseudonymPlanner(),
                        EncryptedVault(work / "vault.db", key_store=key_store, retention_days=1), work / "files")
    job = Job(job_id="check", channel="web", app="claude", scope_id="check",
              created_at=datetime.now(timezone.utc),
              files=[JobFile(file_id="f1", name=path.name, path=str(path), file_type=file_type,
                             size=path.stat().st_size)])
    scan = engine.scan(job, default_policy())
    item = scan.items[0]
    if item.error:
        return "ERROR", [str(item.error)]
    decision = WorkerDecision(job_id="check", action="approve", decided_at=datetime.now(timezone.utc),
                              items=[ItemDecision(item_id="f1", action="clean")])
    result = engine.finalize(job, scan, decision)
    if not result.files:
        return "REFUSED", [f"still in the copy: {v}" for v in _residues(path, file_type, item, work)]
    clean = Path(result.files[0].path)
    if out:
        shutil.copy(clean, out / f"clean_{path.name}")
    text = [_squash(s.text) for s in ADAPTERS[file_type].extract(clean, "f1").segments]
    visible = [v for v in expected if any(_squash(v) in t for t in text)]
    status = "CLEAN" if item.coverage.status == "full" else "CLEAN, partial coverage"
    return status, [f"still visible: {v}" for v in visible]


def _run(path: Path, expected: list[str], out: Path | None) -> tuple[str, list[str], float]:
    started = time.monotonic()
    # the vault keeps its database open, which stops Windows from deleting the folder at once
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        status, notes = check(path.resolve(), expected, Path(work), out)
    return status, notes, time.monotonic() - started


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help="files to check (default: demo/ and public/)")
    parser.add_argument("--out", type=Path, help="folder for the clean copies")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.files:
        paths = [Path(f) if Path(f).exists() else HERE / f for f in args.files]
    else:
        paths = sorted(HERE.glob("demo/*")) + sorted(HERE.glob("public/*"))
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    expected = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))

    problems = 0
    with ProcessPoolExecutor(max_workers=2) as pool:
        runs = [pool.submit(_run, path, expected.get(path.name, []), args.out) for path in paths]
        for path, run in zip(paths, runs):
            status, notes, seconds = run.result()
            problems += bool(notes) or status in ("ERROR", "REFUSED")
            print(f"{path.name}: {status} ({seconds:.0f} s)", flush=True)
            for note in notes:
                print(f"    {note}")
    print(f"{len(paths) - problems} of {len(paths)} files without a problem")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
