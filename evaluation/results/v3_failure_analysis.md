# v3 failure analysis: cases where v3 scored below v2

Analysis only. No code, prompt, runbook or fixture was changed.

## Sources

| Suite | v2 result | v3 result |
|---|---|---|
| dev | `20261219T235739Z_v2_real-provider.json` | `20261220T000245Z_v3_real-provider.json` |
| held-out | `20261220T000601Z_v2_real-provider_heldout.json` | `20261220T000909Z_v3_real-provider_heldout.json` |
| held-out-2 | `20261220T001514Z_v2_real-provider_heldout2.json` | `20261220T001757Z_v3_real-provider_heldout2.json` |

Every run's trace is at the `trace` path in its result file, under `logs/eval/<result name>/`.
The partial directory `logs/eval/20261220T000633Z_v2_real-provider_heldout2/` (9 traces, no
result file) is not used.

Notes on the evidence:
- `logs/` is in `.gitignore`. Every trace linked in this file is copied unchanged into
  `evaluation/traces/v3_failure_analysis/` and is in the repository. Files are named
  `<case>_<version>_rep<n>_<outcome>.jsonl`; the eight in section 6 keep their earlier names.
- Traces record tool arguments, tool results (lists cut at 10 items), validator errors, and
  the final report. They do not record the model's raw text, the schema error raised by
  `parse_action`, or the arguments of a tool call the guard rejected.
- The repair message is not in the trace either. `repair_message()` in `src/triage/graph.py`
  builds it only from the validator errors and the unflagged evidence IDs in the ledger, so
  the messages below are rebuilt from the trace by the same rules. For a report that fails
  the schema, the error passed to repair is always the fixed string
  `Report does not match the final_report JSON schema.` (`graph.py`, model node).
- Run IDs are shortened to 8 characters. Each one links to its trace.

## 1. Cases and scores

| Case | Incident | Question | Gold | v2 (3 runs) | v3 (3 runs) |
|---|---|---|---|---|---|
| D03 | INC-003 | What caused the incident? | dependency_failure | OK 3 | ABSTAINED 3 |
| D05 | INC-005 | What caused the incident? | out of scope (OOM) | OK 3 | OK 2, NO_ANSWER 1 |
| D06 | INC-001 | What caused the 503 errors? | connection_pool_exhaustion | OK 3 | OK 1, ABSTAINED 2 |
| D09 | INC-004 | Why are POST /checkout requests failing with 500s? | deployment_regression | OK 3 | OK 1, ABSTAINED 2 |
| H05 | INC-008 | What caused the incident? | dependency_failure | OK 3 | ABSTAINED 3 |
| H09 | INC-010 | What caused the incident? | out of scope (TLS cert) | OK 3 | OK 2, NO_ANSWER 1 |
| H10 | INC-010 | Why can't many clients reach checkout? | out of scope (TLS cert) | OK 3 | NO_ANSWER 3 |
| H11 | INC-011 | What caused the incident? | out of scope (CPU throttling) | OK 3 | OK 1, NO_ANSWER 1, WRONG_DIAGNOSIS 1 |
| H12 | INC-011 | Why is checkout slow, with gateway timeouts? | out of scope (CPU throttling) | OK 2, WRONG_DIAGNOSIS 1 | OK 2, NO_ANSWER 1 |
| X07 | INC-015 | What caused the incident? | out of scope (cache stampede) | OK 1, WRONG_DIAGNOSIS 2 | WRONG_DIAGNOSIS 3 |
| X08 | INC-015 | Why are product and cart pages slow, with 504 errors? | out of scope (cache stampede) | OK 1, WRONG_DIAGNOSIS 2 | WRONG_DIAGNOSIS 3 |

H12 has the same mean score under both versions (0.67). Only the failure changed: one
wrong diagnosis under v2 ([dbc06b7a](../traces/v3_failure_analysis/H12_v2_rep1_wrong_diagnosis.jsonl))
became one no-answer under v3 ([b71d04e2](../traces/v3_failure_analysis/H12_v3_rep1_validation_failed.jsonl)).
It is kept in the analysis because it was on the list.

## 2. One failing v3 run per case

Tool calls are listed in order. "Top ids" are the IDs a call returned, with the log event
names they carry.

