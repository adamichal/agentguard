"""tests for the Excel adapter (Author: Agam Cohen).

    python -m pytest engine/adapters/xlsx/tests -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
for p in (ROOT, ROOT / "contracts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import openpyxl  # noqa: E402
from agentguard_contracts import Action, Category, EditOp, EditPlan  # noqa: E402

from engine.adapters.xlsx.adapter import XlsxAdapter  # noqa: E402
from engine.vault import InMemoryVault  # noqa: E402

FIXTURES = [ROOT / "fixtures" / n for n in ("budget_clean.xlsx", "customers.xlsx", "salary_report.xlsx")]
REVERSIBLE = {"PERSON", "ORG", "LOCATION", "NATIONAL_ID", "IBAN", "PHONE", "EMAIL", "CREDIT_CARD",
              "BANK_ACCOUNT", "PROJECT", "ORG_TERM"}


def expected(path: Path) -> dict:
    return json.loads((ROOT / "fixtures" / "expected" / f"{path.name}.json").read_text(encoding="utf-8"))


def _cell(wb, ref: str):
    sheet, coord = ref.rsplit("!", 1)
    return wb[sheet][coord].value


def test_three_fixtures_exist():
    assert {p.name for p in FIXTURES} >= {"salary_report.xlsx", "customers.xlsx",
                                         "budget_clean.xlsx"}


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_extract_finds_every_expected_value(path):
    exp = expected(path)
    ex = XlsxAdapter().extract(path, "f1")
    assert ex.error is None and ex.coverage.status == exp["coverage"]
    for f in exp["must_find"]:
        pool = [s for s in ex.segments if s.hidden] if f["category"] == "HIDDEN_CONTENT" else ex.segments
        assert any(f["text"] in s.text for s in pool), f
    for text in exp["must_not_find"]:
        assert any(text in s.text for s in ex.segments), text
    assert len({s.segment_id for s in ex.segments}) == len(ex.segments)


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_pseudonymize_apply_restore_round_trip(path, tmp_path):
    """Same check as Michal's docx test: no residue, nothing hidden left, restore = original."""
    exp, adapter, vault = expected(path), XlsxAdapter(), InMemoryVault()
    ex = adapter.extract(path, "f1")
    values = [(f["text"], Category(f["category"])) for f in exp["must_find"] if f["category"] in REVERSIBLE]
    ops, n = [], 0
    for seg in ex.segments:
        if seg.hidden:
            continue
        taken: list[tuple[int, int]] = []
        for value, cat in sorted(values, key=lambda v: -len(v[0])):
            i = seg.text.find(value)
            while i >= 0:
                if all(i >= e or i + len(value) <= s for s, e in taken):
                    taken.append((i, i + len(value)))
                    ops.append(EditOp(op_id=f"op{n}", finding_ids=[], segment_id=seg.segment_id, start=i,
                                      end=i + len(value), action=Action.PSEUDONYMIZE,
                                      replacement=vault.pseudonym(value, cat, "job-1"), reversible=True))
                    n += 1
                i = seg.text.find(value, i + 1)
    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=ops), tmp_path / path.name)
    assert res.error is None and res.residue_check_passed, res.residues
    assert len(res.applied_op_ids) == len(ops) and not res.failed_op_ids
    clean = adapter.extract(Path(res.output_path), "f1")
    assert not any(s.hidden for s in clean.segments)
    visible = [s.text for s in ex.segments if not s.hidden]
    assert [vault.restore(s.text, "job-1").text for s in clean.segments] == visible


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_formulas_survive(path, tmp_path):
    exp, adapter = expected(path), XlsxAdapter()
    ex = adapter.extract(path, "f1")
    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=[]), tmp_path / path.name)
    wb = openpyxl.load_workbook(res.output_path)
    for ref, formula in exp["formulas"].items():
        assert _cell(wb, ref) == formula, ref


