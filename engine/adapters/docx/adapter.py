"""Real FileAdapter for Word (.docx). Implements agentguard_contracts.interfaces.FileAdapter.

extract(): walker.walk() -> one Segment per non-empty slot, ids f"{file_id}:{n}".
apply():   walk the same file again, check it still matches the extract, apply the plan
           run by run (formatting kept), strip hidden content, remove what must never ship
           (thumbnail of the original, VML textbox copies), save, then re-extract the clean
           copy and look for every removed value in it, and in its raw XML (residue check, raw.py).
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import docx
from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
from docx.opc.exceptions import PackageNotFoundError

from agentguard_contracts import (ApplyResult, Coverage, EditOp, EditPlan, ErrorInfo, ExtractResult,
                                  FileType, Segment)

from engine.adapters.doccommon import ops
from . import raw, walker

_CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"          # OLE container: encrypted docx or old .doc
_ENCRYPTED_STREAM = "EncryptedPackage".encode("utf-16-le")


class DocxOpenError(Exception):
    def __init__(self, info: ErrorInfo):
        super().__init__(info.message)
        self.info = info


def _link_core_properties(doc) -> None:
    """LibreOffice links docProps/core.xml with another relationship type. python-docx does not know it,
    so it makes up empty properties: the real author would stay in the clean copy, unseen."""
    for rel in doc.part.package.rels.values():
        if not rel.is_external and rel.target_part.content_type == CT.OPC_CORE_PROPERTIES:
            rel._reltype = RT.CORE_PROPERTIES


def open_docx(path: Path):
    """Error messages name the exception only: its text may hold the file path (a client's name)."""
    path = Path(path)
    try:
        with open(path, "rb") as f:
            head = f.read(len(_CFB_MAGIC))
    except OSError as e:
        raise DocxOpenError(ErrorInfo(code="bad_request", message=f"cannot read file ({type(e).__name__})")) from e
    if head.startswith(_CFB_MAGIC):
        if _ENCRYPTED_STREAM in path.read_bytes():
            raise DocxOpenError(ErrorInfo(code="encrypted_file", message="password-protected Word file"))
        raise DocxOpenError(ErrorInfo(code="unsupported_type", message="old binary .doc, not .docx"))
    try:
        doc = docx.Document(str(path))
        _link_core_properties(doc)
        return doc
    except (PackageNotFoundError, zipfile.BadZipFile, KeyError, ValueError) as e:
        raise DocxOpenError(ErrorInfo(code="corrupt_file", message=f"not a valid .docx ({type(e).__name__})")) from e
    except Exception as e:  # lxml syntax errors and the like inside the package
        raise DocxOpenError(ErrorInfo(code="corrupt_file", message=f"cannot parse .docx ({type(e).__name__})")) from e


def _numbered(w: walker.Walk, file_id: str):
    """(segment_id, slot) for every slot with text, in walk order."""
    out, n = [], 0
    for slot in w.slots:
        if slot.text.strip():
            out.append((f"{file_id}:{n}", slot))
            n += 1
    return out


def _coverage(w: walker.Walk) -> Coverage:
    unique, seen = [], set()
    for u in w.uncovered:
        key = (u.reason, u.location.model_dump_json())
        if key not in seen:
            seen.add(key)
            unique.append(u)
    return Coverage(status="partial" if unique else "full", uncovered=unique)


class DocxAdapter:
    file_type = FileType.DOCX

    # ---------------------------------------------------------------- extract
    def extract(self, path: Path, file_id: str) -> ExtractResult:
        try:
            doc = open_docx(path)
        except DocxOpenError as e:
            return ExtractResult(file_id=file_id, file_type=FileType.DOCX, segments=[],
                                 coverage=Coverage(status="none"), error=e.info)
        w = walker.walk(doc)
        segments = [
            Segment(segment_id=sid, file_id=file_id, text=slot.text, location=slot.location,
                    hidden=slot.hidden_reason is not None, hidden_reason=slot.hidden_reason)
            for sid, slot in _numbered(w, file_id)
        ]
        return ExtractResult(file_id=file_id, file_type=FileType.DOCX, segments=segments,
                             coverage=_coverage(w))

    # ---------------------------------------------------------------- apply
    def apply(self, path: Path, extract: ExtractResult, plan: EditPlan, out_path: Path) -> ApplyResult:
        fid = extract.file_id

        def fail(info: ErrorInfo) -> ApplyResult:
            return ApplyResult(file_id=fid, applied_op_ids=[],
                               failed_op_ids=[o.op_id for o in plan.ops if o.enabled],
                               residue_check_passed=False, error=info)

        try:
            doc = open_docx(path)
        except DocxOpenError as e:
            return fail(e.info)
        w = walker.walk(doc)
        slots = dict(_numbered(w, fid))
        if set(slots) != {s.segment_id for s in extract.segments} or any(
                slots[s.segment_id].text != s.text for s in extract.segments):
            return fail(ErrorInfo(code="bad_request",
                                  message="the file does not match this extract (changed since extract?)"))

        check = ops.check_plan(extract.segments, plan)
        failed = dict(check.failed)
        by_seg: dict[str, list[EditOp]] = {}
        for op in check.ok_ops:
            by_seg.setdefault(op.segment_id, []).append(op)
        for sid, seg_ops in by_seg.items():
            failed.update(slots[sid].apply(seg_ops))
        applied = [o for o in check.ok_ops if o.op_id not in failed]

        hidden_removed = 0
        if plan.strip_hidden:
            for seg in extract.segments:
                if seg.hidden:
                    slots[seg.segment_id].strip()
                    hidden_removed += 1
            walker.drop_comments(doc, w)
        walker.drop_thumbnail(doc)
        walker.drop_textbox_fallbacks(doc, w)
        walker.flush_xml_parts(w)
        removed = ops.removed_values(extract, plan, applied)
        raw.scrub(doc.part.package, removed, {o.op_id: o.replacement for o in applied})

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(out_path))

        clean = self.extract(out_path, fid)
        residues = ops.find_residues(clean.segments, removed)
        if clean.error is None:
            seen = {r.op_id for r in residues}
            residues += [r for r in raw.residues(out_path, removed) if r.op_id not in seen]
        return ApplyResult(
            file_id=fid, output_path=str(out_path),
            applied_op_ids=[o.op_id for o in applied], failed_op_ids=list(failed),
            hidden_removed=hidden_removed,
            residue_check_passed=clean.error is None and not residues, residues=residues,
            error=clean.error,
        )
