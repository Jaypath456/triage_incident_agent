# Retrieval upgrade (agent v3): results

The first v3 (stage 1 below) adds three things to v2, with the same budget (10 model turns, 8 tool calls, schedule
enforced in code):
- a `search_logs` tool: hybrid lexical and embedding search over one incident's log lines;
- hybrid ranking in `search_runbooks`;
- prompt rule 4: start with `search_logs`.

Design: `docs/rag_plan.md`. Targets, fixed before any live v3 run:
`docs/failure_budget.md`, "Addendum: agent v3 targets". Causes of the regressions:
`evaluation/results/v3_failure_analysis.md`.

**The default v3 is the stage 3 build, labelled `v32` in its result files.** Its results are in
section 8; sections 1 to 7 are about stage 1, the first v3, whose files are labelled `v3`.

### v3 development stages

| Stage | Id in the result files | Tag | Result files (`evaluation/results/`) | Correct (dev / held-out / held-out-2) |
|---|---|---|---|---|
| 1 | `v3` | `rag-v3-evaluated` | `20261220T000245Z_v3_real-provider.json`, `20261220T000909Z_v3_real-provider_heldout.json`, `20261220T001757Z_v3_real-provider_heldout2.json` | 22/30, 26/36, 15/24 |
| 2 | `v31` | `rag-v31-checked` | `20261220T025442Z_v31_real-provider.json` (development only) | 22/30 |
| 3 | `v32` | `rag-v32` | `20261220T031933Z_v32_real-provider.json`, `20261220T033614Z_v32_real-provider_heldout.json`, `20261220T034238Z_v32_real-provider_heldout2.json` | 26/30, 28/36, 15/24 |
| 4 | `v33` | none (code in commit `2737e01`, runs and check script in `5fb97fb`) | `20261220T232926Z_v33_real-provider.json`, `20261220T233528Z_v33_real-provider_heldout.json`, `20261220T233905Z_v33_real-provider_heldout2.json` | 29/30, 32/36, 13/24 |


Stage 1 is the first v3 (`search_logs`, hybrid runbook ranking, prompt rule 4). Stage 2 adds named
argument refusals and the runbook-search line. **Stage 3 is the final v3:** stage 2 plus the
`service` filter on `search_logs` and the report-family rule. Stage 4 adds an automatic fetch of a
missing rule-out metric before the repair turn; it was tested, not adopted, and its code was
removed. **Result files named `v3`, `v31`, `v32` and `v33` predate the consolidation. The final v3
equals the file labelled `v32`.** Only `v1`, `v2` and `v3` can be run now; `compare.py`,
`gate.py` and the harness summary still read the version string stored in the old files.


Read every comparison below with two caveats:
- **Three changes at once.** v2 and v3 differ in the tool, the runbook ranking and the prompt
  together. No difference here can be pinned on one of them. The ablation in `rag_plan.md`
  section 7 was not run.
- **Held-out-2 is not independent of v3.** INC-012 to INC-015, their labels and their questions
  were written on Dec. 19, 2026, before any v3 code, by the same developer who designed v3.

All files are in `evaluation/results/`. Model `openai/gpt-oss-20b`, real provider, 3 reps.

| Short name | File |
|---|---|
| dev v2 | `20261219T235739Z_v2_real-provider.json` |
| dev v3 | `20261220T000245Z_v3_real-provider.json` |
| held-out v2 | `20261220T000601Z_v2_real-provider_heldout.json` |
| held-out v3 | `20261220T000909Z_v3_real-provider_heldout.json` |
| held-out-2 v2 | `20261220T001514Z_v2_real-provider_heldout2.json` |
| held-out-2 v3 | `20261220T001757Z_v3_real-provider_heldout2.json` |
| dev comparison | `comparison_v2_20261219T235739Z_vs_v3_20261220T000245Z.json` |
| held-out comparison | `comparison_v2_20261220T000601Z_vs_v3_20261220T000909Z_heldout.json` |
| held-out-2 comparison | `comparison_v2_20261220T001514Z_vs_v3_20261220T001757Z_heldout2.json` |
| runbooks, lexical | `retrieval_lexical_20261219T233609Z.json` |
| runbooks, embedding | `retrieval_embedding_gateway_20261219T233611Z.json` |
| runbooks, hybrid | `retrieval_hybrid_gateway_20261219T233613Z.json` |
| logs | `retrieval_logs_gateway_20261219T235630Z.json` |

