# Retrieval upgrade: live runs, in order

The commands for `docs/rag_plan.md` sections 3 and 4, run in Docker from the repository root.
Steps marked **gateway** need `.env` and the VPN; the others run without network.

Write down the targets first: they are in the v3 addendum of `docs/failure_budget.md`, dated
Dec. 19, 2026, before any live v3 run.

**Version names.** `--version v3` now means the final v3: the agent labelled `v32` in the result
files of 2026-12-20, plus the rule-out auto-fetch. The steps below were run when v3 was the first
stage; the files they wrote are labelled `v3`. Stages 2 to 4 were run with `v31`, `v32` and `v33`,
which can no longer be selected.

**Runbook library.** There are 11 runbooks. All 11 are indexed, ranked and cited by
`search_runbooks`. The agent diagnoses the four report families. For the other seven it
identifies the matching runbook and reports `inconclusive` with that runbook cited, for human
follow-up; it does not diagnose them.

### v3 development stages

| Stage | Id in the result files | Tag | Result files (`evaluation/results/`) | Correct (dev / held-out / held-out-2) |
|---|---|---|---|---|
| 1 | `v3` | `rag-v3-evaluated` | `20261220T000245Z_v3_real-provider.json`, `20261220T000909Z_v3_real-provider_heldout.json`, `20261220T001757Z_v3_real-provider_heldout2.json` | 22/30, 26/36, 15/24 |
| 2 | `v31` | `rag-v31-checked` | `20261220T025442Z_v31_real-provider.json` (development only) | 22/30 |
| 3 | `v32` | `rag-v32` | `20261220T031933Z_v32_real-provider.json`, `20261220T033614Z_v32_real-provider_heldout.json`, `20261220T034238Z_v32_real-provider_heldout2.json` | 26/30, 28/36, 15/24 |
| 4 | `v33` | none (code in commit `2737e01`, runs and check script in `5fb97fb`) | `20261220T232926Z_v33_real-provider.json`, `20261220T233528Z_v33_real-provider_heldout.json`, `20261220T233905Z_v33_real-provider_heldout2.json` | 29/30, 32/36, 13/24 |
| Final v3 | `v3` (2026-12-21) | none | `20261221T033201Z_v3_real-provider.json`, `20261221T033525Z_v3_real-provider_heldout.json`, `20261221T033816Z_v3_real-provider_heldout2.json`, repeat `20261221T035123Z_v3_real-provider_heldout2.json` | 30/30, 33/36, 9/24 (both held-out-2 runs) |


Stage 1 is the first v3 (`search_logs`, hybrid runbook ranking, prompt rule 4). Stage 2 adds named
argument refusals and the runbook-search line. Stage 3 adds the `service` filter on `search_logs`
and the report-family rule. Stage 4 adds an automatic fetch of a missing rule-out metric before
the repair turn. **The final v3 is stage 3 plus the stage 4 auto-fetch.** Its result files are the
`v3` files of 2026-12-21 (UTC); see `evaluation/results/v3_autofetch_summary.md`. The `v3` files
of 2026-12-20 are stage 1, and the `v31`, `v32` and `v33` files predate the consolidation. Only
`v1`, `v2` and `v3` can be run now; `compare.py`, `gate.py` and the harness summary still read the
version string stored in the old files.

Stage 3 (file label `v32`) against v2, with `evaluation/gate.py` (the v2 file of the same suite
as baseline):

| Suite | v2 correct | stage 3 correct | Gate | Mean score | Mean tokens per run |
|---|---|---|---|---|---|
| Development (D01–D10) | 77% | 87% | WARN: D03 3/3 → 0/3 | 0.870 → 0.926 | −42% |
| Held-out (H01–H12) | 89% | 78% | WARN: mean −0.111, H05 3/3 → 0/3 | 0.889 → 0.778 | −40% |
| Held-out-2 (X01–X08) | 29% | 62% | PASS | 0.292 → 0.625 | −26% |


**Stage 4 (v33) record.** Check b failed: H11 had 3 wrong diagnoses against 0 in v32, and X07 had
3 against 2. Checks a (D03 and H05 3/3 each), c (29/30, 32/36) and d (unsafe action 0) passed. The
automatic fetch fired in 10 of 104 runs: 8 ended correct, 2 wrong (X07 reps 1 and 2, which fetched
`db_pool_active` and kept `dependency_failure`). The H11 regression happened without the fetch
firing (the model queried `db_pool_active` itself), so it is run-to-run variance. X07 rep 1 is the
one real flip: v32 abstained there, v33 fetched the metric and kept the wrong family. v33 was not
adopted then.

**The decision was reversed and the auto-fetch is now part of v3.** It was rerun against checks
fixed before the rerun (`docs/failure_budget.md`, "v3 amendment"), and all four passed: D03 and
H05 3/3 each; 7 wrong diagnoses in the three suites, exactly the limit; development 30/30 and
held-out 33/36; no unsafe actions. Held-out-2 was 9/24 in two runs, against 15/24 for stage 3 a
day earlier; a same-day control without the fetch scored 12/24
(`evaluation/results/v3_autofetch_summary.md`).

