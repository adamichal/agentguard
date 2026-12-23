"""Real Word adapter: extract (parts, locations, hidden content, coverage) and apply."""
from __future__ import annotations

import html
import zipfile
from pathlib import Path

import docx
import pytest
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import parse_xml

from agentguard_contracts import EditOp, EditPlan, ExtractResult
from engine.adapters.docx import DocxAdapter

from .builders import (W, FOOTNOTES_CT, FOOTNOTES_RT, FOOTNOTES_XML, TEXTBOX_RUN, add_raw_paragraph,
                       add_zip_part, basic_doc, run_xml, save)


@pytest.fixture
def adapter():
    return DocxAdapter()


@pytest.fixture
def basic(tmp_path, adapter):
    path = save(basic_doc(), tmp_path / "basic.docx")
    return path, adapter.extract(path, "f1")


def by_text(ex: ExtractResult, text: str):
    return next(s for s in ex.segments if s.text == text)


def op(seg, value: str, replacement: str, op_id: str = None, action="pseudonymize") -> EditOp:
    i = seg.text.index(value)
    return EditOp(op_id=op_id or f"op-{seg.segment_id}-{i}", finding_ids=[], segment_id=seg.segment_id,
                  start=i, end=i + len(value), action=action, replacement=replacement,
                  reversible=action == "pseudonymize")


# ---------------------------------------------------------------- extract
def test_output_is_valid_contract_data(basic):
    _, ex = basic
    assert ExtractResult.model_validate_json(ex.model_dump_json()) == ex
    assert [s.segment_id for s in ex.segments] == [f"f1:{n}" for n in range(len(ex.segments))]
    assert all(s.text.strip() for s in ex.segments)                 # empty paragraphs skipped


def test_header_body_footer_order_and_parts(basic):
    _, ex = basic
    parts = [s.location.part for s in ex.segments if not s.hidden]
    assert parts[0] == "header" and parts[-1] == "footer"
    assert by_text(ex, "הסכם בין ישראל ישראלי, ת\"ז 123456782.").location.paragraph == 1


def test_table_locations_follow_the_grid(basic):
    _, ex = basic
    assert by_text(ex, "מוזג").location.table == (0, 0, 0)
    assert by_text(ex, "שמאל").location.table == (0, 0, 2)          # after a 2-column merged cell
    assert by_text(ex, "050-1234567").location.table == (0, 1, 2)
    assert by_text(ex, "פנימי").location.table == (0, 1, 1)         # nested table: outer cell


def test_hidden_runs_become_their_own_segments(basic):
    _, ex = basic
    assert by_text(ex, "גלוי  עוד גלוי ").hidden is False
    assert by_text(ex, "סוד לבן").hidden_reason == "white_text"
    assert by_text(ex, "זעיר").hidden_reason == "tiny_font"
    assert by_text(ex, "נעלם").hidden_reason == "vanish_property"


def test_metadata_values(basic):
    _, ex = basic
    meta = {s.text for s in ex.segments if s.location.part == "metadata"}
    assert {"Dana Levi", "הסכם – ישראל ישראלי"} <= meta
    assert all(s.hidden_reason == "metadata" for s in ex.segments if s.location.part == "metadata")


def test_white_text_on_dark_shading_is_visible(tmp_path, adapter):
    d = docx.Document()
    add_raw_paragraph(d, run_xml("לבן על שחור", '<w:color w:val="FFFFFF"/><w:shd w:val="clear" w:fill="000000"/>'))
    ex = adapter.extract(save(d, tmp_path / "x.docx"), "f")
    assert by_text(ex, "לבן על שחור").hidden is False


def test_hidden_through_a_character_style(tmp_path, adapter):
    d = docx.Document()
    from docx.enum.style import WD_STYLE_TYPE
    st = d.styles.add_style("Secret", WD_STYLE_TYPE.CHARACTER)
    st.font.hidden = True
    d.add_paragraph().add_run("מוסתר בסגנון", style="Secret")
    ex = adapter.extract(save(d, tmp_path / "x.docx"), "f")
    assert by_text(ex, "מוסתר בסגנון").hidden_reason == "vanish_property"


