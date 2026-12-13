"""End-to-end against the mock, the way the engine will run it on 22.12:
extract -> (fake detector) -> plan with vault tokens -> apply -> restore the AI's answer."""
from agentguard_contracts import Category, EditOp, EditPlan


def test_docx_roundtrip(docx, vault, tmp_path):
    adapter, ex = docx
    name, idn = "ישראל ישראלי", "123456782"
    ops_ = []
    for seg in ex.segments:
        for value, cat in ((name, Category.PERSON), (idn, Category.NATIONAL_ID)):
            i = seg.text.find(value)
            if i >= 0 and not seg.hidden:
                ops_.append(EditOp(op_id=f"op-{len(ops_)}", finding_ids=[], segment_id=seg.segment_id,
                                   start=i, end=i + len(value), action="pseudonymize",
                                   replacement=vault.pseudonym(value, cat, "job-1"), reversible=True))
    res = adapter.apply("sample.docx", ex, EditPlan(file_id="f1", ops=ops_), tmp_path / "clean.json")
    assert res.residue_check_passed and not res.failed_op_ids

    answer = "לפי ההסכם, PERSON_001 (ת\"ז ID_001) צריך לשלם עד ה-1 לחודש."
    back = vault.restore(answer, "job-1")
    assert back.text == "לפי ההסכם, ישראל ישראלי (ת\"ז 123456782) צריך לשלם עד ה-1 לחודש."