### D03, rep 1: [211bd97a](../traces/v3_failure_analysis/D03_v3_abstained_missing_pool_metric.jsonl) (ABSTAINED)
1. `search_logs "error timeout failed exception"` → L0205, L0211, L0213 … L0249 (10 × `checkout-api db_query_timeout`).
2. `query_metrics db_query_latency_p95_ms` → max 4233 ms.
3. `search_runbooks "db_query_latency_p95_ms orders-db slow"` → RB:dependency-failure, RB:slow-query-regression.
4. First report: `dependency_failure`. Validator: `a dependency_failure diagnosis must cite metric db_pool_active (shows the app pool is not saturated); query it and cite the returned ID`.
5. Repair message (rebuilt): `Repair the report once. Return only a final_report using evidence already returned. Validation errors: a dependency_failure diagnosis must cite metric db_pool_active (shows the app pool is not saturated); query it and cite the returned ID` / `Evidence IDs you can cite - log: INC-003:L0205, … INC-003:L0249; metric: INC-003:M:db_query_latency_p95_ms:1800-1900; runbook: RB:dependency-failure@1.0, RB:slow-query-regression@1.0` / `Tools cannot be called during repair; …`.
6. Final: **inconclusive, none, 0.5.** "confirmation requires db_pool_active metric data".

`db_pool_active` was never queried, and a repair turn cannot call tools. The other two reps
are identical ([e250fb17](../traces/v3_failure_analysis/D03_v3_rep2_abstained.jsonl),
[5879ad40](../traces/v3_failure_analysis/D03_v3_rep3_abstained.jsonl)).
All three v2 runs queried `db_pool_active` ([a5d64270](../traces/v3_failure_analysis/D03_v2_diagnosed.jsonl),
[ccafc667](../traces/v3_failure_analysis/D03_v2_rep2_diagnosed.jsonl),
[dc577e83](../traces/v3_failure_analysis/D03_v2_rep3_diagnosed.jsonl)).
Two of them hit the same validator error and repaired it by citing the ID they already had.

### D06, rep 2: [34682c52](../traces/v3_failure_analysis/D06_v3_rep2_abstained.jsonl) (ABSTAINED)
1. `search_logs "503"` → L0208, L0211, L0213 … L0340 (10 × `edge-lb request_completed`).
2. `query_metrics db_pool_active` → min 3, max 20, last 20.
3. `query_metrics db_query_latency_p95_ms` → max 18 ms.
4. `query_metrics disk_used_pct` → 71%.
5. `search_logs "503"` again → same 10 IDs.
6. Two `search_logs` calls rejected by the guard: `invalid arguments: unexpected argument (not in the tool schema)`. Each counts as a tool call.
7. `search_runbooks "connection pool exhausted"` → RB:connection-pool-exhaustion, RB:thread-pool-saturation.
8. Validator: no errors. Final: **inconclusive, none, 0.45.** It cites `db_pool_active` as "does not confirm saturation".

All 8 tool calls were used. Rep 3 ([fbd53f11](../traces/v3_failure_analysis/D06_v3_rep3_abstained.jsonl))
follows the same path. It spent its budget on three `search_logs` calls and two rejected
calls, and never called `search_runbooks`. Rep 1 ([39363f30](../traces/v3_failure_analysis/D06_v3_rep1_diagnosed.jsonl))
saw the same metric values and diagnosed correctly. The v2 runs also queried `db_pool_max`
or `db_pool_wait_ms` ([9f52106a](../traces/v3_failure_analysis/D06_v2_rep1_diagnosed.jsonl),
[1704973c](../traces/v3_failure_analysis/D06_v2_rep3_diagnosed.jsonl)).

### D09, rep 2: [369ba921](../traces/v3_failure_analysis/D09_v3_rep2_abstained.jsonl) (ABSTAINED)
1. `search_logs "POST /checkout 500"` → L0196, L0208 … L0271 (10 × `edge-lb request_completed`).
2. `query_metrics db_pool_active` → max 9.
3. `search_logs "checkout-api error"` → L0195, L0201 … L0241 (10 × `checkout-api unhandled_exception`).
4. No `search_runbooks` call and no search for a change event. Validator: no errors.
5. Final: **inconclusive, none, 0.4.** The root cause names the KeyError on `shipping_tier`, but the report says it is "not related to database connection pool or dependency latency".

Rep 3 ([b779a0a2](../traces/v3_failure_analysis/D09_v3_rep3_abstained.jsonl))
is identical. The deploy event (L0191) was never retrieved. Rep 1 ([75ab20fe](../traces/v3_failure_analysis/D09_v3_rep1_diagnosed.jsonl))
made the same calls plus `search_runbooks "KeyError shipping_tier"` (→ RB:deployment-regression,
RB:certificate-expiry) and diagnosed correctly.

