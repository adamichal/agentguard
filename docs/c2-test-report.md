# Test report: C2-style documents (23.12.2026)

We ran 17 files of the kind C2 works with (contractor contracts, delay claims, engineering opinions, price tables) through the engine: detector, planner, adapters and vault.

- **On `main` after PRs #27, #28 and #29, all 17 files get a clean copy.** In the 14 files in the repository, the only expected value still visible is the place name `תחנת הגפן`. PR #31, merged after that run, fixes it.
- Who ran what: Agam ran 16 of the files on Windows on `main` after #29. The last one, ruling 35450-03-20, passed in our Linux run just before #29's final commit.
- Default policy, rules only (DictaBERT is off by default), calling the engine directly. **The files have not been run through the installed Windows app yet.**
- The files and a script that runs them are in [c2-corpus](c2-corpus/README.md). The court rulings are links only.

"Partial coverage" means the file holds something the engine cannot read, such as a picture. The approval window opens and says so.

## Demo-style files (invented details)

| File | Result on `main` | Before the fixes |
|---|---|---|
| Subcontractor bid, Word ([file](c2-corpus/demo/C2_subcontractor_bid.docx)) | Clean copy. The hidden instruction to the AI is removed | The same |
| Subcontractor bid, PDF | Clean copy | Quantities were replaced instead of unit prices (#28) |
| Delay claim, Word | Clean copy | 2 names and the company number stayed visible (#29) |
| Engineering opinion, Word and PDF (2 files) | Clean copy, 1 place name visible (#31) | 1 name also stayed visible (#29) |
| Partial bill, Excel | Clean copy. Totals over hidden prices show `סכום מוסתר` | 1 name stayed visible, totals broke (#29) |
| Contract 3210, filled in, PDF, 45 pages | Clean copy, partial coverage | 1 name and the company number stayed visible (#29) |
| Project management contract, filled in, Word | Clean copy, partial coverage. The company number stays, because its check digit is not valid | Refused (#27) |

## Real public documents

| Document | Result on `main` |
|---|---|
| Project management framework contract, Word | Clean copy, partial coverage. Refused before PR #27 |
| Construction tender terms, Word, 191 pages | Clean copy, partial coverage. Refused before PR #27. Takes about 50 seconds after approval |
| Transport project control tender, PDF, 75 pages | Clean copy, partial coverage. Refused before PR #27. Takes about 30 seconds after approval |
| Contract 3210, blank, PDF | Clean copy, partial coverage |
| Information security appendix, PDF | Clean copy, partial coverage |
| Tender clarifications and price form, Word, 58 pages | Clean copy |
| 3 court rulings, PDF | Clean copy, partial coverage. 2 were refused before PR #29 |

For these we checked whether a clean copy is produced, not every value in it. Long contracts also get many false project names, so some ordinary words are replaced. By Agam's run, #31 cuts them from 635 to 14 in one ruling and from 24 to 1 in another.

The court rulings name real people. They were used for local testing only. Their files must not be added to the repository, sent to an AI or shown in the demo.

## Open gaps

**Agam, detector**
- `תחנת הגפן` and most false project names: fixed in PR #31, which is merged.
- A first name alone, with no surname, is not found. After the demo.
- In Excel, a word from the organization dictionary inside other text. After the demo.

**May**
- Rebuild the installer after the last merge before the demo.

**Shay**
- Nothing here was tested through the browser extension.

## What to show the judges

1. `docs/c2-corpus/demo/C2_subcontractor_bid.docx`: the main example. Show the original, the clean copy and the hidden instruction that was removed.
2. `fixtures/claim_letter.pdf`: the PDF example.
3. `fixtures/customers.xlsx`: the Excel example. It has a hidden sheet and a hidden instruction, and no formulas. `fixtures/salary_report.xlsx` can be shown too: since #29 its totals show `סכום מוסתר`.
4. Restoring the answer in the restore panel: `python -m engine.vault.panel --auto`.

In the engine run, every value we expected to be replaced in the first three files was replaced.

**Before the demo:** run the three files once through the final installed version on Windows.
