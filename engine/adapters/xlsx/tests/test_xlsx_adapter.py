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
