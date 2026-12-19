"""search_runbooks under v3: fused lexical and embedding ranks, offline with the HashEmbedder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from triage import graph
from triage.config import AGENT_BUDGETS
from triage.embeddings import EmbeddingCache, EmbeddingUnavailable, HashEmbedder, Semantic, cosine
from triage.fusion import reciprocal_rank_fusion
from triage.tools import runbooks as rb
from triage.tools.runbooks import load_runbooks, search_runbooks, search_runbooks_hybrid

POOL_QUERY = "timed out waiting for a connection from pool"

# Recorded from the lexical ranking before v3 was added: (total_matched, [(id, section, score)]).
V2_RANKING = {
    POOL_QUERY: (10, [("RB:connection-pool-exhaustion@1.0", "How to confirm", 46.795),
                      ("RB:dependency-failure@1.0", "How to confirm", 12.034),
                      ("RB:thread-pool-saturation@1.0", "How to confirm", 9.769),
                      ("RB:deployment-regression@1.0", "How to confirm", 7.293)]),
    "Elevated 503 responses on checkout-api": (11, [
        ("RB:deployment-regression@1.0", "How to confirm", 16.024),
        ("RB:disk-exhaustion@1.0", "How to confirm", 13.717),
        ("RB:connection-pool-exhaustion@1.0", "Symptoms", 13.487),
        ("RB:memory-leak@1.0", "How to confirm", 11.094)]),
    "errors after a deploy": (8, [("RB:deployment-regression@1.0", "How to confirm", 28.336),
                                  ("RB:cache-stampede@1.0", "How to confirm", 7.29),
                                  ("RB:slow-query-regression@1.0", "How to confirm", 6.614),
                                  ("RB:memory-leak@1.0", "How to confirm", 5.789)]),
    "qwzx flurb": (0, []),
}


class Broken(HashEmbedder):
    def embed(self, texts):
        raise EmbeddingUnavailable("embedding request timed out")


class Buggy(HashEmbedder):
    def embed(self, texts):
        raise RuntimeError("provider text that must not surface")


@pytest.fixture
def semantic():
    with EmbeddingCache(":memory:") as cache:
        yield Semantic(HashEmbedder(), cache)


class Script:
    """A scripted model: one search_runbooks call, then an inconclusive report."""

    model = "scripted"

    def __init__(self, **args):
        self.args = args or {"query": POOL_QUERY}
        self.seen: list[str] = []

    def complete(self, messages):
        self.seen = [m["content"] for m in messages]
        if len(messages) == 2:
            return json.dumps({"type": "tool_call", "tool": "search_runbooks", "args": self.args})
        return json.dumps({"type": "final_report", "report": {
            "incident_id": "INC-001", "status": "inconclusive", "family": "none", "summary": "Unclear.",
            "root_cause": "Not established.", "confidence": 0.2}})


def run(tmp_path: Path, llm, version: str, **kwargs):
    out = graph.investigate("INC-001", "What caused the errors?", llm=llm, mode="offline-scripted",
                            trace_dir=tmp_path, agent_version=version, **kwargs)
    events = [json.loads(line) for line in out.trace_path.read_text().splitlines()]
    return out, [e for e in events if e["event"] == "tool"]


def test_v3_has_the_v2_budget_and_adds_retrieval_settings():
    v1, v2, v3 = (AGENT_BUDGETS[v] for v in ("v1", "v2", "v3"))
    assert (v3.max_model_turns, v3.max_tool_calls, v3.enforce_schedule) == (10, 8, True)
    assert (v1.retrieval, v2.retrieval, v3.retrieval) == ("lexical", "lexical", "hybrid")
    assert v1.tools == v2.tools and v3.tools == (*v2.tools, "search_logs")


@pytest.mark.parametrize("query", V2_RANKING)
def test_lexical_ranking_is_unchanged(query):
    result = search_runbooks(query, top_k=4)
    got = [(e.evidence_id, e.data["section"], e.data["score"]) for e in result.evidence]
    assert (result.total_matched, got) == V2_RANKING[query]


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_older_versions_never_build_an_embedder(version, tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("embeddings must not be used")

    monkeypatch.setattr(graph, "HashEmbedder", forbidden)
    monkeypatch.setattr(graph, "GatewayEmbedder", forbidden)
    monkeypatch.setattr(graph, "EmbeddingCache", forbidden)
    out, [event] = run(tmp_path, Script(), version)
    assert out.status == "draft_ready"
    assert "semantic" not in event["result"]


def test_hybrid_fuses_section_ranks(semantic):
    books = load_runbooks()
    vectors = rb.section_vectors(books, semantic.embedder, semantic.cache)
    [query_vector] = semantic.embedder.embed([POOL_QUERY])
    keys = [(b.evidence_id, i) for b in books for i in range(len(rb.REQUIRED_SECTIONS))]
    by_cosine = sorted(keys, key=lambda k: (-round(cosine(query_vector, vectors[keys.index(k)]), 9), k))
    fused = reciprocal_rank_fusion([rb._lexical_sections(POOL_QUERY, books), by_cosine])
    expected: dict[str, tuple[str, float]] = {}
    for (evidence_id, i), score in fused:
        expected.setdefault(evidence_id, (rb.REQUIRED_SECTIONS[i], round(score, 5)))

    result = search_runbooks_hybrid(semantic, POOL_QUERY, top_k=4)
    got = [(e.evidence_id, (e.data["section"], e.data["score"])) for e in result.evidence]
    assert got == list(expected.items())[:4]
    assert got[0][0] == "RB:connection-pool-exhaustion@1.0"
    assert result.total_matched == len(books) and result.truncated
    assert "semantic" not in result.model_dump()


def test_hybrid_is_deterministic_and_ranks_without_a_lexical_match(semantic):
    first = search_runbooks_hybrid(semantic, "qwzx flurb")
    assert len(first.evidence) == 2
    assert first == search_runbooks_hybrid(semantic, "qwzx flurb")


def test_hybrid_keeps_arguments_and_data_keys(semantic):
    lexical = search_runbooks(POOL_QUERY, top_k=1)
    hybrid = search_runbooks_hybrid(semantic, query=POOL_QUERY, top_k=1)
    assert set(hybrid.evidence[0].data) == set(lexical.evidence[0].data)
    for bad in ({"query": "  "}, {"query": POOL_QUERY, "top_k": 9}, {"query": POOL_QUERY, "semantic": None}):
        result = search_runbooks_hybrid(semantic, **bad)
        assert not result.ok and result.error


@pytest.mark.parametrize("embedder", [None, Broken(), Buggy()], ids=["none", "unavailable", "error"])
def test_unavailable_embedding_falls_back_to_lexical(embedder):
    with EmbeddingCache(":memory:") as cache:
        result = search_runbooks_hybrid(Semantic(embedder, cache), POOL_QUERY, top_k=4)
    lexical = search_runbooks(POOL_QUERY, top_k=4)
    assert result.ok and result.evidence == lexical.evidence
    assert result.model_dump()["semantic"] == "unavailable"
    assert "provider text" not in result.model_dump_json()


def test_v3_run_uses_hybrid_ranking(tmp_path, semantic):
    llm = Script()
    out, [event] = run(tmp_path, llm, "v3")
    expected = search_runbooks_hybrid(semantic, POOL_QUERY)
    assert out.status == "draft_ready" and out.state["agent_version"] == "v3"
    assert "semantic" not in event["result"]
    assert [e["evidence_id"] for e in event["result"]["evidence"]] == [e.evidence_id for e in expected.evidence]
    assert [e["data"]["score"] for e in event["result"]["evidence"]] == [e.data["score"] for e in expected.evidence]
    assert '"semantic"' not in llm.seen[-1]


@pytest.mark.parametrize("fault", ["embedder", "cache", "construction"])
def test_v3_run_records_unavailable_and_completes(fault, tmp_path, monkeypatch):
    kwargs = {}
    if fault == "embedder":
        kwargs["retrieval_embedder"] = Broken()
    elif fault == "cache":  # a directory where the cache file should be
        (tmp_path / "out" / "embeddings.sqlite").mkdir(parents=True)

        class Other:  # not a HashEmbedder, so the run opens the file cache
            model = "other"

            def embed(self, texts):
                return HashEmbedder().embed(texts)

        kwargs.update(retrieval_embedder=Other(), output_dir=tmp_path / "out")
    else:
        def refuse():
            raise ValueError("no gateway")

        monkeypatch.setattr(graph, "HashEmbedder", refuse)
    llm = Script()
    out, [event] = run(tmp_path, llm, "v3", **kwargs)
    assert out.status == "draft_ready"
    assert event["result"]["semantic"] == "unavailable"
    assert '{"semantic": "unavailable"}' in llm.seen[-1]
    lexical = search_runbooks(POOL_QUERY)
    assert [e["evidence_id"] for e in event["result"]["evidence"]] == [e.evidence_id for e in lexical.evidence]


@pytest.mark.parametrize("review", [False, True])
def test_v3_file_cache_is_filled_for_a_non_hash_embedder(review, tmp_path):
    class Wrapper:
        model = "other"
        embed = HashEmbedder().embed

    out, [event] = run(tmp_path, Script(), "v3", retrieval_embedder=Wrapper(), output_dir=tmp_path / "out",
                       review=review)
    assert out.status == ("awaiting_review" if review else "draft_ready")
    assert "semantic" not in event["result"]
    with EmbeddingCache(tmp_path / "out" / "embeddings.sqlite") as cache:
        assert cache.count("other") == 5 * len(load_runbooks())  # sections only, not the query


def test_model_cannot_pass_the_retrieval_context(tmp_path):
    llm = Script(query=POOL_QUERY, semantic="mine")
    out, tools = run(tmp_path, llm, "v3")
    assert tools == [] and out.status == "draft_ready"
    assert "Tool refused" in llm.seen[-1]


def test_real_provider_mode_uses_the_gateway_embedder(tmp_path, monkeypatch):
    class Gateway:
        model = "gateway-model"

    monkeypatch.setattr(graph, "GatewayEmbedder", Gateway)
    semantic = graph._open_semantic("real-provider", None, tmp_path)
    assert isinstance(semantic.embedder, Gateway)
    assert semantic.cache.path == tmp_path / "embeddings.sqlite"
    semantic.cache.close()
    offline = graph._open_semantic("offline-scripted", None, tmp_path)
    assert isinstance(offline.embedder, HashEmbedder) and offline.cache.path == ":memory:"
    offline.cache.close()
