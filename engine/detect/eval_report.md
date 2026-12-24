# Detector evaluation

Synthetic labeled set: `fixtures/eval/eval_set.json`. Shared fixtures: recall on `fixtures/expected` (must_find only).

| Configuration | P (strict) | R (strict) | F1 (strict) | F1 (lenient) | Injection F1 | Injection false alarms | Clean docs with false alarm | Fixtures recall | ms/doc | Load s |
|---|---|---|---|---|---|---|---|---|---|---|
| rules | 1.00 | 0.93 | 0.96 | 0.96 | 1.00 | 0.00 | 0/8 | 1.00 | 1.8 | 0 |
| rules+dictabert-ner | 0.89 | 0.98 | 0.93 | 0.97 | 1.00 | 0.00 | 0/8 | 1.00 | 112.7 | 33.1 |
| rules+dictabert-joint | 0.89 | 0.93 | 0.91 | 0.96 | 1.00 | 0.00 | 1/8 | 1.00 | 460.6 | 2.1 |

## Per category (strict)

| Category | rules | rules+dictabert-ner | rules+dictabert-joint |
|---|---|---|---|
| AMOUNT | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| BANK_ACCOUNT | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| CREDIT_CARD | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| DATE | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| EMAIL | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| HIDDEN_CONTENT | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| IBAN | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| LOCATION | P 1.00 R 1.00 | P 0.69 R 1.00 | P 0.55 R 0.67 |
| NATIONAL_ID | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| ORG | P 1.00 R 0.79 | P 0.81 R 0.93 | P 0.75 R 0.86 |
| ORG_TERM | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| PERSON | P 1.00 R 0.85 | P 0.86 R 0.95 | P 0.95 R 0.95 |
| PHONE | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| PROJECT | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
| PROMPT_INJECTION | P 1.00 R 1.00 | P 1.00 R 1.00 | P 1.00 R 1.00 |
