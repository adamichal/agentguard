# agam — detector evaluation

Synthetic labeled set: `fixtures/agam_eval/agam_eval_set.json`. Shared fixtures: recall on `fixtures/expected` (must_find only).

| Configuration | P (strict) | R (strict) | F1 (strict) | F1 (lenient) | Injection F1 | Injection false alarms | Clean docs with false alarm | Fixtures recall | ms/doc | Load s |
|---|---|---|---|---|---|---|---|---|---|---|
| rules | 1.00 | 0.88 | 0.94 | 0.94 | 1.00 | 0.00 | 0/8 | 1.00 | 4.4 | 0 |
| rules+dictabert-ner | 0.94 | 0.98 | 0.96 | 0.98 | 1.00 | 0.00 | 0/8 | 1.00 | 624.5 | 18.6 |
| structured+dictabert-ner (no entity rules) | 0.80 | 0.58 | 0.67 | 0.75 | 1.00 | 0.00 | 0/8 | 0.82 | 616.2 | 18.6 |
| rules+dictabert-joint | 0.93 | 0.94 | 0.94 | 0.95 | 1.00 | 0.00 | 1/8 | 1.00 | 1469.3 | 2.5 |
| structured+dictabert-joint (no entity rules) | 0.79 | 0.49 | 0.61 | 0.67 | 1.00 | 0.00 | 1/8 | 0.82 | 1398.3 | 2.5 |

## Per category (strict)

| Category | rules | rules+dictabert-ner | structured+dictabert-ner (no entity rules) | rules+dictabert-joint | structured+dictabert-joint (no entity rules) |
|---|---|---|---|---|---|
| AMOUNT | P 1.00 R 1.00 | P 1.00 R 1.00 | P — R 0.00 | P 1.00 R 1.00 | P — R 0.00 |
| BANK_ACCOUNT | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| CREDIT_CARD | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| DATE | P 1.00 R 1.00 | P 1.00 R 1.00 | P — R 0.00 | P 1.00 R 1.00 | P — R 0.00 |
| EMAIL | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| HIDDEN_CONTENT | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| IBAN | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| LOCATION | P 1.00 R 1.00 | P 0.90 R 1.00 | P 0.44 R 0.44 | P 0.90 R 1.00 | P 0.44 R 0.44 |
| NATIONAL_ID | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| ORG | P 1.00 R 0.79 | P 0.88 R 1.00 | P 0.77 R 0.71 | P 0.75 R 0.86 | P 0.55 R 0.43 |
| ORG_TERM | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| PERSON | P 1.00 R 0.70 | P 0.90 R 0.95 | P 0.80 R 0.80 | P 0.95 R 0.90 | P 0.93 R 0.65 |
| PHONE | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| PROJECT | P 1.00 R 0.67 | P 1.00 R 0.67 | P — R 0.00 | P 1.00 R 0.67 | P — R 0.00 |
| PROMPT_INJECTION | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |

## Run details

Run on 19.12.2026 on Agam's laptop (Windows, CPU only, Python 3.13, torch CPU, transformers).
Models: `dicta-il/dictabert-ner` (token-classification pipeline) and `dicta-il/dictabert-joint`
(its own `predict()`, NER part only). Data: 24 labeled synthetic documents (5 with injections,
8 with no sensitive data) + recall on the 3 shared fixtures. Whole-repo tests: 137 passed, 3 skipped;
DictaBERT tests: 2 passed.

## What the numbers say

* **Best combination: rules + dictabert-ner** — F1 0.96 (strict) / 0.98 (lenient), recall 0.98.
  The model adds what rules cannot know: names outside the lexicon (PERSON recall 0.70 -> 0.95)
  and companies with no בע"מ/Ltd (ORG recall 0.79 -> 1.00), at a small precision cost (1.00 -> 0.94).
* **The model alone is not enough**: without the entity rules F1 drops to 0.61–0.67. DictaBERT has
  no AMOUNT / DATE / PROJECT labels and its addresses miss the house number. Rules + checksums stay.
* **dictabert-joint** is ~2.4x slower than dictabert-ner and slightly worse here (F1 0.94, one false
  alarm on a clean document: "משאבי אנוש" as ORG). Not recommended for detection.
* **Injection rules**: 5/5 injected documents caught, 0/19 false alarms, with every configuration
  (the models do not take part in injection detection).
* **Speed (CPU)**: rules ~4 ms per document; + dictabert-ner ~0.6 s per document (model load ~19 s,
  once). Next steps: ONNX export / quantization, and running NER only on segments where it can matter.

## Caveats — read before quoting these numbers

* The labeled set was written by the same person (Claude, for Agam) who wrote the rules, so the
  **rules-only numbers are optimistic**. The comparison between configurations is fairer than the
  absolute values. The 50-document team set (G02) is the real test.
* 24 + 3 documents is small: one document moves a per-category score a lot.
* Remaining model errors: "שגית נחמיאס" split into two names, "מרכז שירות מערב" tagged ORG,
  "כביש החוף" tagged LOCATION (arguably correct, not in the labels).
* Not evaluated yet: Presidio integration, GLiNER, DictaLM + LoRA, Prompt Guard 2 / PIGuard.
