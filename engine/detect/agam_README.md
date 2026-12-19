# engine/detect — Detector (agam)

Owner: Agam Cohen. Implements `agentguard_contracts.interfaces.Detector` (contracts v1, frozen):

```python
from engine.detect.agam_detector import AgamDetector, default_policy, detect_text, detect_file

findings = AgamDetector().detect(segments, policy)       # the contract entry point (May's engine)
findings = detect_text("הסכם בין ישראל ישראלי, ת\"ז 123456782 ...")   # a typed message
findings = detect_file("fixtures/lease_agreement.docx")  # .docx / .pdf through Michal's adapters, or text files
```

Each result is a contract `Finding` (category, start/end in code points, text, confidence,
severity, detector, explanation_he). Findings are filtered by the policy: category enabled,
action not `ignore`, confidence >= `min_confidence` (`injection_min_confidence` for injections).

Command line, from the repo root (needs `pip install -e contracts`):

```
python -m engine.detect.agam_detector fixtures/lease_agreement.docx --table
python -m engine.detect.agam_detector --text "דנה לוי, 050-1234567"
python -m engine.detect.agam_detector FILE --policy my_policy.json --out findings.json
```

## Layers

| File | What it finds | How |
|---|---|---|
| `agam_patterns.py` | NATIONAL_ID, CREDIT_CARD, IBAN, BANK_ACCOUNT, PHONE, EMAIL | regex + check digit (Israeli ID), Luhn, IBAN mod-97, context words |
| `agam_entities.py` | PERSON, ORG, LOCATION, PROJECT, AMOUNT, DATE, ORG_TERM | Hebrew/English rules with prefix letters (ו ה ב כ ל מ ש), titles, role words, בע"מ/Ltd, street + number + city, currency, dates; policy dictionary |
| `agam_lexicon.py` | — | editable word lists (first names, surnames, cities, suffixes, months) |
| `agam_injection.py` | PROMPT_INJECTION, HIDDEN_CONTENT | weighted Hebrew/English rules, +0.2 for hidden text; every hidden segment reported |
| `agam_ner.py` | PERSON, ORG, LOCATION | DictaBERT (optional, see below) |
| `agam_detector.py` | — | runs the layers, resolves overlaps, propagates names to every occurrence, applies the policy, API + CLI |

False-positive controls: invalid checksums are dropped (or need context), short numbers need
context, first names that are also ordinary words (שלום, ישראל, גל...) need a title, role word,
ID or surname next to them, injection on visible text needs more than one weak cue, long text is
judged sentence by sentence.

## DictaBERT (optional)

Off by default; the detector works on rules alone. To enable:

```
pip install transformers torch            # or onnxruntime + optimum for ONNX
set AGENTGUARD_NER=1                      # dicta-il/dictabert-ner
set AGENTGUARD_NER_MODEL=dicta-il/dictabert-joint   # the joint model, through its predict()
set AGENTGUARD_NER_ONNX=C:\models\dictabert-ner-onnx   # an ONNX export instead of PyTorch
python -m pytest engine/detect/agam_tests/agam_ner_test.py -q
```

Tested on 19.12.2026 on a Windows laptop (CPU): `agam_ner_test.py` passes, and
`agam_eval_report.md` compares the combinations — **rules + dictabert-ner is the best one**
(F1 0.96 vs 0.94 for rules alone), dictabert-joint is slower and not better. Not done yet: Presidio integration, model compression, GLiNER /
DictaLM-LoRA experiments, Prompt Guard 2 / PIGuard baselines, and the 50-document evaluation.

## Tests

```
python -m pytest engine/detect/agam_tests -q
```

Checks every `fixtures/expected/*.json` (must_find exact category + text, nothing on
must_not_find), the Finding contract, each layer, the policy filter and a 150k-character input.
The real-PDF test is skipped where `pymupdf` is missing; the same PDF text is also checked as segments.

Outputs for the other modules (sprint, 20.12): `fixtures/outputs/agam_*.findings.json`.

## Evaluation

```
python -m engine.detect.agam_eval --models ner joint --ner-only --out fixtures/outputs/agam_eval_results.json --md engine/detect/agam_eval_report.md
```

Labeled set: `fixtures/agam_eval/agam_eval_set.json` (24 synthetic documents, Hebrew/English/mixed).