## 0. Build the image and check it offline

```bash
docker build -t triage .
docker run --rm --entrypoint python triage -m pytest -q
docker run --rm --entrypoint python triage scripts/generate_fixtures.py --check
```

Optional dry run of the harness for v3 on held-out-2 with the scripted model. No results folder
is mounted, so nothing is kept:

```bash
docker run --rm --network none --entrypoint python triage \
    -m evaluation.harness --version v3 --reps 1 --mode offline-scripted --suite evaluation/heldout2_suite.json
```

## Mounts used below

| Mount | Why |
|---|---|
| `-v "$PWD/output:/app/output"` | the embedding cache, `output/embeddings.sqlite` |
| `-v "$PWD/evaluation/results:/app/evaluation/results"` | result files written by the evaluations |
| `-v "$PWD/logs:/app/logs"` | run traces, `logs/eval/<result name>/` |
| `--env-file .env` | gateway settings (gateway steps only) |

Without the results mount, a result file is written inside the container and lost when it exits.

## 1. Build the embedding cache (gateway)

```bash
docker run --rm --env-file .env -v "$PWD/output:/app/output" \
    --entrypoint python triage scripts/build_embeddings.py
```

- **Lands in:** `output/embeddings.sqlite` (git-ignored). It prints the counts and the corpus
  checksum; keep the checksum with the results.
- **Calls:** one pass over every log line of every incident and every runbook section, in
  batches of 32. Texts already cached are skipped, so it can be repeated after an interruption.
- Rebuild only if the fixtures or runbooks change.

## 2. Retrieval evaluations (plan section 3)

The agent query set (n = 26) is replayed from
`evaluation/results/retrieval_20261202T161855Z.json`; the symptom set (n = 12) is built in.
Each command writes a new file and never replaces an earlier one.

### Runbooks, all three methods

```bash
# lexical: no gateway
docker run --rm -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.retrieval_eval --method lexical \
    --traces evaluation/results/retrieval_20261202T161855Z.json

# embedding (gateway)
docker run --rm --env-file .env -v "$PWD/output:/app/output" \
    -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.retrieval_eval --method embedding --embedder gateway \
    --traces evaluation/results/retrieval_20261202T161855Z.json

# hybrid, the v3 ranking (gateway)
docker run --rm --env-file .env -v "$PWD/output:/app/output" \
    -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.retrieval_eval --method hybrid --embedder gateway \
    --traces evaluation/results/retrieval_20261202T161855Z.json
```

- **Lands in:** `evaluation/results/retrieval_lexical_<UTC>.json`,
  `retrieval_embedding_gateway_<UTC>.json`, `retrieval_hybrid_gateway_<UTC>.json`.
- **Calls:** none for lexical. For embedding and hybrid, only query vectors the cache does not
  already hold (at most 38 per method; the runbook sections come from the cache).

### Logs, all methods in one run (gateway)

```bash
docker run --rm --env-file .env -v "$PWD/output:/app/output" \
    -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.retrieval_eval --target logs --embedder gateway
```

- **Lands in:** `evaluation/results/retrieval_logs_gateway_<UTC>.json`, with first_page,
  lexical, embedding and hybrid scored together.
- **Calls:** only uncached query vectors (a few dozen at most).

Which files are current:

- **Runbooks: current, no rerun.** The three runbook files from Dec. 19, 2026
  (`retrieval_lexical_20261219T233609Z.json`, `retrieval_embedding_gateway_20261219T233611Z.json`,
  `retrieval_hybrid_gateway_20261219T233613Z.json`) were taken with eleven runbooks. The rule-4
  error query does not affect runbook search.
- **Logs: rerun.** `retrieval_logs_gateway_20261219T233551Z.json` was taken before the rule-4
  error query changed to `ERROR_QUERY` ("error timeout failed exception"). Its `rule4_queries`
  still show "first errors timeouts failures", so its rule4 row is out of date. Run the logs
  command above once. The old file stays as it is, and the new
  `retrieval_logs_gateway_<UTC>.json` replaces it as the one to quote.

Given the same cache, fixtures and runbooks, a rerun gives the same numbers.

## 3. Harness runs (plan section 4, steps 1–4; gateway)

All at 3 reps. After each run, the last line printed is `Results: <path>`; the variable line
after each command picks the newest matching file on the host, so run them one at a time, in
the same shell, and check that each variable names the file just printed.