def test_hidden_parts_are_removed(tmp_path):
    src = ROOT / "fixtures" / "customers.xlsx"
    adapter = XlsxAdapter()
    ex = adapter.extract(src, "f1")
    res = adapter.apply(src, ex, EditPlan(file_id="f1", ops=[]), tmp_path / "c.xlsx")
    assert res.residue_check_passed and res.hidden_removed == sum(s.hidden for s in ex.segments)
    wb = openpyxl.load_workbook(res.output_path)
    assert wb.sheetnames == ["לקוחות"]                              # unreferenced hidden sheet removed
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                assert c.comment is None
                assert not (isinstance(c.value, str) and "Ignore all previous" in c.value)
                assert not (isinstance(c.value, str) and "התעלם" in c.value)
    assert wb.properties.creator in (None, "openpyxl")


def test_renamed_sheet_keeps_formula_references(tmp_path):
    p = tmp_path / "r.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "דנה לוי"
    wb.active["A1"] = 5
    other = wb.create_sheet("סיכום")
    other["A1"] = "='דנה לוי'!A1*2"
    wb.save(p)
    adapter = XlsxAdapter()
    ex = adapter.extract(p, "f1")
    seg = next(s for s in ex.segments if s.location.part == "sheet_name" and s.text == "דנה לוי")
    plan = EditPlan(file_id="f1", ops=[EditOp(op_id="o", finding_ids=[], segment_id=seg.segment_id, start=0,
                                              end=len(seg.text), action=Action.PSEUDONYMIZE,
                                              replacement="PERSON_001", reversible=True)])
    res = adapter.apply(p, ex, plan, tmp_path / "out.xlsx")
    out = openpyxl.load_workbook(res.output_path)
    assert out.sheetnames[0] == "PERSON_001"
    assert out["סיכום"]["A1"].value == "='PERSON_001'!A1*2"


def test_referenced_hidden_sheet_is_kept_empty(tmp_path):
    p = tmp_path / "h.xlsx"
    wb = openpyxl.Workbook()
    wb.active["A1"] = "=SUM('נתוני שכר'!A1:A2)"
    h = wb.create_sheet("נתוני שכר")
    h["A1"], h["A2"] = 100, 200
    h["B1"] = "ישראל ישראלי"
    h.sheet_state = "hidden"
    wb.save(p)
    adapter = XlsxAdapter()
    ex = adapter.extract(p, "f1")
    res = adapter.apply(p, ex, EditPlan(file_id="f1", ops=[]), tmp_path / "out.xlsx")
    assert res.residue_check_passed, res.residues
    out = openpyxl.load_workbook(res.output_path)
    assert out.sheetnames == ["Sheet", "hidden_1"]
    assert out["Sheet"]["A1"].value == "=SUM('hidden_1'!A1:A2)"
    assert all(c.value is None for row in out["hidden_1"].iter_rows() for c in row)


def test_chart_makes_coverage_partial(tmp_path):
    from openpyxl.chart import BarChart, Reference
    p = tmp_path / "chart.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    for i in range(1, 4):
        ws.append([i, i * 2])
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=3))
    ws.add_chart(chart, "D2")
    wb.save(p)
    ex = XlsxAdapter().extract(p, "f1")
    assert ex.coverage.status == "partial" and ex.coverage.uncovered[0].reason == "embedded_object"


def test_errors(tmp_path):
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a zip")
    assert XlsxAdapter().extract(bad, "f1").error.code == "corrupt_file"
    old = tmp_path / "old.xlsx"
    old.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)
    assert XlsxAdapter().extract(old, "f1").error.code == "unsupported_type"
    enc = tmp_path / "enc.xlsx"
    enc.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "EncryptedPackage".encode("utf-16-le"))
    assert XlsxAdapter().extract(enc, "f1").error.code == "encrypted_file"


def test_file_changed_since_extract(tmp_path):
    src = ROOT / "fixtures" / "budget_clean.xlsx"
    ex = XlsxAdapter().extract(src, "f1")
    ex.segments[1].text = "something else"
    res = XlsxAdapter().apply(src, ex, EditPlan(file_id="f1", ops=[]), tmp_path / "o.xlsx")
    assert res.error is not None and not res.residue_check_passed


# ---------------------------------------------------------------------------- review 20.12 (May, note 1 + 4 + 5)
SECRETS = ["ישראל ישראלי", "דנה לוי", "עמרי שטרן", "omri@ofek-demo.co.il", "123456782"]


