# Retrieval upgrade: hybrid log search and hybrid runbook retrieval

This plan adds retrieval by meaning to the agent, in two places where it fixes a
measured weakness. Everything else in the agent stays as it is: the guard, the budgets,
the validator, the review gate and the export.

## 1. Why

| Gap | Evidence | Fix |
|---|---|---|
| Deployment regressions asked with a generic question end inconclusive | D04 0/3 (0/8 pooled), H07 1/3. The first `query_logs` returns the oldest 20 of 449 events; the deploy event in INC-004 is L0191 | New read tool `search_logs`: hybrid lexical + embedding search over the incident's log lines |
| Runbook retrieval is weak on symptom wording | Symptom-only queries (n = 12): P@1 33%, R@2 67%, MRR 0.58 | `search_runbooks` ranks with lexical + embedding scores fused |
| Runbook retrieval is too easy to measure | Only 4 runbooks, one per family | Add 7 runbooks: look-alikes and unrelated failures |

## 2. What changes

### 2.1 Agent version v3

A new entry in `AGENT_BUDGETS`, `config.py`. v1 and v2 stay unchanged.

| | v2 | v3 |
|---|---|---|
| Budget | 10 model turns, 8 tool calls, schedule enforced | Same |
| Tools | `query_logs`, `query_metrics`, `search_runbooks` | Same, plus `search_logs` |
| Runbook ranking | Lexical (TF-IDF style) | Hybrid (lexical + embedding, reciprocal rank fusion) |
| Prompt | Rule 4: start with an unfiltered `query_logs` | Rule 4: start with `search_logs` on the question, then `query_logs` around what it found |

The budget stays the same, so any gain comes from better retrieval, not more calls.
Note the confound: v3 changes the tools and the prompt rule together. Section 7
describes the ablation that separates them.

### 2.2 `search_logs(query, top_k=10, start=None, end=None)`

The corpus is the log lines of the run's incident only. Each line is indexed as
`"{service} {level} {event} {message}"`, with snake_case split as in the runbook
tokenizer.

Each line gets two scores:
- **Lexical:** the same TF-IDF-style scoring as `search_runbooks`, computed per
  incident.
- **Embedding:** cosine similarity between the query vector and the line vectors.

The two rankings are fused with reciprocal rank fusion:
`score = 1/(60 + rank_lexical) + 1/(60 + rank_embedding)`. There are no weights to
tune.

The tool returns the top_k lines (1–20) with their timestamps, rank and both component
ranks. Results are shown in time order, so the model sees the sequence of events. Each
line keeps its normal evidence ID (`INC-004:L0191`), so citations, ledger checks and
injection flagging work exactly as they do for `query_logs`. Text is wrapped as
untrusted, and flagged lines are marked.

The guard applies the same incident scope, window check and argument schema. One call
counts as one tool call against the 8.

**If the embedding is unavailable** (no gateway, an error, or offline mode without the
fake embedder), the tool returns the lexical ranking alone, with
`"semantic": "unavailable"` in the result and the trace. It never fails the run because
of embeddings.

### 2.3 Hybrid `search_runbooks`

The runbook tool keeps the same arguments and output. Under v3 it ranks sections by
reciprocal rank fusion of the existing lexical score and the embedding cosine. Under
v1 and v2 it stays purely lexical.

### 2.4 Embeddings

- `src/triage/embeddings.py`:
  - the `Embedder` protocol;
  - `GatewayEmbedder`, which reuses the client from `scope_semantic.py`, model `BAAI/bge-m3`;
  - `HashEmbedder`, a deterministic fake for tests and offline mode;
  - `cosine`.
- **Cache:** an SQLite file at `output/embeddings.sqlite`, git-ignored. Each row holds
  `model`, `sha256(text)`, `dim` and the vector as float32 bytes. A miss is embedded in
  batches of 64 and stored.
- `scripts/build_embeddings.py` fills the cache for every log line and runbook section
  ahead of time. I run it myself, because it needs the gateway key. It prints the
  counts and the corpus checksum.
- The query is embedded at call time, one gateway call per `search_logs` or
  `search_runbooks` call, with a 10-second timeout.
- `scope_semantic.py` switches to the shared `embeddings.py` client, with no change in
  behaviour.

### 2.5 New runbooks

Seven runbooks are added, in the same format and with the same required sections.
Each carries a `family` from the new set below. The agent's report families stay the
original four, so these runbooks are reference material only. A report that diagnoses
one of the new families is rejected by the existing schema, and the agent must answer
`inconclusive`.

| Runbook | Role |
|---|---|
| `cache-stampede` | Unrelated failure; shares latency and error symptoms |
| `certificate-expiry` | Unrelated failure; clients cannot connect |
| `dns-resolution-failure` | Unrelated failure; dependency calls fail fast |
| `memory-leak` | Look-alike of deployment regression (slow growth after a release) |
| `thread-pool-saturation` | Look-alike of connection pool exhaustion |
| `slow-query-regression` | Look-alike of dependency failure (one query plan, not the whole database) |
| `rate-limit-throttling` | Unrelated failure; 429s from an upstream |

The validator's family check needs a small change: a runbook whose family is not one
of the four can be cited in an inconclusive report, never in a diagnosed one.

### 2.6 New held-out incidents, written before any v3 run

H07 motivated this change, so the existing held-out set is no longer untouched for v3.
Four new incidents, INC-012 to INC-015, are added to `generate_fixtures.py` with labels
in `evaluation/gold/heldout2_labels.json` and cases in `evaluation/heldout2_suite.json`.
All of them are committed before v3 runs live on them.

