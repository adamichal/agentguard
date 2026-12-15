"""The real PDF adapter against fixtures/*.pdf and their fixtures/expected/*.json."""
import json
from pathlib import Path

import pytest

from agentguard_contracts import Category, EditOp, EditPlan
from engine.adapters.pdf import PdfAdapter
from engine.vault import InMemoryVault

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = sorted((ROOT / "fixtures").glob("*.pdf"))
REVERSIBLE = {"PERSON", "ORG", "LOCATION", "NATIONAL_ID", "IBAN", "PHONE", "EMAIL", "CREDIT_CARD",
              "BANK_ACCOUNT", "PROJECT", "ORG_TERM"}


def expected(path: Path) -> dict:
    return json.loads((ROOT / "fixtures" / "expected" / f"{path.name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_extract_finds_every_expected_value(path):
    exp = expected(path)
    ex = PdfAdapter().extract(path, "f1")
    assert ex.error is None and ex.coverage.status == exp["coverage"]
    for f in exp["must_find"]:
        pool = [s for s in ex.segments if s.hidden] if f["category"] == "HIDDEN_CONTENT" else ex.segments
        assert any(f["text"] in s.text for s in pool), f
    for text in exp["must_not_find"]:
        assert any(text in s.text for s in ex.segments), text
    assert any(s.hidden and s.location.part == "body" for s in ex.segments) == exp["injection"]


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_pseudonymize_apply_restore_round_trip(path, tmp_path):
    exp, adapter, vault = expected(path), PdfAdapter(), InMemoryVault()
    ex = adapter.extract(path, "f1")
    values = sorted(((f["text"], Category(f["category"])) for f in exp["must_find"]
                     if f["category"] in REVERSIBLE), key=lambda v: -len(v[0]))
    ops_, tokens = [], {}
    for seg in ex.segments:
        if seg.hidden:
            continue
        taken: list[tuple[int, int]] = []
        for value, cat in values:
            i = seg.text.find(value)
            while i >= 0:
                if all(i >= e or i + len(value) <= s for s, e in taken):
                    taken.append((i, i + len(value)))
                    tokens[value] = vault.pseudonym(value, cat, "job-1")
                    ops_.append(EditOp(op_id=f"op{len(ops_)}", finding_ids=[], segment_id=seg.segment_id,
                                       start=i, end=i + len(value), action="pseudonymize",
                                       replacement=tokens[value], reversible=True))
                i = seg.text.find(value, i + 1)

    res = adapter.apply(path, ex, EditPlan(file_id="f1", ops=ops_), tmp_path / path.name)
    assert res.residue_check_passed, res.residues
    assert len(res.applied_op_ids) == len(ops_) and not res.failed_op_ids    # no collateral either

    clean = adapter.extract(Path(res.output_path), "f1")
    text = "\n".join(s.text for s in clean.segments)
    assert not any(s.hidden for s in clean.segments)
    for value, token in tokens.items():
        assert value not in text and token in text
        assert vault.restore(f"ראה {token}.", "job-1").text == f"ראה {value}."