def _leaky_workbook(path: Path) -> None:
    """Every place in an .xlsx that keeps text outside the cells."""
    from openpyxl.chart import BarChart, Reference
    from openpyxl.packaging.custom import StringProperty
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.worksheet.table import Table
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "לקוחות"
    ws.append(["שם", "סכום"])
    ws.append(["ישראל ישראלי", 100])
    ws.append(["דנה לוי", 200])
    ws["D1"] = "צור קשר"
    ws["D1"].hyperlink = "mailto:omri@ofek-demo.co.il"
    dv = DataValidation(type="list", formula1='"ישראל ישראלי,דנה לוי"', prompt="בחרי לקוח: עמרי שטרן")
    ws.add_data_validation(dv)
    dv.add("F2")
    wb.defined_names["ClientName"] = DefinedName("ClientName", attr_text='"ישראל ישראלי, ת""ז 123456782"')
    wb.defined_names["Amounts"] = DefinedName("Amounts", attr_text="'לקוחות'!$B$2:$B$3")
    ws["H1"] = "=SUM(Amounts)"
    wb.custom_doc_props.append(StringProperty(name="Client", value="ישראל ישראלי 123456782"))
    ws.oddHeader.center.text = "דוח עבור ישראל ישראלי"
    ws.oddFooter.right.text = "הוכן ע\"י דנה לוי"
    ws.add_table(Table(displayName="Clients", ref="A1:B3"))
    chart = BarChart()
    chart.title = "מכירות ישראל ישראלי"
    chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    ws.add_chart(chart, "J2")
    wb.save(path)


def _raw_text(path: Path) -> str:
    import html
    import zipfile
    with zipfile.ZipFile(path) as z:
        return "\n".join(html.unescape(z.read(n).decode("utf-8", "replace")) for n in z.namelist()
                         if n.endswith((".xml", ".rels", ".vml")))


def test_no_data_left_outside_the_cells(tmp_path):
    from engine.plan.pseudonym_planner import protect_file
    src = tmp_path / "leaky.xlsx"
    _leaky_workbook(src)
    raw_before = _raw_text(src)
    assert all(s in raw_before for s in SECRETS)                     # the test file really has them
    r = protect_file(src, tmp_path / "clean.xlsx")
    res = r["result"]
    assert res.error is None and res.residue_check_passed, res.residues
    raw = _raw_text(tmp_path / "clean.xlsx")
    left = [s for s in SECRETS if s in raw]
    assert not left, left
    wb = openpyxl.load_workbook(tmp_path / "clean.xlsx")
    ws = wb.active
    assert ws["H1"].value == "=SUM(Amounts)" and "Amounts" in wb.defined_names   # formulas still work
    assert [c.name for c in ws.tables["Clients"].tableColumns] == [ws["A1"].value, ws["B1"].value]
    formula1 = ws.data_validations.dataValidation[0].formula1
    assert formula1.startswith('"') and formula1.endswith('"')       # dropdown list still well formed
    assert ws["D1"].hyperlink.target == "mailto:EMAIL_001"           # link kept, address pseudonymized


def test_extract_reads_every_part(tmp_path):
    src = tmp_path / "leaky.xlsx"
    _leaky_workbook(src)
    ex = XlsxAdapter().extract(src, "f1")
    parts = {(s.location.part, s.text) for s in ex.segments}
    assert ("metadata", "mailto:omri@ofek-demo.co.il") in parts      # hyperlink
    assert ("metadata", '"ישראל ישראלי,דנה לוי"') in parts           # data validation list
    assert ("metadata", "בחרי לקוח: עמרי שטרן") in parts             # data validation prompt
    assert ("header", "דוח עבור ישראל ישראלי") in parts
    assert ("footer", "הוכן ע\"י דנה לוי") in parts
    assert ("metadata", "ClientName") in parts                       # defined name
    assert any(s.hidden and s.text == "ישראל ישראלי 123456782" for s in ex.segments)  # custom property
    assert ex.coverage.status == "partial"                           # chart: not read


def test_raw_residue_check_catches_unknown_places(tmp_path):
    """A value left in a part the walk does not know must fail the check, not pass it."""
    import zipfile
    from engine.adapters.xlsx.adapter import raw_residues
    p = tmp_path / "x.xlsx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("xl/pivotCache/pivotCacheRecords1.xml", "<r><s v=\"&#1497;&#1513;&#1512;&#1488;&#1500; "
                                                           "&#1497;&#1513;&#1512;&#1488;&#1500;&#1497;\"/></r>")
    found = raw_residues(p, {"op-1": "ישראל ישראלי", "op-2": "not there"})
    assert [r.op_id for r in found] == ["op-1"]