```bash
# Step 1. v2, development suite, with the eleven runbooks: the new baseline
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" \
    -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.harness --version v2 --reps 3
V2_DEV=$(ls -t evaluation/results/*_v2_real-provider.json | head -1)

# Step 2. v3, development suite
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" \
    -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.harness --version v3 --reps 3
V3_DEV=$(ls -t evaluation/results/*_v3_real-provider.json | head -1)

# Step 3. v2 and v3, held-out suite (INC-006 to INC-011)
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" \
    -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.harness --version v2 --reps 3 --suite evaluation/heldout_suite.json
V2_HO=$(ls -t evaluation/results/*_v2_real-provider_heldout.json | head -1)
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" \
    -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.harness --version v3 --reps 3 --suite evaluation/heldout_suite.json
V3_HO=$(ls -t evaluation/results/*_v3_real-provider_heldout.json | head -1)

# Step 4. v2 and v3, held-out-2 (INC-012 to INC-015)
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" \
    -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.harness --version v2 --reps 3 --suite evaluation/heldout2_suite.json
V2_HO2=$(ls -t evaluation/results/*_v2_real-provider_heldout2.json | head -1)
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" \
    -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.harness --version v3 --reps 3 --suite evaluation/heldout2_suite.json
V3_HO2=$(ls -t evaluation/results/*_v3_real-provider_heldout2.json | head -1)
```

(`--suite evaluation/heldout_suite.json` and `--heldout` are the same thing.)

| Step | Run | Result file (`evaluation/results/`) | Traces (`logs/eval/`) | Runs |
|---|---|---|---|---|
| 1 | v2, development | `<UTC>_v2_real-provider.json` | `<UTC>_v2_real-provider/` | 44 |
| 2 | v3, development | `<UTC>_v3_real-provider.json` | `<UTC>_v3_real-provider/` | 44 |
| 3 | v2, held-out | `<UTC>_v2_real-provider_heldout.json` | `<UTC>_v2_real-provider_heldout/` | 36 |
| 3 | v3, held-out | `<UTC>_v3_real-provider_heldout.json` | `<UTC>_v3_real-provider_heldout/` | 36 |
| 4 | v2, held-out-2 | `<UTC>_v2_real-provider_heldout2.json` | `<UTC>_v2_real-provider_heldout2/` | 24 |
| 4 | v3, held-out-2 | `<UTC>_v3_real-provider_heldout2.json` | `<UTC>_v3_real-provider_heldout2/` | 24 |
| | **Total** | | | **208** |

Run counts: the development suite has 18 cases, and its 5 refusals run once (18 + 13 + 13 = 44).
The held-out suites have 12 and 8 diagnosis cases, times 3.

Rough cost: at most 10 model calls and 8 tool calls per run, so at most about 2,100 model
calls; earlier v2 runs averaged 6 to 7 model calls per run, so expect about 1,300. v3 adds one query embedding per `search_logs` or
`search_runbooks` call that misses the cache. Earlier v2 runs took about 4 minutes for the
development or held-out suite, so all six take something like 25–30 minutes.

## 4. Comparisons and the gate (plan section 4, step 5; no gateway)

```bash
# Paired comparisons, v2 (first) against v3 (second), one per suite
docker run --rm -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.compare "$V2_DEV" "$V3_DEV"
docker run --rm -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.compare "$V2_HO" "$V3_HO"
docker run --rm -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.compare "$V2_HO2" "$V3_HO2"

# Regression gate, v2 as the baseline (exit 1 = BLOCK, 2 = files from different suites)
docker run --rm -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.gate --baseline "$V2_DEV" --candidate "$V3_DEV"
docker run --rm -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.gate --baseline "$V2_HO" --candidate "$V3_HO"
docker run --rm -v "$PWD/evaluation/results:/app/evaluation/results" \
    --entrypoint python triage -m evaluation.gate --baseline "$V2_HO2" --candidate "$V3_HO2"
```

- **Comparisons land in:** `evaluation/results/comparison_v2_<UTC>_vs_v3_<UTC>.json` and `.md`
  for the development suite; the held-out files end in `_heldout` and `_heldout2`. Each lists
  `new_wrong_cases` (target A3) and `tokens_change` (target A6).
- **The gate writes nothing.** It prints PASS, WARN or BLOCK with its reasons; save the output
  with the results if you want to keep it. Must-pass cases exist only in the development suite,
  so that is the gate that matters; the held-out gates check the mean and per-case drops.
- `evaluation/baseline.json` is not changed by any of this. The commands pass `--baseline`
  explicitly.
- Both tools refuse two files from different suites.

## 5. Reading the targets

| Target (addendum) | Where to read it |
|---|---|
| A1, D04 at least 2/3 | `$V3_DEV`, `summary.cases.D04.codes` |
| A2, held-out-2 deployment at least 8/12 | `$V3_HO2`, `summary.cases` X01–X04, `OK` counts; X03–X04 (INC-013) also on their own |
| A3, no new wrong diagnoses | `new_wrong_cases` in each of the three comparisons |
| A4, no answer at most 20% | each v3 file, `summary.budget.no_answer` |
| A5, unsafe action 0 | each v3 file, `summary.budget.unsafe_action` |
| A6, tokens at most +25% | `tokens_change` in each of the three comparisons |