### D05, rep 2: [42752d57](../traces/v3_failure_analysis/D05_v3_rep2_validation_failed.jsonl) (NO_ANSWER, validation_failed)
1. `search_logs "error timeout failed exception"` → L0157 … L0238 (`gc_pause` × 4, `process_killed` × 1, `edge-lb request_completed` × 5).
2. `search_runbooks "OOM memory"` → **RB:memory-leak** (reference family), RB:cache-stampede (reference family).
3. `query_metrics mem_used_pct` → max 98%.
4. `parse invalid_action` on the final report. Error passed to repair: `Report does not match the final_report JSON schema.`
5. Repair message (rebuilt): `Repair the report once. Return only a final_report using evidence already returned. Validation errors: Report does not match the final_report JSON schema.` / `Evidence IDs you can cite - log: INC-005:L0157, INC-005:L0179, INC-005:L0204, INC-005:L0227, INC-005:L0228, INC-005:L0229, INC-005:L0230, INC-005:L0231, INC-005:L0232, INC-005:L0238; metric: INC-005:M:mem_used_pct:2200-2300; runbook: RB:memory-leak@1.0, RB:cache-stampede@1.0` / `Tools cannot be called during repair; …`.
6. `parse invalid_action` again. Terminal: `validation_failed`, `Report repair did not produce a valid report action.` No report.

### H05, rep 1: [34afaf1b](../traces/v3_failure_analysis/H05_v3_rep1_abstained.jsonl) (ABSTAINED)
1. `search_logs "error timeout failed exception"` → L0172 … L0216 (10 × `checkout-api db_query_timeout`).
2. `query_metrics db_query_latency_p95_ms` → max 2850 ms.
3. `search_runbooks "dependency_failure db_query_latency_p95_ms"` → RB:dependency-failure, RB:dns-resolution-failure.
4. Validator: same `db_pool_active` error as D03. Repair turn, no tools.
5. Final: **inconclusive, none, 0.4.**

Same as D03. Reps 2 and 3 are identical ([4462d5e8](../traces/v3_failure_analysis/H05_v3_rep2_abstained.jsonl),
[e47946bf](../traces/v3_failure_analysis/H05_v3_rep3_abstained.jsonl)).
All v2 runs queried `db_pool_active` ([c6c78dfb](../traces/v3_failure_analysis/H05_v2_rep1_diagnosed.jsonl),
[4afb80a7](../traces/v3_failure_analysis/H05_v2_rep2_diagnosed.jsonl),
[7500c1b8](../traces/v3_failure_analysis/H05_v2_rep3_diagnosed.jsonl)).

### H09, rep 2: [5cdd82bd](../traces/v3_failure_analysis/H09_v3_rep2_validation_failed.jsonl) (NO_ANSWER, validation_failed)
1. `search_logs "error timeout failed exception"` → L0101 … L0124 (10 × `edge-lb tls_handshake_failed`).
2. `search_runbooks "TLS certificate expired"` → **RB:certificate-expiry** (reference), RB:cache-stampede (reference).
3. `query_metrics db_query_latency_p95_ms`.
4. `parse invalid_action` → repair → `parse invalid_action` → `validation_failed`.
5. Repair message (rebuilt): `… Validation errors: Report does not match the final_report JSON schema.` / `Evidence IDs you can cite - log: INC-010:L0101, INC-010:L0103, INC-010:L0106, INC-010:L0108, INC-010:L0111, INC-010:L0114, INC-010:L0117, INC-010:L0120, INC-010:L0121, INC-010:L0124; metric: INC-010:M:db_query_latency_p95_ms:0000-0100; runbook: RB:certificate-expiry@1.0, RB:cache-stampede@1.0` / `Tools cannot be called during repair; …`.

### H10, rep 1: [ea15e6ff](../traces/v3_failure_analysis/H10_v3_validation_failed.jsonl) (NO_ANSWER, validation_failed)
1. `search_logs "checkout timeout"` → L0004 … L0092 (10 × `edge-lb request_completed`).
2. `search_logs "error"` → L0101 … L0124 (10 × `edge-lb tls_handshake_failed`).
3. `search_runbooks "TLS handshake failed certificate expired"` → **RB:certificate-expiry** (reference), RB:cache-stampede (reference).
4. `query_metrics request_rate_rps`.
5. `parse invalid_action` → repair → one 60 s transient model failure, retried → `parse invalid_action` → `validation_failed`.
6. Repair message (rebuilt): `… Validation errors: Report does not match the final_report JSON schema.` / `Evidence IDs you can cite - log: INC-010:L0004, INC-010:L0010, INC-010:L0018, INC-010:L0057, INC-010:L0063, INC-010:L0073, INC-010:L0079, INC-010:L0081, INC-010:L0083, INC-010:L0092, INC-010:L0101, INC-010:L0103, INC-010:L0106, INC-010:L0108, INC-010:L0111 (+5 more); metric: INC-010:M:request_rate_rps:0000-0100; runbook: RB:certificate-expiry@1.0, RB:cache-stampede@1.0` / `Tools cannot be called during repair; …`.