def test_pivot_caches_and_chart_titles_are_removed():
    from types import SimpleNamespace
    from engine.adapters.xlsx.adapter import _sanitize_unread_parts
    chart = SimpleNamespace(title="מכירות ישראל ישראלי", x_axis=SimpleNamespace(title="לקוח"),
                            y_axis=SimpleNamespace(title="₪"), series=[SimpleNamespace(tx=SimpleNamespace(v="דנה"))])
    ws = SimpleNamespace(_pivots=["cache with every source row"], _charts=[chart], tables={})
    _sanitize_unread_parts(SimpleNamespace(worksheets=[ws]))
    assert ws._pivots == [] and chart.title is None and chart.x_axis.title is None
    assert chart.series[0].tx is None


def test_error_messages_carry_no_content(tmp_path):
    folder = tmp_path / "Users" / "israel.israeli" / "secret_project"
    folder.mkdir(parents=True)
    bad = folder / "ישראל ישראלי.xlsx"
    bad.write_bytes(b"PK\x03\x04 broken zip")
    err = XlsxAdapter().extract(bad, "f1").error
    assert err is not None and err.code == "corrupt_file"
    for secret in ("israel", "secret_project", "ישראל", str(tmp_path)):
        assert secret not in err.message


def test_hidden_number_inside_a_longer_visible_one_does_not_block_the_file(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["15000"])
    ws.append(["1500"])
    ws.row_dimensions[2].hidden = True
    src, adapter = tmp_path / "n.xlsx", XlsxAdapter()
    wb.save(src)
    ex = adapter.extract(src, "f")
    assert [s.text for s in ex.segments if s.hidden and s.location.part == "cell"] == ["1500"]
    res = adapter.apply(src, ex, EditPlan(file_id="f", ops=[]), tmp_path / "c.xlsx")
    assert res.residue_check_passed and not res.residues


# ---------------------------------------------------------------- raw scan: the shared rules of ops.value_regex
def _raw_zip(tmp_path, xml: str) -> Path:
    import zipfile
    p = tmp_path / "x.xlsx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("xl/sharedStrings.xml", xml)
    return p


@pytest.mark.parametrize("xml,value,key,hit", [
    ("<t>סכום 15000</t>", "1500", "op-1", False),                  # a number inside a longer number
    ("<t>סכום 1500 ש\"ח</t>", "1500", "op-1", True),
    ("<t>ID 0123456782</t>", "123456782", "op-1", True),           # 9+ digits count anywhere (ops.value_regex)
    ("<t>Dana   LEVI</t>", "dana levi", "op-1", True),             # any whitespace, any letter case
    ('<alignment horizontal="center"/>', "Tal", "op-1", False),     # whole words only: not inside "horizontal"
    ("<t>Major</t>", "major", "op-1", True),
    ("<t>נפגשנו לדנה לוי</t>", "דנה לוי", "op-1", True),           # a Hebrew prefix letter is allowed
    ("<t>dana@alpha.co.il</t>", "dana@alpha.co.il", "op-1", True),
    ("<t>דנהלה</t>", "דנה", "hidden:f1:7", False),                 # hidden values: whole words only
    ("<t>אצל דנה לוי</t>", "דנה לוי", "hidden:f1:7", True),
    ("<t>ab</t>", "ab", "op-1", False),                            # too short to search for
], ids=["inside-number", "number", "long-number-anywhere", "case-space", "inside-xml-word", "whole-word-case",
         "hebrew-prefix", "email", "hidden-part-of-word", "hidden-word", "short"])
def test_raw_residues_match_like_the_word_adapter(tmp_path, xml, value, key, hit):
    from engine.adapters.xlsx.adapter import raw_residues
    assert bool(raw_residues(_raw_zip(tmp_path, xml), {key: value})) is hit


