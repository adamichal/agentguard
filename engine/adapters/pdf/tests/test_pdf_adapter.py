"""Real PDF adapter: logical text, hidden text, coverage, redaction, residue and collateral."""
from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from agentguard_contracts import EditOp, EditPlan, ExtractResult
from engine.adapters.pdf import PdfAdapter

from .builders import annotated, hebrew_line, hidden_tricks, save, with_image

ROOT = Path(__file__).resolve().parents[4]
CLAIM = ROOT / "fixtures" / "claim_letter.pdf"


@pytest.fixture
def adapter():
    return PdfAdapter()


def seg_with(ex: ExtractResult, text: str):
    return next(s for s in ex.segments if text in s.text)


def op(seg, value: str, replacement: str, op_id: str, action="pseudonymize") -> EditOp:
    i = seg.text.index(value)
    return EditOp(op_id=op_id, finding_ids=[], segment_id=seg.segment_id, start=i, end=i + len(value),
                  action=action, replacement=replacement, reversible=action == "pseudonymize")


def page_text(path, pno=0) -> str:
    with pymupdf.open(str(path)) as d:
        return d[pno].get_text()


# ---------------------------------------------------------------- extract
def test_contract_shape_and_ids(adapter):
    ex = adapter.extract(CLAIM, "f2")
    assert ExtractResult.model_validate_json(ex.model_dump_json()) == ex
    assert [s.segment_id for s in ex.segments] == [f"f2:{n}" for n in range(len(ex.segments))]
    body = [s for s in ex.segments if s.location.part == "body"]
    assert all(s.location.page and s.location.bbox for s in body)


def test_hebrew_lines_come_out_in_reading_order(adapter):
    texts = [s.text for s in adapter.extract(CLAIM, "f").segments]
    assert "התובע: ישראל ישראלי, ת\"ז 123456782, רח' הרצל 10 תל אביב" in texts
    assert "סכום התביעה: 1,250,000 ₪" in texts
    assert "לפרטים: dana.levi@alpha-law.co.il, טלפון 03-5551234" in texts


def test_lines_of_one_block_are_one_segment(tmp_path, adapter):
    doc = pymupdf.open()
    doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 160, 200), "Israel Israeli lives in Tel Aviv")
    ex = adapter.extract(save(doc, tmp_path / "wrap.pdf"), "f")
    assert ex.segments[0].text == "Israel Israeli lives in Tel Aviv"     # broken over lines, found whole


def test_every_kind_of_hidden_text(tmp_path, adapter):
    ex = adapter.extract(hidden_tricks(tmp_path / "h.pdf"), "f")
    reason = {s.text: s.hidden_reason for s in ex.segments}
    assert reason["Visible line"] is None
    assert reason["white secret"] == "white_text"
    assert reason["tiny secret"] == "tiny_font"
    assert reason["invisible secret"] == "zero_opacity"
    assert reason["covered secret"] == "covered"
    assert reason["white on black"] is None
    assert reason["offpage secret"] == "off_page"


def test_annotations_bookmarks_and_metadata(tmp_path, adapter):
    ex = adapter.extract(annotated(tmp_path / "a.pdf"), "f")
    comments = {s.text for s in ex.segments if s.location.part == "comment"}
    meta = {s.text for s in ex.segments if s.location.part == "metadata"}
    assert comments == {"Check with Israel Israeli", "Dana Levi"}
    assert {"Dana Levi", "Lease Israel Israeli", "Israel Israeli appendix"} <= meta
    assert all(s.hidden for s in ex.segments if s.location.part in ("comment", "metadata"))


def test_image_without_text_layer_is_partial_with_ocr_layer_full(tmp_path, adapter):
    ex = adapter.extract(with_image(tmp_path / "i.pdf"), "f")
    assert ex.coverage.status == "partial" and ex.coverage.uncovered[0].reason == "image_no_ocr"
    assert ex.coverage.uncovered[0].location.page == 1
    ex = adapter.extract(with_image(tmp_path / "o.pdf", ocr_text="scanned Israel Israeli"), "f")
    assert ex.coverage.status == "full"
    assert seg_with(ex, "scanned Israel Israeli").hidden is False          # OCR layer is content


