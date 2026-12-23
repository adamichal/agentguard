import pytest

from agentguard_contracts import (Coverage, EditOp, EditPlan, ExtractResult, FileType, Location,
                                  Segment)
from engine.adapters.doccommon import ops


def op(i, seg, s, e, rep="X", action="redact", enabled=True):
    return EditOp(op_id=f"op-{i}", finding_ids=[f"f-{i}"], segment_id=seg, start=s, end=e,
                  action=action, replacement=rep, reversible=action == "pseudonymize", enabled=enabled)


def test_two_ops_in_one_segment_apply_right_to_left(docx):
    _, ex = docx
    seg = ex.segments[2]
    t = seg.text
    a, b = t.index("ישראל ישראלי"), t.index("123456782")
    plan = EditPlan(file_id="f1", ops=[op(1, seg.segment_id, a, a + 12, "PERSON_001", "pseudonymize"),
                                       op(2, seg.segment_id, b, b + 9, "ID_001", "pseudonymize")])
    clean, check, _ = ops.apply_to_segments(ex.segments, plan)
    assert not check.failed
    assert "PERSON_001" in clean[2].text and "ID_001" in clean[2].text
    assert "ישראל ישראלי" not in clean[2].text and "123456782" not in clean[2].text


def test_overlap_bad_offsets_unknown_segment_and_warn_fail(docx):
    _, ex = docx
    plan = EditPlan(file_id="f1", ops=[
        op(1, "f1:2", 0, 10), op(2, "f1:2", 5, 15),          # overlap
        op(3, "f1:2", 0, 10_000),                            # out of range
        op(4, "f1:99", 0, 1),                                # unknown segment
        op(5, "f1:1", 0, 2, action="warn"),                  # not allowed in a plan
    ])
    check = ops.check_plan(ex.segments, plan)
    assert [o.op_id for o in check.ok_ops] == ["op-1"]
    assert check.failed == {"op-2": "overlaps:op-1", "op-3": "bad_offsets",
                            "op-4": "unknown_segment", "op-5": "action_not_allowed_in_plan"}


def test_disabled_op_is_neither_applied_nor_failed(docx):
    _, ex = docx
    check = ops.check_plan(ex.segments, EditPlan(file_id="f1", ops=[op(1, "f1:2", 0, 4, enabled=False)]))
    assert not check.ok_ops and not check.failed


def test_strip_hidden(docx):
    _, ex = docx
    hidden = sum(s.hidden for s in ex.segments)
    clean, _, removed = ops.apply_to_segments(ex.segments, EditPlan(file_id="f1", ops=[]))
    assert removed == hidden == 3 and not any(s.hidden for s in clean)
    clean, _, removed = ops.apply_to_segments(ex.segments, EditPlan(file_id="f1", ops=[], strip_hidden=False))
    assert removed == 0 and len(clean) == len(ex.segments)


def test_mock_apply_reports_residue_when_value_also_sits_in_a_table(docx, tmp_path):
    """The name is in paragraph 1 AND in a table cell; a plan that only covers the paragraph must fail the check."""
    adapter, ex = docx
    t = ex.segments[2].text
    a = t.index("ישראל ישראלי")
    plan = EditPlan(file_id="f1", ops=[op(1, "f1:2", a, a + 12, "PERSON_001", "pseudonymize")])
    res = adapter.apply("sample.docx", ex, plan, tmp_path / "out.json")
    assert res.applied_op_ids == ["op-1"] and not res.residue_check_passed
    assert res.residues[0].found_in.table == (0, 1, 0)

    plan.ops.append(op(2, "f1:6", 0, 12, "PERSON_001", "pseudonymize"))
    res = adapter.apply("sample.docx", ex, plan, tmp_path / "out.json")
    assert res.residue_check_passed and res.hidden_removed == 3


def _seg(n, text, hidden=False):
    return Segment(segment_id=f"f1:{n}", file_id="f1", text=text, hidden=hidden,
                   hidden_reason="metadata" if hidden else None, location=Location(file_type=FileType.DOCX))


def test_hidden_value_that_is_also_visible_is_not_a_residue():
    ex = ExtractResult(file_id="f1", file_type=FileType.DOCX, coverage=Coverage(status="full"),
                       segments=[_seg(0, "הסכם שכירות"), _seg(1, "הסכם שכירות", True), _seg(2, "סוד נסתר", True)])
    assert ops.removed_values(ex, EditPlan(file_id="f1", ops=[]), []) == {"hidden:f1:2": "סוד נסתר"}