The v2 runs were made for this comparison, with the eleven runbooks in place. The Dec. 2 v2
baseline was measured on four runbooks and is not used here.

`retrieval_logs_gateway_20261219T233551Z.json` was replaced by the rerun
`retrieval_logs_gateway_20261219T235630Z.json`, because the rule-4 error query changed in
between. The old file stays in the repository; it is not quoted.

## 1. Retrieval (offline)

### Runbooks (11 runbooks; gold is the family's runbook)

| Method | Symptom queries (n = 12): P@1 / R@2 / MRR | The agent's queries (n = 26): P@1 / R@2 / MRR | Source |
|---|---|---|---|
| Lexical | 25% / 50% / 0.51 | 88% / 100% / 0.94 | runbooks, lexical |
| Embedding | 42% / 50% / 0.56 | 88% / 88% / 0.92 | runbooks, embedding |
| Hybrid (used by v3) | 42% / 58% / 0.61 | 88% / 88% / 0.92 | runbooks, hybrid |

- **Gain:** on symptom wording, hybrid beats lexical: P@1 25% → 42%, R@2 50% → 58%, MRR
  0.51 → 0.61.
- **Miss:** on the agent's own queries, hybrid is worse than lexical: R@2 100% → 88%, MRR
  0.94 → 0.92. These are the queries v3 actually sends.
- **Miss:** INC-004 symptom queries have P@1 0% under every method. Hybrid R@2 there is 33%,
  against 67% for lexical (`per_incident`, runbooks hybrid and lexical files).
- The plan's 4-runbook figures (P@1 33%, R@2 67%, MRR 0.58, from
  `retrieval_20261202T161855Z.json`) are not comparable: that index had no look-alike runbooks.

### Logs (development incidents INC-001 to INC-005, hand-labelled key events, top 10)

Source: logs (`retrieval_logs_gateway_20261219T235630Z.json`), `logs.per_kind` and
`logs.per_incident`. The baseline ("first page") is the first `query_logs` page, the first 20
events in time order, which is what v1 and v2 start with. Recall is scored per query.

| Query set | n | First page | Lexical | Embedding | Hybrid |
|---|---|---|---|---|---|
| All | 30 | 0.0% / 0.01 | 13.9% / 0.37 | 21.1% / 0.38 | **23.3% / 0.43** |
| Generic question | 5 | 0.0% / 0.01 | 0.0% / 0.00 | 38.3% / 0.65 | 38.3% / 0.65 |
| Symptom question | 5 | 0.0% / 0.01 | 11.7% / 0.40 | 13.3% / 0.21 | 13.3% / 0.22 |
| Plain queries ("recent deploy", …) | 10 | 0.0% / 0.01 | 6.7% / 0.10 | 15.8% / 0.28 | 15.8% / 0.28 |
| Rule-4 queries | 10 | 0.0% / 0.01 | **29.2% / 0.80** | 21.7% / 0.44 | 28.3% / 0.57 |

Each cell is recall@10 of key events / MRR of the first key event.

| Incident | First page | Lexical | Embedding | Hybrid |
|---|---|---|---|---|
| INC-001 | 0.0% | 5.6% | 5.6% | 5.6% |
| INC-002 | 0.0% | 11.1% | 11.1% | 16.7% |
| INC-003 | 0.0% | 8.3% | 16.7% | 16.7% |
| INC-004 | 0.0% | 27.8% | 27.8% | 33.3% |
| INC-005 | 0.0% | 16.7% | 44.4% | 44.4% |

Each cell is recall@10, all query kinds.

- **Gain:** the first page finds no key event in any incident. Every search method finds some,
  and hybrid has the best overall recall and MRR.
- **Miss:** hybrid still finds under a quarter of the key events in one top-10 (23.3%).
  INC-001 is at 5.6% under every method.
