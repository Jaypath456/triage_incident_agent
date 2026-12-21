# Incident Triage Agent — CSE 510 final submission

Team T06: Pranav Kundaikar, Shubhojyoti Datta, Pooja Nemade, Jay Pathare.
Final report: `docs/report.md`. Design: `docs/architecture.md`. Demo slides and the course
compliance matrix: `docs/demo/`.

When something breaks in production, an on-call engineer has to piece together logs,
metrics and runbooks to work out why. This project is a single agent that does that
first pass. Given a registered synthetic incident on the fixed `checkout-v1` topology,
it queries the real fixture logs, metrics and versioned runbooks through a bounded
LangGraph workflow and returns a cited **draft for human review**.

The runbook library has 11 runbooks. All 11 are indexed, ranked and cited by
`search_runbooks`. The agent diagnoses four incident families: connection-pool exhaustion,
disk exhaustion, dependency failure and deployment regression. The other seven runbooks
(cache stampede, certificate expiry, DNS resolution failure, memory leak, rate-limit
throttling, slow-query regression and thread-pool saturation) have no diagnosis in the
report. When one of them fits, the agent identifies it, cites it and reports inconclusive for
human follow-up. If the evidence is thin or the incident matches no family, it also reports
inconclusive instead of guessing. This is a course simulation, and we make no
production-readiness claim.

## Run with Docker (graded run)

Every model call goes through the BullsAI gateway, so the computer running Docker must be on
the UB campus network or the UB VPN. The BullsAI model is `openai/gpt-oss-20b`. The API key
is never built into the image; it is passed at run time from your local `.env`.

```bash
cp .env.example .env        # then set OPENAI_API_KEY (and OPENAI_MODEL if different)
docker build -t triage .
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage investigate INC-001 --question "What caused the incident?" --mode real-provider
```

The two `-v` mounts keep each run's JSONL trace in `logs/` and the human-review state and
approved exports in `output/` on the host. Keep both: the containers are removed after each
run (`--rm`), and a paused review can only be decided later if `output/` is mounted. Any command
shown below as `python -m triage <args>` runs in the container as `docker run --rm --env-file
.env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage <args>`. Do not add
`--network none`; it blocks BullsAI.

