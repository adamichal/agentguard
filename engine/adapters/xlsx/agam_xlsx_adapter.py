"""agam — Excel (.xlsx) adapter (Author: Agam Cohen). Implements agentguard_contracts.interfaces.FileAdapter.

    from engine.adapters.xlsx.agam_xlsx_adapter import XlsxAdapter
    ex = XlsxAdapter().extract(path, file_id)
    res = XlsxAdapter().apply(path, ex, plan, out_path)

    python -m engine.adapters.xlsx.agam_xlsx_adapter extract FILE [--file-id ID]

extract(): one Segment per non-empty slot, in a fixed walk order (ids f"{file_id}:{n}"):
  * per sheet: its name (part="sheet_name"), then every cell in row order:
      - text cells (part="cell"); numbers only when they can be sensitive: integers of 7+ digits
        (IDs, phones, accounts) or cells with a currency number format (rendered "12,500 ₪");
      - formulas (part="formula", text = the formula, e.g. '="ת"ז "&B2')
      - cell comments (part="comment", hidden, reason "comment")
  * document properties: creator, last modified by, title, subject, keywords, description,
    category (part="metadata", hidden, reason "metadata")
  hidden: a hidden / very hidden sheet ("hidden_sheet", its name and all its cells), a hidden row
  or column ("hidden_row_col"), white font on no fill ("white_text").
  coverage: "partial" when the workbook has images, charts or embedded objects (not read).

apply(): re-walk the same file and check it still matches the extract; apply the plan slot by
  slot (a number cell that gets an op becomes text); if plan.strip_hidden: clear hidden cells,
  clear and rename hidden sheets ("hidden_1"...), delete comments, clear properties; formulas that
  are not touched are kept as formulas (Excel recalculates them on open; no stale cached values
  are written). References to a renamed sheet inside formulas are renamed too. Then re-extract
  the clean copy and run the shared residue check (engine.adapters.doccommon.ops).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from agentguard_contracts import (ApplyResult, Coverage, EditPlan, ErrorInfo, ExtractResult, FileType,
                                  Location, Segment, UncoveredPart)

from engine.adapters.doccommon import ops as doc_ops

_CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # OLE container: encrypted xlsx or old .xls
_CURRENCY_FMT = re.compile(r"₪|\$|€|£|\[\$(?:₪|ILS|NIS|USD|EUR)|ש\"ח|ש״ח")
_META_FIELDS = ["creator", "lastModifiedBy", "title", "subject", "keywords", "description", "category"]


@dataclass
class Slot:
    text: str
    location: Location
    hidden: bool
    hidden_reason: str | None
    set_text: Callable[[str], None]     # write a new value for this slot
    clear: Callable[[], None]           # remove the slot's content (strip hidden)


def _is_white(cell) -> bool:
    try:
        color = cell.font.color
        rgb = (color.rgb if color is not None and color.type == "rgb" else None) or ""
        fill = cell.fill.fgColor.rgb if cell.fill is not None and cell.fill.fill_type else None
    except Exception:
        return False
    return isinstance(rgb, str) and rgb.upper().endswith("FFFFFF") and (not fill or str(fill).upper().endswith("FFFFFF"))


def _number_text(cell) -> str | None:
    v = cell.value
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    fmt = cell.number_format or ""
    m = _CURRENCY_FMT.search(fmt)
    if m:
        sym = "₪" if any(x in m.group(0) for x in ("₪", "ILS", "NIS", "ש")) else \
            "$" if ("$" in m.group(0) and "€" not in m.group(0)) else "€" if "€" in m.group(0) else "£"
        num = f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"
        return f"{num} {sym}"
    if float(v).is_integer() and len(str(abs(int(v)))) >= 7:
        return str(int(v))
    return None


class _Walk:
    def __init__(self, wb):
        self.wb = wb
        self.slots: list[Slot] = []
        self.uncovered: list[UncoveredPart] = []


def walk(wb) -> _Walk:
    w = _Walk(wb)
    for ws in wb.worksheets:
        sheet_hidden = ws.sheet_state in ("hidden", "veryHidden")
        sh_reason = "hidden_sheet" if sheet_hidden else None

        def rename(new, ws=ws):
            _rename_sheet(wb, ws, new)
        w.slots.append(Slot(ws.title, Location(file_type=FileType.XLSX, part="sheet_name", sheet=ws.title),
                            sheet_hidden, sh_reason, rename, lambda ws=ws: None))
        hidden_rows = {r for r, d in ws.row_dimensions.items() if d.hidden}
        hidden_cols = {c for c, d in ws.column_dimensions.items() if d.hidden}
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if v is None:
                    continue
                col_hidden = cell.column_letter in hidden_cols
                reason = sh_reason or ("hidden_row_col" if (cell.row in hidden_rows or col_hidden) else None)
                if reason is None and _is_white(cell):
                    reason = "white_text"
                is_formula = isinstance(v, str) and v.startswith("=")
                text = v if isinstance(v, str) else _number_text(cell)
                if text is not None and text.strip():
                    def set_(new, cell=cell):
                        cell.value = new

                    def clear(cell=cell):
                        cell.value = None
                    w.slots.append(Slot(text, Location(file_type=FileType.XLSX, sheet=ws.title,
                                                       cell=cell.coordinate,
                                                       part="formula" if is_formula else "cell"),
                                        reason is not None, reason, set_, clear))
                if cell.comment is not None and cell.comment.text.strip():
                    def set_c(new, cell=cell):
                        from openpyxl.comments import Comment  # noqa: PLC0415
                        cell.comment = Comment(new, "") if new.strip() else None

                    def clear_c(cell=cell):
                        cell.comment = None
                    w.slots.append(Slot(cell.comment.text, Location(file_type=FileType.XLSX, sheet=ws.title,
                                                                    cell=cell.coordinate, part="comment"),
                                        True, "comment", set_c, clear_c))
        if getattr(ws, "_images", None) or getattr(ws, "_charts", None):
            w.uncovered.append(UncoveredPart(location=Location(file_type=FileType.XLSX, sheet=ws.title),
                                             reason="embedded_object"))
    props = wb.properties
    for field in _META_FIELDS:
        val = getattr(props, field, None)
        if field == "creator" and val == "openpyxl":
            continue                      # openpyxl's own default when the file names no author
        if isinstance(val, str) and val.strip():
            def set_p(new, field=field):
                setattr(props, field, new or None)

            def clear_p(field=field):
                setattr(props, field, None)
            w.slots.append(Slot(val, Location(file_type=FileType.XLSX, part="metadata"), True, "metadata",
                                set_p, clear_p))
    return w


def _quote(name: str) -> str:
    return "'" + name.replace("'", "''") + "'"


def _rename_sheet(wb, ws, new: str) -> None:
    """Rename a sheet and every formula reference to it (Sheet!A1 and 'Sheet name'!A1)."""
    new = re.sub(r"[\\/*?:\[\]]", "_", new)[:31] or "Sheet"
    old = ws.title
    if new == old:
        return
    taken = {s.title for s in wb.worksheets if s is not ws}
    base, n = new, 1
    while new in taken:
        n += 1
        new = f"{base[:28]}_{n}"
    ws.title = new
    pats = [_quote(old) + "!"] + ([old + "!"] if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", old) else [])
    for other in wb.worksheets:
        for row in other.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    v = cell.value
                    for p in pats:
                        v = v.replace(p, _quote(new) + "!")
                    cell.value = v
    for dn in list(getattr(wb, "defined_names", {}).values()) if hasattr(wb.defined_names, "values") else []:
        if dn.attr_text:
            for p in pats:
                dn.attr_text = dn.attr_text.replace(p, _quote(new) + "!")


def _is_referenced(wb, ws) -> bool:
    """True if a formula on another sheet, or a defined name, points at this sheet."""
    name = ws.title
    pats = [_quote(name) + "!"] + ([name + "!"] if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", name) else [])
    for other in wb.worksheets:
        if other is ws:
            continue
        for row in other.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("=") and any(p in cell.value for p in pats):
                    return True
    try:
        names = list(wb.defined_names.values())
    except Exception:
        names = []
    return any(dn.attr_text and any(p in dn.attr_text for p in pats) for dn in names)


class XlsxOpenError(Exception):
    def __init__(self, info: ErrorInfo):
        super().__init__(info.message)
        self.info = info


def open_xlsx(path: Path):
    import openpyxl  # noqa: PLC0415
    path = Path(path)
    try:
        head = path.read_bytes()[:8]
    except OSError as e:
        raise XlsxOpenError(ErrorInfo(code="bad_request", message=f"cannot read file: {e}")) from e
    if head.startswith(_CFB_MAGIC):
        if "EncryptedPackage".encode("utf-16-le") in path.read_bytes():
            raise XlsxOpenError(ErrorInfo(code="encrypted_file", message="password-protected Excel file"))
        raise XlsxOpenError(ErrorInfo(code="unsupported_type", message="old binary .xls, not .xlsx"))
    try:
        return openpyxl.load_workbook(str(path), data_only=False, keep_vba=False, keep_links=False)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        raise XlsxOpenError(ErrorInfo(code="corrupt_file", message=f"not a valid .xlsx: {e}")) from e
    except Exception as e:
        raise XlsxOpenError(ErrorInfo(code="corrupt_file", message=f"cannot parse .xlsx: {e}")) from e


def _numbered(w: _Walk, file_id: str):
    out, n = [], 0
    for slot in w.slots:
        if slot.text.strip():
            out.append((f"{file_id}:{n}", slot))
            n += 1
    return out


class XlsxAdapter:
    """FileAdapter for .xlsx (Agam)."""
    file_type = FileType.XLSX

    def extract(self, path: Path, file_id: str) -> ExtractResult:
        try:
            wb = open_xlsx(path)
        except XlsxOpenError as e:
            return ExtractResult(file_id=file_id, file_type=FileType.XLSX, segments=[],
                                 coverage=Coverage(status="none"), error=e.info)
        w = walk(wb)
        segs = [Segment(segment_id=sid, file_id=file_id, text=slot.text, location=slot.location,
                        hidden=slot.hidden, hidden_reason=slot.hidden_reason)
                for sid, slot in _numbered(w, file_id)]
        status = "partial" if w.uncovered else "full"
        return ExtractResult(file_id=file_id, file_type=FileType.XLSX, segments=segs,
                             coverage=Coverage(status=status, uncovered=w.uncovered))

    def apply(self, path: Path, extract: ExtractResult, plan: EditPlan, out_path: Path) -> ApplyResult:
        fid = extract.file_id
        try:
            wb = open_xlsx(path)
        except XlsxOpenError as e:
            return ApplyResult(file_id=fid, applied_op_ids=[], residue_check_passed=False, error=e.info)
        w = walk(wb)
        numbered = _numbered(w, fid)
        if [(sid, s.text) for sid, s in numbered] != [(s.segment_id, s.text) for s in extract.segments]:
            return ApplyResult(file_id=fid, applied_op_ids=[], residue_check_passed=False,
                               error=ErrorInfo(code="bad_request",
                                               message="file changed since extract (segments differ)"))
        check = doc_ops.check_plan(extract.segments, plan)
        by_seg: dict[str, list] = {}
        for op in check.ok_ops:
            by_seg.setdefault(op.segment_id, []).append(op)

        hidden_removed = 0
        hidden_sheets = 0
        renames: list[tuple[Slot, str]] = []
        for (sid, slot), seg in zip(numbered, extract.segments):
            if seg.hidden and plan.strip_hidden:
                hidden_removed += 1
                if slot.location.part == "sheet_name":
                    hidden_sheets += 1
                    renames.append((slot, f"hidden_{hidden_sheets}"))
                else:
                    slot.clear()
                continue
            ops_here = by_seg.get(sid)
            if ops_here:
                new = doc_ops.apply_to_text(seg.text, ops_here)
                if slot.location.part == "sheet_name":
                    renames.append((slot, new))
                else:
                    slot.set_text(new)
        hidden_ws = [ws for ws in wb.worksheets if ws.sheet_state in ("hidden", "veryHidden")] \
            if plan.strip_hidden else []
        unreferenced = {id(ws) for ws in hidden_ws if not _is_referenced(wb, ws)}
        for slot, new in renames:            # sheet renames last, so formula updates see final text
            ws = wb[slot.location.sheet] if slot.location.sheet in wb.sheetnames else None
            if ws is not None and id(ws) in unreferenced:
                continue                     # removed below
            slot.set_text(new)
        for ws in hidden_ws:
            if id(ws) in unreferenced:
                wb.remove(ws)                # nothing points at it: drop the sheet entirely
                continue
            for row in ws.iter_rows():       # formulas elsewhere use it: keep it, renamed and empty
                for cell in row:
                    cell.value = None
                    cell.comment = None
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(".tmp.xlsx")
        try:
            wb.save(str(tmp))
            shutil.move(str(tmp), str(out_path))
        except Exception as e:
            return ApplyResult(file_id=fid, applied_op_ids=[], residue_check_passed=False,
                               error=ErrorInfo(code="internal", message=f"cannot save: {e}"))

        clean = self.extract(out_path, fid)
        removed = doc_ops.removed_values(extract, plan, check.ok_ops)
        # a stripped hidden sheet's NAME is only a residue if it is still a sheet name
        residues = doc_ops.find_residues(clean.segments, removed)
        return ApplyResult(file_id=fid, output_path=str(out_path), applied_op_ids=[o.op_id for o in check.ok_ops],
                           failed_op_ids=sorted(check.failed), hidden_removed=hidden_removed,
                           residue_check_passed=not residues and clean.error is None, residues=residues)


def _main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m engine.adapters.xlsx.agam_xlsx_adapter")
    ap.add_argument("cmd", choices=["extract"])
    ap.add_argument("file")
    ap.add_argument("--file-id", default="f1")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    ex = XlsxAdapter().extract(Path(args.file), args.file_id)
    print(json.dumps(ex.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0 if ex.error is None else 1


if __name__ == "__main__":
    raise SystemExit(_main())
