# Retrieval upgrade: Claude Code prompts, one per phase

Paste one prompt at a time. After each report, check it, commit it yourself, then move
on. For phases 2, 4 and 5, switch to plan mode (Shift+Tab) first.

---

## Phase 1: Embedding client and SQLite cache

```
Read CLAUDE.md and docs/rag_plan.md fully. Then read src/triage/scope_semantic.py,
src/triage/config.py, src/triage/tools/runbooks.py and tests/test_scope_semantic.py.

Phase 1 only: plan section 2.4.

1. Create src/triage/embeddings.py:
   - the Embedder protocol;
   - GatewayEmbedder, moved out of scope_semantic.py and unchanged in behaviour;
   - HashEmbedder, a deterministic fake: hashed word and word-pair features, 256 dims,
     L2-normalised;
   - cosine(a, b);
   - EmbeddingCache, an SQLite store at output/embeddings.sqlite with table
     (model, text_sha256, dim, vector BLOB float32), primary key (model, text_sha256);
   - embed_cached(embedder, texts, cache), which embeds misses in batches of 64 and
     returns the vectors in input order.
2. Make scope_semantic.py import GatewayEmbedder and cosine from embeddings.py. Its
   behaviour and its tests must not change.
3. scripts/build_embeddings.py:
   - fills the cache for every log line of every incident and every runbook section,
     using the line text format from plan section 2.2;
   - prints the counts, the model, and a SHA-256 over the sorted text hashes;
   - --dry-run uses HashEmbedder.
   I will run the real build myself.
4. Make sure .gitignore already covers output/; if not, tell me rather than editing it.
5. Tests:
   - HashEmbedder is deterministic and normalised;
   - cosine;
   - cache round trip, hit and miss counts, batch order;
   - scope_semantic still passes;
   - build_embeddings --dry-run on the fixtures.

End-of-phase report, then stop.
```

---

## Phase 2: New runbooks (plan mode first)

```
Phase 2 only: plan section 2.5.

1. Add the seven runbooks listed in the plan to runbooks/, in exactly the format and
   with the required sections of the existing four, version 1.0.
   - Make them realistic for the checkout-v1 topology (read fixtures/topology.json),
     using metric and event names that exist in the fixtures where they fit.
   - Each "Distinguish from" section must say how to tell it apart from the nearest of
     the original four families.
   - Do not copy sentences from the existing runbooks.
2. Extend the runbook family type so these new families load. Keep the report's
   Family literal (the four plus out_of_scope) unchanged.
3. Validator: a runbook whose family is not one of the four may be cited in an
   inconclusive report and never in a diagnosed one. Add an error message for repair.
4. Run evaluation/retrieval_eval.py as it is now (lexical) against all 11 runbooks.
   Save the result as a new file next to the old one, and print P@1, R@2 and MRR for
   both query sets.
5. Tests:
   - all 11 runbooks parse;
   - ids are unique;
   - search_runbooks still returns the right family for each original family's own
     title;
   - the new validator rule, both ways.

End-of-phase report, then stop. Include the new lexical numbers next to the old ones.
```

---

## Phase 3: Held-out-2 incidents and key-event labels

```
Phase 3 only: plan sections 2.6 and 3 (key_events.json only).
This must be finished and committed before any v3 code exists.

1. Extend scripts/generate_fixtures.py with INC-012 to INC-015 as designed in the plan
   table, using the same style as the existing incident scripts: a fixed seed per
   incident and hand-scripted story events.
   - Mark them held-out in the manifest the same way INC-006 to INC-011 are marked.
   - Regenerate, and make sure --check passes and INC-001 to INC-011 are byte-identical
     to before.
2. evaluation/gold/heldout2_labels.json, in the same format as heldout_labels.json.
3. evaluation/heldout2_suite.json: two cases per incident (the generic question "What
   caused the incident?" plus one symptom question), ids X01 to X08, must_pass false.
4. evaluation/gold/key_events.json for INC-001 to INC-005: the 2–5 log event ids a
   responder must see, each with a one-line reason.
5. Make sure no agent tool, prompt or runtime code can read evaluation/gold/; add a
   test that checks this, as the existing gold labels have.
6. Tests for the new fixtures: the checksums and the manifest entries.

End-of-phase report, then stop. List every key event and the story of each new
incident so I can check them by hand before committing.
```

---

## Phase 4: Hybrid runbook retrieval (plan mode first)