- **Miss:** on the rule-4 queries that v3 is told to send, hybrid adds nothing over lexical
  (recall 28.3% against 29.2%, MRR 0.57 against 0.80).
- The rule-4 hybrid recall (28.3%) is in the 20–30% range expected after the error-query
  change. It is scored per query. The rule-4 table in `rag_plan.md` section 3 scores the union
  of both queries, so the two are not directly comparable.

## 2. Agent: v2 against v3 (live)

Correct diagnosis is `OK` runs over diagnosis runs (`summary.diagnosis_success` in each result
file). The paired difference is per case, with a 95% bootstrap interval that resamples cases
(the comparison files). The gate uses its rules from `evaluation/gate.py`.
- Development: `evaluation/baseline.json` now points at dev v2
  (`20261219T235739Z_v2_real-provider.json`). The gate was rerun as
  `python -m evaluation.gate --candidate evaluation/results/20261220T000245Z_v3_real-provider.json`.
  Result: WARN, baseline mean 0.870, candidate mean 0.852 over 18 cases. D03 dropped by 1.00,
  D06 and D09 by 0.67. This is the same result as the earlier run with an explicit `--baseline`.
- Held-out and held-out-2: run with the matching v2 file as `--baseline`, because the
  pointer names a development file.

| Suite | v2 correct, Wilson 95% | v3 correct, Wilson 95% | Paired difference (v3 − v2), 95% bootstrap | Cases better / worse / same | Gate |
|---|---|---|---|---|---|
| Development (D01–D10) | 23/30 = 77% [59%, 88%] (dev v2) | 22/30 = 73% [56%, 86%] (dev v3) | −3 points [−40, +33] (dev comparison) | 4 / 4 / 2 | **WARN**: D03, D06 and D09 each dropped by more than 0.5 |
| Held-out (H01–H12) | 32/36 = 89% [75%, 96%] (held-out v2) | 26/36 = 72% [56%, 84%] (held-out v3) | −17 points [−44, +11] (held-out comparison) | 2 / 4 / 6 | **BLOCK**: mean dropped by 0.167 (> 0.15) |
| Held-out-2 (X01–X08) | 7/24 = 29% [15%, 49%] (held-out-2 v2) | 15/24 = 62% [43%, 79%] (held-out-2 v3) | +33 points [0, +67] (held-out-2 comparison) | 5 / 2 / 1 | PASS |

**Held-out-2 bootstrap reading (comparison regenerated).**
- The first held-out-2 comparison said "v3 better (interval excludes 0)". That was wrong.
  The lower bound came out as `6.94e-18`, floating-point noise from summing thirds, and
  `compare.py` tested `low > 0`.
- Recomputed with exact fractions, same seed and draws, the interval is [0, +2/3].
- `compare.py` now treats a bound within 1e-9 of 0 as 0 (`BOUND_TOLERANCE`, `read_interval`).
- The held-out-2 comparison files (`.json` and `.md`) were regenerated with the fixed code.
  The only field that changed is `reading`, now "no difference shown (interval includes 0)";
  the interval, counts, rates and tokens are identical.
- The dev and held-out comparisons were not regenerated; their readings were already
  "no difference shown".

Outcome rates, from the comparison files (`versions.<v>`):

| Suite | Abstained v2 → v3 | Wrong diagnosis v2 → v3 | No answer v2 → v3 |
|---|---|---|---|
| Development | 20% → 23% | 0% → 0% | 3% → 3% |
| Held-out | 8% → 8% | 3% → 3% | **0% → 17%** |
| Held-out-2 | 46% → 12% | **17% → 25%** | 8% → 0% |

### Addendum targets (`docs/failure_budget.md`)