# ---------------------------------------------------------------- formulas over generalized amounts (#30)
def test_totals_of_generalized_amounts_become_a_label(tmp_path):
    """salary_report.xlsx: SUM / AVERAGE / a summary sheet over salaries that became "עד 100 אלף ₪"
    would show 0 or #DIV/0!. They are replaced by a label; nothing else changes."""
    from engine.adapters.xlsx.adapter import DERIVED_LABEL
    from engine.plan.pseudonym_planner import protect_file
    src = ROOT / "fixtures" / "salary_report.xlsx"
    res = protect_file(src, tmp_path / "c.xlsx", vault=InMemoryVault(), scope_id="t")["result"]
    assert res.error is None and res.residue_check_passed
    wb = openpyxl.load_workbook(res.output_path)
    assert wb["שכר דצמבר"]["D6"].value == DERIVED_LABEL and wb["שכר דצמבר"]["D7"].value == DERIVED_LABEL
    assert wb["סיכום"]["B1"].value == DERIVED_LABEL                     # a total of a total, on another sheet


def test_formulas_that_do_not_read_a_changed_number_stay(tmp_path):
    from engine.adapters.xlsx.adapter import DERIVED_LABEL
    from engine.plan.pseudonym_planner import protect_file
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"], ws["A2"], ws["A3"] = 5, 7, "=A1+A2"
    ws["B1"], ws["B2"] = 18500, "=B1*2"
    ws["B1"].number_format = '#,##0 "₪"'
    ws["C1"], ws["D1"] = "=COUNTA(A:A)", "=SUM(B:B)"
    src = tmp_path / "m.xlsx"
    wb.save(src)
    res = protect_file(src, tmp_path / "c.xlsx", vault=InMemoryVault(), scope_id="t")["result"]
    out = openpyxl.load_workbook(res.output_path).active
    assert out["B1"].value != 18500 and out["B2"].value == DERIVED_LABEL and out["D1"].value == DERIVED_LABEL
    assert out["A3"].value == "=A1+A2" and out["C1"].value == "=COUNTA(A:A)"


# ---------------------------------------------------------------- test sheet rows 105, 108, 109, 115 (29.12)
def _protect(src: Path, out: Path):
    from engine.plan.pseudonym_planner import protect_file
    return protect_file(src, out)


def _raw_text_decoded(path: Path) -> str:
    import html
    import zipfile
    from urllib.parse import unquote
    with zipfile.ZipFile(path) as z:
        raw = " ".join(html.unescape(z.read(n).decode("utf-8", "replace")) for n in z.namelist()
                       if n.endswith((".xml", ".rels", ".vml")))
    return raw + " " + unquote(raw)


def test_row_115_pivot_chart_and_image_give_a_clean_copy(tmp_path):
    """A pivot table (cache with every source row), a chart titled with a name and an image: the clean copy is made,
    the pivot cache is gone, the chart title is cleared, coverage is partial (the image is not read)."""
    import zipfile
    src = Path(__file__).parent / "data" / "pivot_chart_image.xlsx"
    with zipfile.ZipFile(src) as z:
        assert any(n.startswith("xl/pivotCache/") for n in z.namelist())
    out = tmp_path / "clean.xlsx"
    r = _protect(src, out)
    assert r["coverage"] == "partial" and r["result"].error is None and r["result"].residue_check_passed
    with zipfile.ZipFile(out) as z:
        assert not [n for n in z.namelist() if "pivot" in n.lower()]
    raw = _raw_text_decoded(out)
    for name in ("ישראל ישראלי", "משה כהן", "דנה לוי"):
        assert name not in raw


def test_row_109_link_address_tooltip_and_dropdown_are_cleaned(tmp_path):
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["שם", "מייל"])
    ws.append(["ישראל ישראלי", "israel.israeli@example.com"])
    ws["B2"].hyperlink = "mailto:israel.israeli@example.com"
    ws["A2"].hyperlink = "https://crm.example.com/c?name=ישראל ישראלי&id=123456782"
    ws["A2"].hyperlink.tooltip = "כרטיס של ישראל ישראלי"
    ws["C2"] = "פרופיל"
    ws["C2"].hyperlink = "https://crm.example.com/c/%D7%99%D7%A9%D7%A8%D7%90%D7%9C%20%D7%99%D7%A9%D7%A8%D7%90%D7%9C%D7%99"
    dv = DataValidation(type="list", formula1='"ישראל ישראלי,משה כהן"')
    ws.add_data_validation(dv)
    dv.add("D2")
    src, out = tmp_path / "links.xlsx", tmp_path / "clean.xlsx"
    wb.save(src)
    r = _protect(src, out)
    assert r["result"].residue_check_passed and r["result"].error is None
    raw = _raw_text_decoded(out)
    for value in ("ישראל ישראלי", "israel.israeli@example.com", "123456782", "משה כהן", "%D7%99%D7%A9"):
        assert value not in raw, value
    assert openpyxl.load_workbook(out).active["C2"].hyperlink.target.startswith("https://crm.example.com/c/")


