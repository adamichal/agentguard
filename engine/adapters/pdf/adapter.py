"""Real FileAdapter for PDF (PyMuPDF). Implements agentguard_contracts.interfaces.FileAdapter.

extract(): one Segment per text block (logical reading order, Hebrew included), one per kind
           of hidden text in the block, plus annotations, bookmarks and metadata.
apply():   walk the same file again and check it matches the extract; turn each op into
           redaction bands (true removal of the glyphs, not a box drawn on top); write the
           replacement in the freed space; strip hidden text, annotations and metadata; save
           with garbage collection so the removed text is not left in old objects; re-extract
           and run the residue check. An op that removed a neighbouring glyph is reported in
           failed_op_ids (CONTRACT_NOTES item 3).

Note: PyMuPDF is AGPL. Fine for the course project, check before a customer pilot.
"""
from __future__ import annotations

from pathlib import Path

import pymupdf

from agentguard_contracts import (ApplyResult, Coverage, EditOp, EditPlan, ErrorInfo, ExtractResult,
                                  FileType, Segment)

from engine.adapters.doccommon import ops
from . import bidi, model, redact, walker


class PdfOpenError(Exception):
    def __init__(self, info: ErrorInfo):
        super().__init__(info.message)
        self.info = info


def open_pdf(path: Path) -> pymupdf.Document:
    """Error messages name the exception only: its text may hold the file path (a client's name)."""
    try:
        doc = pymupdf.open(str(path), filetype="pdf")
    except Exception as e:  # pymupdf raises FileDataError / RuntimeError subclasses
        code = "bad_request" if not Path(path).is_file() else "corrupt_file"
        raise PdfOpenError(ErrorInfo(code=code, message=f"cannot open PDF ({type(e).__name__})")) from e
    if doc.needs_pass:
        doc.close()
        raise PdfOpenError(ErrorInfo(code="encrypted_file", message="password-protected PDF"))
    return doc


def _numbered(w: walker.Walk, file_id: str):
    out, n = [], 0
    for slot in w.slots:
        if slot.text.strip():
            out.append((f"{file_id}:{n}", slot))
            n += 1
    return out


def _coverage(w: walker.Walk) -> Coverage:
    seen, unique = set(), []
    for u in w.uncovered:
        key = (u.reason, u.location.model_dump_json())
        if key not in seen:
            seen.add(key)
            unique.append(u)
    return Coverage(status="partial" if unique else "full", uncovered=unique)


def _page_glyphs(doc) -> dict[int, list[model.Glyph]]:
    return {pno: [g for block in model.PageScanner(doc[pno]).glyphs() for g in block]
            for pno in range(doc.page_count)}