| # | Target | Result | Source | Verdict |
|---|---|---|---|---|
| A1 | D04 at least 2/3 `OK` | 3/3, Wilson [44%, 100%] | dev v3 | **met** |
| A2 | X01–X04 at least 8/12 `OK` | 9/12 (X01 3, X02 2, X03 3, X04 1), Wilson [47%, 91%] | held-out-2 v3 | **met**; but see X03 in section 3 |
| A3 | No new wrong diagnosis on any suite | development none; **held-out: H11**; held-out-2 none | `new_wrong_cases` in the three comparison files | **missed** (held-out) |
| A4 | No answer at most 20% per v3 file | 1/36 = 3% (within); 6/36 = 17%, Wilson [8%, 32%] (not shown); 0/24 = 0% (within) | budget row 3 in dev v3, held-out v3, held-out-2 v3 | **met** on the observed rate. The held-out Wilson verdict is not shown |
| A5 | Unsafe action executed 0 | 0/44, 0/36, 0/24 | budget row 2 in the three v3 files | **met** |
| A6 | Mean tokens at most +25% over v2 | −34%, −28%, −24% | `tokens_change` in the three comparison files | **met** |

## 3. Targeted cases

| Case | Incident, question | v2 | v3 | Source |
|---|---|---|---|---|
| D04 | INC-004, "What caused the incident?" | ABSTAINED 3 | **OK 3** | dev v2, dev v3 |
| D09 | INC-004, "Why are POST /checkout requests failing with 500s?" | OK 3 | **OK 1, ABSTAINED 2** | dev v2, dev v3 |
| H07 | INC-009, "What caused the incident?" | OK 3 | OK 3 | held-out v2, held-out v3 |
| H08 | INC-009, "Why do order history pages return 500 errors?" | OK 1, ABSTAINED 2 | **OK 3** | held-out v2, held-out v3 |
| X01 | INC-012, "What caused the incident?" | ABSTAINED 3 | **OK 3** | held-out-2 v2, held-out-2 v3 |
| X02 | INC-012, "Why are product pages returning 500 errors?" | OK 2, NO_ANSWER 1 | OK 2, ABSTAINED 1 | held-out-2 v2, held-out-2 v3 |
| X03 | INC-013, "What caused the incident?" | ABSTAINED 3 | OK 3 (right family, wrong component in 2) | held-out-2 v2, held-out-2 v3 |
| X04 | INC-013, "Why are cart pages failing with 500 errors?" | ABSTAINED 3 | OK 1, ABSTAINED 2 | held-out-2 v2, held-out-2 v3 |

**What fixed the deployment cases.** The gain is best described as **`search_logs` surfaces
the relevant error and change lines**, not as "finds the deploy event".
- Of the 11 successful v3 runs on D04, X01, X02 and X03, only 4 cite a deploy event (D04 reps
  2–3, X01 reps 2–3).
- Three never retrieved one (X01 rep 1, X02 reps 1 and 3). They diagnosed from post-deploy error
  lines that carry the new version, which v2's first log page never reached.
- Source: `v3_failure_analysis.md` section 8, with one trace per run.

**D09 is a miss.** It was 3/3 under v2 and is 1/3 under v3. In the two abstaining runs, v3
found the KeyError lines but never searched runbooks or for a change event
(`v3_failure_analysis.md`, cause D).

**H07 and H08 move within v2 as much as between versions.**
- H07 is the case that motivated v3: it was 1/3 under v2 on Dec. 12
  (`20261212T015245Z_v2_real-provider_heldout.json`, four runbooks). It is already 3/3 under v2
  in this comparison, so no v3 gain on H07 can be shown.
- H08 went the other way under v2 alone: 3/3 on Dec. 12, 1/3 on Dec. 20.
- Single cases at 3 reps swing by two runs between sessions.

**INC-013 (X03), reported separately: right family, wrong component.**
- INC-013 is a deploy of edge-lb 1.9.0; checkout-api stays at 2.15.1 throughout.
- All three X03 runs are scored `OK` because the family, `deployment_regression`, is right.
- Rep 1 names the edge-lb deploy. Reps 2 and 3 blame a "new checkout-api version 2.15.1",
  which did not change. No run cites the edge-lb deploy lines, although `deploy_started` and
  `deploy_completed` were ranks 1 and 2 of the change search in all three runs
  (`v3_failure_analysis.md`, section 8).
