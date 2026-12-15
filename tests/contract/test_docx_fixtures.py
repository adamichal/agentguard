"""The real Word adapter against fixtures/*.docx and their fixtures/expected/*.json.

Same checks the engine will rely on at integration: every value the detector must find is in
some segment (hidden ones in a hidden segment), and a full pseudonymize -> apply -> restore
round trip leaves no original value in the clean copy and gives back the original text.
"""
import json
from pathlib import Path

import pytest

from agentguard_contracts import Category, EditOp, EditPlan
from engine.adapters.docx import DocxAdapter
from engine.vault import InMemoryVault

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = sorted((ROOT / "fixtures").glob("*.docx"))
REVERSIBLE = {"PERSON", "ORG", "LOCATION", "NATIONAL_ID", "IBAN", "PHONE", "EMAIL", "CREDIT_CARD",
              "BANK_ACCOUNT", "PROJECT", "ORG_TERM"}


def expected(path: Path) -> dict:
    return json.loads((ROOT / "fixtures" / "expected" / f"{path.name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_extract_finds_every_expected_value(path):
    exp = expected(path)
    ex = DocxAdapter().extract(path, "f1")
    assert ex.error is None and ex.coverage.status == exp["coverage"]
    for f in exp["must_find"]:
        pool = [s for s in ex.segments if s.hidden] if f["category"] == "HIDDEN_CONTENT" else ex.segments
        assert any(f["text"] in s.text for s in pool), f
    for text in exp["must_not_find"]:
        assert any(text in s.text for s in ex.segments), text
    assert any(s.hidden and s.location.part not in ("metadata", "comment")
               for s in ex.segments) == exp["injection"]


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_pseudonymize_apply_restore_round_trip(path, tmp_path):
    exp, adapter, vault = expected(path), DocxAdapter(), InMemoryVault()
    ex = adapter.extract(path, "f1")
    values = [(f["text"], Category(f["category"])) for f in exp["must_find"] if f["category"] in REVERSIBLE]
    ops_, n = [], 0
    for seg in ex.segments:
        if seg.hidden:
            continue
        taken: list[tuple[int, int]] = []
        for value, cat in sorted(values, key=lambda v: -len(v[0])):
            i = seg.text.find(value)
            while i >= 0:
                if all(i >= e or i + len(value) <= s for s, e in taken):
                    taken.append((i, i + len(value)))
                    ops_.append(EditOp(op_id=f"op{n}", finding_ids=[], segment_id=seg.segment_id, start=i,
                                       end=i + len(value), action="pseudonymize",
                                       replacement=vault.pseudonym(value, cat, "job-1"), reversible=True))
                    n += 1
                i = seg.text.find(value, i + 1)

    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=ops_), tmp_path / path.name)
    assert res.residue_check_passed, res.residues
    assert len(res.applied_op_ids) == len(ops_) and not res.failed_op_ids

    clean = adapter.extract(Path(res.output_path), "f1")
    assert not any(s.hidden for s in clean.segments)
    original_visible = [s.text for s in ex.segments if not s.hidden]
    assert [vault.restore(s.text, "job-1").text for s in clean.segments] == original_visible