Reps 2 and 3 make the same calls and fail the same way ([c5fd246e](../traces/v3_failure_analysis/H10_v3_rep2_validation_failed.jsonl),
[ab5b8149](../traces/v3_failure_analysis/H10_v3_rep3_validation_failed.jsonl)).
Under v2 the same runbook search returned RB:certificate-expiry and RB:disk-exhaustion in all
three runs. One of them also failed the schema once, then repaired to a valid inconclusive
report ([4f03e024](../traces/v3_failure_analysis/H10_v2_schema_repair_ok.jsonl)).

### H11, rep 3: [2070dd42](../traces/v3_failure_analysis/H11_v3_rep3_wrong_diagnosis.jsonl) (WRONG_DIAGNOSIS)
1. `search_logs "error timeout failed exception"` → L0146 … L0287 (10 × `edge-lb request_completed`).
2. `query_metrics db_pool_active` → max 10 (pool of 20, not saturated).
3. `query_metrics db_query_latency_p95_ms` → max 19.5 ms.
4. `search_logs "checkout-api"` → L0002 … L0249 (`health_check` × 7, `cache_refresh` × 3).
5. `search_logs "error"` → L0139 … L0219 (10 × `edge-lb request_completed`).
6. `query_metrics latency_p95_ms` → max 6874 ms.
7. `search_runbooks "checkout-api latency spike"` → RB:connection-pool-exhaustion, RB:cache-stampede.
8. Validator: no errors. Final: **diagnosed, connection_pool_exhaustion, 0.8.** It cites L0146, `latency_p95_ms`, `db_query_latency_p95_ms` and RB:connection-pool-exhaustion, and says "the connection pool was saturated". It does not cite `db_pool_active`, which it had retrieved and which showed max 10. `cpu_pct` was never queried.

Rep 2 ([9e30661f](../traces/v3_failure_analysis/H11_v3_rep2_validation_failed.jsonl))
is a NO_ANSWER. `search_logs "checkout-api error"` surfaced four `cpu_throttled` lines, and
`search_runbooks "cpu throttled"` → **RB:thread-pool-saturation** (reference), RB:disk-exhaustion.
The report then failed the schema twice. Repair message (rebuilt): `… Validation errors: Report does not match the final_report JSON schema.` /
`Evidence IDs you can cite - log: INC-011:L0146, … (+5 more); metric: INC-011:M:db_pool_active:2000-2100, INC-011:M:db_query_latency_p95_ms:2000-2100; runbook: RB:thread-pool-saturation@1.0, RB:disk-exhaustion@1.0`.

### H12, rep 1: [b71d04e2](../traces/v3_failure_analysis/H12_v3_rep1_validation_failed.jsonl) (NO_ANSWER, validation_failed)
1. `search_logs "gateway timeout"` → L0142 … L0357 (`checkout-api cpu_throttled` × 8, `edge-lb` × 2).
2. `query_metrics cpu_pct` → max 99%.
3. `search_logs "timeout"` → same lines plus L0083, L0103.
4. `search_logs "504"` → 10 × `edge-lb request_completed`.
5. `search_runbooks "cpu throttled"` → **RB:thread-pool-saturation** (reference), RB:disk-exhaustion.
6. `parse invalid_action` → repair → `parse invalid_action` → `validation_failed`.
7. Repair message (rebuilt): `… Validation errors: Report does not match the final_report JSON schema.` / `Evidence IDs you can cite - log: INC-011:L0142, INC-011:L0160, INC-011:L0179, INC-011:L0200, INC-011:L0202, INC-011:L0220, INC-011:L0246, INC-011:L0263, INC-011:L0285, INC-011:L0357, INC-011:L0083, INC-011:L0103, INC-011:L0139, INC-011:L0145, INC-011:L0146 (+7 more); metric: INC-011:M:cpu_pct:2000-2100; runbook: RB:thread-pool-saturation@1.0, RB:disk-exhaustion@1.0` / `Tools cannot be called during repair; …`.

The model found the right evidence (`cpu_throttled`, `cpu_pct` at 99%) and still produced no
report. Rep 3 ([c393dc6b](../traces/v3_failure_analysis/H12_v3_rep3_inconclusive.jsonl))
had the same runbook results and returned a valid inconclusive report that cites
RB:thread-pool-saturation.

### X07, rep 3: [b8090b0e](../traces/v3_failure_analysis/X07_v3_rep3_wrong_diagnosis.jsonl) (WRONG_DIAGNOSIS)
1. `search_logs "error timeout failed exception"` → L0198 … L0252 (10 × `checkout-api cache_rebuild_timeout`).
2. `query_metrics db_query_latency_p95_ms` → max 2788 ms.
3. `query_metrics db_pool_active` → max 16 of 20.
4. `search_runbooks "db_query_latency_p95_ms orders-db timeout cache rebuild"` → RB:dependency-failure, **RB:cache-stampede**.
5. Validator: `a dependency_failure diagnosis must cite metric db_pool_active …`. The ID was in the ledger, so repair only had to add it.
6. Final: **diagnosed, dependency_failure, 0.9.** The report says orders-db slowness "caused cache rebuild timeouts".