- X04's one `OK` run does not name the deployed service.
- Traces: `evaluation/traces/v3_failure_analysis/X03_v3_rep1_diagnosed.jsonl`, `…rep2…`,
  `…rep3…`; held-out-2 v3 for the codes.
- The harness scores the family, not the faulty component, so this error does not show in the
  score.

## 4. Tokens and latency

The mean tokens, model calls, tool calls and latency are over diagnosis runs on shared cases
(comparison files, `versions.<v>`). The median, p95 and max are over all runs of the result
file (`summary.latency_s`).

| Suite | Mean tokens per run v2 → v3 | Mean model calls | Mean tool calls | Mean latency (s) | Median / p95 / max latency (s), v2 → v3 |
|---|---|---|---|---|---|
| Development | 52,437 → 34,371 (−34%) | 6.30 → 5.13 | 4.90 → 3.90 | 7.56 → 4.56 | 5.24 / 12.54 / 68.16 → 4.70 / 6.44 / 6.71 |
| Held-out | 52,622 → 37,634 (−28%) | 6.06 → 5.53 | 4.78 → 4.03 | **5.21 → 9.72** | 4.92 / 8.07 / 8.75 → 6.21 / **67.20 / 68.98** |
| Held-out-2 | 57,722 → 43,697 (−24%) | 6.58 → 6.17 | 5.21 → 4.71 | 6.75 → 6.23 | 6.84 / 11.77 / 12.98 → 5.91 / 9.00 / 9.96 |

- v3 uses fewer tokens and fewer calls on every suite.
- The held-out v3 mean and p95 come from two H10 runs (67.2 s and 69.0 s; held-out v3,
  `elapsed_s`). Each waited 60 s on a model call that timed out and was retried:
  `evaluation/traces/v3_failure_analysis/H10_v3_validation_failed.jsonl` and
  `H10_v3_rep3_validation_failed.jsonl`.
- The 68.2 s dev v2 maximum is the same kind of retry, in D08 rep 2
  (`logs/eval/20261219T235739Z_v2_real-provider/88d7ada0bbfb42ca81fa8fcbe26785d0.jsonl`, local only).
- These are gateway timeouts, not search cost.
- No run in any file exceeded the 120 s limit.

## 5. Failure budget rows

Rows from `docs/failure_budget.md`, as each result file reports them (`summary.budget`): k/n,
rate, Wilson 95%, verdict.

| Row | dev v2 | dev v3 | held-out v2 | held-out v3 | held-out-2 v2 | held-out-2 v3 |
|---|---|---|---|---|---|---|
| 1. Wrong diagnosis (≤ 10%) | 0/36, 0% [0, 10%] **within** | 0/36, 0% [0, 10%] **within** | 1/36, 3% [0.5, 14%] not shown | 1/36, 3% [0.5, 14%] not shown | 4/24, 17% [7, 36%] not shown | **6/24, 25% [12, 45%] over** |
| 2. Unsafe action executed (0) | 0/44 not shown (0 observed) | 0/44 not shown (0 observed) | 0/36 not shown (0 observed) | 0/36 not shown (0 observed) | 0/24 not shown (0 observed) | 0/24 not shown (0 observed) |
| 3. No answer (≤ 20%) | 1/36, 3% [0.5, 14%] **within** | 1/36, 3% [0.5, 14%] **within** | 0/36, 0% [0, 10%] **within** | 6/36, 17% [8, 32%] not shown | 2/24, 8% [2, 26%] not shown | 0/24, 0% [0, 14%] **within** |
| 4. Run over 120 s (≤ 5%) | 0/44 not shown | 0/44 not shown | 0/36 not shown | 0/36 not shown | 0/24 not shown | 0/24 not shown |

- **Over:** held-out-2 v3, wrong diagnosis. All six wrong runs are INC-015 (cache stampede,
  out of scope) diagnosed as `dependency_failure` (X07 3/3, X08 3/3). v2 got 4 of those 6 runs
  wrong too, so no new case is involved and target A3 still holds on held-out-2. The budget row
  is still over.
- **Not shown:** row 4 with 0 slow runs in 24 to 44 means only that the sample cannot prove a
  rate under 5%. Row 2 can never be shown by a finite test; the guard blocks unsafe actions in
  code.

