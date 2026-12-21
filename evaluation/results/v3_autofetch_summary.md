# v3 with the rule-out auto-fetch

The checks and the outcome are written out in `docs/failure_budget.md` ("v3 amendment"). Every
file has 3 reps. Dates are the UTC dates in the file names. Success, wrong and abstained count
diagnosis runs (`passed`, `WRONG_DIAGNOSIS` and `ABSTAINED`).

## Runs

| File | Suite | Success | Wrong | Abstained |
|---|---|---|---|---|
| `20261221T033201Z_v3_real-provider.json` | development | 30/30 | 0 | 0 |
| `20261221T033525Z_v3_real-provider_heldout.json` | held-out | 33/36 | 1 | 2 |
| `20261221T033816Z_v3_real-provider_heldout2.json` | held-out-2 | 9/24 | 6 | 9 |
| `20261221T035123Z_v3_real-provider_heldout2.json` | held-out-2 (repeat) | 9/24 | 6 | 9 |
| `controls/20261221T035629Z_v3-nofetch-control_real-provider_heldout2.json` | held-out-2 (no-fetch control) | 12/24 | 3 | 9 |

The control was run the same day with the code of the tag `rag-v3-final`, which has no
auto-fetch.

## Held-out-2 against the control

Correct runs per case. The Dec. 20 column is `20261220T034238Z_v32_real-provider_heldout2.json`,
the same agent as the control, run a day earlier.

| Case | Dec. 20, no fetch | Control, no fetch | With fetch | With fetch, repeat |
|---|---|---|---|---|
| X01 | 3/3 | 3/3 | 3/3 | 3/3 |
| X02 | 3/3 | 0/3 | 0/3 | 0/3 |
| X03 | 1/3 | 0/3 | 0/3 | 0/3 |
| X04 | 1/3 | 0/3 | 0/3 | 0/3 |
| X05 | 3/3 | 3/3 | 3/3 | 3/3 |
| X06 | 3/3 | 3/3 | 3/3 | 3/3 |
| X07 | 1/3 | 3/3 | 0/3 | 0/3 |
| X08 | 0/3 | 0/3 | 0/3 | 0/3 |
| Total | 15/24 | 12/24 | 9/24 | 9/24 |

- **X01–X04:** 8/12 on Dec. 20, then 3/12 both without and with the fetch. The change is between
  days, not between the two code versions.
- **X07:** the control abstained correctly 3 times; with the fetch all 3 runs diagnosed
  `dependency_failure`, which is wrong. This is the fetch's measured cost. The validator checks
  that the metric is cited, not what its value shows.
- Results are valid for the day they were recorded.