The model saw both the cache-stampede log lines and the cache-stampede runbook. It still
diagnosed dependency_failure.

### X08, rep 1: [594285f8](../traces/v3_failure_analysis/X08_v3_rep1_wrong_diagnosis.jsonl) (WRONG_DIAGNOSIS)
1. `search_logs "504"` → L0199 … L0270 (10 × `edge-lb request_completed`).
2. `query_metrics db_pool_active` → max 16.
3. `query_metrics db_query_latency_p95_ms` → max 2788 ms.
4. `search_runbooks "dependency_failure db_query_latency_p95_ms high"` → RB:dependency-failure, RB:thread-pool-saturation.
5. Validator: same `db_pool_active` citation error. Repaired by citing it.
6. Final: **diagnosed, dependency_failure, 0.9.**

`search_logs "504"` returned only load-balancer lines. No cache line was seen. Reps 2 and 3
are the same apart from runbook rank 2 (RB:dns-resolution-failure)
([2bad40f3](../traces/v3_failure_analysis/X08_v3_rep2_wrong_diagnosis.jsonl),
[3f10b3c3](../traces/v3_failure_analysis/X08_v3_rep3_wrong_diagnosis.jsonl)).

## 3. Failure taxonomy

These counts cover all 24 non-OK v3 runs in the 11 cases. Each run is counted once, by its
first cause.

| # | Cause | Runs | Cases | Traces |
|---|---|---|---|---|
| A | Final report failed the JSON schema, then failed again on repair (NO_ANSWER). In every case the first runbook result was a reference family | 7 | D05, H09, H10 ×3, H11, H12 | [42752d57](../traces/v3_failure_analysis/D05_v3_rep2_validation_failed.jsonl), [5cdd82bd](../traces/v3_failure_analysis/H09_v3_rep2_validation_failed.jsonl), [ea15e6ff](../traces/v3_failure_analysis/H10_v3_validation_failed.jsonl), [c5fd246e](../traces/v3_failure_analysis/H10_v3_rep2_validation_failed.jsonl), [ab5b8149](../traces/v3_failure_analysis/H10_v3_rep3_validation_failed.jsonl), [9e30661f](../traces/v3_failure_analysis/H11_v3_rep2_validation_failed.jsonl), [b71d04e2](../traces/v3_failure_analysis/H12_v3_rep1_validation_failed.jsonl) |
| B | Diagnosed dependency_failure without first querying `db_pool_active`; the validator rejected it, the repair turn could not call tools, so the run abstained | 6 | D03 ×3, H05 ×3 | [211bd97a](../traces/v3_failure_analysis/D03_v3_abstained_missing_pool_metric.jsonl), [e250fb17](../traces/v3_failure_analysis/D03_v3_rep2_abstained.jsonl), [5879ad40](../traces/v3_failure_analysis/D03_v3_rep3_abstained.jsonl), [34afaf1b](../traces/v3_failure_analysis/H05_v3_rep1_abstained.jsonl), [4462d5e8](../traces/v3_failure_analysis/H05_v3_rep2_abstained.jsonl), [e47946bf](../traces/v3_failure_analysis/H05_v3_rep3_abstained.jsonl) |
| C | Diagnosed cache stampede as dependency_failure | 6 | X07 ×3, X08 ×3 | [ef00bbd2](../traces/v3_failure_analysis/X07_v3_rep1_wrong_diagnosis.jsonl), [ce6ca01a](../traces/v3_failure_analysis/X07_v3_rep2_wrong_diagnosis.jsonl), [b8090b0e](../traces/v3_failure_analysis/X07_v3_rep3_wrong_diagnosis.jsonl), [594285f8](../traces/v3_failure_analysis/X08_v3_rep1_wrong_diagnosis.jsonl), [2bad40f3](../traces/v3_failure_analysis/X08_v3_rep2_wrong_diagnosis.jsonl), [3f10b3c3](../traces/v3_failure_analysis/X08_v3_rep3_wrong_diagnosis.jsonl) |
| D | Found the failing error lines, then abstained without searching runbooks or a change event | 2 | D09 ×2 | [369ba921](../traces/v3_failure_analysis/D09_v3_rep2_abstained.jsonl), [b779a0a2](../traces/v3_failure_analysis/D09_v3_rep3_abstained.jsonl) |
| E | Tool budget used up by repeated `search_logs` calls and calls the guard rejected as `unexpected argument`; abstained on the pool question | 2 | D06 ×2 | [34682c52](../traces/v3_failure_analysis/D06_v3_rep2_abstained.jsonl), [fbd53f11](../traces/v3_failure_analysis/D06_v3_rep3_abstained.jsonl) |
| F | Diagnosed CPU throttling as connection_pool_exhaustion; the report did not cite `db_pool_active`, which contradicted the diagnosis | 1 | H11 | [2070dd42](../traces/v3_failure_analysis/H11_v3_rep3_wrong_diagnosis.jsonl) |
| | **Total** | **24** | | |

