"""agam — DictaBERT NER layer test (Author: Agam Cohen).

Skipped unless the model is enabled and installed:
    AGENTGUARD_NER=1 python -m pytest engine/detect/agam_tests/agam_ner_test.py -q
(first run downloads dicta-il/dictabert-ner; needs transformers + torch)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
for p in (ROOT, ROOT / "contracts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from agentguard_contracts import Category  # noqa: E402

from engine.detect import agam_ner  # noqa: E402
from engine.detect.agam_detector import AgamDetector, detect_text  # noqa: E402

ner = agam_ner.get_ner()
pytestmark = pytest.mark.skipif(ner is None, reason="DictaBERT not enabled/installed (set AGENTGUARD_NER=1)")


def test_ner_finds_hebrew_names_and_orgs():
    hits = ner.find("נפגשתי אתמול עם אבישג רוזנטל מחברת טבע בחיפה.")
    cats = {(h.category, "אבישג רוזנטל" in "נפגשתי אתמול עם אבישג רוזנטל מחברת טבע בחיפה."[h.start:h.end])
            for h in hits}
    assert (Category.PERSON, True) in cats


def test_ner_adds_names_the_rules_miss():
    text = "המסמך נשלח על ידי אבישג רוזנטל."            # first name not in the rules' lexicon
    rules_only = AgamDetector(use_ner=False)
    assert not any(f.category == Category.PERSON for f in detect_text(text, detector=rules_only))
    assert any(f.category == Category.PERSON and "רוזנטל" in f.text for f in detect_text(text))
