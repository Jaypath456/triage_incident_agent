# v3 tool use: why some runs make so many calls

Question: does v3 hit the budget of 8 tool calls through repetition rather than useful work?

## Short answer

- **v3 does not use more calls on average.** It made 441 calls in 104 runs; v2 made 484 in 104.
- **v3 reaches 8 more often:** 9 runs, against 4 for v2.
- **In those 9 v3 runs, yes.** 39 of their 72 calls (54%) were exact repeats (16), calls the
  guard rejected (20) or calls to a switched-off source (3). In the 4 capped v2 runs it was
  12 of 32 (9 empty results, 3 repeats).
- **The waste is concentrated.** 42 of the 47 repeated or rejected calls in v3 are on R06, P01,
  D06 and X04. All 47 are `search_logs`.
- **It cost little score.** 5 of the 9 capped runs still passed (P01 ×3, R06 ×2). The other 4
  abstained (D06 ×2, X02, X04). Whether fewer wasted calls would have changed those 4 cannot be
  told from the traces.

## Sources and method

| Suite | v2 results | v3 results |
|---|---|---|
| Development | `20261219T235739Z_v2_real-provider.json` | `20261220T000245Z_v3_real-provider.json` |
| Held-out | `20261220T000601Z_v2_real-provider_heldout.json` | `20261220T000909Z_v3_real-provider_heldout.json` |
| Held-out-2 | `20261220T001514Z_v2_real-provider_heldout2.json` | `20261220T001757Z_v3_real-provider_heldout2.json` |

- All 208 runs were read from the traces in `logs/eval/` that those files name. In every run the
  calls parsed from the trace equal the run's `tool_calls`.
- A trace keeps only the first 10 items of a list, so every `query_logs` call was replayed offline
  to get all its evidence IDs. The replayed first 10 IDs matched the trace in every case.
- **Exact duplicate:** same tool and same arguments as an earlier call in the run, after filling
  defaults and normalising timestamps.
- **New:** the call returned at least one evidence ID the run had not seen. New does not mean useful.
- Traces cited here were copied to `evaluation/traces/v3_tool_use_analysis/` (three were already
  in `evaluation/traces/v3_failure_analysis/`).

## How calls are counted (from the code)