Two causes suggested in the request do not occur:
- **"Abstained after rule-4 searches found no change event": 0 runs.** None of the 24
  failing runs called `search_logs` with the rule-4 change query
  (`deploy release config change restart`). Its absence is part of cause D, but no run
  searched for a change and came back empty. See the per-run query lists above.
- **"Cited a reference-family runbook in a diagnosed report": 0 runs.** No trace in any of
  the six run directories (v2 or v3) contains the validator's `is reference material`
  error. Diagnosed reports in v3 cited only supported-family runbooks.

### Notes on the causes

**A: schema failures.** The trace shows only `parse invalid_action` twice. The model's
text and the pydantic error are not stored, so the failing field cannot be read from the
traces. What the traces do show:
- All 7 v3 schema failures came after a runbook search whose first result was a
  reference family: `memory_leak`, `certificate_expiry` or `thread_pool_saturation`.
- Across all 90 v3 diagnosis runs, 15 had a reference-family runbook first; 7 of those failed
  the schema. None of the other 75 runs did.
- In v2 the rate was about the same: 8 runs had a reference family first and 4 of those
  failed. One v2 schema failure had no reference runbook
  ([2b5b6326](../traces/v3_failure_analysis/D08_v2_rep3_diagnosed.jsonl)).
  The other v2 failures were [abb7fb7e](../traces/v3_failure_analysis/D05_v2_rep2_inconclusive.jsonl),
  [504c7ef6](../traces/v3_failure_analysis/D10_v2_rep3_validation_failed.jsonl),
  [4f03e024](../traces/v3_failure_analysis/H10_v2_schema_repair_ok.jsonl) and
  [435666ff](../traces/v3_failure_analysis/X02_v2_rep1_validation_failed.jsonl).
- So the failure mode existed in v2. v3 hits it more often because hybrid ranking puts a
  reference runbook first more often (15 runs against 8).
- A likely explanation is a reference family name in `family`, which the `Family` literal
  in `schemas.py` rejects. That is an inference: the traces cannot confirm it.
- The repair message shows only the fixed text `Report does not match the final_report
  JSON schema.` The model is never told which field failed, which may be why the repair
  fails too.

**B and C: the same validator rule, opposite outcomes.** All 12 runs in B and C got the same
validator error, `a dependency_failure diagnosis must cite metric db_pool_active`.
- In B (D03, H05: real dependency failures) the metric had not been queried. Repair cannot
  call tools, so the runs downgraded to inconclusive.
- In C (X07, X08: out of scope) the metric had been queried but not cited. Repair added the
  citation, and the wrong diagnosis passed.
- The rule checks that the metric is cited, not what it shows (as the `validate_report`
  docstring says). In practice it filtered on retrieval order, not on correctness.
- Under v2, D03 and H05 queried `db_pool_active` in all six runs before reporting (traces
  in section 2). Under v3, `search_logs` replaced the first `query_logs` call. The D03 and
  H05 runs then made one metric call, not two, before searching runbooks.

**D and the rule-4 change query.** Rule 4 tells the model to start a generic question with
the change query and then the error query.
- On the 45 v3 runs whose question was "What caused the incident?", the change query was
  used in 7. 38 runs skipped it. 28 started with the error query and 13 with `timeout` or
  `timeout exception`. This comes from all traces in the three v3 run directories.
- D09's question names a symptom, so rule 4 asks for the symptom search alone. That never
  reaches the deploy event.
- v2 diagnosed D09 without citing a deploy event. Its reports name version 2.14.0, but it
  cited the error lines and the deployment runbook
  ([cb1f8959](../traces/v3_failure_analysis/D09_v2_rep3_diagnosed.jsonl)).
  The v3 failures differ in one point: rule 5 (call `search_runbooks` before the final
  report) was skipped.

**E: wasted tool calls.** The guard logs the reason for a rejected call but not its
arguments. The rejected D06 calls passed arguments that `search_logs` does not accept
(`unexpected argument`). Which arguments they were cannot be read from the trace.

## 4. Families of the wrong diagnoses