```
Phase 4 only: plan sections 2.1 (version entry only), 2.3 and 3 (runbooks).

1. config.py: add agent version v3 to AGENT_BUDGETS with the same budget as v2 and the
   fields the plan needs (for example retrieval="hybrid", tools including search_logs).
   - v1 and v2 must behave exactly as before.
   - search_logs itself comes in phase 5; for now v3 differs only in runbook ranking.
2. Add reciprocal rank fusion (k = 60) in a small shared module, with ties broken by
   evidence id.
3. search_runbooks:
   - Under v3, rank sections by fusing the lexical rank and the embedding rank. It
     gets the embedder and cache passed in from the run, never as a model argument.
   - If the embedding fails, use lexical alone and record "semantic": "unavailable".
4. retrieval_eval.py: add --method lexical|embedding|hybrid and --embedder
   gateway|hash. Results go to a new file named with the method.
5. Tests:
   - fusion maths;
   - v2 ranking unchanged;
   - v3 with HashEmbedder;
   - the unavailable fallback;
   - the method flag.

End-of-phase report, then stop. Tell me the exact commands to run the gateway
retrieval eval for all three methods.
```

---

## Phase 5: search_logs and agent v3 (plan mode first)

```
Phase 5 only: plan sections 2.1, 2.2, 3 (logs) and 6.

1. src/triage/tools/search_logs.py, exactly as in plan section 2.2:
   - the argument model with extra="forbid";
   - hybrid ranking over the run's incident only;
   - results in time order with their component ranks;
   - normal log evidence ids;
   - wrap_untrusted and flag_evidence applied;
   - the lexical fallback.
2. Register it as a read tool, available only when the run's agent version is v3.
   - Under v1 and v2, the guard must treat it as an unknown tool and halt, as before.
   - It counts toward max_tool_calls and is refused after tools close.
   - It gets the incident scope and window checks.
3. llm.py: under v3 only, change rule 4 as the plan says and add the tool to the tool
   list. v1 and v2 prompts must be byte-identical to before; add a test for that.
4. fake_llm.py: a scripted v3 run that uses search_logs and reaches draft_ready.
5. retrieval_eval.py: add the log evaluation from plan section 3.
   - Report recall@10 and first-key MRR for lexical, embedding, hybrid and the "first
     query_logs page" baseline.
   - Use the HashEmbedder offline; gateway when asked.
6. CLI and harness: --agent-version v3 works everywhere v2 does.
7. Tests: everything listed in plan section 6.

End-of-phase report, then stop. Include the offline (HashEmbedder) log retrieval
numbers, labelled as offline.
```

---

## Phase 6: Live run plan

```
Phase 6 only: plan section 4. Do not run anything that needs the gateway.

1. Add the v3 addendum to docs/failure_budget.md with the targets from plan section 4.
   Date it. Do not change the existing text.
2. Make sure evaluation/harness.py accepts --suite evaluation/heldout2_suite.json with
   the heldout2 labels, and that compare.py and gate.py work for v2 vs v3 files.
   Add tests if anything changed.
3. Write docs/rag_runs.md: the exact Docker commands, in order, for:
   - building the embedding cache;
   - the retrieval evals for all methods (runbooks and logs);
   - the harness runs from plan section 4, steps 1–4;
   - the comparisons and the gate.
   Include where each result file lands and a rough run count.

End-of-phase report, then stop.
```

After this phase, run the commands in `docs/rag_runs.md` yourself, since they need your
`.env`, then continue.

---

## Phase 7: Results, UI and docs

```
Phase 7 only. The live result files are now in evaluation/results/.

1. Read the new result files and write evaluation/results/rag_summary.md:
   - retrieval tables (runbooks and logs, per method);
   - v2 vs v3 on development, held-out and held-out-2, with Wilson intervals and the
     paired bootstrap;
   - the targeted cases D04, D09, H07, H08 and X01 to X04;
   - tokens and latency;
   - each failure budget row, marked within, not shown or over.
   Every number must name its source file. Report misses as plainly as gains.
2. UI: show search_logs results with their lexical and embedding ranks in the Evidence
   view, add the tool to the Guardrails view, and add v3 to the version selector. Run
   the ui tests.
3. README: a short "Retrieval (v3)" section with what changed, the headline numbers,
   and the known limitations. docs/architecture.md: add search_logs to the tools table
   and the where-each-limit-lives table.

End-of-phase report, then stop.
```