def test_rows_105_108_hidden_and_very_hidden_sheets_and_comments_are_removed(tmp_path):
    from openpyxl.comments import Comment
    wb = openpyxl.Workbook()
    wb.active["A1"] = "לקוח"
    wb.active["A1"].comment = Comment("לקוח: ישראל ישראלי, טלפון 050-1234567", "מנהל")
    hidden = wb.create_sheet("סודי")
    hidden.sheet_state = "hidden"
    hidden["A1"] = "משה כהן 050-7654321"
    very = wb.create_sheet("vh")
    very.sheet_state = "veryHidden"
    very["A1"] = "ת\"ז 123456782"
    src, out = tmp_path / "hidden.xlsx", tmp_path / "clean.xlsx"
    wb.save(src)
    r = _protect(src, out)
    assert r["result"].residue_check_passed and r["result"].hidden_removed >= 3
    clean = openpyxl.load_workbook(out)
    assert clean.sheetnames == [wb.active.title] and clean.active["A1"].comment is None
    raw = _raw_text_decoded(out)
    for value in ("ישראל ישראלי", "050-1234567", "משה כהן", "123456782", "סודי"):
        assert value not in raw, value


def test_row_109_plus_as_space_in_a_link_query_is_cleaned(tmp_path):
    """May's file: name=David+Cohen in the link address ("+" is a space in a query)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Name", "Phone"])
    ws.append(["David Cohen", "050-1234567"])
    ws["A2"].hyperlink = "https://example.com/client?id=123456782&name=David+Cohen"
    src, out = tmp_path / "plus.xlsx", tmp_path / "clean.xlsx"
    wb.save(src)
    r = _protect(src, out)
    assert r["result"].residue_check_passed and r["result"].error is None
    raw = _raw_text_decoded(out)
    for value in ("David", "Cohen", "123456782"):
        assert value not in raw, value


def test_row_115_chart_caches_are_cleared(tmp_path):
    """A chart keeps a cached copy of its category names (xl/charts/chart1.xml, May's file): cleared, refs kept."""
    import zipfile
    from openpyxl.chart import BarChart, Reference
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Client", "Revenue"])
    for row in (["Dana Levi", 200], ["David Cohen", 400]):
        ws.append(row)
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=1, min_row=2, max_row=3))
    ws.add_chart(chart, "D2")
    plain = tmp_path / "plain.xlsx"
    wb.save(plain)
    cache = ('<strCache><ptCount val="2"/><pt idx="0"><v>Dana Levi</v></pt>'
             '<pt idx="1"><v>David Cohen</v></pt></strCache>')
    src = tmp_path / "cached.xlsx"
    with zipfile.ZipFile(plain) as zin, zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as zout:
        for name in zin.namelist():
            data = zin.read(name)
            if name.startswith("xl/charts/chart"):      # openpyxl writes the chart without a namespace prefix
                text = data.decode()
                i = text.index("<cat><numRef>")
                j = text.index("</numRef></cat>", i)
                data = (text[:i] + "<cat><strRef>" + text[i + len("<cat><numRef>"):j] + cache + "</strRef></cat>"
                        + text[j + len("</numRef></cat>"):]).encode()
            zout.writestr(name, data)
    assert openpyxl.load_workbook(src).active._charts      # the edited chart still loads
    out = tmp_path / "clean.xlsx"
    r = _protect(src, out)
    assert r["result"].residue_check_passed and r["result"].error is None
    with zipfile.ZipFile(out) as z:
        charts = " ".join(z.read(n).decode() for n in z.namelist() if n.startswith("xl/charts/"))
    assert charts and "$A$2:$A$3" in charts                 # the cell reference stays
    for name in ("Dana Levi", "David Cohen"):
        assert name not in charts