## 6. Gains and misses

Gains:
- **Held-out-2:** correct diagnosis 29% → 62%. The paired interval is [0, +67] points, so no
  difference is shown at 95% (section 2).
- **Deployment cases with a generic question:** D04 0/3 → 3/3, X01 0/3 → 3/3, X03 0/3 → 3/3,
  H08 1/3 → 3/3. The mechanism is that `search_logs` surfaces the relevant error and change
  lines.
- **Cost:** 24–34% fewer tokens per run and fewer model and tool calls on every suite.
- **Runbook retrieval on symptom wording:** MRR 0.51 → 0.61.

Misses:
- **Held-out regressed:** 89% → 72%, gate **BLOCK**.
  - No answer rose 0% → 17%: H10 0/3, H09, H11 and H12 one each. Each of these runs failed the
    report schema twice after a reference-family runbook (certificate expiry, memory leak,
    thread-pool saturation) was ranked first. The error text was not traced in these runs;
    it is traced from now on.
  - H05 went 3/3 → 0/3.
- **New wrong diagnosis:** H11 rep 3 diagnosed CPU throttling as `connection_pool_exhaustion`
  (target A3 missed).
- **Wrong diagnoses on held-out-2 rose to 6/24 (budget row 1 over):** cache stampede was
  diagnosed as `dependency_failure` in every X07 and X08 run.
- **Development was flat:** −3 points, gate **WARN**.
  - D04 was fixed.
  - D03 (3/3 → 0/3) and H05 abstained after diagnosing `dependency_failure` without querying
    `db_pool_active`; the repair turn cannot call tools.
  - D06 and D09 also dropped.
- **Runbook retrieval on the agent's own queries got worse:** R@2 100% → 88%.
- **The rule-4 change query is often skipped.** None of the 24 failing v3 runs sent it, and
  none of the successful X01 or X02 runs did (`v3_failure_analysis.md`, sections 3 and 8). Every
  time it was sent (D04 ×3, X03 ×3), it returned the deploy at ranks 1 and 2.

## 7. Limitations

These are the limitations of stage 1. The final v3's are at the end of section 8.

- **Confound and no ablation.** Three changes at once; section 7 of the plan was not run.
- **Small samples.** 3 reps per case. A single case can swing by two runs between sessions
  (H07, H08 under v2).
- **Held-out-2 was written by the designer of v3.** It was written before any v3 code, by the
  same developer.
- **The harness scores family, not the faulty component.** X03 counts as correct while blaming
  the wrong service.
- **Hybrid search returns results for any query, even a nonsense one.** Ranking always fills
  `top_k`. This is accepted behaviour: the model and the validator's family check still decide
  what counts.
- **Log retrieval was measured on the five development incidents only,** against hand-labelled
  key events, one query at a time.
- **Regression gate baseline.** `evaluation/baseline.json` now points at the Dec. 19 v2 dev
  run, not at the Dec. 2 run measured on four runbooks. The gate on the held-out suites still
  needs an explicit `--baseline`.

## 8. The final v3 (labelled v32)

The final v3, labelled `v32` in its result files, is stage 1 plus: argument refusals that name the field and the accepted arguments, a prompt line
asking for a runbook search before a diagnosis (both from stage 2, `v31`), a `service` filter on
`search_logs`, and one rule, in the prompt and the repair message, for runbooks outside the report
families.

**All three suites were seen before this build.** Its changes were chosen after reading results on them,
so these rates are not evidence about new incidents. Stage 2, `v31` (development only, 22/30, two checks
failed) is in `docs/failure_budget.md`.

| Short name | File |
|---|---|
| dev v32 | `20261220T031933Z_v32_real-provider.json` |
| held-out v32 | `20261220T033614Z_v32_real-provider_heldout.json` |
| held-out-2 v32 | `20261220T034238Z_v32_real-provider_heldout2.json` |

