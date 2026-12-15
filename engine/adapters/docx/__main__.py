"""python -m engine.adapters.docx extract FILE [--file-id ID]
python -m engine.adapters.docx apply FILE PLAN.json OUT [--file-id ID]"""
from __future__ import annotations

import argparse
from pathlib import Path

from agentguard_contracts import EditPlan

from .adapter import DocxAdapter


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m engine.adapters.docx")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract"); e.add_argument("file"); e.add_argument("--file-id", default="f1")
    a = sub.add_parser("apply"); a.add_argument("file"); a.add_argument("plan"); a.add_argument("out")
    a.add_argument("--file-id", default="f1")
    args = p.parse_args(argv)
    adapter = DocxAdapter()
    extract = adapter.extract(Path(args.file), args.file_id)
    if args.cmd == "extract":
        print(extract.model_dump_json(indent=2))
        return 0
    plan = EditPlan.model_validate_json(Path(args.plan).read_text(encoding="utf-8"))
    print(adapter.apply(Path(args.file), extract, plan, Path(args.out)).model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