def test_comments_are_hidden_with_their_author(tmp_path, adapter):
    d = docx.Document()
    p = d.add_paragraph("טקסט עם הערה")
    d.add_comment(p.runs, text="לבדוק מול ישראל", author="Dana Levi", initials="DL")
    ex = adapter.extract(save(d, tmp_path / "c.docx"), "f")
    comments = [s for s in ex.segments if s.location.part == "comment"]
    assert {s.text for s in comments} == {"Dana Levi", "לבדוק מול ישראל"}
    assert all(s.hidden_reason == "comment" for s in comments)


def test_footnotes(tmp_path, adapter):
    path = save(docx.Document(), tmp_path / "fn.docx")
    add_zip_part(path, "word/footnotes.xml", FOOTNOTES_XML, FOOTNOTES_CT, FOOTNOTES_RT, "rId900")
    ex = adapter.extract(path, "f")
    fn = [s for s in ex.segments if s.location.part == "footnote"]
    assert [s.text for s in fn] == ["מקור: ישראל ישראלי"]           # separator skipped


def test_textbox_is_read_once(tmp_path, adapter):
    d = docx.Document()
    add_raw_paragraph(d, TEXTBOX_RUN)
    ex = adapter.extract(save(d, tmp_path / "tb.docx"), "f")
    assert [s.text for s in ex.segments if s.location.part == "textbox"] == ["תיבה: ישראל ישראלי"]


def test_image_hyperlink_and_tracked_deletion_make_coverage_partial(tmp_path, adapter):
    d = docx.Document()
    d.add_paragraph("נקי")
    assert adapter.extract(save(d, tmp_path / "a.docx"), "f").coverage.status == "full"
    add_raw_paragraph(d, '<w:del w:id="1" w:author="x"><w:r><w:delText>מחוק</w:delText></w:r></w:del>')
    ex = adapter.extract(save(d, tmp_path / "b.docx"), "f")
    assert ex.coverage.status == "partial"
    assert ex.coverage.uncovered[0].reason == "unsupported_part"
    assert all("מחוק" not in s.text for s in ex.segments)


def test_corrupt_and_encrypted_files(tmp_path, adapter):
    bad = tmp_path / "bad.docx"; bad.write_bytes(b"not a zip")
    assert adapter.extract(bad, "f").error.code == "corrupt_file"
    enc = tmp_path / "enc.docx"
    enc.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600 + "EncryptedPackage".encode("utf-16-le"))
    ex = adapter.extract(enc, "f")
    assert ex.error.code == "encrypted_file" and ex.coverage.status == "none"


# ---------------------------------------------------------------- apply
def test_apply_replaces_split_value_and_keeps_formatting(basic, adapter, tmp_path):
    path, ex = basic
    seg = by_text(ex, "הסכם בין ישראל ישראלי, ת\"ז 123456782.")
    plan = EditPlan(file_id="f1", ops=[op(seg, "ישראל ישראלי", "PERSON_001", "a"),
                                       op(seg, "123456782", "ID_001", "b")], strip_hidden=False)
    res = adapter.apply(path, ex, plan, tmp_path / "out" / "clean.docx")
    assert res.applied_op_ids == ["a", "b"] and not res.failed_op_ids
    out = docx.Document(res.output_path)
    p = out.paragraphs[1]
    assert p.text == "הסכם בין PERSON_001, ת\"ז ID_001."
    assert next(r for r in p.runs if "PERSON_001" in r.text).bold is True


def test_residue_check_catches_a_value_left_elsewhere(tmp_path, adapter):
    d = docx.Document()
    d.add_paragraph("השוכר: ישראל ישראלי")
    d.add_table(rows=1, cols=1).cell(0, 0).text = "ישראל ישראלי"
    path = save(d, tmp_path / "in.docx")
    ex = adapter.extract(path, "f1")
    body = by_text(ex, "השוכר: ישראל ישראלי")
    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=[op(body, "ישראל ישראלי", "PERSON_001", "a")]),
                        tmp_path / "clean.docx")
    assert res.applied_op_ids == ["a"] and not res.residue_check_passed
    assert [(r.op_id, r.found_in.table) for r in res.residues] == [("a", (0, 0, 0))]