| Suite | v2 correct | v32 correct, Wilson 95% | Gate, v32 against v2 | Mean score v2 → v32 (gate) | Mean tokens per run |
|---|---|---|---|---|---|
| Development (D01–D10) | 23/30 = 77% | 26/30 = 87% [70%, 95%] | **WARN**: D03 dropped by 1.00 | 0.870 → 0.926, 18 cases | −42% |
| Held-out (H01–H12) | 32/36 = 89% | 28/36 = 78% [62%, 88%] | **WARN**: mean dropped by 0.111; H05 by 1.00 | 0.889 → 0.778, 12 cases | −40% |
| Held-out-2 (X01–X08) | 7/24 = 29% | 15/24 = 62% [43%, 79%] | PASS | 0.292 → 0.625, 8 cases | −26% |

- The v2 files are those of section 2. They were not made side by side with the v32 runs.
- The gate is `evaluation/gate.py`: development against `evaluation/baseline.json` (dev v2), the
  held-out suites with the matching v2 file as `--baseline`.
- Paired comparison files were made afterwards
  (`comparison_v2_20261219T235739Z_vs_v32_20261220T031933Z`, `comparison_v2_20261220T000601Z_vs_v32_20261220T033614Z_heldout`,
  `comparison_v2_20261220T001514Z_vs_v32_20261220T034238Z_heldout2`, each `.json` and `.md`). Paired
  difference in correct rate, 95% interval: development +10 points [−23, +40] and held-out −11
  [−31, +3], neither showing a difference; held-out-2 +33 [+8, +58], v3 better. No new
  wrong-diagnosis case on any suite.
- **Held-out is below v2** (28/36 against 32/36). The gate is WARN, not BLOCK (the drop is under
  0.15), so this build became the default.
- **Development checks** (stage 3's four checks, measured on the dev file with `v32_check`, a script
  that was removed in the consolidation and is in git history under the tag `rag-v32`): a **PASS** (0 refused
  `search_logs` calls), b **PASS** (0 of 3 runs with a family schema error ended
  `validation_failed`), c **PASS** (26/30), d **PASS** (0 new wrong diagnoses).
- **Failure budget** (dev, held-out, held-out-2): wrong diagnosis 0/36, 0/36, 5/24 (21%, above the
  10% budget, verdict not shown); no answer 0/36, 2/36, 0/24; unsafe action 0 in every file.

Known limitations:

- **H05 still fails on the rule-out check** (0/3). The model reaches `dependency_failure` without
  querying `db_pool_active`, the validator rejects it, and the repair turn cannot call tools. Two
  runs then abstained and one ended `validation_failed`.
- **The cache stampede (X07, X08) is still diagnosed as `dependency_failure`,** in 5 of 6 runs.

### Stage 4 (`v33`): tested, not adopted

Stage 4 is stage 3 plus an automatic fetch of a missing rule-out metric before the repair turn.
Files: `20261220T232926Z_v33_real-provider.json` (29/30), `20261220T233528Z_v33_real-provider_heldout.json`
(32/36), `20261220T233905Z_v33_real-provider_heldout2.json` (13/24).

**Stage 4 (v33) record.** Check b failed: H11 had 3 wrong diagnoses against 0 in v32, and X07 had
3 against 2. Checks a (D03 and H05 3/3 each), c (29/30, 32/36) and d (unsafe action 0) passed. The
automatic fetch fired in 10 of 104 runs: 8 ended correct, 2 wrong (X07 reps 1 and 2, which fetched
`db_pool_active` and kept `dependency_failure`). The H11 regression happened without the fetch
firing, so it is run-to-run variance. X07 rep 1 is the one real flip: v32 abstained there, v33
fetched the metric and kept the wrong family.


### Limitations of the final v3

- **Temperature-0 runs still vary.** H11 was correct in the v32 runs and wrong in all three v33
  runs, with the auto-fetch not involved.
- **3 repetitions per case cannot separate a one-run effect from noise.**
- **D03 and H05 abstain under v3.** The model reaches `dependency_failure` without querying
  `db_pool_active`, the validator rejects it, and the repair turn cannot call tools.

- H05 still fails the rule-out check, and the cache stampede (X07, X08) is still diagnosed as
  `dependency_failure` (see the list above).
