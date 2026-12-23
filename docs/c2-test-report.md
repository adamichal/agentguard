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

- **#28 (PDF price tables): merged to `main` on 23.12, after the run in the tables above.** The bid PDF is now correct: every price is replaced and the quantities stay.
- **#29 (detector): merged to `main` on 23.12.** In our run at `63f15a4`:
  - It finds all the names listed below, and company numbers with a valid check digit.
  - Ruling 21879-07-19 gets a clean copy. Ruling 22631-06-16 was still refused, only because of the closing quote in `פרויקט דנן"`.
  - Without a title it missed names such as `מתן אברמוביץ` and `יעל גבריאלי`.
  - Long contracts still get many false project names.
- **After our run**, Agam changed #29 again (`022dcb0`) before the merge. That commit covers the names without a title, the closing quote and the Excel totals, with tests. **We have not run the 17 files on it**, so ruling 22631-06-16 still has to be confirmed. May ran 4 of the files and 2 demo files from `fixtures/` on `main` after the merge: all got a clean copy.

## Open gaps

**Agam, detector** (before #29, which closes the first two)
- Missed names: `גדעון שקולניק` (also after `מר`), `מתניה אפרתי`, and `רונית אלקיים` after `עו"ד`.
- Company numbers (`ח.פ. 512345679`) have no category, so they are never masked.
- The place name `תחנת הגפן` in the engineering opinion is missed, also with #29.
- False hits: any word after `פרויקט` becomes a project name (`פרויקט בלבד`), and `מתן שירותי` becomes a person. The project rule is why the 2 rulings are refused. PR #29 fixes most of this.

**Agam, Excel adapter** (before #29, which now replaces such totals with `סכום מוסתר`)
- A replaced price becomes text, so formulas that use it stop working. `fixtures/salary_report.xlsx` has the same problem.

**Michal, PDF adapter**
- Price tables: fixed in PR #28, which is merged.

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
