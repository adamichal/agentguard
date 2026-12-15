"""The run text model: offsets -> runs, replacement that keeps formatting."""
from docx.oxml import parse_xml

from engine.adapters.docx import runs
from engine.adapters.docx.ns import w

from .builders import W


def _para(inner: str):
    return parse_xml(f"<w:p {W}>{inner}</w:p>")


def _runs(p):
    return list(p.iter(w("r")))


def test_text_joins_runs_tabs_and_breaks():
    p = _para("<w:r><w:t>אב</w:t><w:tab/></w:r><w:r><w:t>גד</w:t><w:br/><w:t>הו</w:t></w:r>")
    assert runs.text_of(_runs(p)) == "אב\tגד\nהו"


def test_value_split_over_runs_is_replaced_in_the_first_run():
    p = _para("<w:r><w:rPr><w:b/></w:rPr><w:t>בין ישר</w:t></w:r>"
              "<w:r><w:rPr><w:i/></w:rPr><w:t>אל ישרא</w:t></w:r>"
              "<w:r><w:t>לי, ת\"ז</w:t></w:r>")
    rs = _runs(p)
    assert runs.replace(rs, 4, 16, "PERSON_001") is None
    assert runs.text_of(rs) == "בין PERSON_001, ת\"ז"
    assert [t.text for t in p.iter(w("t"))] == ["בין PERSON_001", "", ", ת\"ז"]
    assert rs[0].find(w("rPr")).find(w("b")) is not None      # formatting of the first run kept


def test_tab_inside_the_value_goes_with_it():
    p = _para("<w:r><w:t>12</w:t><w:tab/><w:t>34 סוף</w:t></w:r>")
    rs = _runs(p)
    assert runs.replace(rs, 0, 5, "X") is None
    assert runs.text_of(rs) == "X סוף"


def test_range_with_only_a_tab_fails_cleanly():
    p = _para("<w:r><w:t>א</w:t><w:tab/><w:t>ב</w:t></w:r>")
    assert runs.replace(_runs(p), 1, 2, "X") == "no_text_run"


def test_spaces_at_the_edges_are_preserved_in_xml():
    p = _para("<w:r><w:t>שם ישראל</w:t></w:r>")
    rs = _runs(p)
    runs.replace(rs, 3, 8, "")
    t = next(p.iter(w("t")))
    assert t.text == "שם " and t.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve"


def test_apply_ops_right_to_left_keeps_offsets_valid():
    from agentguard_contracts import EditOp
    p = _para("<w:r><w:t>א 111 ב 222</w:t></w:r>")
    mk = lambda i, s, e, r: EditOp(op_id=i, finding_ids=[], segment_id="s", start=s, end=e,
                                   action="redact", replacement=r, reversible=False)
    failed = runs.apply_ops(_runs(p), [mk("a", 2, 5, "[הושחר]"), mk("b", 8, 11, "[הושחר]")])
    assert failed == {} and runs.text_of(_runs(p)) == "א [הושחר] ב [הושחר]"