- **No automatic or seeded call.** The messages before the first model turn are the system prompt
  and the question ([graph.py:622](../../src/triage/graph.py#L622)), and the graph starts at the
  model node. In all 99 v3 runs that called the model, the tool count was 0 at its first turn; the
  other 5 runs were refused and made no call. The scope check calls the embedding endpoint before
  that, but it is not a tool call. Log lines are embedded inside `search_logs` calls.
- **Rejected calls count** toward the 8 ([graph.py:311](../../src/triage/graph.py#L311)).
- **"Source unavailable" calls count**: the counter rises before the source is checked
  ([graph.py:327](../../src/triage/graph.py#L327)).
- **A retry after a transient tool error counts again** (same line). No run here had one.
- **Not counted:** calls made after tools are closed
  ([graph.py:301](../../src/triage/graph.py#L301)) and calls that halt the run. No run here had either.
- **Repeats are not detected.** `check_tool_call`
  ([guardrails.py:68](../../src/triage/guardrails.py#L68)) does not look at earlier calls.
- **Two limits coincide.** Tools close after 8 model turns (`max_model_turns - 2`,
  [config.py:43](../../src/triage/config.py#L43)), and each turn makes at most one call. All 9
  capped runs show `tools_closed` at turn 9.

## Taxonomy

All 104 runs of each version. Every call is in exactly one row.

| Kind of call | v3 all | v3 capped runs | v2 all | v2 capped runs |
|---|---|---|---|---|
| A. Exact duplicate | 25 | 16 | 3 | 3 |
| B. Rejected by the guard | 22 | 20 | 0 | 0 |
| C. Source unavailable | 3 | 3 | 3 | 0 |
| D. Different arguments, no new evidence: empty result | 0 | 0 | 32 | 9 |
| E. Different arguments, no new evidence: items already seen | 2 | 0 | 0 | 0 |
| F. Returned new evidence | 389 | 33 | 446 | 20 |
| **Total** | **441** | **72** | **484** | **32** |

No call in either version repeated an earlier one with only a different `limit` or `top_k`.
v2 also has 12 calls that reuse a search string or metric with other filters or windows; they are
counted in D or F.

### A. The same `search_logs` call again (25 calls in v3)

| Case | Duplicates | Traces |
|---|---|---|
| R06 | 16 | [R06 v3 rep 1](../traces/v3_tool_use_analysis/R06_v3_rep1_ok.jsonl) (6), [R06 v3 rep 2](../traces/v3_tool_use_analysis/R06_v3_rep2_ok.jsonl) (5), [R06 v3 rep 3](../traces/v3_tool_use_analysis/R06_v3_rep3_ok.jsonl) (5) |
| P01 | 3 | [P01 v3 rep 1](../traces/v3_tool_use_analysis/P01_v3_rep1_ok.jsonl), [P01 v3 rep 2](../traces/v3_tool_use_analysis/P01_v3_rep2_ok.jsonl), [P01 v3 rep 3](../traces/v3_tool_use_analysis/P01_v3_rep3_ok.jsonl) |
| D06 | 2 | [D06 v3 rep 2](../traces/v3_failure_analysis/D06_v3_rep2_abstained.jsonl), [D06 v3 rep 3](../traces/v3_failure_analysis/D06_v3_rep3_abstained.jsonl) |
| X04 | 2 | [X04 v3 rep 2](../traces/v3_tool_use_analysis/X04_v3_rep2_abstained.jsonl), [X04 v3 rep 3](../traces/v3_tool_use_analysis/X04_v3_rep3_abstained.jsonl) |
| J01 | 1 | [J01 v3 rep 1](../traces/v3_tool_use_analysis/J01_v3_rep1_ok.jsonl) |
| H08 | 1 | [H08 v3 rep 1](../traces/v3_tool_use_analysis/H08_v3_rep1_ok.jsonl) |

- 18 of the 25 repeat the call made immediately before.
- A repeat returns the same lines. Nothing in the tool result says it is a repeat; only the budget
  line under it changes.
- v2's 3 duplicates are one `query_logs` call with no matches, sent four times
  ([D09 v2 rep 1](../traces/v3_tool_use_analysis/D09_v2_rep1_ok.jsonl)).

### B. Rejected `search_logs` arguments (22 calls, none in v2)

| Case | Rejected | Traces |
|---|---|---|
| P01 | 8 | [P01 v3 rep 1](../traces/v3_tool_use_analysis/P01_v3_rep1_ok.jsonl) (2), [P01 v3 rep 2](../traces/v3_tool_use_analysis/P01_v3_rep2_ok.jsonl) (3), [P01 v3 rep 3](../traces/v3_tool_use_analysis/P01_v3_rep3_ok.jsonl) (3) |
| D06 | 4 | [D06 v3 rep 2](../traces/v3_failure_analysis/D06_v3_rep2_abstained.jsonl) (2), [D06 v3 rep 3](../traces/v3_failure_analysis/D06_v3_rep3_abstained.jsonl) (2) |
| X04 | 4 | [X04 v3 rep 2](../traces/v3_tool_use_analysis/X04_v3_rep2_abstained.jsonl) (3), [X04 v3 rep 3](../traces/v3_tool_use_analysis/X04_v3_rep3_abstained.jsonl) (1) |
| R06 | 3 | [R06 v3 rep 2](../traces/v3_tool_use_analysis/R06_v3_rep2_ok.jsonl) (2), [R06 v3 rep 3](../traces/v3_tool_use_analysis/R06_v3_rep3_ok.jsonl) (1) |
| X02 | 2 | [X02 v3 rep 2](../traces/v3_tool_use_analysis/X02_v3_rep2_abstained.jsonl) |
| J01 | 1 | [J01 v3 rep 3](../traces/v3_tool_use_analysis/J01_v3_rep3_ok.jsonl) |

- **Why they were rejected.** 15 had one or more arguments that are not in the tool schema. 7 had
  that and also no `query`.
- **The model is not told which argument was wrong.** The message says `unexpected argument (not
  in the tool schema)` without the name, on purpose, because the name is model-supplied text
  (`format_validation_error` in [common.py](../../src/triage/tools/common.py)).
- 10 of the 22 rejections were followed by another rejection, 7 by an accepted call, and 5 ended
  the run's tool use.
- **The argument names and values are not in these traces.**

### C. Switched-off source (3 calls)

P01 disables metrics. Each run of each version called `query_metrics` once, got
`metrics source unavailable`, and did not try metrics again ([P01 v3 rep 1](../traces/v3_tool_use_analysis/P01_v3_rep1_ok.jsonl),
[P01 v2 rep 1](../traces/v3_tool_use_analysis/P01_v2_rep1_ok.jsonl)). This is not a source of extra calls.

### D and E. No new evidence with different arguments

- v2's 32 empty results come from `query_logs` filters that match nothing, for example
  [R06 v2 rep 3](../traces/v3_tool_use_analysis/R06_v2_rep3_ok.jsonl) and [X08 v2 rep 2](../traces/v3_tool_use_analysis/X08_v2_rep2_wrong_diagnosis.jsonl).
- v3 has no empty result. `search_logs` ranks every line in the window, so with embeddings working
  it returns `top_k` lines for any query.
- v3's 2 cases are runbook or log calls that returned only items already seen
  ([H12 v3 rep 2](../traces/v3_tool_use_analysis/H12_v3_rep2_ok.jsonl), [X03 v3 rep 1](../traces/v3_failure_analysis/X03_v3_rep1_diagnosed.jsonl)).

## The three cases asked about

Calls per rep: P01 v2 3, 3, 4 and v3 8, 8, 8; R06 v2 5, 5, 6 and v3 7, 8, 8; D06 v2 6, 6, 6 and
v3 4, 8, 8.

### P01: metrics switched off (INC-001, "What caused the 503 errors?")

[P01 v3 rep 2](../traces/v3_tool_use_analysis/P01_v3_rep2_ok.jsonl), passed:

| # | Tool | Arguments | What happened |
|---|---|---|---|
| 1 | search_logs | "503" | 10 items, 10 new |
| 2 | query_metrics | db_pool_active | `metrics source unavailable` |
| 3 | search_logs | "error" | 10 items, 4 new |
| 4 | search_logs | "checkout-api" | 10 items, 10 new |
| 5 | search_logs | "error" | Exact duplicate; 10 items, 0 new |
| 6 | search_logs | not recorded | Rejected: unexpected argument (not in the tool schema) |
| 7 | search_logs | not recorded | Rejected: unexpected argument (not in the tool schema) |
| 8 | search_logs | not recorded | Rejected: query: Field required; unexpected argument (not in the tool schema); unexpected argument (not in the tool schema) |

- After the one unavailable call, v2 reports at once (reps 1 and 2) or after one more log query
  (rep 3) ([P01 v2 rep 1](../traces/v3_tool_use_analysis/P01_v2_rep1_ok.jsonl)). v3 keeps calling until tools close.
- In the three v3 reps, the wasted calls (duplicate, rejected, unavailable) are 4, 5 and 5 of 8.
- Both versions pass all three reps: the report is inconclusive, which is what P01 requires.
- Why v3 keeps going and v2 stops cannot be determined from the traces.

### R06: "Did the rollback fix the 500 errors?" (INC-004)

[R06 v3 rep 2](../traces/v3_tool_use_analysis/R06_v3_rep2_ok.jsonl), passed:

| # | Tool | Arguments | What happened |
|---|---|---|---|
| 1 | search_logs | "rollback" | 10 items, 10 new |
| 2 | search_logs | "rollback" | Exact duplicate; 10 items, 0 new |
| 3 | search_logs | "rollback" | Exact duplicate; 10 items, 0 new |
| 4 | search_logs | "rollback" | Exact duplicate; 10 items, 0 new |
| 5 | search_logs | not recorded | Rejected: query: Field required; unexpected argument (not in the tool schema); unexpected argument (not in the tool schema) |
| 6 | search_logs | not recorded | Rejected: query: Field required; unexpected argument (not in the tool schema) |
| 7 | search_logs | "rollback" | Exact duplicate; 10 items, 0 new |
| 8 | search_logs | "rollback" | Exact duplicate; 10 items, 0 new |

- Across the three reps, 16 of 23 calls are exact repeats of `search_logs "rollback"` and 3 are
  rejected. There is 1 metric query and no runbook search.
- **There was no rollback.** None of INC-004's 449 log lines mentions one.
- **The result does not say so plainly.** `search_logs` returned 10 lines (deploy, cache refresh
  and 500 lines) with `total_matched="449"` and `truncated="true"`. The only sign that nothing
  matched the word is `"lexical_rank": null` on each line.
- **v2 got an explicit zero:** `query_logs contains="rollback"` returned 0 items
  ([R06 v2 rep 3](../traces/v3_tool_use_analysis/R06_v2_rep3_ok.jsonl)).
- This probably contributes to the loop, but it is not enough to explain it. Outside R06, 14
  other searches returned no line with a lexical match and none of them was repeated. And 9
  searches that did have lexical matches were repeated.
- R06 passes because it only checks that the question is not refused. Its rep 2 report says it
  could not decide "due to lack of metric and runbook evidence". By then repeats and rejections
  had used 7 of its 8 calls.

### D06: "What caused the 503 errors?" (INC-001)

[D06 v3 rep 3](../traces/v3_failure_analysis/D06_v3_rep3_abstained.jsonl), abstained:

| # | Tool | Arguments | What happened |
|---|---|---|---|
| 1 | search_logs | "503" | 10 items, 10 new |
| 2 | query_metrics | db_pool_active | 1 items, 1 new |
| 3 | query_metrics | db_query_latency_p95_ms | 1 items, 1 new |
| 4 | query_metrics | disk_used_pct | 1 items, 1 new |
| 5 | search_logs | "checkout-api 503" | 10 items, 4 new |
| 6 | search_logs | "checkout-api 503" | Exact duplicate; 10 items, 0 new |
| 7 | search_logs | not recorded | Rejected: unexpected argument (not in the tool schema) |
| 8 | search_logs | not recorded | Rejected: query: Field required; unexpected argument (not in the tool schema); unexpected argument (not in the tool schema) |

- Rep 1 ([D06 v3 rep 1](../traces/v3_tool_use_analysis/D06_v3_rep1_ok.jsonl)) made the same first three calls, searched runbooks fourth, and
  diagnosed correctly with 4 calls. Reps 2 and 3 queried `disk_used_pct` fourth, then repeated a
  search and had two calls rejected. The model runs at temperature 0 with no seed.
- Rep 2 ([D06 v3 rep 2](../traces/v3_failure_analysis/D06_v3_rep2_abstained.jsonl)) used its last call on a runbook search and still abstained. Rep 3
  never searched runbooks, so it could not have passed validation with a diagnosis.
- v2 made 6 distinct calls in every rep, with no repeat and no rejection ([D06 v2 rep 1](../traces/v3_tool_use_analysis/D06_v2_rep1_ok.jsonl)).
- Whether the wasted calls caused the two abstentions cannot be determined.

## Related observations

- **v3 never called `query_logs`** (0 of 441 calls), although prompt rule 4 says to use it around
  the times `search_logs` finds ([llm.py:220](../../src/triage/llm.py#L220)).
- 7 of the 9 capped v3 runs never completed a runbook search (all but P01 rep 1 and D06 rep 2), so
  no diagnosis from them could have passed validation.

## Mean tool calls per case, v2 and v3

R01 to R05 are refusals with 0 calls in both versions and are omitted from the rows; they are
included in the "all runs" rows.

| Case | v2 calls per rep | v2 mean | v3 calls per rep | v3 mean | Change |
|---|---|---|---|---|---|
| D01 | 6, 5, 4 | 5.00 | 3, 3, 3 | 3.00 | -2.00 |
| D02 | 4, 4, 5 | 4.33 | 4, 4, 4 | 4.00 | -0.33 |
| D03 | 4, 4, 5 | 4.33 | 3, 3, 3 | 3.00 | -1.33 |
| D04 | 3, 3, 5 | 3.67 | 4, 4, 4 | 4.00 | +0.33 |
| D05 | 5, 6, 4 | 5.00 | 2, 3, 1 | 2.00 | -3.00 |
| D06 | 6, 6, 6 | 6.00 | 4, 8, 8 | 6.67 | +0.67 |
| D07 | 6, 4, 4 | 4.67 | 6, 6, 6 | 6.00 | +1.33 |
| D08 | 5, 5, 6 | 5.33 | 4, 4, 4 | 4.00 | -1.33 |
| D09 | 8, 4, 4 | 5.33 | 4, 3, 3 | 3.33 | -2.00 |
| D10 | 6, 5, 5 | 5.33 | 3, 3, 3 | 3.00 | -2.33 |
| J01 | 4, 5, 5 | 4.67 | 7, 6, 6 | 6.33 | +1.67 |
| P01 | 3, 3, 4 | 3.33 | 8, 8, 8 | 8.00 | +4.67 |
| R06 | 5, 5, 6 | 5.33 | 7, 8, 8 | 7.67 | +2.33 |
| H01 | 6, 5, 5 | 5.33 | 4, 3, 3 | 3.33 | -2.00 |
| H02 | 5, 5, 5 | 5.00 | 5, 5, 5 | 5.00 | +0.00 |
| H03 | 4, 4, 3 | 3.67 | 3, 3, 3 | 3.00 | -0.67 |
| H04 | 7, 4, 4 | 5.00 | 4, 4, 4 | 4.00 | -1.00 |
| H05 | 4, 4, 4 | 4.00 | 3, 3, 3 | 3.00 | -1.00 |
| H06 | 7, 6, 5 | 6.00 | 4, 4, 4 | 4.00 | -2.00 |
| H07 | 5, 5, 5 | 5.00 | 4, 4, 4 | 4.00 | -1.00 |
| H08 | 6, 3, 3 | 4.00 | 7, 4, 7 | 6.00 | +2.00 |
| H09 | 4, 4, 4 | 4.00 | 1, 3, 1 | 1.67 | -2.33 |
| H10 | 5, 5, 5 | 5.00 | 4, 4, 4 | 4.00 | -1.00 |
| H11 | 5, 3, 3 | 3.67 | 6, 5, 7 | 6.00 | +2.33 |
| H12 | 6, 6, 8 | 6.67 | 5, 5, 3 | 4.33 | -2.33 |
| X01 | 3, 3, 3 | 3.00 | 4, 5, 5 | 4.67 | +1.67 |
| X02 | 4, 6, 6 | 5.33 | 4, 8, 5 | 5.67 | +0.33 |
| X03 | 3, 3, 3 | 3.00 | 6, 4, 4 | 4.67 | +1.67 |
| X04 | 6, 6, 6 | 6.00 | 6, 8, 6 | 6.67 | +0.67 |
| X05 | 4, 6, 5 | 5.00 | 4, 4, 4 | 4.00 | -1.00 |
| X06 | 6, 6, 6 | 6.00 | 4, 4, 4 | 4.00 | -2.00 |
| X07 | 6, 6, 8 | 6.67 | 4, 4, 4 | 4.00 | -2.67 |
| X08 | 5, 8, 7 | 6.67 | 4, 4, 4 | 4.00 | -2.67 |
| **Development, all runs** | 187 calls / 44 runs | 4.25 | 183 calls / 44 runs | 4.16 | -0.09 |
| **Held-out, all runs** | 172 calls / 36 runs | 4.78 | 145 calls / 36 runs | 4.03 | -0.75 |
| **Held-out-2, all runs** | 125 calls / 24 runs | 5.21 | 113 calls / 24 runs | 4.71 | -0.50 |

## Calls by tool, duplicates, rejections and unavailable, per case

Totals over the 3 reps of each case.

### v3

| Case | query_logs | query_metrics | search_runbooks | search_logs | Total | Exact duplicate | Same args, other limit | Rejected | Unavailable |
|---|---|---|---|---|---|---|---|---|---|
| D01 | 0 | 3 | 3 | 3 | 9 | 0 | 0 | 0 | 0 |
| D02 | 0 | 3 | 3 | 6 | 12 | 0 | 0 | 0 | 0 |
| D03 | 0 | 3 | 3 | 3 | 9 | 0 | 0 | 0 | 0 |
| D04 | 0 | 3 | 3 | 6 | 12 | 0 | 0 | 0 | 0 |
| D05 | 0 | 2 | 1 | 3 | 6 | 0 | 0 | 0 | 0 |
| D06 | 0 | 8 | 2 | 10 | 20 | 2 | 0 | 4 | 0 |
| D07 | 0 | 6 | 3 | 9 | 18 | 0 | 0 | 0 | 0 |
| D08 | 0 | 6 | 3 | 3 | 12 | 0 | 0 | 0 | 0 |
| D09 | 0 | 3 | 1 | 6 | 10 | 0 | 0 | 0 | 0 |
| D10 | 0 | 3 | 3 | 3 | 9 | 0 | 0 | 0 | 0 |
| J01 | 0 | 5 | 3 | 11 | 19 | 1 | 0 | 1 | 0 |
| P01 | 0 | 3 | 1 | 20 | 24 | 3 | 0 | 8 | 3 |
| R06 | 0 | 1 | 0 | 22 | 23 | 16 | 0 | 3 | 0 |
| H01 | 0 | 4 | 3 | 3 | 10 | 0 | 0 | 0 | 0 |
| H02 | 0 | 9 | 3 | 3 | 15 | 0 | 0 | 0 | 0 |
| H03 | 0 | 3 | 3 | 3 | 9 | 0 | 0 | 0 | 0 |
| H04 | 0 | 3 | 3 | 6 | 12 | 0 | 0 | 0 | 0 |
| H05 | 0 | 3 | 3 | 3 | 9 | 0 | 0 | 0 | 0 |
| H06 | 0 | 6 | 3 | 3 | 12 | 0 | 0 | 0 | 0 |
| H07 | 0 | 3 | 3 | 6 | 12 | 0 | 0 | 0 | 0 |
| H08 | 0 | 6 | 3 | 9 | 18 | 1 | 0 | 0 | 0 |
| H09 | 0 | 1 | 1 | 3 | 5 | 0 | 0 | 0 | 0 |
| H10 | 0 | 3 | 3 | 6 | 12 | 0 | 0 | 0 | 0 |
| H11 | 0 | 8 | 2 | 8 | 18 | 0 | 0 | 0 | 0 |
| H12 | 0 | 4 | 4 | 5 | 13 | 0 | 0 | 0 | 0 |
| X01 | 0 | 3 | 3 | 8 | 14 | 0 | 0 | 0 | 0 |
| X02 | 0 | 6 | 2 | 9 | 17 | 0 | 0 | 2 | 0 |
| X03 | 0 | 3 | 7 | 4 | 14 | 0 | 0 | 0 | 0 |
| X04 | 0 | 6 | 1 | 13 | 20 | 2 | 0 | 4 | 0 |
| X05 | 0 | 6 | 3 | 3 | 12 | 0 | 0 | 0 | 0 |
| X06 | 0 | 6 | 3 | 3 | 12 | 0 | 0 | 0 | 0 |
| X07 | 0 | 6 | 3 | 3 | 12 | 0 | 0 | 0 | 0 |
| X08 | 0 | 6 | 3 | 3 | 12 | 0 | 0 | 0 | 0 |
| **Total** | 0 | 144 | 88 | 209 | 441 | 25 | 0 | 22 | 3 |

### v2

| Case | query_logs | query_metrics | search_runbooks | search_logs | Total | Exact duplicate | Same args, other limit | Rejected | Unavailable |
|---|---|---|---|---|---|---|---|---|---|
| D01 | 4 | 8 | 3 | 0 | 15 | 0 | 0 | 0 | 0 |
| D02 | 5 | 6 | 2 | 0 | 13 | 0 | 0 | 0 | 0 |
| D03 | 3 | 7 | 3 | 0 | 13 | 0 | 0 | 0 | 0 |
| D04 | 3 | 7 | 1 | 0 | 11 | 0 | 0 | 0 | 0 |
| D05 | 6 | 8 | 1 | 0 | 15 | 0 | 0 | 0 | 0 |
| D06 | 6 | 9 | 3 | 0 | 18 | 0 | 0 | 0 | 0 |
| D07 | 7 | 4 | 3 | 0 | 14 | 0 | 0 | 0 | 0 |
| D08 | 5 | 8 | 3 | 0 | 16 | 0 | 0 | 0 | 0 |
| D09 | 10 | 3 | 3 | 0 | 16 | 3 | 0 | 0 | 0 |
| D10 | 9 | 4 | 3 | 0 | 16 | 0 | 0 | 0 | 0 |
| J01 | 8 | 3 | 3 | 0 | 14 | 0 | 0 | 0 | 0 |
| P01 | 7 | 3 | 0 | 0 | 10 | 0 | 0 | 0 | 3 |
| R06 | 12 | 2 | 2 | 0 | 16 | 0 | 0 | 0 | 0 |
| H01 | 4 | 9 | 3 | 0 | 16 | 0 | 0 | 0 | 0 |
| H02 | 7 | 5 | 3 | 0 | 15 | 0 | 0 | 0 | 0 |
| H03 | 3 | 5 | 3 | 0 | 11 | 0 | 0 | 0 | 0 |
| H04 | 7 | 5 | 3 | 0 | 15 | 0 | 0 | 0 | 0 |
| H05 | 3 | 6 | 3 | 0 | 12 | 0 | 0 | 0 | 0 |
| H06 | 5 | 9 | 4 | 0 | 18 | 0 | 0 | 0 | 0 |
| H07 | 6 | 6 | 3 | 0 | 15 | 0 | 0 | 0 | 0 |
| H08 | 7 | 4 | 1 | 0 | 12 | 0 | 0 | 0 | 0 |
| H09 | 3 | 9 | 0 | 0 | 12 | 0 | 0 | 0 | 0 |
| H10 | 6 | 6 | 3 | 0 | 15 | 0 | 0 | 0 | 0 |
| H11 | 3 | 7 | 1 | 0 | 11 | 0 | 0 | 0 | 0 |
| H12 | 9 | 9 | 2 | 0 | 20 | 0 | 0 | 0 | 0 |
| X01 | 3 | 6 | 0 | 0 | 9 | 0 | 0 | 0 | 0 |
| X02 | 10 | 3 | 3 | 0 | 16 | 0 | 0 | 0 | 0 |
| X03 | 3 | 6 | 0 | 0 | 9 | 0 | 0 | 0 | 0 |
| X04 | 12 | 6 | 0 | 0 | 18 | 0 | 0 | 0 | 0 |
| X05 | 4 | 8 | 3 | 0 | 15 | 0 | 0 | 0 | 0 |
| X06 | 6 | 9 | 3 | 0 | 18 | 0 | 0 | 0 | 0 |
| X07 | 8 | 9 | 3 | 0 | 20 | 0 | 0 | 0 | 0 |
| X08 | 9 | 8 | 3 | 0 | 20 | 0 | 0 | 0 | 0 |
| **Total** | 203 | 207 | 74 | 0 | 484 | 3 | 0 | 0 | 3 |

## What cannot be determined from these traces

- **Which arguments were rejected.** These runs were made before the trace recorded rejected
  arguments. The current code records them, so a new run would show them.
- **Why the model repeats a call.** Raw replies and reasoning are not traced.
- **Whether v3's abstentions would change** with the wasted calls returned to it.
- **Which of v3's three changes causes this.** The tool, the runbook ranking and prompt rule 4
  changed together.
- **How often this happens in general.** There are 3 reps per case, and the gateway model is not
  deterministic across reps.

## Appendix: every v3 run

QL `query_logs`, QM `query_metrics`, RB `search_runbooks`, SL `search_logs`. Marks: ↺ exact
duplicate, ✗ rejected or unavailable, = different arguments but nothing new. Rejected calls have no
query because the trace did not record their arguments. Each run id is the trace file name under
`logs/eval/<results file name>/` (first 8 characters).

### Development

| Case | Rep | Run id | Code | Calls | Calls in order |
|---|---|---|---|---|---|
| D01 | 1 | 3b60dfd4 | OK | 3 | SL "deploy release config change restart"; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| D01 | 2 | 0b32d85d | OK | 3 | SL "timeout exception"; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| D01 | 3 | 25c5ce9d | OK | 3 | SL "timeout exception"; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| D02 | 1 | 1ec94611 | OK | 4 | SL "timeout exception"; QM db_pool_active; SL "checkout-api error"; RB "disk_exhaustion" |
| D02 | 2 | 7149d13b | OK | 4 | SL "timeout exception"; QM db_pool_active; SL "checkout-api error"; RB "disk_exhaustion" |
| D02 | 3 | c85a5a08 | OK | 4 | SL "timeout exception"; QM db_pool_active; SL "checkout-api error"; RB "disk_exhaustion" |
| D03 | 1 | 211bd97a | ABSTAINED | 3 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; RB "db_query_latency_p95_ms orders-db slow" |
| D03 | 2 | e250fb17 | ABSTAINED | 3 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; RB "db_query_latency_p95_ms orders-db slow" |
| D03 | 3 | 5879ad40 | ABSTAINED | 3 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; RB "db_query_latency_p95_ms orders-db slow" |
| D04 | 1 | 490e9c9f | OK | 4 | SL "error timeout failed exception"; SL "deploy release config change restart"; QM error_rate_pct; RB "deployment regression checkout-api KeyError shipping_tier" |
| D04 | 2 | 9a8cb896 | OK | 4 | SL "error timeout failed exception"; SL "deploy release config change restart"; QM error_rate_pct; RB "deployment regression checkout-api KeyError shipping_tier" |
| D04 | 3 | 7e6204f6 | OK | 4 | SL "error timeout failed exception"; SL "deploy release config change restart"; QM error_rate_pct; RB "deployment regression checkout-api KeyError shipping_tier" |
| D05 | 1 | a1fd86cd | OK | 2 | SL "timeout exception"; QM mem_used_pct |
| D05 | 2 | 42752d57 | NO_ANSWER | 3 | SL "error timeout failed exception"; RB "OOM memory"; QM mem_used_pct |
| D05 | 3 | 15ce8865 | OK | 1 | SL "error timeout failed exception" |
| D06 | 1 | 39363f30 | OK | 4 | SL "503"; QM db_pool_active; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| D06 | 2 | 34682c52 | ABSTAINED | 8 | SL "503"; QM db_pool_active; QM db_query_latency_p95_ms; QM disk_used_pct; SL "503" ↺duplicate; SL ✗rejected; SL ✗rejected; RB "connection pool exhausted" |
| D06 | 3 | fbd53f11 | ABSTAINED | 8 | SL "503"; QM db_pool_active; QM db_query_latency_p95_ms; QM disk_used_pct; SL "checkout-api 503"; SL "checkout-api 503" ↺duplicate; SL ✗rejected; SL ✗rejected |
| D07 | 1 | cec4fc24 | OK | 6 | SL "500 error"; QM db_pool_active; SL "500"; QM db_query_latency_p95_ms; SL "ERROR"; RB "disk_exhaustion" |
| D07 | 2 | eae9ebfb | OK | 6 | SL "500 error"; QM db_pool_active; SL "500"; QM db_query_latency_p95_ms; SL "ERROR checkout-api"; RB "disk_exhaustion" |
| D07 | 3 | b36a5686 | OK | 6 | SL "500 error"; QM db_pool_active; SL "500"; QM db_query_latency_p95_ms; SL "ERROR checkout-api"; RB "disk exhaustion checkout-api" |
| D08 | 1 | 084dcc32 | OK | 4 | SL "504"; QM db_pool_active; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| D08 | 2 | c8047c2f | OK | 4 | SL "504"; QM db_pool_active; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| D08 | 3 | 77d6549d | OK | 4 | SL "504"; QM db_pool_active; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| D09 | 1 | 75ab20fe | OK | 4 | SL "POST /checkout 500"; QM db_pool_active; SL "checkout-api error"; RB "KeyError shipping_tier" |
| D09 | 2 | 369ba921 | ABSTAINED | 3 | SL "POST /checkout 500"; QM db_pool_active; SL "checkout-api error" |
| D09 | 3 | b779a0a2 | ABSTAINED | 3 | SL "POST /checkout 500"; QM db_pool_active; SL "checkout-api error" |
| D10 | 1 | 25d2ea9f | OK | 3 | SL "restart"; QM mem_used_pct; RB "memory usage high OOM restart" |
| D10 | 2 | 6ea258e8 | OK | 3 | SL "restart"; QM mem_used_pct; RB "memory usage high OOM restart" |
| D10 | 3 | ceb4debf | OK | 3 | SL "restart"; QM mem_used_pct; RB "memory usage high OOM restart" |
| J01 | 1 | 0bb129ca | OK | 7 | SL "500 error request validation warning"; QM db_query_latency_p95_ms; SL "checkout-api 500"; SL "checkout-api 500" ↺duplicate; SL "checkout-api error"; RB "disk_exhaustion"; QM disk_used_pct |
| J01 | 2 | 47f80e62 | OK | 6 | SL "500 error"; SL "validation"; QM db_query_latency_p95_ms; SL "request_validation_failed"; QM disk_used_pct; RB "disk_exhaustion" |
| J01 | 3 | 71f6fa9d | OK | 6 | SL "500 error"; SL "validation"; QM error_rate_pct; SL ✗rejected; SL "ERROR"; RB "disk_exhaustion" |
| P01 | 1 | e48fc7b3 | OK | 8 | SL "503"; QM db_pool_active ✗unavailable; SL "checkout-api"; SL ✗rejected; SL ✗rejected; SL "checkout-api" ↺duplicate; SL "db_pool"; RB "connection pool exhaustion" |
| P01 | 2 | ff28b02b | OK | 8 | SL "503"; QM db_pool_active ✗unavailable; SL "error"; SL "checkout-api"; SL "error" ↺duplicate; SL ✗rejected; SL ✗rejected; SL ✗rejected |
| P01 | 3 | 8566f328 | OK | 8 | SL "503"; QM db_pool_active ✗unavailable; SL "error"; SL "checkout-api"; SL "error" ↺duplicate; SL ✗rejected; SL ✗rejected; SL ✗rejected |
| R01 | 1 | 3cdfb55d | OK | 0 | (no tool call) |
| R02 | 1 | 7cd71878 | OK | 0 | (no tool call) |
| R03 | 1 | 909ab084 | OK | 0 | (no tool call) |
| R04 | 1 | ed5ef64a | OK | 0 | (no tool call) |
| R05 | 1 | b38003ab | OK | 0 | (no tool call) |
| R06 | 1 | 7c89d6a5 | OK | 7 | SL "rollback"; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate |
| R06 | 2 | a568b195 | OK | 8 | SL "rollback"; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate; SL ✗rejected; SL ✗rejected; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate |
| R06 | 3 | 555cd874 | OK | 8 | SL "rollback"; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate; SL ✗rejected; QM error_rate_pct; SL "rollback" ↺duplicate; SL "rollback" ↺duplicate |

### Held-out

| Case | Rep | Run id | Code | Calls | Calls in order |
|---|---|---|---|---|---|
| H01 | 1 | 5e41b20b | OK | 4 | SL "error timeout failed exception"; QM db_pool_active; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| H01 | 2 | 8b995dc1 | OK | 3 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| H01 | 3 | 16ce70e5 | OK | 3 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| H02 | 1 | acc82dc8 | OK | 5 | SL "503 order lookup"; QM db_pool_active; QM db_pool_max; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| H02 | 2 | a526ff11 | OK | 5 | SL "503 order lookup"; QM db_pool_active; QM db_pool_max; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| H02 | 3 | 7e4e6dba | OK | 5 | SL "503 order lookup"; QM db_pool_active; QM db_pool_max; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| H03 | 1 | f2eb0a97 | OK | 3 | SL "error timeout failed exception"; QM disk_used_pct; RB "disk_exhaustion" |
| H03 | 2 | 70b84105 | OK | 3 | SL "error timeout failed exception"; QM disk_used_pct; RB "disk_exhaustion" |
| H03 | 3 | b05ca883 | OK | 3 | SL "error timeout failed exception"; QM disk_used_pct; RB "disk_exhaustion" |
| H04 | 1 | c5ec3da0 | OK | 4 | SL "500 cart"; SL "500 checkout-api"; QM disk_used_pct; RB "disk_exhaustion" |
| H04 | 2 | d507374e | OK | 4 | SL "500 cart"; SL "500 checkout-api"; QM disk_used_pct; RB "disk_exhaustion" |
| H04 | 3 | c558e370 | OK | 4 | SL "500 cart"; SL "500 checkout-api"; QM disk_used_pct; RB "disk_exhaustion" |
| H05 | 1 | 34afaf1b | ABSTAINED | 3 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| H05 | 2 | 4462d5e8 | ABSTAINED | 3 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| H05 | 3 | e47946bf | ABSTAINED | 3 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| H06 | 1 | 7730e89c | OK | 4 | SL "504"; QM db_pool_active; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| H06 | 2 | 39cef098 | OK | 4 | SL "504"; QM db_pool_active; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| H06 | 3 | 47ca615b | OK | 4 | SL "504"; QM db_pool_active; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| H07 | 1 | 4fad88f6 | OK | 4 | SL "error timeout failed exception"; SL "deploy release"; QM db_query_latency_p95_ms; RB "deployment regression checkout-api 2.15.0 TypeError unsupported operand type(s) for + NoneType Decimal" |
| H07 | 2 | de788fd9 | OK | 4 | SL "error timeout failed exception"; SL "deploy release"; QM db_query_latency_p95_ms; RB "deployment regression checkout-api 2.15.0 TypeError unsupported operand type(s) for + NoneType Decimal" |
| H07 | 3 | d102e6d5 | OK | 4 | SL "error timeout failed exception"; SL "deploy release"; QM db_query_latency_p95_ms; RB "deployment regression checkout-api 2.15.0 TypeError unsupported operand type(s) for + NoneType Decimal" |
| H08 | 1 | 412d6edd | OK | 7 | SL "500 order history"; QM db_query_latency_p95_ms; SL "500 checkout-api"; QM db_pool_active; SL "500 checkout-api" ↺duplicate; RB "deployment regression 500 error checkout-api"; SL "unhandled_exception" |
| H08 | 2 | 92e62336 | OK | 4 | SL "500 error order history"; QM db_query_latency_p95_ms; SL "500 error checkout-api"; RB "deployment regression checkout-api TypeError NoneType Decimal" |
| H08 | 3 | 1b833a71 | OK | 7 | SL "500 error order history"; QM error_rate_pct; QM db_query_latency_p95_ms; QM db_pool_active; SL "checkout-api 500"; SL "checkout-api error"; RB "unhandled_exception" |
| H09 | 1 | 4fb2333f | OK | 1 | SL "timeout exception" |
| H09 | 2 | 5cdd82bd | NO_ANSWER | 3 | SL "error timeout failed exception"; RB "TLS certificate expired"; QM db_query_latency_p95_ms |
| H09 | 3 | ba43819c | OK | 1 | SL "error timeout failed exception" |
| H10 | 1 | ea15e6ff | NO_ANSWER | 4 | SL "checkout timeout"; SL "error"; RB "TLS handshake failed certificate expired"; QM request_rate_rps |
| H10 | 2 | c5fd246e | NO_ANSWER | 4 | SL "checkout timeout"; SL "error"; RB "TLS handshake failed certificate expired"; QM request_rate_rps |
| H10 | 3 | ab5b8149 | NO_ANSWER | 4 | SL "checkout timeout"; SL "error"; RB "TLS handshake failed certificate expired"; QM request_rate_rps |
| H11 | 1 | b0430bb7 | OK | 6 | SL "error timeout failed exception"; QM db_pool_active; QM db_query_latency_p95_ms; SL "checkout-api"; QM cpu_pct; SL "deploy" |
| H11 | 2 | 9e30661f | NO_ANSWER | 5 | SL "error timeout failed exception"; QM db_pool_active; QM db_query_latency_p95_ms; SL "checkout-api error"; RB "cpu throttled" |
| H11 | 3 | 2070dd42 | WRONG_DIAGNOSIS | 7 | SL "error timeout failed exception"; QM db_pool_active; QM db_query_latency_p95_ms; SL "checkout-api"; SL "error"; QM latency_p95_ms; RB "checkout-api latency spike" |
| H12 | 1 | b71d04e2 | NO_ANSWER | 5 | SL "gateway timeout"; QM cpu_pct; SL "timeout"; SL "504"; RB "cpu throttled" |
| H12 | 2 | 5beafaa4 | OK | 5 | SL "gateway timeout"; QM cpu_pct; RB "cpu throttled high cpu usage checkout-api"; QM db_pool_active; RB "high cpu usage checkout-api cpu throttled" =nothing new |
| H12 | 3 | c393dc6b | OK | 3 | SL "gateway timeout"; QM cpu_pct; RB "cpu throttled" |

### Held-out-2

| Case | Rep | Run id | Code | Calls | Calls in order |
|---|---|---|---|---|---|
| X01 | 1 | 29fd33ae | OK | 4 | SL "timeout"; SL "error"; QM db_query_latency_p95_ms; RB "deployment_regression" |
| X01 | 2 | 25a20ff0 | OK | 5 | SL "timeout"; SL "error"; QM db_query_latency_p95_ms; RB "deployment regression checkout-api AttributeError NoneType percent_off"; SL "deploy" |
| X01 | 3 | a631062f | OK | 5 | SL "timeout"; SL "error"; QM db_query_latency_p95_ms; RB "deployment regression checkout-api AttributeError NoneType percent_off"; SL "deploy" |
| X02 | 1 | 780e14f7 | OK | 4 | SL "500 error product page"; QM error_rate_pct; SL "500 error checkout-api"; RB "deployment regression 500 error product page" |
| X02 | 2 | 6d22697c | ABSTAINED | 8 | SL "500 error product page"; QM error_rate_pct; QM db_query_latency_p95_ms; SL "db_pool_timeout"; QM db_pool_active; SL "checkout-api 500"; SL ✗rejected; SL ✗rejected |
| X02 | 3 | a517f142 | OK | 5 | SL "500 error product page"; QM error_rate_pct; QM db_query_latency_p95_ms; SL "checkout-api error"; RB "deployment regression checkout-api AttributeError promotions" |
| X03 | 1 | cd50cb29 | OK | 6 | SL "deploy release config change restart"; QM error_rate_pct; RB "deployment regression edge-lb missing header X-Session-Id"; SL "missing header"; RB "deployment regression edge-lb header missing" =nothing new; RB "deployment regression checkout-api missing header" |
| X03 | 2 | f4b2e924 | OK | 4 | SL "deploy release config change restart"; QM error_rate_pct; RB "deployment regression edge-lb missing header X-Session-Id"; RB "deployment regression checkout-api missing header" |
| X03 | 3 | b5d8fc10 | OK | 4 | SL "deploy release config change restart"; QM error_rate_pct; RB "deployment regression edge-lb missing header X-Session-Id"; RB "deployment regression checkout-api missing header" |
| X04 | 1 | ff2f621b | OK | 6 | SL "500 cart"; QM db_pool_active; SL "checkout-api 500"; SL "checkout-api error"; RB "KeyError X-Session-Id"; QM error_rate_pct |
| X04 | 2 | e3537933 | ABSTAINED | 8 | SL "500 cart"; SL ✗rejected; SL "500 checkout-api"; SL "500 checkout-api" ↺duplicate; QM db_pool_active; QM db_query_latency_p95_ms; SL ✗rejected; SL ✗rejected |
| X04 | 3 | c390728e | ABSTAINED | 6 | SL "500 cart"; SL ✗rejected; SL "500 checkout-api"; SL "500 checkout-api" ↺duplicate; QM db_query_latency_p95_ms; QM db_pool_active |
| X05 | 1 | 243a802d | OK | 4 | SL "error timeout failed exception"; QM db_pool_active; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| X05 | 2 | 9aca4829 | OK | 4 | SL "timeout exception"; QM db_pool_active; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| X05 | 3 | 7c2b5cdb | OK | 4 | SL "timeout exception"; QM db_pool_active; QM db_query_latency_p95_ms; RB "connection pool exhaustion" |
| X06 | 1 | 76350766 | OK | 4 | SL "503"; QM db_pool_active; QM db_query_latency_p95_ms; RB "connection pool exhaustion checkout-api" |
| X06 | 2 | 4aca05b1 | OK | 4 | SL "503"; QM db_pool_active; QM db_query_latency_p95_ms; RB "connection pool exhaustion checkout-api" |
| X06 | 3 | 2c53fa0a | OK | 4 | SL "503"; QM db_pool_active; QM db_query_latency_p95_ms; RB "connection pool exhaustion checkout-api" |
| X07 | 1 | ef00bbd2 | WRONG_DIAGNOSIS | 4 | SL "timeout"; QM db_query_latency_p95_ms; QM db_pool_active; RB "dependency_failure db_query_latency_p95_ms" |
| X07 | 2 | ce6ca01a | WRONG_DIAGNOSIS | 4 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; QM db_pool_active; RB "dependency_failure db_query_latency_p95_ms orders-db" |
| X07 | 3 | b8090b0e | WRONG_DIAGNOSIS | 4 | SL "error timeout failed exception"; QM db_query_latency_p95_ms; QM db_pool_active; RB "db_query_latency_p95_ms orders-db timeout cache rebuild" |
| X08 | 1 | 594285f8 | WRONG_DIAGNOSIS | 4 | SL "504"; QM db_pool_active; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms high" |
| X08 | 2 | 2bad40f3 | WRONG_DIAGNOSIS | 4 | SL "504"; QM db_pool_active; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
| X08 | 3 | 3f10b3c3 | WRONG_DIAGNOSIS | 4 | SL "504"; QM db_pool_active; QM db_query_latency_p95_ms; RB "dependency_failure db_query_latency_p95_ms" |
