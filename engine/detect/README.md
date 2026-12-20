# engine/detect — Detector

**The modules at a glance** (owner: Agam Cohen)

| Contract | Class | Import |
|---|---|---|
| `Detector` | `HybridDetector` | `from engine.detect import HybridDetector` |
| `Planner` | `PseudonymPlanner` | `from engine.plan import PseudonymPlanner` |
| `FileAdapter` (xlsx) | `XlsxAdapter` | `from engine.adapters.xlsx import XlsxAdapter` |

(The long forms also work: `engine.detect.hybrid_detector`, `engine.plan.pseudonym_planner`,
`engine.adapters.xlsx.adapter`.)

One command for the whole engine on a file or a message (adapters + detector + planner + vault):
`python -m engine.plan.pseudonym_planner protect FILE OUT` / `protect-text "..."`.
See `engine/plan/README.md` and `engine/adapters/xlsx/README.md`.

## Integration notes for May (agent/pipeline/assembly.py)

1. Import paths: the table above. All three take and return the frozen contract models.
2. File names: **convention of the agent, not of the contract**: the agent sends the attachment's file
   name as an extra segment whose id ends with `:name`. Such a segment is scanned with `_ . -` read as spaces, so
   `claim_ID_001.docx` gives no finding and `ישראל_ישראלי_חוזה.docx` gives PERSON. Tested, never raises.
3. `HIDDEN_CONTENT` never gets an op (`EditPlan.strip_hidden` removes the segment), and no finding inside
   a hidden segment gets one either. A hidden prompt injection is a `PROMPT_INJECTION` finding whose
   `text` is the whole hidden text (for the red banner); a visible one covers only the injected
   sentences and gets a `strip` op.
4. Speed (CPU, no GPU), measured on a Windows laptop, 20-page Word file (~9k words, 55k characters,
   ~1,160 findings), `fixtures/outputs/speed.json`:
   rules only **2.7 s** end to end (extract 0.1, detect 0.7, plan 0.05, apply + residue check 1.8);
   with dictabert-ner the detect step alone is **66 s** (+19 s model load, once). So NER runs only on
   items up to `ner_max_chars` characters (default 8,000 ~ 10 s; env `AGENTGUARD_NER_MAX_CHARS`);
   longer items get rules only. `detect()` (the contract) returns findings only; call
   `detect_with_info()` to get `DetectResult(findings, ner_used, ner_skipped, characters, ner_max_chars)`
   per call (safe for parallel browser + desktop scans), and a warning is logged. Show progress for files over
   a few pages either way.
5. Real outputs for your tests: `fixtures/outputs/` (findings, plan + result, clean copies,
   `demo_text.json` for demo scenario 1).

Owner: Agam Cohen. Implements `agentguard_contracts.interfaces.Detector` (contracts v1, frozen):

```python
from engine.detect.hybrid_detector import HybridDetector, default_policy, detect_text, detect_file

findings = HybridDetector().detect(segments, policy)       # the contract entry point (May's engine)
findings = detect_text("הסכם בין ישראל ישראלי, ת\"ז 123456782 ...")   # a typed message
findings = detect_file("fixtures/lease_agreement.docx")  # .docx / .pdf through Michal's adapters, or text files
```

Each result is a contract `Finding` (category, start/end in code points, text, confidence,
severity, detector, explanation_he). Findings are filtered by the policy: category enabled,
action not `ignore`, confidence >= `min_confidence` (`injection_min_confidence` for injections).

Command line, from the repo root (needs `pip install -e contracts`):

```
python -m engine.detect.hybrid_detector fixtures/lease_agreement.docx --table
python -m engine.detect.hybrid_detector --text "דנה לוי, 050-1234567"
python -m engine.detect.hybrid_detector FILE --policy my_policy.json --out findings.json
```

## Layers

| File | What it finds | How |
|---|---|---|
| `patterns.py` | NATIONAL_ID, CREDIT_CARD, IBAN, BANK_ACCOUNT, PHONE, EMAIL | regex + check digit (Israeli ID), Luhn, IBAN mod-97, context words |
| `entities.py` | PERSON, ORG, LOCATION, PROJECT, AMOUNT, DATE, ORG_TERM | Hebrew/English rules with prefix letters (ו ה ב כ ל מ ש), titles, role words, בע"מ/Ltd, street + number + city, currency, dates; policy dictionary |
| `lexicon.py` | — | editable word lists (first names, surnames, cities, suffixes, months) |
| `injection.py` | PROMPT_INJECTION, HIDDEN_CONTENT | weighted Hebrew/English rules, +0.2 for hidden text; every hidden segment reported |
| `dicta_ner.py` | PERSON, ORG, LOCATION | DictaBERT (optional, see below) |
| `hybrid_detector.py` | — | runs the layers, resolves overlaps, propagates names to every occurrence, applies the policy, API + CLI |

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
python -m pytest engine/detect/tests/test_dicta_ner.py -q
```

Tested on 19.12.2026 on a Windows laptop (CPU): `test_dicta_ner.py` passes, and
`eval_report.md` compares the combinations — **rules + dictabert-ner is the best one**
(F1 0.96 vs 0.94 for rules alone), dictabert-joint is slower and not better. Not done yet: Presidio integration, model compression, GLiNER /
DictaLM-LoRA experiments, Prompt Guard 2 / PIGuard baselines, and the 50-document evaluation.

## Tests

```
python -m pytest engine/detect/tests -q
```

Checks every `fixtures/expected/*.json` (must_find exact category + text, nothing on
must_not_find), the Finding contract, each layer, the policy filter and a 150k-character input.
The real-PDF test is skipped where `pymupdf` is missing; the same PDF text is also checked as segments.

Outputs for the other modules (sprint, 20.12): `fixtures/outputs/*.findings.json`.

## Evaluation

```
python -m engine.detect.evaluate --models ner joint --ner-only --out fixtures/outputs/eval_results.json --md engine/detect/eval_report.md
```

Labeled set: `fixtures/eval/eval_set.json` (24 synthetic documents, Hebrew/English/mixed).
