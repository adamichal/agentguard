"""FileAdapter for plain-text files (.txt .csv .md ...). One segment per line, so offsets stay small."""
from __future__ import annotations

from pathlib import Path

from agentguard_contracts import (
    ApplyResult, Coverage, EditPlan, ErrorInfo, ExtractResult, FileType, Location, Segment,
)

from engine.adapters.doccommon import ops

TEXT_SUFFIXES = {".txt", ".csv", ".tsv", ".md", ".json", ".log"}


def _decode(raw: bytes) -> str | None:
    for enc in ("utf-8-sig", "cp1255"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


class TextFileAdapter:
    file_type = FileType.TEXT

    def extract(self, path: Path, file_id: str) -> ExtractResult:
        text = _decode(Path(path).read_bytes())
        if text is None:
            return ExtractResult(file_id=file_id, file_type=FileType.TEXT, segments=[],
                                 coverage=Coverage(status="none"),
                                 error=ErrorInfo(code="corrupt_file", message="not a readable text file"))
        lines = text.splitlines()
        segs = [Segment(segment_id=f"{file_id}:{n}", file_id=file_id, text=line,
                        location=Location(file_type=FileType.TEXT, part="body", paragraph=n))
                for n, line in enumerate(lines)]
        return ExtractResult(file_id=file_id, file_type=FileType.TEXT, segments=segs,
                             coverage=Coverage(status="full"))

    def apply(self, path: Path, extract: ExtractResult, plan: EditPlan, out_path: Path) -> ApplyResult:
        raw = _decode(Path(path).read_bytes()) or ""
        newline = "\r\n" if "\r\n" in raw else "\n"
        clean, check, hidden_removed = ops.apply_to_segments(extract.segments, plan)
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        body = newline.join(s.text for s in clean)
        if raw.endswith(("\n", "\r")):  # splitlines() drops the last line break: keep it
            body += newline
        out_path.write_text(body, encoding="utf-8", newline="")
        removed = ops.removed_values(extract, plan, check.ok_ops)
        again = self.extract(out_path, extract.file_id)
        residues = ops.find_residues(again.segments, removed)
        return ApplyResult(file_id=extract.file_id, output_path=str(out_path),
                           applied_op_ids=[o.op_id for o in check.ok_ops],
                           failed_op_ids=list(check.failed), hidden_removed=hidden_removed,
                           residue_check_passed=not residues and not check.failed, residues=residues)