def test_strip_hidden_removes_hidden_runs_comments_metadata_and_thumbnail(tmp_path, adapter):
    d = basic_doc()
    p = d.add_paragraph("טקסט עם הערה")
    d.add_comment(p.runs, text="לבדוק מול ישראל", author="Dana Levi", initials="DL")
    path = save(d, tmp_path / "in.docx")
    assert "docProps/thumbnail.jpeg" in zipfile.ZipFile(path).namelist()   # python-docx template has one
    ex = adapter.extract(path, "f1")
    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=[]), tmp_path / "clean.docx")
    assert res.hidden_removed == sum(s.hidden for s in ex.segments)
    assert res.residue_check_passed, res.residues
    clean = adapter.extract(Path(res.output_path), "f1")
    assert not any(s.hidden for s in clean.segments)
    text = "\n".join(s.text for s in clean.segments)
    for gone in ("סוד לבן", "זעיר", "נעלם", "Dana Levi", "לבדוק מול ישראל"):
        assert gone not in text
    names = zipfile.ZipFile(res.output_path).namelist()
    assert not any("thumbnail" in n for n in names)
    assert b"commentReference" not in zipfile.ZipFile(res.output_path).read("word/document.xml")


def test_ops_on_hidden_text_when_not_stripping(basic, adapter, tmp_path):
    path, ex = basic
    seg = by_text(ex, "סוד לבן")
    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=[op(seg, "סוד", "X", "h")], strip_hidden=False),
                        tmp_path / "clean.docx")
    assert res.applied_op_ids == ["h"] and res.hidden_removed == 0
    assert "X לבן" in {s.text for s in adapter.extract(Path(res.output_path), "f1").segments}


def test_metadata_op_changes_the_property(basic, adapter, tmp_path):
    path, ex = basic
    seg = by_text(ex, "Dana Levi")
    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=[op(seg, "Dana Levi", "PERSON_002", "m")],
                                           strip_hidden=False), tmp_path / "clean.docx")
    assert docx.Document(res.output_path).core_properties.author == "PERSON_002"


def test_footnote_and_textbox_are_edited(tmp_path, adapter):
    d = docx.Document()
    add_raw_paragraph(d, TEXTBOX_RUN)
    path = save(d, tmp_path / "in.docx")
    add_zip_part(path, "word/footnotes.xml", FOOTNOTES_XML, FOOTNOTES_CT, FOOTNOTES_RT, "rId900")
    ex = adapter.extract(path, "f")
    ops_ = [op(s, "ישראל ישראלי", "PERSON_001", f"o{i}") for i, s in enumerate(ex.segments)
            if "ישראל ישראלי" in s.text]
    assert len(ops_) == 2
    res = adapter.apply(path, ex, EditPlan(file_id="f", ops=ops_), tmp_path / "clean.docx")
    assert res.residue_check_passed and len(res.applied_op_ids) == 2
    raw = b"".join(zipfile.ZipFile(res.output_path).read(n) for n in ("word/document.xml", "word/footnotes.xml"))
    assert "ישראל ישראלי".encode() not in raw                     # VML fallback copy is gone too


def test_bad_plan_ops_fail_without_stopping_the_rest(basic, adapter, tmp_path):
    path, ex = basic
    seg = by_text(ex, "050-1234567")
    good = op(seg, "050-1234567", "PHONE_001", "good")
    overlap = good.model_copy(update={"op_id": "overlap", "start": 2})
    unknown = good.model_copy(update={"op_id": "unknown", "segment_id": "f1:999"})
    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=[good, overlap, unknown]), tmp_path / "c.docx")
    assert res.applied_op_ids == ["good"] and set(res.failed_op_ids) == {"overlap", "unknown"}


def test_apply_refuses_a_file_that_changed_since_extract(basic, adapter, tmp_path):
    path, ex = basic
    other = save(docx.Document(), tmp_path / "other.docx")
    res = adapter.apply(other, ex, EditPlan(file_id="f1", ops=[]), tmp_path / "c.docx")
    assert res.error.code == "bad_request" and not res.residue_check_passed


def test_title_property_equal_to_the_heading_does_not_block_the_file(tmp_path, adapter):
    d = docx.Document()
    d.core_properties.title = "הסכם שכירות"
    d.add_heading("הסכם שכירות")
    path = save(d, tmp_path / "t.docx")
    res = adapter.apply(path, adapter.extract(path, "f"), EditPlan(file_id="f", ops=[]), tmp_path / "c.docx")
    assert res.residue_check_passed and not res.residues
    out = docx.Document(res.output_path)
    assert out.core_properties.title == "" and "הסכם שכירות" in [p.text for p in out.paragraphs]


