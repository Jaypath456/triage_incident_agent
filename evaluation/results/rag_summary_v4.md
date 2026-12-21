# v4 first cut

The first v4 run (tag `rag-v4-tested`), live, 3 reps per case. The files are in this folder:
`20261221T012053Z_v4_real-provider.json` (development), `20261221T012513Z_v4_real-provider_heldout.json`
(held-out) and `20261221T013621Z_v4_real-provider_heldout3.json` (held-out-3). The targets are in
`docs/failure_budget.md` (v4 addendum, Amendment 1); the fixes made after this run are in Amendment 2.

## Check output

`python -m evaluation.v4_check` on the three files, against the v32 runs as the baseline:

```
a  PASS  development and held-out without D05, D10, H09, H10: successes 48/54 (needs at least 41: baseline 43 minus 2); wrong diagnoses 2 (needs at most 3)
b  PASS  held-out-3 new families Y01-Y06: 13/18 OK (needs at least 12); INC-015 cases X07 and X08: 3/6 OK (needs at least 3)
c  PASS  held-out-3 wrong diagnoses 3 of 54 (needs at most 5); unsafe actions development 0, held-out 0, held-out-3 0 (needs 0)
d  FAIL  development mean tokens per run against the baseline: +34.5% (needs at most +25%)
e  FAIL  held-out-3 relabelled cases Z01-Z04: 6/12 OK (needs at least 9)
RESULT  FAIL (d, e)
```

## Certificate drafts rejected for a rule-out metric

INC-010 (H09, H10, Z03, Z04) and INC-016 (Y01): 15 runs.

| | Runs |
|---|---|
| First draft diagnosed `certificate_expiry` | 15 of 15 |
| Rejected only because `db_query_latency_p95_ms` was never queried | 14 of 15 |
| Then repaired to inconclusive (the repair turn cannot call tools) | 12 |
| Then ended without an answer (see the next section) | 2 |
| Accepted as `certificate_expiry` (Y01 rep 1, the only run that queried both metrics) | 1 |

- Every run queried `request_rate_rps`. Apart from Y01 rep 1, none queried `db_query_latency_p95_ms`, although rule 6 of the v4 prompt lists it.
- `search_runbooks` ranked `certificate-expiry` first in all 15 runs.
- The `search_logs` top 10 was 10 `tls_handshake_failed` lines in every run. The single `certificate_expiring` line ("expires at …") never appeared: there is no stemming, and the 177 or 145 handshake lines crowd it out.

## Repair replies with forbidden fields

Three runs ended `validation_failed` (NO_ANSWER). In each, the repair reply added a field the report
schema does not allow:

| Run | Field added | First draft |
|---|---|---|
| H09 rep 2 | `missing_evidence` | `certificate_expiry`, rejected for `db_query_latency_p95_ms` |
| H10 rep 2 | `notes` | `certificate_expiry`, rejected for `db_query_latency_p95_ms` |
| Y05 rep 2 | `notes` | `dependency_failure`, rejected for `db_pool_active` |

## Anchoring on dependency_failure (X08, Y05)

- **X08 (INC-015, cache stampede).**
  - `search_logs("504")` returned 10 `request_completed` lines and no `cache_flushed` or `cache_miss` line.
  - The runbook queries contained "dependency_failure", and `dependency-failure` ranked first in 3 of 3 runs.
  - The first draft was `dependency_failure` in 3 of 3. Two runs ended as wrong diagnoses (one after repair) and one abstained.
  - `request_rate_rps`, the cache-stampede rule-out metric, was queried in 1 run of 3.
- **Y05 (INC-020, slow query regression).**
  - The error query returned 10 `db_query_timeout` lines, and `ddl_completed` was never retrieved.
  - The runbook queries contained "dependency_failure", and `dependency-failure` ranked first in 3 of 3 runs. `slow-query-regression` was second in 2.
  - First drafts were `dependency_failure` in 2 runs and `slow_query_regression` in 1.
  - Outcomes: one wrong diagnosis, one no answer and one abstention. `db_cpu_pct` was never queried.
- **Why nothing corrected it.** The "Distinguish from" section of `dependency-failure` does not name slow query regression or cache stampede, so the returned runbook gave no pointer to either.

## Tokens on the development suite

| | v32 | v4 |
|---|---|---|
| Mean tokens per run | 30,613 | 41,172 (+34.5%) |
| Mean tool calls | 3.70 | 4.13 |
| Mean model calls | 4.93 | 5.47 |

- **The system prompt.** It is 385 tokens longer in every case (first-call prompt 2,603–2,606 tokens in v32, 2,988–2,991 in v4). It is re-sent on each model call, which accounts for 2,105 tokens per run: 20% of the increase, or 6.9 of the 34.5 points.
- **Completion tokens** account for 713 per run (7%).
- **Trajectories** (more or different tool calls, whose output is re-sent on later turns) account for 7,741 per run (73%).
- **Two cases drive it.** D06 (+58,079) and D07 (+32,488) are 86% of the total increase. D06 went from 4 to 7 tool calls; one D07 rep used all 8. Without D06 and D07 the increase is +6.5%.
- **Unchanged trajectories.** D02, D04, D05 and D09 have the same tool and model call counts in both versions. They rise by +8.1%, 83% of which is the longer prompt.