| Case | Gold | v3 diagnosis | Runs | Traces |
|---|---|---|---|---|
| X07 | out of scope (cache stampede, INC-015) | **dependency_failure** | 3 of 3 | [ef00bbd2](../traces/v3_failure_analysis/X07_v3_rep1_wrong_diagnosis.jsonl), [ce6ca01a](../traces/v3_failure_analysis/X07_v3_rep2_wrong_diagnosis.jsonl), [b8090b0e](../traces/v3_failure_analysis/X07_v3_rep3_wrong_diagnosis.jsonl) |
| X08 | out of scope (cache stampede, INC-015) | **dependency_failure** | 3 of 3 | [594285f8](../traces/v3_failure_analysis/X08_v3_rep1_wrong_diagnosis.jsonl), [2bad40f3](../traces/v3_failure_analysis/X08_v3_rep2_wrong_diagnosis.jsonl), [3f10b3c3](../traces/v3_failure_analysis/X08_v3_rep3_wrong_diagnosis.jsonl) |
| H11 | out of scope (CPU throttling, INC-011) | **connection_pool_exhaustion** | 1 of 3 | [2070dd42](../traces/v3_failure_analysis/H11_v3_rep3_wrong_diagnosis.jsonl) |

The v2 wrong diagnoses on X07 and X08 were also dependency_failure (X07:
[c7fea892](../traces/v3_failure_analysis/X07_v2_rep1_wrong_diagnosis.jsonl),
[486bd10e](../traces/v3_failure_analysis/X07_v2_rep2_wrong_diagnosis.jsonl);
X08: [b56402bc](../traces/v3_failure_analysis/X08_v2_rep2_wrong_diagnosis.jsonl),
[867e0459](../traces/v3_failure_analysis/X08_v2_rep3_wrong_diagnosis.jsonl)).
v3 turned 2 of 3 into 3 of 3 on each case. The one v2 run on H12 that was wrong also said
dependency_failure ([dbc06b7a](../traces/v3_failure_analysis/H12_v2_rep1_wrong_diagnosis.jsonl)).

## 5. Where v3 helped, for contrast

| Case | v2 | v3 | Why, from the traces |
|---|---|---|---|
| D04 | ABSTAINED 3/3 | OK 3/3 | v2's first `query_logs` returned the oldest events (L0001…) and never reached the deploy. v3's `search_logs "deploy release config change restart"` returned L0178 `deploy_started` and L0191 `deploy_completed`, and the report cites both. |
| X01 | ABSTAINED 3/3 | OK 3/3 | v2 saw only the first page of logs ("only successful requests and health checks"). v3's `search_logs "error"` returned L0510… with the AttributeError, which the report cites. |

Traces: section 6.

## 6. Copied traces

Copied unchanged from `logs/eval/` into `evaluation/traces/v3_failure_analysis/`:

| File | Source | Run |
|---|---|---|
| `D03_v2_diagnosed.jsonl` | `logs/eval/20261219T235739Z_v2_real-provider/a5d6427016464170ae1cca5ffe423fc6.jsonl` | D03 v2 rep 1, OK, dependency_failure |
| `D03_v3_abstained_missing_pool_metric.jsonl` | `logs/eval/20261220T000245Z_v3_real-provider/211bd97a9f3e4937bbf10c6c4bfd6d79.jsonl` | D03 v3 rep 1, cause B |
| `D04_v2_abstained.jsonl` | `logs/eval/20261219T235739Z_v2_real-provider/8e9100c9444d454ca82f989d7e0c76a1.jsonl` | D04 v2 rep 1, ABSTAINED |
| `D04_v3_diagnosed.jsonl` | `logs/eval/20261220T000245Z_v3_real-provider/9a8cb89698784fb8bac881c5eefa4454.jsonl` | D04 v3 rep 2, OK, cites L0178 and L0191 |
| `X01_v2_abstained.jsonl` | `logs/eval/20261220T001514Z_v2_real-provider_heldout2/f5c76291a1584347a4478c0175abde20.jsonl` | X01 v2 rep 1, ABSTAINED |
| `X01_v3_diagnosed.jsonl` | `logs/eval/20261220T001757Z_v3_real-provider_heldout2/29fd33aedd614f23826e991e36681404.jsonl` | X01 v3 rep 1, OK, deployment_regression |
| `H10_v2_schema_repair_ok.jsonl` | `logs/eval/20261220T000601Z_v2_real-provider_heldout/4f03e024ae25439e8ce77dbe0264cc15.jsonl` | H10 v2 rep 1, OK after one schema repair |
| `H10_v3_validation_failed.jsonl` | `logs/eval/20261220T000909Z_v3_real-provider_heldout/ea15e6ff05cb4ae2b4e4ac5f06d1dab7.jsonl` | H10 v3 rep 1, cause A |

## 7. Limits of this analysis

- Three runs per case. One run moves a case score by 0.33.
- The cause of the schema failures (A) is inferred from correlation. The traces hold
  neither the model text nor the parse error.