# ---------------------------------------------------------------- text we do not read -> partial
_M = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
_CP = "http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"
_VT = "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"
_CHART = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"


@pytest.mark.parametrize("inner", [
    f"<m:oMath {_M}><m:r><m:t>דנה לוי</m:t></m:r></m:oMath>",
    f'<w:ins w:id="1" w:author="דנה לוי">{run_xml("נוסף")}</w:ins>',
    f'<w:sdt><w:sdtPr><w:alias w:val="דנה לוי"/></w:sdtPr><w:sdtContent>{run_xml("שדה")}</w:sdtContent></w:sdt>',
], ids=["equation", "tracked_change_author", "content_control_name"])
def test_unread_text_in_the_body_makes_coverage_partial(tmp_path, adapter, inner):
    d = docx.Document()
    add_raw_paragraph(d, inner)
    assert adapter.extract(save(d, tmp_path / "x.docx"), "f").coverage.status == "partial"


@pytest.mark.parametrize("name,ctype,rel,xml", [
    ("charts/chart1.xml", "application/vnd.openxmlformats-officedocument.drawingml.chart+xml", "chart",
     f'<c:chartSpace xmlns:c="{_CHART}"><c:v>דנה לוי</c:v></c:chartSpace>'),
    ("custom.xml", "application/vnd.openxmlformats-officedocument.custom-properties+xml", "custom-properties",
     f'<Properties xmlns="{_CP}" xmlns:vt="{_VT}"><property name="Client"><vt:lpwstr>דנה לוי</vt:lpwstr>'
     '</property></Properties>'),
    ("item9.xml", "application/xml", "customXml", '<client name="דנה לוי"/>'),
    ("part.bin", "application/vnd.example.unknown", "whatever", "not xml"),
], ids=["chart", "custom_properties", "custom_xml", "unknown_part"])
def test_unread_parts_make_coverage_partial(tmp_path, adapter, name, ctype, rel, xml):
    d = docx.Document()
    part = Part(PackURI(f"/word/{name}"), ctype, xml.encode("utf-8"), d.part.package)
    d.part.relate_to(part, _REL + rel)
    assert adapter.extract(save(d, tmp_path / "x.docx"), "f").coverage.status == "partial"


def test_plain_document_is_still_fully_covered(tmp_path, adapter):
    d = docx.Document()
    d.add_paragraph("שלום")
    assert adapter.extract(save(d, tmp_path / "x.docx"), "f").coverage.status == "full"


# ---------------------------------------------------------------- raw XML: scrub + residues
EMAIL = "dana@alpha.co.il"


def _all_xml(path) -> str:
    with zipfile.ZipFile(path) as z:
        return "\n".join(html.unescape(z.read(n).decode("utf-8", "ignore")) for n in z.namelist())


def _clean(adapter, path, out, value, token):
    ex = adapter.extract(path, "f")
    ops_ = [op(s, value, token) for s in ex.segments if value in s.text and not s.hidden]
    return adapter.apply(path, ex, EditPlan(file_id="f", ops=ops_), out)