def test_bad_files(tmp_path, adapter):
    bad = tmp_path / "bad.pdf"; bad.write_bytes(b"not a pdf at all")
    assert adapter.extract(bad, "f").error.code == "corrupt_file"
    doc = pymupdf.open(); doc.new_page().insert_text((72, 72), "secret")
    enc = save(doc, tmp_path / "enc.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    ex = adapter.extract(enc, "f")
    assert ex.error.code == "encrypted_file" and ex.coverage.status == "none"


# ---------------------------------------------------------------- apply
def test_redaction_really_removes_text_and_writes_the_token(adapter, tmp_path):
    ex = adapter.extract(CLAIM, "f")
    seg = seg_with(ex, "התובע: ישראל")
    plan = EditPlan(file_id="f", ops=[op(seg, "ישראל ישראלי", "PERSON_001", "a"),
                                      op(seg, "123456782", "ID_001", "b"),
                                      op(seg, "הרצל 10 תל אביב", "LOC_001", "c")])
    res = adapter.apply(CLAIM, ex, plan, tmp_path / "clean.pdf")
    assert res.residue_check_passed and sorted(res.applied_op_ids) == ["a", "b", "c"]
    assert not res.failed_op_ids                                            # no collateral
    text = "\n".join(s.text for s in adapter.extract(Path(res.output_path), "f").segments)
    for gone in ("ישראל ישראלי", "123456782", "הרצל"):
        assert gone not in text
    for kept in ("התובע", "ת\"ז", "רח'", "PERSON_001", "ID_001", "LOC_001"):
        assert kept in text
    raw = Path(res.output_path).read_bytes()
    assert b"123456782" not in raw                                          # not left in old objects


def test_hebrew_replacement_text(adapter, tmp_path):
    ex = adapter.extract(CLAIM, "f")
    seg = seg_with(ex, "סכום התביעה")
    res = adapter.apply(CLAIM, ex, EditPlan(file_id="f", ops=[
        op(seg, "1,250,000 ₪", "1–2 מיליון ₪", "g", action="generalize")]), tmp_path / "c.pdf")
    assert res.residue_check_passed and "מיליון" in page_text(res.output_path)


def test_strip_hidden_removes_hidden_text_annotations_and_metadata(tmp_path, adapter):
    src = hidden_tricks(tmp_path / "h.pdf")
    ex = adapter.extract(src, "f")
    res = adapter.apply(src, ex, EditPlan(file_id="f", ops=[]), tmp_path / "clean.pdf")
    assert res.hidden_removed == sum(s.hidden for s in ex.segments)
    assert res.residue_check_passed, res.residues
    left = {s.text for s in adapter.extract(Path(res.output_path), "f").segments}
    assert left == {"Visible line", "white on black"}

    src = annotated(tmp_path / "a.pdf")
    ex = adapter.extract(src, "f")
    res = adapter.apply(src, ex, EditPlan(file_id="f", ops=[]), tmp_path / "clean2.pdf")
    with pymupdf.open(res.output_path) as d:
        assert not list(d[0].annots()) and not d.get_toc() and not d.metadata.get("author")


def test_value_ops_when_not_stripping(tmp_path, adapter):
    src = annotated(tmp_path / "a.pdf")
    ex = adapter.extract(src, "f")
    note = next(s for s in ex.segments if s.text == "Check with Israel Israeli")
    author = next(s for s in ex.segments if s.location.part == "metadata" and s.text == "Dana Levi")
    res = adapter.apply(src, ex, EditPlan(file_id="f", strip_hidden=False, ops=[
        op(note, "Israel Israeli", "PERSON_001", "n"), op(author, "Dana Levi", "PERSON_002", "m")]),
        tmp_path / "c.pdf")
    assert sorted(res.applied_op_ids) == ["m", "n"]
    with pymupdf.open(res.output_path) as d:
        assert next(d[0].annots()).info["content"] == "Check with PERSON_001"
        assert d.metadata["author"] == "PERSON_002"


def test_link_under_a_removed_value_is_dropped(tmp_path, adapter):
    doc = pymupdf.open(); p = doc.new_page()
    p.insert_text((72, 72), "Mail dana.levi@alpha-law.co.il today")
    r = p.search_for("dana.levi@alpha-law.co.il")[0]
    p.insert_link({"kind": pymupdf.LINK_URI, "from": r, "uri": "mailto:dana.levi@alpha-law.co.il"})
    src = save(doc, tmp_path / "l.pdf")
    ex = adapter.extract(src, "f")
    assert ex.coverage.status == "partial"                                  # link target not scanned
    seg = seg_with(ex, "Mail")
    res = adapter.apply(src, ex, EditPlan(file_id="f", ops=[op(seg, "dana.levi@alpha-law.co.il", "EMAIL_001", "e")]),
                        tmp_path / "c.pdf")
    assert b"alpha-law" not in Path(res.output_path).read_bytes()


def test_bad_ops_and_changed_file(tmp_path, adapter):
    ex = adapter.extract(CLAIM, "f")
    seg = seg_with(ex, "כתב תביעה")
    good = op(seg, "תביעה", "X", "good", action="redact")
    overlap = good.model_copy(update={"op_id": "overlap", "start": good.start + 1})
    res = adapter.apply(CLAIM, ex, EditPlan(file_id="f", ops=[good, overlap]), tmp_path / "c.pdf")
    assert res.applied_op_ids == ["good"] and res.failed_op_ids == ["overlap"]

    doc = pymupdf.open(); doc.new_page().insert_text((72, 72), "other")
    other = save(doc, tmp_path / "o.pdf")
    res = adapter.apply(other, ex, EditPlan(file_id="f", ops=[]), tmp_path / "c2.pdf")
    assert res.error.code == "bad_request" and not res.residue_check_passed


def test_rtl_line_from_a_layout_engine(tmp_path, adapter):
    doc = pymupdf.open()
    hebrew_line(doc.new_page(), 72, "השוכר ישראל ישראלי גר ברחוב הרצל 10 (להלן: הדירה)")
    ex = adapter.extract(save(doc, tmp_path / "r.pdf"), "f")
    assert ex.segments[0].text == "השוכר ישראל ישראלי גר ברחוב הרצל 10 (להלן: הדירה)"


def test_bookmark_and_title_equal_to_the_heading_do_not_block_the_file(tmp_path, adapter):
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Lease Agreement")
    d.set_toc([[1, "Lease Agreement", 1]])
    d.set_metadata({"title": "Lease Agreement"})
    src = save(d, tmp_path / "t.pdf")
    res = adapter.apply(src, adapter.extract(src, "f"), EditPlan(file_id="f", ops=[]), tmp_path / "c.pdf")
    assert res.residue_check_passed and not res.residues
    assert "Lease Agreement" in page_text(res.output_path)


def test_text_after_a_replacement_stays_in_place(tmp_path, adapter):
    """PyMuPDF 2.0-2.3 pull it back over the replacement; requirements.txt keeps us below 2."""
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Tenant Dana Levi signed")
    src = save(d, tmp_path / "s.pdf")
    ex = adapter.extract(src, "f")
    res = adapter.apply(src, ex, EditPlan(file_id="f", ops=[op(ex.segments[0], "Dana Levi", "PERSON_001", "a")]),
                        tmp_path / "c.pdf")

    def x_of_signed(path):
        with pymupdf.open(str(path)) as doc:
            return doc[0].search_for("signed")[0].x0
    assert abs(x_of_signed(src) - x_of_signed(res.output_path)) < 0.5
    assert not res.failed_op_ids


@pytest.mark.parametrize("angle", [90, 270])
def test_rotated_text_makes_coverage_partial(tmp_path, adapter, angle):
    d = pymupdf.open()
    d.new_page().insert_text((200, 400), "ID 123456782", rotate=angle)
    assert adapter.extract(save(d, tmp_path / "r.pdf"), "f").coverage.status == "partial"


def test_switched_off_layer_makes_coverage_partial(tmp_path, adapter):
    for on, status in ((False, "partial"), (True, "full")):
        d = pymupdf.open()
        d.new_page().insert_text((72, 72), "ID 123456782", oc=d.add_ocg("layer", on=on))
        assert adapter.extract(save(d, tmp_path / f"{on}.pdf"), "f").coverage.status == status


def test_error_messages_do_not_contain_the_file_path(tmp_path, adapter):
    bad = tmp_path / "דנה לוי.pdf"
    for content in (None, b"not a pdf"):
        if content:
            bad.write_bytes(content)
        assert "דנה" not in adapter.extract(bad, "f").error.message


def test_price_table_cells_keep_their_order_and_currency(adapter, tmp_path):
    """Quantity and price are neighbours with no letter between them: the sign belongs to the price."""
    doc = pymupdf.open()
    page = doc.new_page()
    for x, text in ((440, "עוגנים"), (340, "1,450"), (240, "620 ₪"), (120, "899,000 ₪")):
        page.insert_htmlbox(pymupdf.Rect(x, 100, x + 80, 125),
                            f'<p dir="rtl" style="margin:0;font-size:11pt;text-align:right">{text}</p>')
    ex = adapter.extract(save(doc, tmp_path / "t.pdf"), "f1")
    assert " ".join("|".join(s.text for s in ex.segments).split()) in (
        "עוגנים 1,450 620 ₪ 899,000 ₪", "עוגנים|1,450|620 ₪|899,000 ₪")
    assert "1,450 620" not in "|".join(s.text for s in ex.segments)       # a space would make it one number
