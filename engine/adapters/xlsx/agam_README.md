# engine/adapters/xlsx — Excel adapter (agam)

Owner: Agam Cohen. Implements `agentguard_contracts.interfaces.FileAdapter` for `.xlsx` (openpyxl).

```python
from engine.adapters.xlsx.agam_xlsx_adapter import XlsxAdapter
ex  = XlsxAdapter().extract(path, file_id)              # -> ExtractResult
res = XlsxAdapter().apply(path, ex, plan, out_path)     # -> ApplyResult (clean copy + residue check)
```
`python -m engine.adapters.xlsx.agam_xlsx_adapter extract FILE`

**Segments** (`Location.sheet`, `Location.cell`, `part`): sheet names, text cells, formulas (the formula
text), numbers that can be sensitive (7+ digit integers; currency-formatted cells as "12,500 ₪"),
cell comments, document properties. **Hidden**: hidden / very hidden sheets (`hidden_sheet`), hidden
rows and columns (`hidden_row_col`), white text (`white_text`), comments, metadata.
Coverage is `partial` when there are charts or images (not read).

**Apply**: ops are applied slot by slot; a number cell that gets an op becomes text. With
`strip_hidden`: hidden cells are cleared, comments and properties removed, a hidden sheet is deleted, or,
if a formula still points at it, kept empty and renamed `hidden_N` with the formula updated. Formulas
that are not edited stay formulas (no stale cached values are written; Excel recalculates on open), and
a renamed sheet is renamed inside every formula that uses it.

**Supported vs not**: formulas keep working when their inputs are not edited. When an input is
generalized (an amount becomes "עד 100 אלף ₪") the formula is kept but its result changes, by design,
the real number must not leave the computer. Not handled yet: pivot tables, charts' cached data,
external links, macros (.xlsm), .xls.

**Fixtures** (`engine/adapters/xlsx/agam_tests/agam_make_xlsx_fixtures.py` rebuilds them):
`fixtures/agam_salary_report.xlsx` (IDs, salaries, formulas, hidden column, comment, author),
`fixtures/agam_customers.xlsx` (companies, phones, emails, white-text and hidden-sheet injections),
`fixtures/agam_budget_clean.xlsx` (no sensitive data, formulas), with `fixtures/expected/<name>.json`.

Tests: `python -m pytest engine/adapters/xlsx/agam_tests -q`.
