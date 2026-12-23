# Test report: C2-style documents (23.12.2026)

We ran 17 files of the kind C2 works with (contractor contracts, delay claims, engineering opinions, price tables) through the engine: detector, planner, adapters and vault.

- Code: `main` after PR #27, default policy, rules only (DictaBERT is off by default).
- Run on Linux, calling the engine directly. **The files have not been run through the installed Windows app yet.**
- The files and a script that runs them are in [c2-corpus](c2-corpus/README.md). The court rulings are links only.
- **15 of 17 files get a clean copy. The 2 that are refused are both court rulings.**
- The most important open gap is names that the detector misses.
- With PRs #28 and #29 on top (#29 at `63f15a4`), **16 of 17** get a clean copy: one ruling is still refused. See [PRs #28 and #29](#prs-28-and-29).

"Partial coverage" means the file holds something the engine cannot read, such as a picture. The approval window opens and says so.

## Demo-style files (invented details)

| File | Result | What stays visible or breaks |
|---|---|---|
| Subcontractor bid, Word ([file](c2-corpus/demo/C2_subcontractor_bid.docx)) | Clean copy | Nothing. All values found, and the hidden instruction to the AI is removed |
| Subcontractor bid, PDF | Clean copy | Unit prices stay visible and quantities are replaced instead. Fixed in PR #28 |
| Delay claim, Word | Clean copy | 2 names, company number |
| Engineering opinion, Word and PDF (2 files) | Clean copy | 1 name, 1 place name |
| Partial bill, Excel | Clean copy | 1 name. Totals break (see gaps) |
| Contract 3210, filled in, PDF, 45 pages | Clean copy, partial coverage | 1 name, company number |
| Project management contract, filled in, Word | Clean copy, partial coverage. Refused before PR #27 | Company number |

## Real public documents

| Document | Result |
|---|---|
| Project management framework contract, Word | Clean copy, partial coverage. Refused before PR #27 |
| Construction tender terms, Word, 191 pages | Clean copy, partial coverage. Refused before PR #27. Takes about 50 seconds after approval |
| Transport project control tender, PDF, 75 pages | Clean copy, partial coverage. Refused before PR #27. Takes about 30 seconds after approval |
| Contract 3210, blank, PDF | Clean copy, partial coverage |
| Information security appendix, PDF | Clean copy, partial coverage |
| Tender clarifications and price form, Word, 58 pages | Clean copy |
| 3 court rulings, PDF | 1 clean copy with partial coverage, 2 refused |

For these we checked whether a clean copy is produced, not every value in it. Long contracts also get many false hits, so some ordinary words are replaced.

The court rulings name real people. They were used for local testing only. Their files must not be added to the repository, sent to an AI or shown in the demo.

## PRs #28 and #29

Both were tested together on `main`, with all 17 files. #29 was tested at `63f15a4`. Engine, contract and integration tests: 352 passed, 3 skipped (Linux).

- **#28 (PDF price tables): safe to merge before the demo.** The bid PDF is now correct: every price is replaced and the quantities stay.
- **#29 (detector): can be merged before the demo, with one known trade-off.**
  - It now finds all the names listed below, and company numbers with a valid check digit.
  - Ruling 21879-07-19 now gets a clean copy.
  - Ruling 22631-06-16 is still refused, only because of `פרויקט דנן"`: the closing quote is part of the word, so it does not match the stop-list. Strip it before the comparison.
  - Trade-off: without a title, it misses some names that `main` finds: `מתן אברמוביץ`, `חיים ברקוביץ`, `נתן סנדרוביץ`, `יעל גבריאלי`, and `מנהל הפרויקט: אלון סנדרוביץ`. These are first names that are also common words, with a surname that is not on the list. No demo file is affected.
  - Long contracts still get many false project names.

## Open gaps

**Agam, detector** (on `main`; #29 closes the first two, except the names above)
- Missed names: `גדעון שקולניק` (also after `מר`), `מתניה אפרתי`, and `רונית אלקיים` after `עו"ד`.
- Company numbers (`ח.פ. 512345679`) have no category, so they are never masked.
- The place name `תחנת הגפן` in the engineering opinion is missed, also with #29.
- False hits: any word after `פרויקט` becomes a project name (`פרויקט בלבד`), and `מתן שירותי` becomes a person. The project rule is why the 2 rulings are refused. PR #29 fixes most of this.

**Agam, Excel adapter**
- A replaced price becomes text, so formulas that use it stop working. `fixtures/salary_report.xlsx` has the same problem.

**Michal, PDF adapter**
- Price tables: fixed in PR #28. Until it is merged, do not show a PDF with quantities and prices side by side.

**May**
- Rebuild the installer after the last merge before the demo.

**Shay**
- Nothing here was tested through the browser extension.

## What to show the judges

1. `docs/c2-corpus/demo/C2_subcontractor_bid.docx`: the main example. Show the original, the clean copy and the hidden instruction that was removed.
2. `fixtures/claim_letter.pdf`: the PDF example.
3. `fixtures/customers.xlsx`: the Excel example. It has a hidden sheet and a hidden instruction, and no formulas. Do not use `salary_report.xlsx`, because its totals break.
4. Restoring the answer in the restore panel: `python -m engine.vault.panel --auto`.

In the engine run, every value we expected to be replaced in these three files was replaced.

**Before the demo:** run the three files once through the final installed version on Windows.