def test_removed_value_is_also_scrubbed_from_links_fields_and_tracked_changes(tmp_path, adapter):
    d = docx.Document()
    d.core_properties.author = "עורך ראשי"
    p = d.add_paragraph(f"לפרטים: {EMAIL}")
    rid = d.part.relate_to("mailto:Dana%40alpha.co.il", _REL + "hyperlink", is_external=True)
    link = parse_xml(f'<w:hyperlink {W} xmlns:r="{_REL[:-1]}" r:id="{rid}" w:tooltip="{EMAIL}"/>')
    link.append(parse_xml(run_xml("כתבו לנו")))
    p._p.append(link)
    add_raw_paragraph(d, '<w:r><w:instrText>HYPERLINK "mailto:dana</w:instrText></w:r>'
                         '<w:r><w:instrText>@alpha.co.il"</w:instrText></w:r>')
    add_raw_paragraph(d, f'<w:del w:id="1" w:author="עורך ראשי"><w:r><w:delText>{EMAIL}</w:delText></w:r></w:del>')
    path = save(d, tmp_path / "x.docx")
    res = _clean(adapter, path, tmp_path / "c.docx", EMAIL, "EMAIL_001")
    assert res.residue_check_passed and not res.residues
    xml = _all_xml(res.output_path)
    assert "alpha.co.il" not in xml and "עורך ראשי" not in xml
    assert 'mailto:EMAIL_001"' in "".join(e.text for e in docx.Document(res.output_path).element.iter(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}instrText"))


def test_raw_residue_blocks_the_file_when_scrub_misses_it(tmp_path, adapter, monkeypatch):
    d = docx.Document()
    d.add_paragraph(EMAIL)
    add_raw_paragraph(d, f'<w:del w:id="1" w:author=""><w:r><w:delText>{EMAIL}</w:delText></w:r></w:del>')
    path = save(d, tmp_path / "x.docx")
    monkeypatch.setattr("engine.adapters.docx.raw.scrub", lambda *a: None)
    res = _clean(adapter, path, tmp_path / "c.docx", EMAIL, "EMAIL_001")
    assert not res.residue_check_passed and len(res.residues) == 1


def test_technical_numbers_are_neither_changed_nor_residues(tmp_path, adapter):
    d = docx.Document()
    d.add_paragraph("סכום 1200")
    add_raw_paragraph(d, run_xml("רווח"), ppr='<w:spacing w:after="1200"/>')
    path = save(d, tmp_path / "x.docx")
    res = _clean(adapter, path, tmp_path / "c.docx", "1200", "[סכום]")
    assert res.residue_check_passed
    assert 'w:after="1200"' in _all_xml(res.output_path)


def test_error_messages_do_not_contain_the_file_path(tmp_path, adapter):
    bad = tmp_path / "דנה לוי.docx"
    for content in (None, b"not a zip"):
        if content:
            bad.write_bytes(content)
        assert "דנה" not in adapter.extract(bad, "f").error.message


@pytest.mark.parametrize("ctype,xml", [
    ("application/vnd.ms-office.classificationlabels+xml",
     '<l:labelList xmlns:l="http://schemas.microsoft.com/office/2020/mipLabelMetadata"><l:label id="{1-2}"/>'
     '</l:labelList>'),
    ("application/xml", '<ct:contentTypeSchema ct:name="Document" '
     'xmlns:ct="http://schemas.microsoft.com/office/2006/metadata/contentType"/>'),
    ("application/xml", '<F xmlns="http://schemas.microsoft.com/sharepoint/v3/contenttype/forms">'
     '<Display>DocumentLibraryForm</Display></F>'),
    ("application/xml", '<p:properties xmlns:p="http://schemas.microsoft.com/office/2006/metadata/properties" '
     'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><documentManagement><x xsi:nil="true"/>'
     '</documentManagement></p:properties>'),
], ids=["sensitivity_label", "content_type", "forms", "empty_properties"])
def test_office_boilerplate_parts_do_not_open_the_window(tmp_path, adapter, ctype, xml):
    d = docx.Document()
    d.part.relate_to(Part(PackURI("/word/x9.xml"), ctype, xml.encode(), d.part.package), _REL + "customXml")
    assert adapter.extract(save(d, tmp_path / "x.docx"), "f").coverage.status == "full"


def test_author_of_a_libreoffice_file_is_read_and_removed(tmp_path, adapter):
    """LibreOffice links the core properties with another relationship type than Word does."""
    d = docx.Document()
    d.add_paragraph("שלום")
    d.core_properties.author = "Dana Levi"
    word, path = save(d, tmp_path / "word.docx"), tmp_path / "lo.docx"
    with zipfile.ZipFile(word) as src, zipfile.ZipFile(path, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "_rels/.rels":
                new = data.replace(b"openxmlformats.org/package/2006/relationships/metadata/core-properties",
                                   b"openxmlformats.org/officedocument/2006/relationships/metadata/core-properties")
                assert new != data
                data = new
            dst.writestr(name, data)
    ex = adapter.extract(path, "f1")
    assert any(s.text == "Dana Levi" and s.hidden for s in ex.segments)
    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=[]), tmp_path / "out.docx")
    assert res.residue_check_passed
    with zipfile.ZipFile(res.output_path) as z:
        assert z.namelist().count("docProps/core.xml") == 1
        assert not any(b"Dana Levi" in z.read(n) for n in z.namelist())
