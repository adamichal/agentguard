# engine/plan — Planner

Owner: Agam Cohen. Implements `agentguard_contracts.interfaces.Planner`.

```python
from engine.plan.pseudonym_planner import PseudonymPlanner
plan = PseudonymPlanner().plan(file_id, segments, findings, policy, vault, scope_id)   # -> EditPlan
res  = PseudonymPlanner().apply_text(text, plan)                                        # -> ApplyResult
```

| Policy action | Op | Replacement | Reversible |
|---|---|---|---|
| pseudonymize | pseudonymize | `vault.pseudonym(value, category, scope_id)` (Michal's Vault: `PERSON_001`...) | yes |
| generalize | generalize | AMOUNT: the policy's `amount_buckets` label ("עד 100 אלף ₪"; $/€ keep their sign); DATE: month + year ("מרץ 2026"); other: `[CATEGORY]` | no |
| redact | redact | `[REDACTED]` | no |
| strip | strip | `""` (visible prompt injection) | no |
| warn / ignore | — | no op (warn findings are still shown in the approval window) | — |

* The action comes from `policy.categories[category]`, except for a dictionary term: it takes its own
  `DictionaryTerm.action`, whatever its category's action is. A term set to ignore is not marked at
  all, and no name, org, place or project inside it is marked either.
* `HIDDEN_CONTENT` and every finding inside a hidden segment get no op when `strip_hidden` is on
  (`plan.strip_hidden = policy.strip_hidden_content`); the format adapter removes the whole segment.
* pseudonymize on AMOUNT / DATE (no token prefix in the vault) falls back to generalize.
* Ops never overlap, and no finding is dropped: findings whose spans overlap (nested or partially) become
  ONE op over the union of their spans, with the strongest action in the group (strip > redact >
  pseudonymize > generalize) and every finding id in it. So a partial overlap never leaves a tail of
  text behind (ORG_TERM "פרויקט מגדלי הים" covers PROJECT "מגדלי הים"; a visible injection covers what is inside it).
* `apply_text` uses the shared `engine.adapters.doccommon.ops` (same rules as the file adapters) and runs the
  residue check on the output.

Whole engine in one command (step 1 of integration day):

```
python -m engine.plan.pseudonym_planner protect fixtures/customers.xlsx out/customers_clean.xlsx --json out/customers.json
python -m engine.plan.pseudonym_planner protect-text "הלקוח ישראל ישראלי, ת\"ז 123456782, חייב 1,250,000 ₪"
```

Tests: `python -m pytest engine/plan/tests -q` (demo scenario 1, actions, overlaps, hidden content,
token consistency, amount buckets, dates, every fixture end to end with the residue check).
Outputs for the team: `python engine/plan/tests/make_outputs.py` -> `fixtures/outputs/`.
