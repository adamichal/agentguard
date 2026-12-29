"""Excel (.xlsx) adapter (Author: Agam Cohen). Implements agentguard_contracts.interfaces.FileAdapter.

    from engine.adapters.xlsx.adapter import XlsxAdapter
    ex = XlsxAdapter().extract(path, file_id)
    res = XlsxAdapter().apply(path, ex, plan, out_path)

    python -m engine.adapters.xlsx.adapter extract FILE [--file-id ID]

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
from urllib.parse import quote, unquote, unquote_plus

from agentguard_contracts import (ApplyResult, Coverage, EditPlan, ErrorInfo, ExtractResult, FileType,
                                  Location, Segment, UncoveredPart)

from engine.adapters.doccommon import ops as doc_ops

_CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # OLE container: encrypted xlsx or old .xls
_CURRENCY_FMT = re.compile(r"₪|\$|€|£|\[\$(?:₪|ILS|NIS|USD|EUR)|ש\"ח|ש״ח")
_META_FIELDS = ["creator", "lastModifiedBy", "title", "subject", "keywords", "description", "category",
                "contentStatus", "identifier", "language", "version"]
_HF_PARTS = [("oddHeader", "header"), ("evenHeader", "header"), ("firstHeader", "header"),
             ("oddFooter", "footer"), ("evenFooter", "footer"), ("firstFooter", "footer")]
_DV_FIELDS = ["formula1", "prompt", "promptTitle", "error", "errorTitle"]


@dataclass
class Slot:
    text: str
    location: Location
    hidden: bool
    hidden_reason: str | None
    set_text: Callable[[str], None]     # write a new value for this slot
    clear: Callable[[], None]           # remove the slot's content (strip hidden)
    number_cell: tuple[str, str] | None = None   # (sheet, coordinate) of a cell whose value is a number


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
                _hyperlink_slots(w, ws, cell)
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
                                        reason is not None, reason, set_, clear,
                                        (ws.title, cell.coordinate) if not isinstance(v, str) else None))
                if cell.comment is not None and cell.comment.text.strip():
                    def set_c(new, cell=cell):
                        from openpyxl.comments import Comment  # noqa: PLC0415
                        cell.comment = Comment(new, "") if new.strip() else None

                    def clear_c(cell=cell):
                        cell.comment = None
                    w.slots.append(Slot(cell.comment.text, Location(file_type=FileType.XLSX, sheet=ws.title,
                                                                    cell=cell.coordinate, part="comment"),
                                        True, "comment", set_c, clear_c))
        _validation_slots(w, ws, sh_reason)
        _header_footer_slots(w, ws, sh_reason)
        _defined_name_slots(w, wb, ws.title, getattr(ws, "defined_names", None), sh_reason)
        if getattr(ws, "_images", None) or getattr(ws, "_charts", None):
            # images are not read (no OCR); chart titles are cleared on apply, chart data comes from cells
            w.uncovered.append(UncoveredPart(location=Location(file_type=FileType.XLSX, sheet=ws.title),
                                             reason="embedded_object"))
        if getattr(ws, "_pivots", None):
            # a pivot cache keeps a full copy of the source data: not read, removed on apply
            w.uncovered.append(UncoveredPart(location=Location(file_type=FileType.XLSX, sheet=ws.title),
                                             reason="unsupported_part"))
    if getattr(wb, "_agentguard_pivots", None):
        # pivot caches were taken out on open (they are not written to the clean copy)
        w.uncovered.append(UncoveredPart(location=Location(file_type=FileType.XLSX), reason="unsupported_part"))
    _defined_name_slots(w, wb, None, wb.defined_names, None)
    _custom_property_slots(w, wb)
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


def _slot(w: _Walk, text, location: Location, hidden: bool, reason, set_text, clear) -> None:
    if isinstance(text, str) and text.strip():
        w.slots.append(Slot(text, location, hidden, reason, set_text, clear))


def _hyperlink_slots(w: _Walk, ws, cell) -> None:
    """Link target (mailto:, https://...) and tooltip. Not hidden (the user sees them on hover),
    so only detected values are edited; the link itself is kept."""
    link = cell.hyperlink
    if link is None:
        return
    loc = Location(file_type=FileType.XLSX, sheet=ws.title, cell=cell.coordinate, part="metadata")
    for field in ("target", "tooltip", "display"):
        value = getattr(link, field, None)
        encoded = field == "target" and isinstance(value, str) and _url_decoded(value) != value
        if encoded:
            value = _url_decoded(value)   # "%D7%99%D7%A9..." in a link address is a name too (sheet row 109)

        def set_(new, link=link, field=field, encoded=encoded):
            if encoded and new:
                new = quote(new, safe=_URL_SAFE)
            setattr(link, field, new or None)

        def clear(cell=cell):
            cell.hyperlink = None
        _slot(w, value, loc, False, None, set_, clear)


_URL_SAFE = ":/?#[]@!$&'()*+,;=%-._~"


def _url_decoded(value: str) -> str:
    """The link address as text: %-escapes decoded, and "+" in the query is a space ("name=David+Cohen", row 109)."""
    base, sep, query = value.partition("?")
    try:
        return unquote(base, errors="strict") + sep + unquote_plus(query, errors="strict")
    except UnicodeDecodeError:
        return value


def _validation_slots(w: _Walk, ws, sh_reason) -> None:
    """Data validation: the dropdown list ("a,b,c") and the input / error messages."""
    dvs = getattr(getattr(ws, "data_validations", None), "dataValidation", None) or []
    for dv in dvs:
        for field in _DV_FIELDS:
            val = getattr(dv, field, None)
            if field == "formula1" and not (isinstance(val, str) and val.startswith('"')):
                continue                                  # a range reference, not a literal list
            loc = Location(file_type=FileType.XLSX, sheet=ws.title, part="metadata",
                           cell=str(dv.sqref).split()[0] if dv.sqref else None)

            def set_(new, dv=dv, field=field):
                setattr(dv, field, new or None)

            def clear(dv=dv, field=field):
                setattr(dv, field, None)
            _slot(w, val, loc, sh_reason is not None, sh_reason, set_, clear)


def _header_footer_slots(w: _Walk, ws, sh_reason) -> None:
    """Print headers and footers (left / center / right of odd, even and first pages)."""
    for attr, part in _HF_PARTS:
        hf = getattr(ws, attr, None)
        if hf is None:
            continue
        for side in ("left", "center", "right"):
            item = getattr(hf, side, None)
            if item is None:
                continue

            def set_(new, item=item):
                item.text = new or None

            def clear(item=item):
                item.text = None
            _slot(w, item.text, Location(file_type=FileType.XLSX, sheet=ws.title, part=part),
                  sh_reason is not None, sh_reason, set_, clear)


def _defined_name_slots(w: _Walk, wb, sheet: str | None, names, sh_reason) -> None:
    """Defined names (Name Manager): the name, and its value when it holds a literal ("...").
    A plain range reference is skipped: it follows the sheet name."""
    if not names:
        return
    for name, dn in list(names.items()):
        loc = Location(file_type=FileType.XLSX, sheet=sheet, part="metadata")

        def rename(new, names=names, name=name):
            _rename_defined_name(wb, names, name, new)

        def drop(names=names, name=name):
            names.pop(name, None)
        if not name.startswith("_xlnm"):                  # built-in names (print area...) stay
            _slot(w, name, loc, sh_reason is not None, sh_reason, rename, drop)
        val = dn.attr_text
        if isinstance(val, str) and '"' in val:
            def set_v(new, dn=dn):
                dn.attr_text = new
            _slot(w, val, loc, sh_reason is not None, sh_reason, set_v, drop)


def _rename_defined_name(wb, names, old: str, new: str) -> None:
    new = re.sub(r"\W", "_", new) or "Name"
    if not re.match(r"[A-Za-z_\u0590-\u05FF]", new):
        new = "_" + new
    if new == old or old not in names:
        return
    dn = names.pop(old)
    dn.name = new
    names[new] = dn
    pat = re.compile(rf"(?<![\w.]){re.escape(old)}(?![\w(])")
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.value = pat.sub(new, cell.value)


def _custom_property_slots(w: _Walk, wb) -> None:
    """File > Info > Properties > Custom (docProps/custom.xml): hidden metadata."""
    props = getattr(wb, "custom_doc_props", None)
    if props is None:
        return
    for prop in list(getattr(props, "props", [])):
        val = getattr(prop, "value", None)
        if not isinstance(val, str):
            continue

        def set_(new, prop=prop):
            prop.value = new

        def clear(prop=prop, props=props):
            if prop in props.props:
                props.props.remove(prop)
        _slot(w, val, Location(file_type=FileType.XLSX, part="metadata"), True, "metadata", set_, clear)


def _sanitize_unread_parts(wb) -> None:
    """Parts the walk does not read but that can hold copies of the data: removed or cleared."""
    for ws in wb.worksheets:
        if getattr(ws, "_pivots", None):
            ws._pivots = []                               # pivot caches keep the original source rows
        for chart in getattr(ws, "_charts", []) or []:
            chart.title = None
            for axis in ("x_axis", "y_axis", "z_axis"):
                ax = getattr(chart, axis, None)
                if ax is not None:
                    ax.title = None
            for series in getattr(chart, "series", []) or []:
                tx = getattr(series, "tx", None)
                if tx is not None and getattr(tx, "v", None):
                    series.tx = None                      # literal series names (cell refs are kept)
                _clear_chart_caches(series)
        for table in getattr(ws, "tables", {}).values():
            _sync_table_columns(ws, table)


def _clear_chart_caches(series) -> None:
    """A chart keeps a cached copy of the cells it shows (category names, values, series names) next to the cell
    references (sheet row 115: the client names stayed in xl/charts/chart1.xml). The references stay, so Excel rebuilds
    the chart from the clean cells; literal data has no reference and is dropped."""
    for part in ("tx", "cat", "val", "xVal", "yVal", "bubbleSize"):
        data = getattr(series, part, None)
        if data is None:
            continue
        for ref, cache in (("strRef", "strCache"), ("numRef", "numCache"), ("multiLvlStrRef", "multiLvlStrCache")):
            r = getattr(data, ref, None)
            if r is not None and getattr(r, cache, None) is not None:
                setattr(r, cache, None)
        if getattr(data, "strLit", None) is not None or getattr(data, "numLit", None) is not None:
            setattr(series, part, None)


def _sync_table_columns(ws, table) -> None:
    """A table keeps its own copy of the header texts: make it match the (edited) header row."""
    from openpyxl.utils.cell import range_boundaries  # noqa: PLC0415
    try:
        min_col, min_row, max_col, _ = range_boundaries(table.ref)
    except Exception:
        return
    used: set[str] = set()
    for i, col in enumerate(table.tableColumns or []):
        value = ws.cell(row=min_row, column=min_col + i).value
        name = str(value) if value not in (None, "") else f"Column{i + 1}"
        while name in used:
            name += "_"
        used.add(name)
        col.name = name


def _raw_pattern(value: str, key: str):
    """The shared residue rules of doccommon.ops.value_regex, in any letter case (as docx/raw.py does):
    "Tal" is not found in horizontal="center", "major" is found in "Major", "כהן" in "לכהן", 1500 not in
    15000; a stripped hidden value only as whole words. None for values too short to search for."""
    value = doc_ops._norm(value)
    return re.compile(doc_ops.value_regex(value, key), re.IGNORECASE) if len(value) >= RAW_MIN_LEN else None


RAW_MIN_LEN = 3


def raw_residues(path: Path, removed: dict[str, str]):
    """Format-independent residue check: every XML part of the saved file, decoded
    (&#1497; -> י), searched for every removed value. Catches places the walk does not read."""
    import html  # noqa: PLC0415
    from agentguard_contracts import Residue  # noqa: PLC0415
    with zipfile.ZipFile(path) as z:
        texts = [(name, doc_ops._norm(html.unescape(z.read(name).decode("utf-8", "replace"))))
                 for name in z.namelist() if name.endswith((".xml", ".rels", ".vml"))]
    texts += [(name, doc_ops._norm(_url_decoded(text))) for name, text in texts if "%" in text or "+" in text]   # link addresses
    found: list[Residue] = []
    for key, value in removed.items():
        pattern = _raw_pattern(value, key)
        if pattern is None:
            continue
        escaped = _raw_pattern(html.escape(doc_ops._norm(value), quote=False), key)
        for name, text in texts:
            if pattern.search(text) or (escaped and escaped.search(text)):
                found.append(Residue(op_id=key, found_in=Location(file_type=FileType.XLSX, part="metadata",
                                                                  sheet=name)))
                break
    return found


DERIVED_LABEL = "סכום מוסתר"   # a formula computed from amounts that were generalized away


def _formula_refs(formula: str, sheet: str):
    """(sheet, min_col, min_row, max_col, max_row) for every cell or range a formula reads.
    None in a bound means a whole column or row (A:A, 3:3)."""
    from openpyxl.formula import Tokenizer  # noqa: PLC0415
    from openpyxl.utils.cell import range_boundaries  # noqa: PLC0415
    try:
        tokens = Tokenizer(formula).items
    except Exception:
        return
    for tok in tokens:
        if tok.type != "OPERAND" or tok.subtype != "RANGE":
            continue
        ref, where = tok.value, sheet
        if "!" in ref:
            where, ref = ref.rsplit("!", 1)
            where = where.strip("'").replace("''", "'")
        try:
            yield (where, *range_boundaries(ref.replace("$", "")))
        except Exception:
            continue                                   # a defined name or a table reference


def _hide_dependent_formulas(wb, changed: set[tuple[str, str]]) -> int:
    """A number that became text ("עד 100 אלף ₪") breaks every formula that adds it up: SUM gives 0,
    AVERAGE an error. Those totals are sensitive too, so each formula that reads a changed cell, directly
    or through another formula, is replaced by DERIVED_LABEL. Returns how many were replaced."""
    from openpyxl.utils.cell import coordinate_to_tuple  # noqa: PLC0415
    if not changed:
        return 0
    formulas = [(ws.title, c) for ws in wb.worksheets for row in ws.iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=")]
    pos = {}
    for sheet, coord in changed:
        r, c = coordinate_to_tuple(coord)
        pos.setdefault(sheet, set()).add((r, c))

    def reads_changed(sheet, cell) -> bool:
        for where, c1, r1, c2, r2 in _formula_refs(cell.value, sheet):
            for r, c in pos.get(where, ()):
                if (c1 is None or c1 <= c <= c2) and (r1 is None or r1 <= r <= r2):
                    return True
        return False

    replaced, grew = 0, True
    while grew:                                        # totals of totals: repeat until nothing changes
        grew = False
        for sheet, cell in formulas:
            if isinstance(cell.value, str) and cell.value.startswith("=") and reads_changed(sheet, cell):
                cell.value = DERIVED_LABEL
                pos.setdefault(sheet, set()).add((cell.row, cell.column))
                replaced += 1
                grew = True
    return replaced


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


_PIVOT_PART = re.compile(r"^xl/(?:pivotCache|pivotTables)/")


def _without_pivots(path: Path):
    """(file to load, pivot sheets) with every pivot table and pivot cache taken out before openpyxl reads the file.
    A pivot cache keeps a full copy of the source rows, and openpyxl fails on many pivots Excel writes, so no clean
    copy was made at all (sheet row 115). The pivot's output cells are ordinary cells and are still read."""
    import io  # noqa: PLC0415
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if not any(_PIVOT_PART.match(n) for n in names):
                return str(path), []
            parts = {n: z.read(n) for n in names}
    except (zipfile.BadZipFile, OSError):
        return str(path), []
    pivot_sheets: list[str] = []
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            if _PIVOT_PART.match(name):
                continue
            if name == "xl/workbook.xml":
                data = re.sub(rb"<(?:\w+:)?pivotCaches\b.*?</(?:\w+:)?pivotCaches>|<(?:\w+:)?pivotCaches\s*/>", b"",
                              data, flags=re.S)
            elif name.endswith(".rels"):
                kept = re.sub(rb"<Relationship\b[^>]*?/pivot(?:CacheDefinition|Table)\"[^>]*/>", b"", data)
                if kept != data and name.startswith("xl/worksheets/_rels/"):
                    pivot_sheets.append(name.rsplit("/", 1)[1].removesuffix(".rels"))
                data = kept
            elif name == "[Content_Types].xml":
                data = re.sub(rb"<Override\b[^>]*PartName=\"/xl/(?:pivotCache|pivotTables)/[^>]*/>", b"", data)
            z.writestr(name, data)
    out.seek(0)
    return out, pivot_sheets or ["?"]


def open_xlsx(path: Path):
    import openpyxl  # noqa: PLC0415
    path = Path(path)
    try:
        head = path.read_bytes()[:8]
    except OSError as e:
        raise XlsxOpenError(ErrorInfo(code="bad_request", message=f"cannot read file: {type(e).__name__}")) from e
    if head.startswith(_CFB_MAGIC):
        if "EncryptedPackage".encode("utf-16-le") in path.read_bytes():
            raise XlsxOpenError(ErrorInfo(code="encrypted_file", message="password-protected Excel file"))
        raise XlsxOpenError(ErrorInfo(code="unsupported_type", message="old binary .xls, not .xlsx"))
    source, had_pivots = _without_pivots(path)
    try:
        wb = openpyxl.load_workbook(source, data_only=False, keep_vba=False, keep_links=False)
        wb._agentguard_pivots = had_pivots
        return wb
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        raise XlsxOpenError(ErrorInfo(code="corrupt_file", message=f"not a valid .xlsx: {type(e).__name__}")) from e
    except Exception as e:
        raise XlsxOpenError(ErrorInfo(code="corrupt_file", message=f"cannot parse .xlsx: {type(e).__name__}")) from e


def _numbered(w: _Walk, file_id: str):
    out, n = [], 0
    for slot in w.slots:
        if slot.text.strip():
            out.append((f"{file_id}:{n}", slot))
            n += 1
    return out


class XlsxAdapter:
    """FileAdapter for .xlsx."""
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
        now_text: set[tuple[str, str]] = set()      # number cells that the plan turned into text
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
                    if slot.number_cell:
                        now_text.add(slot.number_cell)
        _hide_dependent_formulas(wb, now_text)       # totals of generalized amounts become a label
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
        _sanitize_unread_parts(wb)
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(".tmp.xlsx")
        try:
            wb.save(str(tmp))
            shutil.move(str(tmp), str(out_path))
        except Exception as e:
            return ApplyResult(file_id=fid, applied_op_ids=[], residue_check_passed=False,
                               error=ErrorInfo(code="internal", message=f"cannot save: {type(e).__name__}"))

        clean = self.extract(out_path, fid)
        removed = doc_ops.removed_values(extract, plan, check.ok_ops)
        residues = doc_ops.find_residues(clean.segments, removed)
        seen = {r.op_id for r in residues}
        residues += [r for r in raw_residues(out_path, removed) if r.op_id not in seen]
        return ApplyResult(file_id=fid, output_path=str(out_path), applied_op_ids=[o.op_id for o in check.ok_ops],
                           failed_op_ids=sorted(check.failed), hidden_removed=hidden_removed,
                           residue_check_passed=not residues and clean.error is None, residues=residues)


def _main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m engine.adapters.xlsx.adapter")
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