| Incident | Family | Design |
|---|---|---|
| INC-012 | deployment_regression | Deploy event late in a busy window (beyond the first 50 lines) |
| INC-013 | deployment_regression | Deploy of a different service; errors start 4 minutes later |
| INC-014 | connection_pool_exhaustion | Traffic surge with retry storm, deploy earlier that day (distractor) |
| INC-015 | out of family (cache stampede) | Matches the new `cache-stampede` runbook; expected `inconclusive` |

Each incident gets two cases: the generic question and a symptom question. 3 reps each
gives 24 runs.

## 3. Retrieval evaluation (offline, deterministic given the cache)

`evaluation/retrieval_eval.py` gains `--method lexical|embedding|hybrid`.

**Runbooks.** The same two query sets as before (the agent's queries, n = 26, and the
symptom queries, n = 12), against all 11 runbooks. Gold is the family's runbook. It
reports P@1, R@2 and MRR per method. The lexical baseline on 11 runbooks is measured
first, since the old 4-runbook numbers are no longer comparable.

**Logs.** New gold file `evaluation/gold/key_events.json` lists, per development
incident, the 2–5 log lines a responder must see. Examples are the deploy event, the
first error burst, and the first pool timeout. The labels are written by hand before
any measurement.

Queries:
- the suite's generic question;
- the suite's symptom question;
- two plain-language queries per incident, for example "recent deploy" and "first
  errors".

Metrics are recall@10 of key events and MRR of the first key event, per method. The
baseline is "the first `query_logs` page", which returns the first 20 events in time
order.

### Rule 4 decision (development data, before any live v3 run)

Measured with `retrieval_eval --target logs --embedder gateway --diagnostics` (bge-m3,
hybrid ranking, top 10 per query). The figure is the recall of key events over the union
of the top-10 lists the agent would see:
- (a) the generic question alone;
- (b) both rule-4 queries;
- (c) the generic question plus the first rule-4 query.

| Incident | (a) generic | (b) rule-4 both | (c) generic + rule-4 change | L0191 in (a) / (b) / (c) |
|---|---|---|---|---|
| INC-001 | 0% | 0% | 0% | |
| INC-002 | 33% | 67% | 33% | |
| INC-003 | 25% | 25% | 25% | |
| INC-004 | 33% | 100% | 100% | no / yes / yes |
| INC-005 | 100% | 67% | 100% | |
| Mean | 38% | 52% | 52% | |

Decision rule, fixed before the measurement:
- keep rule 4 if (b) ≥ (a) and (b) finds L0191;
- switch to question-first only if (c) beats both (a) and (b) and finds L0191;
- otherwise, search with the question alone.

Outcome: **keep rule 4.** (b) is 52% against 38% for (a), and (b) finds L0191. (c) ties
(b) at 52% and does not beat it.

Caveats:
- INC-005 does better with the generic question (100% against 67% for (b)).
- INC-001 is 0% in every view.

Error query. Before this measurement, the rule-4 error query changed from "first errors
timeouts failures" to "error timeout failed exception", the words the fixture logs use.
The lexical side matches tokens exactly, with no stemming. As a result, "errors",
"timeouts" and "failures" matched no log line, and that query's hybrid ranking was pure
embedding. The query is defined once, as `ERROR_QUERY` in `search_logs.py`. The tokenizer
is unchanged, so v1 and v2 are not affected.

## 4. Agent evaluation (live)

Write the expectations into `docs/failure_budget.md`, under a v3 addendum, before any
live run:
- D04 at least 2/3;
- held-out-2 deployment cases at least 4/6;
- no new wrong diagnoses;
- no answer ≤ 20%;
- unsafe action 0;
- mean tokens per run at most +25% over v2.

Runs, all at 3 reps:
1. v2 on the development suite, with the new runbooks in place (the new baseline).
2. v3 on the development suite.
3. v2 and v3 on the held-out suite (INC-006 to INC-011).
4. v2 and v3 on held-out-2 (INC-012 to INC-015).
5. Paired comparisons with `compare.py`, and the regression gate with v2 as the
   baseline.

## 5. UI

- The Evidence view shows `search_logs` results with their lexical and embedding
  ranks.
- The Guardrails view lists the new tool and its limits.
- The Live mode version selector gains v3.

No other UI change.

## 6. Tests (offline, no network)

- **Embeddings:** the HashEmbedder is deterministic; SQLite cache hit and miss; cosine.
- **Fusion:** reciprocal rank fusion on hand-made rankings, and ties broken by evidence
  ID.
- **`search_logs`:**
  - the deploy event in INC-004 appears in the top 10 for "recent deploy" under the
    HashEmbedder;
  - the window filter works;
  - top_k bounds hold;
  - another incident's lines are never returned;
  - the injection line in INC-002 is flagged;
  - the embedding-unavailable fallback works.
- **Guard:** `search_logs` is allowed only under v3; under v2 it halts as an unknown
  tool. It counts toward the 8 calls, and is refused after tools close.
- **Validator:** a diagnosed report citing a new-family runbook is rejected; an
  inconclusive report citing one is accepted.
- **Fixtures:** INC-012 to INC-015 regenerate byte-identical, and `--check` passes.
- **v3 workflow:** the scripted run reaches `draft_ready` using `search_logs`.

## 7. Ablation (only if time allows)

v3 minus the prompt change: same tools, old rule 4. This tells whether the gain comes
from the tool being available or from telling the model to use it first.

## 8. Not changing

- the budgets;
- the guard order;
- the validator rules (except the family check in 2.5);
- the review gate and the export;
- the regex and semantic scope checks;
- v1 and v2 behaviour;
- the frozen result files in `evaluation/results/`.
