# engine/adapters/xlsx — Excel adapter

Owner: Agam Cohen. Implements `agentguard_contracts.interfaces.FileAdapter` for `.xlsx` (openpyxl).

```python
from engine.adapters.xlsx.adapter import XlsxAdapter
ex  = XlsxAdapter().extract(path, file_id)              # -> ExtractResult
res = XlsxAdapter().apply(path, ex, plan, out_path)     # -> ApplyResult (clean copy + residue check)
```
`python -m engine.adapters.xlsx.adapter extract FILE`

**Segments** (`Location.sheet`, `Location.cell`, `part`): sheet names, text cells, formulas (the formula
text), numbers that can be sensitive (7+ digit integers; currency-formatted cells as "12,500 ₪"),
cell comments, **hyperlinks** (target, tooltip), **data validation** (dropdown list, input and error
messages), **print headers and footers** (`part="header"/"footer"`), **defined names** (the name, and its
value when it is a literal), document properties, **custom properties**. **Hidden**: hidden / very hidden
sheets (`hidden_sheet`), hidden rows and columns (`hidden_row_col`), white text (`white_text`), comments,
document and custom properties (`metadata`). Coverage is `partial` when there are charts or images
(`embedded_object`, not read) or pivot tables (`unsupported_part`).

**Apply**: ops are applied slot by slot; a number cell that gets an op becomes text. With
`strip_hidden`: hidden cells are cleared, comments, document and custom properties removed, a hidden sheet
is deleted, or, if a formula still points at it, kept empty and renamed `hidden_N` with the formula
updated. Always: **pivot caches are removed** (they keep a full copy of the source rows; the pivot's
values stay as cells), **chart titles, axis titles and literal series names are cleared**, and a table's
own copy of its header texts is synced to the (edited) header row. A renamed defined name or sheet is
renamed inside every formula that uses it. Formulas that are not edited stay formulas.

**Residue check, two layers**: (1) re-extract the clean copy and search every segment; (2) **raw scan**:
every XML part of the saved file, decoded (`&#1497;` -> `י`), is searched for every removed value. A value
left in a part the adapter does not read makes the check fail instead of pass.

Error messages carry no content (no path, no file text): only the error type.

**Supported vs not**: formulas keep working when their inputs are not edited. When an input is
generalized (an amount becomes "עד 100 אלף ₪"), every formula that reads it, directly or through
another formula (a total, an average, a summary sheet), is replaced by the text "סכום מוסתר". Otherwise
SUM would show 0 and AVERAGE an error, and a total of real salaries is as sensitive as the salaries.
Rounding the number instead was rejected: a round salary (15,000) would stay exactly the same. Not handled yet: images (no OCR), external links, macros (.xlsm), .xls.

**Fixtures** (`engine/adapters/xlsx/tests/make_xlsx_fixtures.py` rebuilds them):
`fixtures/salary_report.xlsx` (IDs, salaries, formulas, hidden column, comment, author),
`fixtures/customers.xlsx` (companies, phones, emails, white-text and hidden-sheet injections),
`fixtures/budget_clean.xlsx` (no sensitive data, formulas), with `fixtures/expected/<name>.json`.

Tests: `python -m pytest engine/adapters/xlsx/tests -q`.
