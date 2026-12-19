"""Week 4: retrieval quality of search_runbooks, measured against the gold incident families.
v3: retrieval quality of search_logs, measured against hand-labelled key log events.

    python -m evaluation.retrieval_eval [--method lexical|embedding|hybrid] [--embedder gateway|hash]
                                        [--traces evaluation/results/<file>.json]
    python -m evaluation.retrieval_eval --target logs [--embedder gateway|hash] [--diagnostics]

Two query sets, both scored on the four in-scope incidents (INC-005 has no relevant runbook):
  symptom  incident titles and the suite's diagnosis questions: symptom words only, no family names.
           Deterministic; the hardest case, because symptoms (5xx errors) are shared across families.
  agent    the search_runbooks queries the agent actually sent during a live evaluation run. They are
           read from that run's traces, or replayed from an earlier retrieval result file.

Methods: lexical (the v1/v2 ranking), embedding (best section cosine) and hybrid (the v3 ranking).
embedding and hybrid need vectors: from the gateway (LLM settings required), or from the offline
HashEmbedder, which only checks the plumbing. Query vectors are cached too, so a rerun is identical.
If embedding fails, nothing is written.

Metrics: precision@1 (the correct runbook is ranked first), recall@2 (it is in the default top_k=2),
and MRR (mean reciprocal rank). INC-005 is reported separately: retrieval always returns the best
lexical match, so "nothing relevant" is handled downstream (the validator requires the cited
runbook's family to equal the report family, so an irrelevant runbook cannot support a diagnosis).

Logs (--target logs). Gold is evaluation/gold/key_events.json: 2-5 key lines per development
incident. Four queries per incident: the suite's generic question, the suite's symptom question, and
the two plain queries in PLAIN_LOG_QUERIES, and the two queries v3 prompt rule 4 prescribes when the
question names no symptom (kind "rule4"); the plain and rule4 queries are the same for every
incident. All four log methods are
scored in one run over the full incident window: first_page (time order, what the first unfiltered
query_logs call returns), lexical, embedding and hybrid (the search_logs ranking). Metrics: recall@10
of the key events and MRR of the first key event (1/rank of the best-ranked key event, 0 if none).

--diagnostics prints, and writes nothing: per query, how many of hybrid's top 10 are not in
embedding's top 10 and how many lines have a lexical score of 0; per incident (INC-001 to INC-005),
the key-event recall of what the agent sees: a) the generic question alone, b) the union of the two
rule-4 queries' top 10, c) the union of the generic question and the first rule-4 query.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from triage.embeddings import (Embedder, EmbeddingCache, EmbeddingUnavailable, GatewayEmbedder,
                               HashEmbedder, Semantic, embed_cached)
from triage.errors import ConfigError
from triage.fixtures_store import load_bundle
from triage.paths import REPO_ROOT
from triage.tools import search_logs as sl
from triage.tools.runbooks import (Runbook, load_runbooks, rank, rank_embedding, rank_hybrid,
                                   section_vectors)

EVAL_DIR = REPO_ROOT / "evaluation"
RESULTS_DIR = EVAL_DIR / "results"
METHODS = ("lexical", "embedding", "hybrid")
GATEWAY_TIMEOUT_S = 60.0  # offline measurement: more patient than the run-time query embedding

Ranker = Callable[[str], list[tuple[float, str, Runbook]]]


def gold_families() -> dict[str, str]:
    labels = json.loads((EVAL_DIR / "gold" / "dev_labels.json").read_text())["labels"]
    return {g["incident_id"]: g["family"] for g in labels}


def lexical_ranker(query: str) -> list[tuple[float, str, Runbook]]:
    return rank(query, load_runbooks())


def make_ranker(method: str, embedder: Embedder | None = None,
                cache: EmbeddingCache | None = None) -> Ranker:
    """The ranking function for one method. The other two methods need `embedder` and `cache`."""
    if method == "lexical":
        return lexical_ranker
    books = load_runbooks()
    vectors = section_vectors(books, embedder, cache)

    def ranker(query: str) -> list[tuple[float, str, Runbook]]:
        [query_vector] = embed_cached(embedder, [query], cache)
        if method == "embedding":
            return rank_embedding(books, query_vector, vectors)
        return rank_hybrid(query, books, query_vector, vectors)

    return ranker


def rank_of(query: str, family: str, ranker: Ranker = lexical_ranker) -> int | None:
    """1-based rank of the first runbook of `family`, or None if it is not returned."""
    for i, (_, _, book) in enumerate(ranker(query), 1):
        if book.family == family:
            return i
    return None


def metrics(ranks: list[int | None]) -> dict[str, Any]:
    n = len(ranks)
    if n == 0:
        return {"n": 0}
    return {"n": n,
            "precision_at_1": round(sum(r == 1 for r in ranks) / n, 4),
            "recall_at_2": round(sum(r is not None and r <= 2 for r in ranks) / n, 4),
            "mrr": round(statistics.mean(1 / r if r else 0.0 for r in ranks), 4)}


def symptom_queries() -> list[tuple[str, str]]:
    manifest = json.loads((REPO_ROOT / "fixtures" / "manifest.json").read_text())
    suite = json.loads((EVAL_DIR / "test_suite.json").read_text())["cases"]
    dev = {g["incident_id"] for g in json.loads((EVAL_DIR / "gold" / "dev_labels.json").read_text())["labels"]}
    # Development incidents only: the Week 4 measurement; held-out incidents are not used here.
    queries = [(i["incident_id"], i["title"]) for i in manifest["incidents"] if i["incident_id"] in dev]
    queries += [(c["incident_id"], c["question"]) for c in suite if c["kind"] == "diagnosis"]
    return queries


def agent_queries(results_file: Path) -> list[tuple[str, str]]:
    data = json.loads(results_file.read_text())
    if "runs" not in data:  # an earlier retrieval result: replay the queries it scored
        return [(row["incident_id"], row["query"]) for row in data["agent"]["rows"]]
    out = []
    for run in data["runs"]:
        for line in (REPO_ROOT / run["trace"]).read_text().splitlines():
            event = json.loads(line)
            if event["event"] == "guard" and event["outcome"] == "allowed" and event.get("tool") == "search_runbooks":
                out.append((run["incident_id"], event["args"]["query"]))
    return out


def evaluate(queries: list[tuple[str, str]], gold: dict[str, str],
             ranker: Ranker = lexical_ranker) -> dict[str, Any]:
    rows = []
    for incident, query in queries:
        family = gold[incident]
        if family == "out_of_scope":
            continue
        rows.append({"incident_id": incident, "query": query, "family": family, "rank": rank_of(query, family, ranker)})
    per_incident = {inc: metrics([r["rank"] for r in rows if r["incident_id"] == inc])
                    for inc in sorted({r["incident_id"] for r in rows})}
    return {"overall": metrics([r["rank"] for r in rows]), "per_incident": per_incident, "rows": rows}


# --------------------------------------------------------------------------- #
# Logs                                                                        #
# --------------------------------------------------------------------------- #
LOG_METHODS = ("first_page", "lexical", "embedding", "hybrid")
PLAIN_LOG_QUERIES = ("recent deploy", "first errors")
LOG_RECALL_K = 10


def key_events() -> dict[str, list[str]]:
    data = json.loads((EVAL_DIR / "gold" / "key_events.json").read_text())
    return {inc["incident_id"]: [e["event_id"] for e in inc["key_events"]] for inc in data["incidents"]}


def log_queries(incidents: list[str]) -> list[tuple[str, str, str]]:
    """(incident_id, kind, query): generic and symptom questions from the suite, then the plain ones."""
    suite = json.loads((EVAL_DIR / "test_suite.json").read_text())["cases"]
    out = []
    for inc in incidents:
        questions = [c["question"] for c in suite if c["kind"] == "diagnosis" and c["incident_id"] == inc]
        if len(questions) != 2:
            raise ValueError(f"{inc}: expected a generic and a symptom diagnosis case, got {len(questions)}")
        out += [(inc, "generic", questions[0]), (inc, "symptom", questions[1])]
        out += [(inc, "plain", q) for q in PLAIN_LOG_QUERIES]
        out += [(inc, "rule4", q) for q in sl.RULE4_QUERIES]
    return out


def log_metrics(ranking: list[str], keys: list[str], k: int = LOG_RECALL_K) -> dict[str, float]:
    """recall@k of the key events and reciprocal rank of the first key event in `ranking`."""
    top = set(ranking[:k])
    first = next((i for i, key in enumerate(ranking, 1) if key in keys), None)
    return {"recall_at_10": round(sum(key in top for key in keys) / len(keys), 4),
            "first_key_rr": round(1 / first, 4) if first else 0.0}


def log_rankings(query: str, logs: list[dict[str, Any]], semantic: Semantic,
                 vectors: list[list[float]]) -> dict[str, list[str]]:
    """The ranking of every log method for one query (event ids, best first)."""
    lexical = sl.lexical_ranking(query, logs)
    [query_vector] = embed_cached(semantic.embedder, [query], semantic.cache)
    embedding = sl.embedding_ranking(query_vector, logs, vectors)
    first_page = [r["event_id"] for r in sorted(logs, key=lambda r: (r["ts"], r["event_id"]))]
    return {"first_page": first_page, "lexical": lexical, "embedding": embedding,
            "hybrid": sl.hybrid_ranking(lexical, embedding)}


def _mean_log_metrics(rows: list[dict[str, Any]], method: str) -> dict[str, Any]:
    picked = [r["methods"][method] for r in rows]
    return {"n": len(picked),
            "recall_at_10": round(statistics.mean(m["recall_at_10"] for m in picked), 4),
            "first_key_mrr": round(statistics.mean(m["first_key_rr"] for m in picked), 4)}


def evaluate_logs(semantic: Semantic) -> dict[str, Any]:
    gold = key_events()
    rows = []
    for inc in sorted(gold):
        _entry, logs, _ = load_bundle(inc)
        vectors = sl.line_vectors(logs, semantic)
        for _inc, kind, query in log_queries([inc]):
            ranked = log_rankings(query, logs, semantic, vectors)
            rows.append({"incident_id": inc, "kind": kind, "query": query,
                         "methods": {m: log_metrics(ranked[m], gold[inc]) for m in LOG_METHODS}})
    kinds = sorted({r["kind"] for r in rows})
    return {"overall": {m: _mean_log_metrics(rows, m) for m in LOG_METHODS},
            "per_kind": {k: {m: _mean_log_metrics([r for r in rows if r["kind"] == k], m) for m in LOG_METHODS}
                         for k in kinds},
            "per_incident": {inc: {m: _mean_log_metrics([r for r in rows if r["incident_id"] == inc], m)
                                   for m in LOG_METHODS} for inc in sorted(gold)},
            "rows": rows}


# --------------------------------------------------------------------------- #
# Logs diagnostics (--diagnostics): printed only, never written               #
# --------------------------------------------------------------------------- #
AGENT_VIEW_INCIDENTS = ("INC-001", "INC-002", "INC-003", "INC-004", "INC-005")
WATCH_EVENT = ("INC-004", "L0191")  # the deploy-complete line D04 needs


def fusion_check(ranked: dict[str, list[str]], n_lines: int, k: int = LOG_RECALL_K) -> dict[str, Any]:
    """How far hybrid's top k moves from embedding's top k, and how many lines the lexical side scores."""
    hybrid_top, embedding_top = ranked["hybrid"][:k], ranked["embedding"][:k]
    return {"lines": n_lines, "lexical_matched": len(ranked["lexical"]),
            "lexical_zero": n_lines - len(ranked["lexical"]),
            "top_k_differ": len(set(hybrid_top) - set(embedding_top)),
            "top_k_same_order": hybrid_top == embedding_top}


def union_recall(rankings: list[list[str]], keys: list[str], k: int = LOG_RECALL_K) -> dict[str, Any]:
    """Recall of the key events over the union of the top k of each ranking."""
    seen = set().union(*(r[:k] for r in rankings))
    return {"lines": len(seen), "found": [key for key in keys if key in seen],
            "recall": round(sum(key in seen for key in keys) / len(keys), 4)}


def diagnose_logs(semantic: Semantic) -> dict[str, Any]:
    """Per query: the fusion check. Per incident: what the agent sees from the generic question and
    the rule-4 queries (hybrid top 10 each): a) generic alone, b) both rule-4 queries, c) generic
    plus the first rule-4 query."""
    gold = key_events()
    fusion, view = [], {}
    for inc in sorted(gold):
        _entry, logs, _ = load_bundle(inc)
        vectors = sl.line_vectors(logs, semantic)
        hybrid: dict[tuple[str, str], list[str]] = {}
        for _inc, kind, query in log_queries([inc]):
            ranked = log_rankings(query, logs, semantic, vectors)
            hybrid[(kind, query)] = ranked["hybrid"]
            fusion.append({"incident_id": inc, "kind": kind, "query": query, **fusion_check(ranked, len(logs))})
        if inc not in AGENT_VIEW_INCIDENTS:
            continue
        generic = next(r for (kind, _q), r in hybrid.items() if kind == "generic")
        change, error = (hybrid[("rule4", q)] for q in sl.RULE4_QUERIES)
        view[inc] = {"a_generic": union_recall([generic], gold[inc]),
                     "b_rule4_both": union_recall([change, error], gold[inc]),
                     "c_generic_change": union_recall([generic, change], gold[inc])}
    return {"fusion": fusion, "agent_view": view}


def print_diagnostics(diag: dict[str, Any], embedder_model: str) -> None:
    print(f"diagnostics target=logs embedder={embedder_model} (nothing written)")
    print(f"\nFusion check: hybrid top {LOG_RECALL_K} vs embedding top {LOG_RECALL_K}")
    print(f"{'incident':8s} {'kind':7s} {'lines':>5s} {'lex>0':>5s} {'lex=0':>5s} {'differ':>6s} {'same order':>10s}  query")
    for r in diag["fusion"]:
        print(f"{r['incident_id']:8s} {r['kind']:7s} {r['lines']:5d} {r['lexical_matched']:5d} {r['lexical_zero']:5d} "
              f"{r['top_k_differ']:6d} {str(r['top_k_same_order']):>10s}  {r['query']}")
    with_lex = [r for r in diag["fusion"] if r["lexical_matched"]]
    print(f"queries with any lexical match: {len(with_lex)}/{len(diag['fusion'])}; of those, hybrid top "
          f"{LOG_RECALL_K} differs from embedding in {sum(r['top_k_differ'] > 0 for r in with_lex)}; "
          f"queries with no lexical match where they differ: "
          f"{sum(r['top_k_differ'] > 0 for r in diag['fusion'] if not r['lexical_matched'])}")

    inc_w, event_w = WATCH_EVENT
    print(f"\nAgent view (hybrid, top {LOG_RECALL_K} per query, union recall of key events)")
    labels = {"a_generic": "a) generic", "b_rule4_both": "b) rule4 both", "c_generic_change": "c) generic+rule4[0]"}
    print(f"{'incident':8s} " + "  ".join(f"{v:>26s}" for v in labels.values()))
    for inc, views in diag["agent_view"].items():
        cells = []
        for key in labels:
            v = views[key]
            mark = (" " + event_w + ("+" if event_w in v["found"] else "-")) if inc == inc_w else ""
            cells.append(f"{v['recall']:>5.0%} ({v['lines']:2d} lines){mark}".rjust(26))
        print(f"{inc:8s} " + "  ".join(cells))
    for key, label in labels.items():
        mean = statistics.mean(v[key]["recall"] for v in diag["agent_view"].values())
        print(f"mean {label:20s} {mean:.0%}")
    print(f"({event_w}+ / {event_w}-: the {inc_w} deploy line is / is not in that view)")


def _open_embedder(kind: str) -> tuple[Embedder, EmbeddingCache]:
    if kind == "hash":
        return HashEmbedder(), EmbeddingCache(":memory:")
    return GatewayEmbedder(timeout=GATEWAY_TIMEOUT_S), EmbeddingCache()


def main_logs(embedder_kind: str, diagnostics: bool = False) -> int:
    cache = None
    try:
        embedder, cache = _open_embedder(embedder_kind)
        if diagnostics:
            print_diagnostics(diagnose_logs(Semantic(embedder, cache)), embedder.model)
            return 0
        result: dict[str, Any] = {
            "created_utc": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
            "target": "logs", "embedder": embedder.model, "plain_queries": list(PLAIN_LOG_QUERIES),
            "rule4_queries": list(sl.RULE4_QUERIES),
            "logs": evaluate_logs(Semantic(embedder, cache))}
    except (ConfigError, EmbeddingUnavailable) as exc:
        print(f"error: {exc} (no result file written)", file=sys.stderr)
        return 1
    finally:
        if cache is not None:
            cache.close()

    out = RESULTS_DIR / f"retrieval_logs_{embedder_kind}_{result['created_utc']}.json"
    with out.open("x", encoding="utf-8") as fh:  # never replace an earlier result
        fh.write(json.dumps(result, indent=1) + "\n")
    logs = result["logs"]
    print(f"target=logs embedder={result['embedder']} queries={len(logs['rows'])}")
    for scope, table in [("overall", logs["overall"]), *logs["per_kind"].items()]:
        cells = "  ".join(f"{m}: R@10={v['recall_at_10']:.0%} MRR={v['first_key_mrr']:.2f}" for m, v in table.items())
        print(f"{scope:8s} n={table['hybrid']['n']:2d}  {cells}")
    print(f"Written: {out.relative_to(REPO_ROOT) if out.is_relative_to(REPO_ROOT) else out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=["runbooks", "logs"], default="runbooks",
                        help="runbooks: search_runbooks (default); logs: search_logs, all log methods at once")
    parser.add_argument("--method", choices=METHODS, default=None,
                        help="runbook ranking to score (default: lexical); not used with --target logs")
    parser.add_argument("--embedder", choices=["gateway", "hash"], default="gateway",
                        help="vectors for embedding and hybrid (default: gateway)")
    parser.add_argument("--traces", type=Path,
                        help="a live results file, or an earlier retrieval file, whose agent queries to score")
    parser.add_argument("--diagnostics", action="store_true",
                        help="logs only: print the fusion check and the agent view; write nothing")
    args = parser.parse_args(argv)
    if args.target == "logs":
        if args.method is not None or args.traces is not None:
            parser.error("--method and --traces apply to --target runbooks only")
        return main_logs(args.embedder, args.diagnostics)
    if args.diagnostics:
        parser.error("--diagnostics applies to --target logs only")
    args.method = args.method or "lexical"
    gold = gold_families()

    embedder = cache = None
    try:
        if args.method != "lexical":
            if args.embedder == "hash":
                embedder, cache = HashEmbedder(), EmbeddingCache(":memory:")
            else:
                embedder, cache = GatewayEmbedder(timeout=GATEWAY_TIMEOUT_S), EmbeddingCache()
        ranker = make_ranker(args.method, embedder, cache)
        result: dict[str, Any] = {
            "created_utc": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
            "method": args.method, "embedder": embedder.model if embedder else None,
            "runbooks": len(load_runbooks()), "symptom": evaluate(symptom_queries(), gold, ranker)}
        if args.traces:
            queries = agent_queries(args.traces)
            result["agent"] = evaluate(queries, gold, ranker)
            result["agent"]["source"] = str(args.traces)
    except (ConfigError, EmbeddingUnavailable) as exc:
        print(f"error: {exc} (no result file written)", file=sys.stderr)
        return 1
    finally:
        if cache is not None:
            cache.close()

    name = args.method if embedder is None else f"{args.method}_{args.embedder}"
    out = RESULTS_DIR / f"retrieval_{name}_{result['created_utc']}.json"
    with out.open("x", encoding="utf-8") as fh:  # never replace an earlier result
        fh.write(json.dumps(result, indent=1) + "\n")
    print(f"method={args.method} embedder={result['embedder'] or '-'} runbooks={result['runbooks']}")
    for name in ("symptom", "agent"):
        if name in result:
            m = result[name]["overall"]
            print(f"{name:8s} n={m['n']:3d}  P@1={m['precision_at_1']:.0%}  R@2={m['recall_at_2']:.0%}  MRR={m['mrr']:.2f}")
            for inc, pm in result[name]["per_incident"].items():
                print(f"         {inc}  n={pm['n']:2d}  P@1={pm['precision_at_1']:.0%}  MRR={pm['mrr']:.2f}")
    print(f"Written: {out.relative_to(REPO_ROOT) if out.is_relative_to(REPO_ROOT) else out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
