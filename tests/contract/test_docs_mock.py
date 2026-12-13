"""The mock's output must be valid contract data - this is what Agam and May build on."""
import json
from agentguard_contracts import ExtractResult, FileType


def test_round_trips_through_json(docx, pdf):
    for _, ex in (docx, pdf):
        again = ExtractResult.model_validate_json(ex.model_dump_json())
        assert again == ex


def test_segment_ids_are_file_id_and_running_number(docx):
    _, ex = docx
    assert [s.segment_id for s in ex.segments] == [f"f1:{n}" for n in range(len(ex.segments))]
    assert all(s.file_id == "f1" for s in ex.segments)


def test_hidden_segments_have_a_reason_and_visible_ones_dont(docx, pdf):
    for _, ex in (docx, pdf):
        for s in ex.segments:
            assert (s.hidden_reason is not None) == s.hidden


def test_docx_covers_the_parts_the_real_adapter_will(docx):
    _, ex = docx
    parts = {s.location.part for s in ex.segments}
    assert {"header", "body", "comment", "metadata"} <= parts
    assert any(s.location.table for s in ex.segments)
    assert any(s.hidden_reason == "white_text" for s in ex.segments)


def test_pdf_has_pages_bboxes_and_partial_coverage(pdf):
    _, ex = pdf
    assert all(s.location.page and s.location.bbox for s in ex.segments)
    assert ex.coverage.status == "partial" and ex.coverage.uncovered[0].reason == "image_no_ocr"


def test_cli_extract(tmp_path, capsys):
    from mocks.mock_adapters import main
    assert main(["extract", str(tmp_path / "x.docx"), "--file-id", "abc"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["file_type"] == FileType.DOCX.value and data["segments"][0]["segment_id"] == "abc:0"


def test_mock_reads_fixtures_expected_and_copies_file(tmp_path):
    from agentguard_contracts import EditPlan
    from mocks.mock_adapters import MockFileAdapter
    exp = tmp_path / "exp"; exp.mkdir()
    (exp / "claim_letter.pdf.json").write_text(json.dumps({
        "file": "claim_letter.pdf", "coverage": "full", "injection": False,
        "must_find": [{"category": "PERSON", "text": "ישראל ישראלי"},
                      {"category": "NATIONAL_ID", "text": "123456782"}],
        "must_not_find": ["בית המשפט"]}, ensure_ascii=False), encoding="utf-8")
    src = tmp_path / "claim_letter.pdf"; src.write_bytes(b"%PDF-1.7 fake")
    a = MockFileAdapter(FileType.PDF, expected_dir=exp)
    ex = a.extract(src, "f9")
    assert [s.text for s in ex.segments] == ["ישראל ישראלי", "123456782", "בית המשפט"]
    res = a.apply(src, ex, EditPlan(file_id="f9", ops=[]), tmp_path / "out" / "claim_letter.pdf")
    assert (tmp_path / "out" / "claim_letter.pdf").read_bytes() == b"%PDF-1.7 fake"
    assert (tmp_path / "out" / "claim_letter.pdf.mock.json").is_file()
    assert res.residue_check_passed and res.applied_op_ids == []
