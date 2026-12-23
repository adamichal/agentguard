# Test report: C2-style documents (23.12.2026)

We ran 17 files of the kind C2 works with (contractor contracts, delay claims, engineering opinions, price tables) through the engine: detector, planner, adapters and vault.

- Code: `main` after PR #27, default policy, rules only (DictaBERT is off by default).
- Run on Linux, calling the engine directly. **The files have not been run through the installed Windows app yet.**
- **15 of 17 files get a clean copy. The 2 that are refused are both court rulings.**
- The most important open gap is names that the detector misses.
- We ran all 17 files again with PRs #28 and #29 on top. The same 2 rulings are refused, for the same reason. See [PRs #28 and #29](#prs-28-and-29).

"Partial coverage" means the file holds something the engine cannot read, such as a picture. The approval window opens and says so.

## Demo-style files (invented details)

| File | Result | What stays visible or breaks |
|---|---|---|
| Subcontractor bid, Word ([file](demo/C2_subcontractor_bid.docx)) | Clean copy | Nothing. All values found, and the hidden instruction to the AI is removed |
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

The court rulings name real people. They were used for local testing only and must not be added to the repository, sent to an AI or shown in the demo.

## PRs #28 and #29

Both were tested together on `main`, with all 17 files. Engine, contract and integration tests: 334 passed, 3 skipped (Linux).

- **#28 (PDF price tables): safe to merge before the demo.** The bid PDF is now correct: every price is replaced and the quantities stay. No other file changed its result.
- **#29 (detector, common words): needs a fix before it is merged.**
  - It removes many false hits, such as `מתן שירותי` and `פרויקט בלבד`, but no file changes its result.
  - It misses names that `main` finds: `מתן אברמוביץ`, `חיים ברקוביץ`, `יעל גבריאלי`, and even `מנהל הפרויקט: אלון סנדרוביץ`. A first name that is also a common word now needs a title or a surname from the short list.
  - It does not add the names or the company numbers listed below.
  - Rulings: adding `כזה אחד מהר מתי דנן כאן ואז בסך` to `PROJECT_STOP_HE` clears one. The other is then refused only because of `פרויקט דנן"`: the closing quote is part of the word, so it does not match the stop-list. Strip it before the comparison.

## Open gaps

**Agam, detector**
- Missed names: `גדעון שקולניק` (also after `מר`), `מתניה אפרתי`, and `רונית אלקיים` after `עו"ד`.
- Company numbers (`ח.פ. 512345679`) have no category, so they are never masked.
- False hits: any word after `פרויקט` becomes a project name (`פרויקט בלבד`), and `מתן שירותי` becomes a person. PR #29 fixes part of this. The project rule is why the 2 rulings are refused.

**Agam, Excel adapter**
- A replaced price becomes text, so formulas that use it stop working. `fixtures/salary_report.xlsx` has the same problem.

**Michal, PDF adapter**
- Price tables: fixed in PR #28. Until it is merged, do not show a PDF with quantities and prices side by side.

**May**
- Rebuild the installer after the last merge before the demo.

**Shay**
- Nothing here was tested through the browser extension.

## What to show the judges

1. `docs/demo/C2_subcontractor_bid.docx`: the main example. Show the original, the clean copy and the hidden instruction that was removed.
2. `fixtures/claim_letter.pdf`: the PDF example.
3. `fixtures/customers.xlsx`: the Excel example. It has a hidden sheet and a hidden instruction, and no formulas. Do not use `salary_report.xlsx`, because its totals break.
4. Restoring the answer in the restore panel: `python -m engine.vault.panel --auto`.

In the engine run, every value we expected to be replaced in these three files was replaced.

**Before the demo:** run the three files once through the final installed version on Windows.
