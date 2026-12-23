"""The residue check end to end in Word, PDF and Excel: chance matches pass, real leaks block."""
import docx
import openpyxl
import pymupdf
import pytest

from agentguard_contracts import EditOp, EditPlan
from engine.adapters.docx import DocxAdapter
from engine.adapters.pdf import PdfAdapter
from engine.adapters.xlsx import XlsxAdapter


def make(kind, path, lines):
    if kind == "docx":
        d = docx.Document()
        for line in lines:
            d.add_paragraph(line)
        d.save(path)
        return DocxAdapter()
    if kind == "xlsx":
        wb = openpyxl.Workbook()
        for line in lines:
            wb.active.append([line])
        wb.save(path)
        return XlsxAdapter()
    d = pymupdf.open()
    page = d.new_page()
    for i, line in enumerate(lines):
        page.insert_htmlbox(pymupdf.Rect(72, 72 + 60 * i, 520, 110 + 60 * i), f'<p dir="rtl">{line}</p>')
    d.save(path)
    return PdfAdapter()


def check(tmp_path, kind, value, token, other):
    src = tmp_path / f"in.{kind}"
    adapter = make(kind, src, [f"ערך {value} כאן", other])
    ex = adapter.extract(src, "f")
    seg = next(s for s in ex.segments if value in s.text and "כאן" in s.text)
    i = seg.text.index(value)
    plan = EditPlan(file_id="f", ops=[EditOp(op_id="op-1", finding_ids=[], segment_id=seg.segment_id, start=i,
                                             end=i + len(value), action="pseudonymize", replacement=token,
                                             reversible=True)])
    res = adapter.apply(src, ex, plan, tmp_path / f"out.{kind}")
    assert res.error is None
    return res.residue_check_passed


@pytest.mark.parametrize("kind", ["docx", "pdf", "xlsx"])
@pytest.mark.parametrize("value,token,other,ok", [
    ("1500", "ACCOUNT_001", "מספר 15000", True),
    ("1500", "ACCOUNT_001", "מספר 1500", False),
    ("דני כהן", "PERSON_001", "נמסר לדני כהן", False),
    ("כהן", "PERSON_001", "נמסר לכהן.", False),
])
def test_only_a_real_leak_blocks_the_file(tmp_path, kind, value, token, other, ok):
    assert check(tmp_path, kind, value, token, other) is ok


@pytest.mark.parametrize("kind", ["docx", "pdf"])   # the Excel raw XML scan has its own rules (engine/adapters/xlsx)
def test_a_name_inside_another_word_does_not_block(tmp_path, kind):
    assert check(tmp_path, kind, "לוי", "PERSON_001", "העניין תלוי ועומד")
