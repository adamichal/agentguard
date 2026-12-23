# C2 test files

The files behind the [test report](../c2-test-report.md). They are not in `fixtures/`, so `pytest` does not collect them.

## Run

From the repository root, on the branch you want to check:

```
python docs/c2-corpus/check.py                       # all 14 files, a minute or two
python docs/c2-corpus/check.py demo/C2_claim.docx    # one file
python docs/c2-corpus/check.py --out out_dir         # also keep the clean copies
```

To test another branch, such as `agam`, bring only this folder into it without committing: `git checkout origin/michal/c2-test-report -- docs/c2-corpus`.

- `CLEAN`: a clean copy was made. "Partial coverage" means the file holds something the engine cannot read, such as a picture.
- `REFUSED`: no clean copy. The lines below it show which values were still in the copy.
- `still visible`: a value from `expected.json` that is still readable in the clean copy. Dates are not listed there, because the default policy keeps them.

The results below are from a run with #29 at `63f15a4`. #29 was merged with one more commit, so Excel totals and ruling 22631-06-16 may now be better.

## demo/: invented details

The people, companies, ID numbers and phone numbers are made up. The two contracts are real government templates that we filled in.

| File | Expected with #28 and #29 |
|---|---|
| C2_subcontractor_bid.docx, .pdf | Clean. The hidden instruction to the AI is removed |
| C2_claim.docx | Clean |
| C2_expert_opinion.docx, .pdf | Clean, `תחנת הגפן` still visible |
| C2_partial_bill.xlsx | Clean, but the totals break because a replaced price becomes text |
| C2_contract3210_filled.pdf | Clean, partial coverage |
| C2_pm_contract_filled.docx | Clean, partial coverage. Company number 513456785 stays because its check digit is not valid |

## public/: real government documents

For testing only, not for the demo. Published by the government. The only names we found in them are of the officials who wrote or handled them. We did not check every value in these files, only that a clean copy is made.

| File | Source |
|---|---|
| contract3210_blank.pdf | Ministry of Defense, standard contract 3210 |
| pm_contract_blank.docx | mr.gov.il, tender 32/2011 (converted from .doc) |
| netivot_terms.docx | mr.gov.il, construction tender 68/2015, 191 pages (converted from .doc). Takes about a minute |
| clarifications_boq.docx | mr.gov.il, clarifications and price form |
| security_appendix.pdf | gov.il, information security appendix for suppliers |
| transport_control_tender.pdf | mr.gov.il, transport project control tender, 75 pages |

## Court rulings: links only

They name real people. Download them outside the repository, do not commit them, do not send them to an AI, and pass the path to `check.py`.

| Ruling | `main` | With #28 and #29 |
|---|---|---|
| [21879-07-19](https://www.gov.il/BlobFolder/dynamiccollectorresultitem/decision21879-07-19/he/21879-07-19.pdf) | Refused | Clean, partial coverage |
| [22631-06-16](https://www.gov.il/BlobFolder/dynamiccollectorresultitem/decision22631-06-16/he/22631-06-16.pdf), takes about 2 to 4 minutes | Refused | Refused, because of `פרויקט דנן"` |
| [35450-03-20](https://www.gov.il/BlobFolder/dynamiccollectorresultitem/decision35450-03-20/he/35450-03-20.pdf) | Clean, partial coverage | Clean, partial coverage |