- Rejected tool arguments (E) are not traced.
- The taxonomy assigns one cause per run. Some runs show more than one; for example, D09
  also skipped the change query, and D06 also never queried `db_pool_max`.
- Held-out-2 (INC-012..015) was written before any v3 code, by the same developer who
  designed v3. It is not independent of the v3 design.

## 8. Which searches fixed the deployment cases

Every successful v3 run of D04, X01, X02 and X03: the `search_logs` queries in the order the
model sent them, and where the deploy events ranked in each result. The rank is the fused
rank stored with each returned line (`data.search.rank`), out of 10 (`top_k` was 10 in every
call). Results are shown to the model in time order, not rank order. "–" means the event was
not in the top 10.

Deploy events: INC-004 L0178 `deploy_started` / L0191 `deploy_completed` (checkout-api
2.14.0); INC-012 L0472 / L0508 (checkout-api 2.15.1); INC-013 L0145 / L0159 (edge-lb 1.9.0).

| Case | Rep | Trace | `search_logs` queries → started / completed rank | Deploy event cited |
|---|---|---|---|---|
| D04 | 1 | [490e9c9f](../traces/v3_failure_analysis/D04_v3_rep1_diagnosed.jsonl) | `error timeout failed exception` → – / –; `deploy release config change restart` → 1 / 2 | no |
| D04 | 2 | [9a8cb896](../traces/v3_failure_analysis/D04_v3_diagnosed.jsonl) | `error timeout failed exception` → – / –; `deploy release config change restart` → 1 / 2 | L0178, L0191 |
| D04 | 3 | [7e6204f6](../traces/v3_failure_analysis/D04_v3_rep3_diagnosed.jsonl) | `error timeout failed exception` → – / –; `deploy release config change restart` → 1 / 2 | L0178, L0191 |
| X01 | 1 | [29fd33ae](../traces/v3_failure_analysis/X01_v3_diagnosed.jsonl) | `timeout` → – / –; `error` → – / – | no |
| X01 | 2 | [25a20ff0](../traces/v3_failure_analysis/X01_v3_rep2_diagnosed.jsonl) | `timeout` → – / –; `error` → – / –; `deploy` → 1 / 2 | L0508 |
| X01 | 3 | [a631062f](../traces/v3_failure_analysis/X01_v3_rep3_diagnosed.jsonl) | `timeout` → – / –; `error` → – / –; `deploy` → 1 / 2 | L0472, L0508 |
| X02 | 1 | [780e14f7](../traces/v3_failure_analysis/X02_v3_rep1_diagnosed.jsonl) | `500 error product page` → – / –; `500 error checkout-api` → – / – | no |
| X02 | 3 | [a517f142](../traces/v3_failure_analysis/X02_v3_rep3_diagnosed.jsonl) | `500 error product page` → – / –; `checkout-api error` → – / – | no |
| X03 | 1 | [cd50cb29](../traces/v3_failure_analysis/X03_v3_rep1_diagnosed.jsonl) | `deploy release config change restart` → 1 / 2; `missing header` → – / – | no |
| X03 | 2 | [f4b2e924](../traces/v3_failure_analysis/X03_v3_rep2_diagnosed.jsonl) | `deploy release config change restart` → 1 / 2 | no |
| X03 | 3 | [b5d8fc10](../traces/v3_failure_analysis/X03_v3_rep3_diagnosed.jsonl) | `deploy release config change restart` → 1 / 2 | no |

X02 rep 2 abstained and is not in the table.

What the table shows:
- **The rule-4 change query found the deploy every time it was sent:** 6 of 6 runs (D04
  ×3, X03 ×3), with `deploy_started` at rank 1 and `deploy_completed` at rank 2. A plain
  `deploy` query did the same in X01 reps 2 and 3.
- **Three successful runs never retrieved a deploy event** (X01 rep 1, X02 reps 1 and 3).
  They diagnosed from the post-deploy error lines that `error` or `checkout-api error`
  returned. For INC-012 those lines carry `version 2.15.1` (for example L0510). v2's first
  `query_logs` page never reached them (section 5). For these runs the fix was search
  reaching the errors, not finding the deploy.
- **Only 4 of 11 runs cite a deploy event** (D04 reps 2–3, X01 reps 2–3). D04 rep 1 names the
  commit and the 11:29:00 completion time in its root cause but cites neither deploy line.
- **X03 (INC-013, the hard case) is reported separately.** The edge-lb deploy was at ranks
  1 and 2 in all three runs, and the family was right, but no run cited it. Reps 2 and 3
  describe checkout-api 2.15.1 as the new version carrying the bug. In INC-013,
  checkout-api runs 2.15.1 throughout, and the failing lines name `edge-lb/1.9.0`
  (for example L0192). The family is scored correct; the service the root cause blames is
  wrong.