class PdfAdapter:
    file_type = FileType.PDF

    # ---------------------------------------------------------------- extract
    def extract(self, path: Path, file_id: str) -> ExtractResult:
        try:
            doc = open_pdf(path)
        except PdfOpenError as e:
            return ExtractResult(file_id=file_id, file_type=FileType.PDF, segments=[],
                                 coverage=Coverage(status="none"), error=e.info)
        with doc:
            w = walker.walk(doc)
            segments = [
                Segment(segment_id=sid, file_id=file_id, text=slot.text, location=slot.location,
                        hidden=slot.hidden_reason is not None, hidden_reason=slot.hidden_reason)
                for sid, slot in _numbered(w, file_id)
            ]
            return ExtractResult(file_id=file_id, file_type=FileType.PDF, segments=segments,
                                 coverage=_coverage(w))

    # ---------------------------------------------------------------- apply
    def apply(self, path: Path, extract: ExtractResult, plan: EditPlan, out_path: Path) -> ApplyResult:
        fid = extract.file_id

        def fail(info: ErrorInfo) -> ApplyResult:
            return ApplyResult(file_id=fid, applied_op_ids=[],
                               failed_op_ids=[o.op_id for o in plan.ops if o.enabled],
                               residue_check_passed=False, error=info)

        try:
            doc = open_pdf(path)
        except PdfOpenError as e:
            return fail(e.info)
        with doc:
            w = walker.walk(doc)
            slots = dict(_numbered(w, fid))
            if set(slots) != {s.segment_id for s in extract.segments} or any(
                    slots[s.segment_id].text != s.text for s in extract.segments):
                return fail(ErrorInfo(code="bad_request",
                                      message="the file does not match this extract (changed since extract?)"))
            glyphs = _page_glyphs_from(w)

            check = ops.check_plan(extract.segments, plan)
            failed = dict(check.failed)
            by_seg: dict[str, list[EditOp]] = {}
            for op in check.ok_ops:
                by_seg.setdefault(op.segment_id, []).append(op)

            hidden_ids = {s.segment_id for s in extract.segments if s.hidden} if plan.strip_hidden else set()
            removed: dict[int, set[int]] = {}               # page -> id(glyph) taken away
            bands: dict[int, list[pymupdf.Rect]] = {}
            inserts: dict[int, list[tuple]] = {}            # page -> (rect, text, size, color)
            op_runs: dict[str, tuple[int, list[redact.Run]]] = {}

            for sid, seg_ops in by_seg.items():
                slot = slots[sid]
                if isinstance(slot, walker.ValueSlot):
                    slot.apply(seg_ops)
                    continue
                for op in seg_ops:
                    runs = redact.runs_for(slot.chars[op.start:op.end], glyphs[slot.page])
                    if not runs:
                        failed[op.op_id] = "no_glyphs"       # the range is only inserted spaces
                        continue
                    op_runs[op.op_id] = (slot.page, runs)
                    for r in runs:
                        bands.setdefault(slot.page, []).append(r.band)
                        removed.setdefault(slot.page, set()).update(id(g) for g in r.glyphs)
                    if sid not in hidden_ids:
                        g0 = runs[0].glyphs[0]
                        rtl = bidi.base_direction(slot.text) == "R"
                        inserts.setdefault(slot.page, []).append(
                            (runs[0].bbox, op.replacement, g0.size, g0.color, rtl))

            hidden_removed = 0
            for sid in hidden_ids:
                slot = slots[sid]
                hidden_removed += 1
                if isinstance(slot, walker.ValueSlot):
                    continue                                 # annotations/metadata: removed below
                for r in redact.runs_for(slot.chars, glyphs[slot.page]):
                    bands.setdefault(slot.page, []).append(r.band)
                    removed.setdefault(slot.page, set()).update(id(g) for g in r.glyphs)

            for pno, rects in bands.items():
                page = w.pages[pno]
                for rect in rects:
                    page.add_redact_annot(rect, fill=False)
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                      graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                      text=pymupdf.PDF_REDACT_TEXT_REMOVE)
                for link in page.get_links():                # a mailto: under a removed value
                    if any(pymupdf.Rect(link["from"]).intersects(r.bbox) for _, runs in
                           [v for v in op_runs.values() if v[0] == pno] for r in runs):
                        page.delete_link(link)
            for pno, items in inserts.items():
                for rect, text, size, color, rtl in items:
                    redact.insert_text(w.pages[pno], rect, text, size, color, rtl)

            if plan.strip_hidden:
                for page in w.pages.values():
                    for annot in list(page.annots() or []):
                        if annot.type[0] not in (pymupdf.PDF_ANNOT_LINK, pymupdf.PDF_ANNOT_WIDGET):
                            page.delete_annot(annot)
                doc.set_toc([])
            doc.scrub(attached_files=False, clean_pages=False, embedded_files=False, hidden_text=False,
                      javascript=True, metadata=plan.strip_hidden, redactions=False, redact_images=0,
                      remove_links=False, reset_fields=False, reset_responses=plan.strip_hidden,
                      thumbnails=True, xml_metadata=plan.strip_hidden)

            out_path = Path(out_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            doc.save(str(out_path), garbage=4, deflate=True, clean=True)

        # collateral: every kept neighbour of a removed run must still be on the page
        with pymupdf.open(str(out_path)) as out_doc:
            after = _page_glyphs(out_doc)
        for op_id, (pno, runs) in op_runs.items():
            for run in runs:
                for n in redact.neighbours(run, glyphs[pno], removed.get(pno, set())):
                    if not any(g.c == n.c and abs(g.origin[0] - n.origin[0]) < 1 and abs(g.origin[1] - n.origin[1]) < 1
                               for g in after.get(pno, [])):
                        failed.setdefault(op_id, "collateral")
        applied = [o for o in check.ok_ops if o.op_id not in failed or failed[o.op_id] == "collateral"]

        clean = self.extract(out_path, fid)
        residues = ops.find_residues(clean.segments, ops.removed_values(extract, plan, applied))
        return ApplyResult(
            file_id=fid, output_path=str(out_path),
            applied_op_ids=[o.op_id for o in applied if o.op_id not in failed], failed_op_ids=list(failed),
            hidden_removed=hidden_removed,
            residue_check_passed=clean.error is None and not residues, residues=residues,
            error=clean.error,
        )


def _page_glyphs_from(w: walker.Walk) -> dict[int, list[model.Glyph]]:
    """All glyphs of each page as the walk saw them (same objects the slots point to)."""
    out: dict[int, list[model.Glyph]] = {}
    seen: set[int] = set()
    for slot in w.slots:
        if isinstance(slot, walker.TextSlot):
            for c in slot.chars:
                if c.glyph is not None and id(c.glyph) not in seen:
                    seen.add(id(c.glyph))
                    out.setdefault(slot.page, []).append(c.glyph)
    return out