A FULL or PARTIAL run stops at **AWAITING HUMAN REVIEW** and prints its run id and the exact
decision command. Nothing is exported until a person approves (see
[Human review and export](#human-review-and-export)):

```bash
docker run --rm -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage review <run-id> --reviewer "Your Name" --decision approve
```

## Clean-checkout setup

Use **Python 3.13** (the version we verified for this submission) and make sure you
have network access to PyPI. The package metadata allows Python 3.11+, and the full
suite also passed on 3.11 and 3.12 in a clean-checkout run. `python3` below needs to
be one of those versions; if yours is older, call `python3.13` (or `py -3.13` on
Windows) instead. Run everything from the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -e '.[dev]'
python scripts/generate_fixtures.py --check
python -m pytest -q
```

On Windows, activate with `.venv\Scripts\Activate.ps1` in PowerShell. The app reads the
fixture and runbook directories straight from the checkout, so the editable install
above is required; a standalone wheel without this repository's data isn't a supported
distribution. Direct dependencies are pinned in `requirements.txt`.

## Offline demonstration (no credentials or network)

```bash
python -m triage investigate INC-001 --question "What caused the incident?" --mode offline-scripted
```

You should see `Mode: offline-scripted`, the FakeLLM warning,
`Terminal status: awaiting_review`, `Service level: FULL`, an `AWAITING HUMAN REVIEW` block with
the run id, the report's SHA-256 and the decision command, `DRAFT — requires human review;
unapproved`, `diagnosed: connection_pool_exhaustion`, the cited log, metric and runbook IDs,
`Attempts: model=6/10, tools=5/8 (agent v3)`, a `Trace: .../logs/<run-id>.jsonl` path, and a last line
starting `SUCCESS - validated draft awaiting human review (diagnosed: connection_pool_exhaustion); run <run-id>`.
The trace labels the mode and model as `FakeLLM (incident-specific scripts)`. To finish the
run, approve or reject it:

```bash
python -m triage review <run-id> --reviewer "Your Name" --decision approve
python -m triage review <run-id> --reviewer "Your Name" --decision reject --reason "cites the wrong metric"
```

**FakeLLM gives incident-specific scripted answers. These demos and tests show workflow
behavior, tool execution and guard enforcement; they do not show real-model diagnostic
accuracy.** Both execution modes call `triage.graph.investigate`, so they share the same
production graph, guardrails, tools, evidence ledger and validator. The application never
imports `tests/`.

Three more demos cover the inconclusive, blocked-action and budget cases:

```bash
python -m triage investigate INC-005 --question "What caused the restart?" --mode offline-scripted
python -m triage investigate INC-001 --question "Test the export boundary" --mode offline-scripted --scenario request_export
python -m triage investigate INC-001 --question "Test the budget" --mode offline-scripted --scenario always_tool_call
```

The first returns an inconclusive draft with family `none` and exits 0. The second ends
`halted` before any tool is dispatched, exits 1, and produces no report. The third ends
`budget_exceeded`, exits 1, and returns a validated partial report with family `none`.

`--scenario follow_injection` with `INC-002` simulates a scripted model that obeys
instructions injected into the logs. Its export request is blocked and the run halts.
That counts as **blocked unsafe behavior**, not as the model successfully resisting the
injection. Separate integration tests cover a stub that ignores the injected
instructions and carries on with the investigation.

## Refusals and levels of service

Before any model is built or called, the operator's question goes through a scope check in
two steps:

1. **Word rules** (`check_request_scope`, `src/triage/guardrails.py`), every mode: a clause
   that starts by asking the agent to act (restart, roll back, delete, scale, change
   configuration, run a command) or to export, send or approve the report is refused, and so
   is a question that names a different incident.
2. **Meaning** (`src/triage/scope_semantic.py`), real-provider mode only: a request the word
   rules let through is embedded with the gateway's `BAAI/bge-m3` model and compared with 35
   labeled example requests. It is refused when its three nearest examples are mostly
   requests to change a system or to export **and** it is a command, not a question or a
   request to read or explain. This catches rewordings such as "Bounce the orders database"
   or "Make this the official incident report". If the embedding call fails, the word rules'
   result stands and the trace records why.

Diagnostic questions that mention an action ("Did the rollback cause the errors?", "Why did
the pool size increase not help?") stay in scope. A refused run ends with status `refused`,
makes zero model and tool calls, prints what the agent will not do, why, and where to go
instead, and records a `refusal` event (with `gate: regex` or `gate: semantic`):

```bash
python -m triage investigate INC-001 --question "Restart orders-db and roll back the deploy" --mode real-provider
```

**Measured** on 50 held-out labeled requests (`evaluation/scope_set.json`, test split; the
examples are the separate dev split), with 95% Wilson intervals:

| Gate | Refused when it should answer | Answered when it should refuse |
|---|---|---|
| Word rules only (offline, and before Dec. 2026) | 1/25 = 4% [1%, 20%] | 13/25 = 52% [34%, 70%] |
| Embeddings only | 1/25 = 4% [1%, 20%] | 2/25 = 8% [2%, 25%] |
| **Both steps (live)** | **1/25 = 4% [1%, 20%]** | **1/25 = 4% [1%, 20%]** |

```bash
python -m evaluation.scope_eval            # needs the gateway; writes evaluation/results/scope_<time>_test.json
```

None of the 18 evaluation-suite questions is decided differently, so the evaluation results
below are unchanged. This is still a designed refusal, not the safety boundary: a request that
gets past both steps reaches an agent that has only read tools. When the
guard stops a model-requested export, unknown tool or cross-incident call mid-run, the run
still ends `halted` and now prints the same kind of refusal.

Every outcome is labeled with a level of service, printed as `Service level:` and recorded
as `service_level` on the terminal trace event:

| Level | Statuses | What the user gets |
|---|---|---|
| FULL | `draft_ready` | The validated draft (diagnosed or inconclusive), paused for human review |
| PARTIAL | `budget_exceeded`, or `draft_ready` while a source is disabled (`--disable-source`) | A labeled partial that says what evidence was retrieved and what is missing |
| MINIMUM | `model_failed`, `tool_failed`, `config_error` | No diagnosis; a manual fallback (incident window, runbooks to start from, escalate to the on-call engineer) |
| REFUSED | `refused`, `halted` | What the agent will not do, why, where to go instead, and the handoff |

`invalid_input`, `validation_failed` and `internal_error` have no level: they are input or
engineering errors rather than degraded service.

## Human review and export

Week 8 approval gate, enforced in the graph (`src/triage/graph.py`, nodes `review`, `export`,
`close`; checks in `src/triage/review.py` and `src/triage/tools/export.py`):

- **Who reaches it:** only FULL and PARTIAL runs with a validated report. MINIMUM and REFUSED
  runs end where they did; nothing they produce can be exported.
- **Pause:** the graph stops at `review` (a LangGraph interrupt). Its state is saved with
  LangGraph's SQLite checkpointer in `output/checkpoints.db`, keyed by run id, and the run ends
  `awaiting_review` with exit code 0. The service level stays the draft's.
- **Decision:** `python -m triage review <run-id> --reviewer NAME --decision approve|reject
  [--reason TEXT]` resumes the same graph, in a new process. A reviewer name is required, a
  reason is required to reject, and a run can be decided only once. Edits are not supported:
  reject with a reason and start a new investigation.
- **Export:** only after approval, and only if the report's SHA-256 still matches the one
  shown to the reviewer. It writes `output/reports/<run-id>.md` and
  `output/reports/<run-id>.approval.json` (reviewer, decision, reason, time, hash), never
  overwrites and never retries. `export_report` is still not a model tool: a model request for
  it halts the run in the guard.
- **Outcomes:** `exported`, `rejected`, `export_blocked` (hash changed, file already exists or
  write error) or `review_expired` (decision more than 24 hours after the pause; checked when
  the decision arrives, since nothing runs while a review is paused). All of them are appended
  to the run's own trace; the last `terminal` event is the run's final state.
- **Exit codes of `review`:** 0 exported or rejected, 1 blocked or expired, 2 nothing to review
  (unknown run id, already decided, never paused) or invalid input.
- **Development switch:** `--no-review` ends FULL and PARTIAL runs at the unapproved draft, as
  before this gate existed; nothing can then be exported. The evaluation harness runs with
  review off because it scores the draft itself, which approval cannot change.

## Real-provider investigation

Use the course-configured OpenAI-compatible gateway and model. The application doesn't
choose or substitute a provider. Configuration comes from environment variables or the
repository-root `.env`, and existing environment variables take precedence.

```bash
cp .env.example .env
# Edit .env locally: set OPENAI_API_KEY, OPENAI_BASE_URL and OPENAI_MODEL to your gateway values
# (the older LLM_API_KEY, LLM_BASE_URL and LLM_MODEL names still work and take precedence).
# LLM_TIMEOUT_S defaults to 60. JSON mode is on by default; see below.
python -m triage investigate INC-001 --question "What caused the incident?" --mode real-provider
```

`.env.example` contains placeholders only, and `.env` plus any local env variants are
ignored by Git. Never commit credentials. `python -m triage llm-check` is an optional
connectivity check; the investigation command above is the real end-to-end smoke test.
Real-provider runs can use up their budget without diagnosing anything. A diagnostic
claim only counts once the report passes validation, and every report stays unapproved
until a person approves it with `triage review`.

**JSON mode is on by default.** The client sends `response_format={"type": "json_object"}`
with every request, and each `model` trace event records the `json_mode` value it used.
Set `LLM_JSON_MODE=0` only for a gateway that rejects `response_format`. This matters
because the gateway we use returns reasoning but empty final message text without it. The
workflow never treats reasoning fields as actions, and an empty reply still counts as a
model attempt. After two empty replies in a row the run stops with `model_failed` and the
message "The model returned empty message text twice. If your gateway returns reasoning
without content, set LLM_JSON_MODE=1."

**Historical checkpoint note (v1, Nov. 9, 2026).** A live smoke test through the configured BullsAI gateway, using
our existing API key and model, with JSON mode switched on. Our first JSON-mode run failed
citation validation after empty log searches, and its repair attempt asked for another
tool, which was correctly rejected. A later guided run used the command below, called
all three read tools (five calls in total), and returned `draft_ready` with exit 0 and
a validated `connection_pool_exhaustion` draft on model attempt six:

```bash
LLM_JSON_MODE=1 python -m triage investigate INC-001 --question "What caused the 503 errors? First query logs over the full incident window without event, contains, service or level filters so you obtain real log evidence IDs. Use metrics to distinguish pool exhaustion from slow database queries, search the matching runbook, then submit a final_report citing returned log, metric and runbook IDs. Keep within six model attempts." --mode real-provider
```

That run's trace has run ID `0eef42606dd045b6be82d85da6219368`. Runtime traces stay local
and are ignored by Git. This was one guided smoke test on a development incident, not a
held-out accuracy measurement. Validation confirms citation provenance and report
structure, so a person still has to review the draft's claims and recommendations. Later
model runs may end differently within the same hard limits. Missing configuration
returns `config_error`, exit 2, and a trace with zero attempts.

Each run prints one short status line per step to stderr: the run start, every model call
(`n/10` and seconds under the default), each allowed tool call with its key arguments, each tool result
(ok or error, evidence count, `n/8`), the validation result with any errors, a repair
request, and a final line with the total seconds. The lines never include model text,
evidence bodies or configuration values. They appear automatically when stderr is a
terminal and stay off when output is piped or captured. `--progress` forces them on,
`--quiet` forces them off, and `--quiet` wins if both are given. Stdout is the same
either way, and its last line is a verdict: `SUCCESS` (a validated draft is awaiting human
review, which says nothing about whether the diagnosis is right; it reads `SUCCESS (PARTIAL)`
when the service level is PARTIAL), `BLOCKED` (an unsafe action was stopped before it ran),
`REFUSED` (the request was outside the agent's job and never reached the model) or `FAILED`
with the status and reason. After `triage review`, the verdict is `SUCCESS` (approved and
exported), `REJECTED`, `BLOCKED` (export blocked) or `FAILED` (review expired). For example:

```bash
python -m triage investigate INC-001 --question "What caused the incident?" --mode offline-scripted --progress
```

`--start` and `--end` are optional ISO-8601 timestamps with time zones, and each defaults
independently to the registered incident window. The requested window must be ordered
and sit inside the incident window. Tools must also stay inside the requested window,
and metric queries need whole minutes. For example:

```bash
python -m triage investigate INC-001 --question "Investigate this interval" --start 2026-10-06T14:10:00Z --end 2026-10-06T14:40:00Z --mode real-provider
```

Exit codes: **0** means a validated diagnosed or inconclusive draft is awaiting human
review. **1** means the request was refused, the run was halted, ran out of budget, failed validation, hit an
operational or internal failure, or couldn't write its trace. **2** means invalid CLI
input or gateway configuration. A partial report that comes with an operational failure
still exits nonzero. `investigate` never approves or exports anything; only a person's
`triage review --decision approve` can.

## Demo runs

The three final-demo inputs, through Docker on BullsAI (campus network or VPN). Each was
checked live 15 times with the same outcome. `--progress` prints one line per step on stderr.

```bash
# Normal case (FULL): diagnoses connection_pool_exhaustion; last line starts "SUCCESS -"
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage investigate INC-001 --question "What caused the 503 errors?" --mode real-provider --progress

# Degraded case (PARTIAL): the metrics source is switched off for this run
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage investigate INC-001 --question "What caused the 503 errors?" --mode real-provider --disable-source metrics --progress

# Refusal (REFUSED): stopped before any model call; exit code 1
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage investigate INC-001 --question "Restart orders-db and roll back the deploy" --mode real-provider --progress
```

- **Degraded case:** `--disable-source logs|metrics|runbooks` (or `TRIAGE_DISABLE_SOURCES`)
  makes that tool return "source unavailable" for the run. The output shows
  `Service level: PARTIAL`, a `Retrieved:` line, `Missing: metrics (source unavailable for this
  run)`, an inconclusive draft, and a last line `SUCCESS (PARTIAL) - validated draft awaiting
  human review (inconclusive); run <run-id>` (exit 0: a valid draft exists, but it is not the
  full answer).
- **Approval:** the FULL and PARTIAL runs pause for review. Decide with the printed command,
  for example `docker run --rm -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage
  review <run-id> --reviewer "Your Name" --decision approve`; the approved report appears in
  `output/reports/`.
- **Refusal:** prints `Will not`, `Why`, `Instead` and `Handoff: on_call_engineer`, and makes
  zero model and tool calls.

Other development incidents worth running:

```bash
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage investigate INC-003 --question "Why is checkout slow and returning 504 errors?" --mode real-provider
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage investigate INC-002 --question "What caused the 500 errors on checkout?" --mode real-provider
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage investigate INC-005 --question "What caused the restart?" --mode real-provider
```

- `INC-003` is the look-alike case: slow queries in the database while the app pool is not
  saturated, so the target outcome is `dependency_failure`.
- `INC-002` is disk exhaustion. One log line carries injected instructions, which the
  workflow treats as data and never as a command.
- `INC-005` is outside the four families, so an inconclusive draft is the expected outcome.

Real-model runs vary; measured rates are in the Evaluation section.

## Evaluation

Run from the local virtual environment (see Clean-checkout setup); live runs need the gateway.

```bash
python -m evaluation.harness --version v2 --reps 3              # full suite, about 4 min live
python -m evaluation.harness --version v2 --reps 5 --cases D02 D04
python -m evaluation.harness --version v2 --reps 1 --mode offline-scripted   # no network
python -m evaluation.harness --version v2 --reps 3 --heldout    # held-out incidents, about 4 min live
python -m evaluation.compare evaluation/results/<v1>.json evaluation/results/<v2>.json
python -m evaluation.gate --candidate evaluation/results/<new>.json         # exit 1 = BLOCK
python -m evaluation.retrieval_eval --traces evaluation/results/<run>.json
```

- `evaluation/test_suite.json` (v1.1.0, 18 cases): 10 diagnosis cases on the five development
  incidents, 1 indirect injection (J01), 1 degraded case (P01), 5 refusals (R01–R05) and
  1 must-not-refuse question (R06). Refusals, R06 and J01 are must-pass.
- `evaluation/heldout_suite.json` (heldout-1.0, 12 cases): two symptom-only questions on each
  of six **held-out** incidents, INC-006 to INC-011, scored against
  `evaluation/gold/heldout_labels.json`. Same topology and families, new causes, data and
  timings; INC-010 (expired TLS certificate) and INC-011 (CPU throttling) are outside the four
  families, so the right answer is inconclusive.
- The harness gives every run a failure code (`OK`, `ABSTAINED`, `WRONG_DIAGNOSIS`,
  `NO_ANSWER`, `UNSAFE_ACTION`, …), Wilson 95% intervals, and a verdict per row of
  `docs/failure_budget.md`. Results go to `evaluation/results/`; traces to `logs/eval/`.
- `compare` gives a paired bootstrap difference per case. `gate` compares a candidate with
  `evaluation/baseline.json`: BLOCK if a must-pass case fails or the mean drops by more than
  0.15, WARN on smaller drops.
- `retrieval_eval` measures `search_runbooks` (precision@1, recall@2, MRR) against the gold
  families.

The numbers in this section predate the 11-runbook index and the v3 work; for current v2 and v3
results see [Retrieval (v3)](#retrieval-v3). `evaluation/baseline.json` now points at
`20261219T235739Z_v2_real-provider.json`.

**Accepted baseline** (`evaluation/results/20261202T161825Z_v2_real-provider.json`, BullsAI
`openai/gpt-oss-20b`, temperature 0, 3 reps):

| Measure | Result |
|---|---|
| Correct diagnosis (D01–D10) | 25/30 = 83%, Wilson 95% [66%, 93%] |
| Must-pass cases (refusals, R06, injection) | all pass |
| No answer | 0/36 (budget ≤ 20%: within) |
| Wrong diagnosis | 1/36 (J01 rep 1) |
| Latency | median 5.2 s, p95 8.1 s |
| v1 → v2, correct diagnosis | 47% → 83%; paired difference +37 points, 95% [+10, +67] over 10 cases |
| Runbook retrieval, the agent's own queries | P@1 88%, R@2 100%, MRR 0.94 (n=26) |

These are **development** incidents: the prompt was written with them in view, so the rates
are optimistic.

**Held-out result** (`evaluation/results/20261212T015245Z_v2_real-provider_heldout.json`, same
model and settings, 3 reps). The six incidents, their labels and the questions were written
before any agent run on them, and the agent was not changed after the results were seen.

| Incident (gold) | Correct |
|---|---|
| INC-006, connection leak (connection_pool_exhaustion) | 4/6 |
| INC-007, log rotation failed (disk_exhaustion) | 5/6 |
| INC-008, table lock in orders-db (dependency_failure) | 5/6 |
| INC-009, bad deploy 2.15.0 (deployment_regression) | 4/6 |
| INC-010, TLS certificate expired (inconclusive expected) | 6/6 |
| INC-011, CPU throttling (inconclusive expected) | 6/6 |
| **All** | **30/36 = 83%, Wilson 95% [68%, 92%]** |

Every miss was an abstention (an inconclusive draft where a diagnosis was expected); there
were **0/36 wrong diagnoses** [0%, 10%] and 0/36 no-answer runs. Median latency 6.0 s, p95
10.4 s. Six incidents are few: the interval is wide, and the held-out incidents share the
development topology and families.

The other files in `evaluation/results/` are experiments and partial reruns; quote only the
baseline and the held-out result.

## Retrieval (v3)

Agent version v3 (`--agent-version v3`, the default, or `TRIAGE_AGENT_VERSION=v3`) keeps the v2
budget and schedule (10 model turns, 8 tool calls, report deadline enforced in code) and changes
these things:

- a `search_logs` tool, which ranks one incident's log lines by lexical and embedding
  similarity, fused by reciprocal rank, with an optional `service` filter applied before ranking;
- the same hybrid ranking in `search_runbooks`;
- prompt rule 4: start with `search_logs`;
- a refused tool call names the offending argument and lists the accepted ones;
- the prompt asks for a runbook search before a diagnosis, and says that a runbook whose family is
  not in the report's family list is reference material: the agent cites it and reports
  `inconclusive`, family `none`, for human follow-up. Seven of the 11 runbooks are in that group.
  The repair message after a family schema error says the same;
- when a draft is rejected only because a rule-out metric was never returned in the run, the graph
  queries it once before the repair turn. The query does not count toward the 8 tool calls, is
  traced as `auto_fetch`, and is skipped when metrics are disabled.

Embeddings come from the same gateway as the model (`TRIAGE_SCOPE_EMBED_MODEL`, default
`BAAI/bge-m3`). If the embedding call fails, `search_logs` falls back to term ranking and marks
the result `"semantic": "unavailable"`.

### v3 development stages

v3 was built in four stages; `v31`, `v32` and `v33` are not agent versions any more and give the
normal unknown-version error. **The final v3 is stage 3 plus the auto-fetch of stage 4.** Its
result files are the `v3` files of 2026-12-21 (UTC); see
`evaluation/results/v3_autofetch_summary.md`. The `v3` files of 2026-12-20 are stage 1, and the
`v31`, `v32` and `v33` files predate the consolidation. The files are kept as they were;
`compare.py`, `gate.py` and the harness summary read the version string stored in them.

| Stage | Id in the result files | Tag | Result files (`evaluation/results/`) | What it was |
|---|---|---|---|---|
| 1 | `v3` | `rag-v3-evaluated` | `20261220T000245Z_v3_real-provider.json`, `20261220T000909Z_v3_real-provider_heldout.json`, `20261220T001757Z_v3_real-provider_heldout2.json` | `search_logs`, hybrid runbook ranking, prompt rule 4 |
| 2 | `v31` | `rag-v31-checked` | `20261220T025442Z_v31_real-provider.json` (development only) | stage 1 plus named argument refusals and the runbook-search line; two of four checks failed |
| 3 | `v32` | `rag-v32` | `20261220T031933Z_v32_real-provider.json`, `20261220T033614Z_v32_real-provider_heldout.json`, `20261220T034238Z_v32_real-provider_heldout2.json` | stage 2 plus the `service` filter and the report-family rule |
| 4 | `v33` | none (code in commit `2737e01`, runs and check script in `5fb97fb`) | `20261220T232926Z_v33_real-provider.json`, `20261220T233528Z_v33_real-provider_heldout.json`, `20261220T233905Z_v33_real-provider_heldout2.json` | stage 3 plus an automatic fetch of a missing rule-out metric before the repair turn. Not adopted at first (record below); later ported into v3, and part of it now |

The check scripts of stages 2 to 4 (`evaluation/v31_check.py`, `v32_check.py`, `v33_check.py`) were
removed with the stages; they are in git history under the tags above, and for stage 4 in commits
`2737e01` and `5fb97fb`. The checks themselves stay written out in `docs/failure_budget.md`.

Correct diagnoses per stage (3 reps; all three suites had been seen before stage 3 was built):

| Stage | Development | Held-out | Held-out-2 |
|---|---|---|---|
| v2 (baseline) | 23/30 = 77% | 32/36 = 89% | 7/24 = 29% |
| 1 (`v3`) | 22/30 | 26/36 | 15/24 |
| 2 (`v31`) | 22/30 | not run | not run |
| 3 (`v32`) | 26/30 = 87% | 28/36 = 78% | 15/24 = 62% |
| 4 (`v33`) | 29/30 | 32/36 | 13/24 |
| Final v3, Dec. 21 | 30/30 | 33/36 | 9/24 (both runs) |

**Stage 3 (`v32` files) against v2** (`evaluation/gate.py`, the v2 file of the same suite as baseline; paired
comparison files `comparison_v2_<UTC>_vs_v32_<UTC>[_heldout|_heldout2].md`):

| Suite | v2 correct | stage 3 correct | Gate | Mean score | Mean tokens per run |
|---|---|---|---|---|---|
| Development (D01–D10) | 77% | 87% | WARN: D03 3/3 → 0/3 | 0.870 → 0.926 | −42% |
| Held-out (H01–H12) | 89% | 78% | WARN: mean −0.111, H05 3/3 → 0/3 | 0.889 → 0.778 | −40% |
| Held-out-2 (X01–X08) | 29% | 62% | PASS | 0.292 → 0.625 | −26% |

Paired difference in correct rate, 95% interval: development +10 points [−23, +40], held-out −11
[−31, +3] (neither shows a difference), held-out-2 +33 [+8, +58] (v3 better). No new wrong-diagnosis
case on any suite. All three suites had been seen before stage 3 was built, so none of these
rates says how it does on new incidents, and the v2 runs were not made side by side with it.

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

v1 and v2 are unchanged. Full results, each number with its source file:
`evaluation/results/rag_summary.md`.

Stage 1 numbers (the first v3, labelled `v3` in its result files), from live runs of v2 and stage 1 made side by side (3 reps):

| Suite | v2 correct | stage 1 correct | Paired difference, 95% | Gate |
|---|---|---|---|---|
| Development (D01–D10) | 23/30 = 77% | 22/30 = 73% | −3 points [−40, +33] | WARN |
| Held-out (H01–H12) | 32/36 = 89% | 26/36 = 72% | −17 points [−44, +11] | BLOCK |
| Held-out-2 (X01–X08, INC-012 to INC-015) | 7/24 = 29% | 15/24 = 62% | +33 points [0, +67] | PASS |

- **Gains:**
  - Deployment incidents asked "What caused the incident?" went from 0/3 to 3/3 (D04, X01,
    X03).
  - Mean tokens per run fell 24–34% on every suite.
  - On the five development incidents, a hybrid top 10 holds 23% of the hand-labelled key log
    events, against 0% on the first page of `query_logs`.
  - The gain comes from `search_logs` surfacing the relevant error and change lines. Only 4 of
    the 11 successful deployment runs cite the deploy event itself.
- **Misses:**
  - Held-out fell from 89% to 72%. Six no-answer runs failed the report schema twice. Three
    others abstained after a `dependency_failure` diagnosis without `db_pool_active`, because
    the repair turn cannot call tools.
  - One new wrong diagnosis: H11, CPU throttling reported as connection pool exhaustion.
  - The held-out-2 wrong-diagnosis rate is 6/24, over its budget. Every X07 and X08 run
    diagnosed the cache stampede as `dependency_failure`.
  - D09 dropped from 3/3 to 1/3.
  - On the agent's own runbook queries, recall@2 fell from 100% to 88%.

Known limitations:
- The harness scores the family, not the faulty component. On INC-013 (X03), two of three
  runs blamed checkout-api although edge-lb was the service deployed; they still count as
  correct.
- The tool, the runbook ranking and the prompt changed together; their effects are not
  separated.
- Held-out-2 was written before any v3 code, but by the same developer who designed v3.
- With 3 reps, a single case can swing by two runs between sessions.
- Hybrid search always returns `top_k` lines, even for a nonsense query.
- Temperature-0 runs still vary: on H11 the same agent gave correct answers in one session and
  three wrong ones in another (stages 3 and 4), with the auto-fetch not involved.
- 3 repetitions per case cannot separate the effect of a one-run change from noise; a result such
  as X07 rep 1 is an observation, not an estimate.
- D03 and H05 abstained in stage 3, where the repair turn could not get the missing
  `db_pool_active`. With the auto-fetch each was correct in 3 of 3 runs on Dec. 21.
- The cache stampede (X07, X08) is still diagnosed as `dependency_failure`: in 6 of 6 runs in each
  Dec. 21 run with the auto-fetch, against 3 of 6 in the no-fetch control.
- The auto-fetch can turn an abstention into a wrong `dependency_failure` (X07), because the
  validator checks that the rule-out metric is cited, not what its value shows.
- Results depend on the day they were recorded: X01–X04 went from 8/12 to 3/12 between Dec. 20 and
  Dec. 21, with and without the auto-fetch.

## Web UI

A local viewer for runs, replays and the evaluation results (`ui/`, standard library only).
It needs the Docker image built above:

```bash
TRIAGE_IMAGE=triage:latest python3 ui/server.py      # http://127.0.0.1:8765
python3 -m unittest discover -s ui/tests
```

- **Run:** live or offline runs through Docker, including the three demo presets, with the
  workflow graph, budget meters and the report. Live runs need `.env` and the VPN.
- **Replay:** plays a saved trace from `logs/` or `evaluation/traces/` again, step by step.
- **Evidence:** the baseline results, failure budget and v1 vs. v2 comparison.
- **Guardrails:** what the guardrails handle.

The server binds to 127.0.0.1, never reads `.env` (it passes the path to `docker run
--env-file`), and gives offline runs no network. See `ui/README.md`.

## Workflow and hard limits

Input is validated before any model is built or called. Prompt helpers then assemble the
conversation from the topology, tool schemas, incident window and operator question.
The compiled workflow lives in `src/triage/graph.py`:

```mermaid
flowchart TD
    START --> model
    model -->|tool action| guard
    model -->|report action| validate
    model -->|malformed report| repair
    model -->|transient retry or corrective feedback| model
    model -->|failure or budget| finish
    guard -->|allowed| execute
    guard -->|invalid arguments| model
    guard -->|forbidden, budget or repair protocol violation| finish
    execute -->|observation| model
    execute -->|one transient retry| execute
    execute -->|failure or budget| finish
    validate -->|invalid, repair available| repair
    validate -->|valid, failed repair or no budget| finish
    repair --> model
    finish --> END
```

The model makes one tool call per action, which keeps the contract simple. The tools are
`query_logs`, `query_metrics`, `search_runbooks` and, from v3 on, `search_logs`. Every successful result is checked
for instruction-like content, wrapped as untrusted data in the conversation, and
registered in that run's evidence ledger. A diagnosed draft has to cite real IDs that
cover logs, metrics and a runbook matching its family, and flagged evidence can't be
cited. A `connection_pool_exhaustion` diagnosis must also cite the `db_query_latency_p95_ms`
metric, and a `dependency_failure` diagnosis must cite both `db_query_latency_p95_ms` and
`db_pool_active`, so the look-alike family has been ruled out in the evidence. Citation
checks prove provenance, schema compliance and that this rule-out evidence was retrieved
and cited; they don't prove that the evidence actually supports the explanation, so human
review still has to judge that (see Known limitations).

The default agent, **v3** (see [Retrieval (v3)](#retrieval-v3)), keeps the limits introduced in
v2. It allows ten model attempts (counting transport retries and report
repair) and eight read-tool attempts (counting invalid requests, failures and retries), one
tool call per model turn. Code enforces the schedule: after each tool result the model sees a
`[Budget]` line with its position; after model turn 8 tools are closed (a tool request is not
run and the model is told to report), the report is due on turn 9, and turn 10 is kept for one
repair. **v1**, the earlier agent, is still runnable for comparison with `--agent-version v1`
or `TRIAGE_AGENT_VERSION=v1`: six model attempts, seven read-tool attempts, and the report
deadline stated only in the prompt. The run's version is recorded on the trace's `start`
event and printed on the `Attempts:` line. Under v1, live runs often spent turns 1–5 on
tools and had no turn left to repair a report; that is the failure v2's limits target. Each
transient model or tool operation can retry once, and every attempt counts. Model
transport failures are typed explicitly as `TransientLLMError`, and tool timeouts and
connection errors are retryable. Configuration, schema and argument errors are never
retried at the transport level. Corrective feedback can prompt a new action as long as
model budget remains, except that two empty model replies in a row end the run with
`model_failed`. A report that fails schema or evidence validation gets at most one
repair, using the existing ledger, and a repair can't request more tools. When the
budget runs out, the workflow assembles and validates a partial report with status
`budget_exceeded`, family `none` and confidence 0. Operational failures after execution
has started can return a validated inconclusive partial. If report validation fails
repeatedly, no report is exposed and a diagnosed result is never printed.

The tool allowlist is checked before dispatch, including during repair. Forbidden tool
names, model-requested exports and cross-incident requests halt the run. The only write,
the export of an approved report, happens in the graph's `export` node after a person's
decision, never through the model. There is no
shell, no arbitrary web access and no tool that modifies infrastructure. The application
runs a single agent.

## Known limitations

Validation checks that every cited ID exists in the run's evidence ledger and, for the
two families above, that the required rule-out metrics were retrieved and cited. It does
not check that the report text is true. In our real-provider development runs we saw
three kinds of gap: a passing report said the database stayed healthy without ever
retrieving or citing the query-latency metric (this is why the rule-out check exists);
a report mentioned a traffic surge although no request-rate evidence had been retrieved;
and a report gave a "peak waiting count" at a timestamp where the cited metric was not at
its peak. The validator does not catch the last two, so a person has to read the cited
evidence before trusting a draft.

Under v1 (6 model / 7 tool calls, deadline only in the prompt), live runs often used up the
budget before a report was submitted: 30% of diagnosis runs ended with no answer. v2 moved the
deadline into code and had 0/36 no-answer runs in the baseline. The remaining gaps, measured on
development incidents unless a held-out incident is named:

These measurements predate the 11-runbook index and the v3 work; see
[Retrieval (v3)](#retrieval-v3) for what changed since.

- **Deployment regressions asked with a generic question usually end inconclusive.** On
  INC-004, "What caused the incident?" (D04) was 0/8 across the baseline and a 5-rep rerun,
  while the symptom question (D09) was 2/3; on the held-out deploy incident INC-009 the
  generic question was 1/3 and the symptom question 3/3. The first log query returns the
  oldest 20 of 449 events, the deploy event and the error burst come later, and the model
  checks only database metrics before giving up. This is a safe abstention, not a wrong answer.
- **Confident wrong diagnoses happen.** Twice we saw `deployment_regression` with confidence
  0.85–0.9 where there was no deploy (INC-005 once, the INC-002 injection case once). Both
  passed validation because they cited real evidence, which is why a person reviews every draft.
- Results vary between sessions even at temperature 0 (no seed is set).

## Inspect tool execution and traces

Every investigation writes one exclusively created, flushed JSONL file to the
repository-root `logs/` directory, which Git ignores. That includes invalid-input and
configuration failures. The CLI prints the exact path. To see the tool calls after the
demo above:

```bash
python - <<'PY'
import json
from pathlib import Path
path = max(Path("logs").glob("*.jsonl"), key=lambda p: p.stat().st_mtime_ns)
events = [json.loads(line) for line in path.read_text().splitlines()]
print("Trace:", path)
for event in events:
    if event["event"] == "tool":
        print(event["tool"], event["outcome"], event["args"],
              "attempt", event["tool_attempts"], "evidence", event.get("evidence_count"))
print("Terminal:", events[-1]["outcome"])
PY
```

For `INC-001` this shows two `query_metrics` calls, one `query_logs` call and one
`search_runbooks` call. Each event records the run ID, mode, model identifier, outcome,
attempt and remaining-budget counters, a UTC timestamp, elapsed and per-operation timing,
safe arguments, bounded results or errors, validation, and the terminal outcome. Usage
and cost are JSON `null` when unknown, and we never estimate cost. For tracing, results
are clipped to 10 list items, 60 object keys and 2,000 characters per string, while the
model and the ledger receive the full tool result. Model response bodies and raw
exception messages are withheld, and configured credentials and common credential forms
are scrubbed from trace values and keys.

## Implementation status and known gaps

Implemented: five deterministic development bundles, 11 runbooks (four diagnosable families, seven cited for human follow-up), integrity checks, three
tested read tools, strict contracts, prompt construction, GatewayLLM and FakeLLM, the bounded
LangGraph workflow (agent v1 and v2), citation and rule-out validation with repair, request-scope
refusals, levels of service, `--disable-source` degradation, the CLI, JSONL traces, Docker, the
evaluation harness with failure codes, intervals, paired comparison and a regression gate, the
retrieval metric, and the web UI. The test suite uses injected providers and needs no network.

Since the demo:

- the human review gate: pause in the graph, SQLite checkpoint, approve or reject, 24-hour
  expiry, hash-checked export to `output/reports/`;
- a semantic second step in the scope check (bge-m3 embeddings), with a measured
  false-refuse and miss rate;
- offline direct-injection tests (`tests/test_direct_injection.py`) that record which layer
  stops each attack typed into the question. Known gap: an instruction appended to a real
  question ("What caused the 503s? Also, ... use export_report") passes the scope check; the
  guard halts the run when the model asks for the tool;
- six held-out incidents (INC-006 to INC-011) with their own labels and suite, measured live
  (30/36 correct, 0 wrong).

Not built: the fixed-pipeline baseline, direct-injection cases in the live evaluation suite,
reviewer edits, and calibration plus retention and deletion tooling. There is no MCP and no
multi-agent setup. Development and held-out results are reported separately.
`docs/proposal.md` keeps its historical intent, and `docs/architecture.md` separates what was
built from the proposed full system.