def test_hidden_value_whose_visible_copy_was_replaced_is_still_checked():
    ex = ExtractResult(file_id="f1", file_type=FileType.DOCX, coverage=Coverage(status="full"),
                       segments=[_seg(0, "דנה לוי"), _seg(1, "דנה לוי", True)])
    o = op(1, "f1:0", 0, 7, "PERSON_001", "pseudonymize")
    assert "hidden:f1:1" in ops.removed_values(ex, EditPlan(file_id="f1", ops=[o]), [o])


def test_hidden_value_inside_a_longer_visible_one_is_neither_excused_nor_a_residue():
    """Agam's case: a hidden cell 1500 next to a visible 15000."""
    ex = ExtractResult(file_id="f1", file_type=FileType.XLSX, coverage=Coverage(status="full"),
                       segments=[_seg(0, "15000"), _seg(1, "1500", True)])
    removed = ops.removed_values(ex, EditPlan(file_id="f1", ops=[]), [])
    assert removed == {"hidden:f1:1": "1500"}
    assert not ops.find_residues([_seg(0, "15000")], removed)
    assert ops.find_residues([_seg(0, "15000"), _seg(1, "1500", True)], removed)      # the strip failed


# ---------------------------------------------------------------- a replaced value: left in, or part of something else?
@pytest.mark.parametrize("value,text", [
    ("דני כהן", "נמסר לדני כהן אתמול"), ("דני כהן", "(דני כהן)"), ("דני כהן", "דני  כהן,"),
    ("כהן", "לכהן"), ("כהן", "ושלכהן."), ("כהן", 'עו"ד כהן-לוי'), ("כהן", "כהן_חוזה"), ("כהן", "כהן2"),
    ("מתן שירותי", "על מתן שירותי ניהול"),
    ("Tal", "by Tal."), ("dana@alpha.co.il", "mailto:dana@alpha.co.il?x"),
    ("1500", "סכום:1500."), ("1500", "1500₪"), ("1500", "(1500)"), ("1500", "2000,1500,900"), ("1500", "1500.75"),
    ("1500", "ID1500"), ("1,500 ₪", "רק 1,500 ₪."), ("1,500", "1,500, ועוד"), ("500", "500-600"),
    ("050-1234567", "טל:050-1234567,"), ("123456782", 'ת"ז123456782'), ("123456782", "0123456782"),
    ("4580123412341234", "00458012341234123400"), ("הרצל 12", "ברחוב הרצל 12, תל אביב"),
])
def test_a_real_leak_is_still_caught(value, text):
    removed = {"op-1": value}
    assert ops.find_residues([_seg(0, text)], removed)


@pytest.mark.parametrize("value,text", [
    ("1500", "15000"), ("1500", "11500"), ("1500", "215003"), ("1,500", "11,500"), ("1,500", "1,500,000"),
    ("1,500 ₪", "11,500 ₪"), ("500", "1,500"), ("500", "500,000"), ("הרצל 1", "הרצל 12"),
    ("לוי", "העניין תלוי ועומד"), ("רון", "אחרון"), ("Tal", "Talent"),
    ("מתן שירותי", "לצורך מתן שירותים"), ("דני כהן", "גדני כהן"),
])
def test_part_of_a_longer_number_or_word_does_not_block(value, text):
    assert not ops.find_residues([_seg(0, text)], {"op-1": value})


def test_amount_that_the_range_label_repeats_does_not_block_but_other_values_do():
    text = "שילם 100 אלף ₪ לדני כהן"
    amount = op(1, "f1:0", 5, 14, "עד 100 אלף ₪", "generalize")
    name = op(2, "f1:0", 16, 23, "PERSON_001", "pseudonymize")
    assert (text[5:14], text[16:23]) == ("100 אלף ₪", "דני כהן")
    ex = ExtractResult(file_id="f1", file_type=FileType.DOCX, coverage=Coverage(status="full"), segments=[_seg(0, text)])
    assert ops.removed_values(ex, EditPlan(file_id="f1", ops=[amount, name]), [amount, name]) == {"op-2": "דני כהן"}
    # a token that repeats the value (an employee's edit) excuses nothing
    edited = op(2, "f1:0", 16, 23, "דני כהן", "pseudonymize")
    assert "op-2" in ops.removed_values(ex, EditPlan(file_id="f1", ops=[edited]), [edited])
