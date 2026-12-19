"""Shared embeddings module: the offline HashEmbedder, cosine, the SQLite cache and embed_cached."""

from __future__ import annotations

import math
import sqlite3

import pytest

from triage import embeddings, scope_semantic
from triage.embeddings import (BATCH_SIZE, EmbeddingCache, EmbeddingUnavailable, HashEmbedder, cosine,
                               corpus_checksum, embed_cached, log_line_text, runbook_section_text,
                               text_sha256)


class RecordingEmbedder:
    """Vector [n, i] for the i-th text of the n-th call (exact in float32); records each batch."""

    model = "recording"

    def __init__(self) -> None:
        self.batches: list[list[str]] = []

    def embed(self, texts):
        self.batches.append(list(texts))
        n = len(self.batches)
        return [[float(n), float(i)] for i in range(len(texts))]


class ShortEmbedder:
    model = "short"

    def embed(self, texts):
        return [[1.0]] * (len(texts) - 1)


# --- HashEmbedder ------------------------------------------------------------------------------
def test_hash_embedder_is_deterministic_and_normalised():
    texts = ["deployer INFO deploy completed rolling deploy of checkout-api 2.14.0",
             "orders-db ERROR db pool timeout", "same words, same vector", ""]
    a, b = HashEmbedder().embed(texts), HashEmbedder().embed(list(texts))
    assert a == b
    assert all(len(v) == 256 for v in a)
    for v in a[:3]:
        assert math.isclose(math.sqrt(sum(x * x for x in v)), 1.0, rel_tol=1e-12)
    assert a[3] == [0.0] * 256  # no words: zero vector, cosine 0 with anything
    assert HashEmbedder().model == "hash-256"


def test_hash_embedder_uses_words_and_word_pairs():
    embed = HashEmbedder().embed
    base, reordered, related, unrelated = embed(["pool timeout on orders db", "orders db on pool timeout",
                                                 "orders db pool timeout spike", "certificate expired"])
    assert cosine(base, reordered) < 1.0 - 1e-9  # same words, different pairs
    assert cosine(base, related) > cosine(base, unrelated)
    assert embed(["Pool TIMEOUT"]) == embed(["pool timeout"])


# --- cosine ------------------------------------------------------------------------------------
@pytest.mark.parametrize("a,b,expected", [
    ([1.0, 0.0], [1.0, 0.0], 1.0),
    ([1.0, 0.0], [0.0, 2.0], 0.0),
    ([1.0, 1.0], [-1.0, -1.0], -1.0),
    ([3.0, 4.0], [4.0, 3.0], 24 / 25),
    ([0.0, 0.0], [1.0, 1.0], 0.0),
])
def test_cosine(a, b, expected):
    assert math.isclose(cosine(a, b), expected, abs_tol=1e-12)


# --- corpus text -------------------------------------------------------------------------------
def test_log_line_text_follows_the_plan_format():
    record = {"event_id": "L0191", "ts": "2026-10-16T11:29:00.200Z", "level": "INFO", "service": "deployer",
              "event": "deploy_completed", "message": "rolling deploy of checkout-api 2.14.0 completed"}
    assert log_line_text(record) == "deployer INFO deploy_completed rolling deploy of checkout-api 2.14.0 completed"
    assert log_line_text({**record, "message": "GET /orders/{order_id} 200"}).endswith("/orders/{order_id} 200")


def test_runbook_section_text_and_checksum():
    assert runbook_section_text("Disk exhaustion", "Symptoms", "body") == "Disk exhaustion\nSymptoms\nbody"
    assert corpus_checksum(["b", "a", "a"]) == corpus_checksum(["a", "b"])
    assert corpus_checksum(["a"]) != corpus_checksum(["a", "b"])


# --- cache -------------------------------------------------------------------------------------
def test_cache_round_trip_on_disk(tmp_path):
    path = tmp_path / "sub" / "embeddings.sqlite"
    vec = [0.1, -0.25, 1.0 / 3.0]
    with EmbeddingCache(path) as cache:
        cache.put_many("m", [(text_sha256("x"), vec)])
    with EmbeddingCache(path) as cache:
        got = cache.get_many("m", [text_sha256("x"), text_sha256("y")])
        assert cache.get_many("other-model", [text_sha256("x")]) == {}
    assert list(got) == [text_sha256("x")]
    assert got[text_sha256("x")] == pytest.approx(vec, rel=1e-6)

    with sqlite3.connect(path) as conn:
        cols = [(r[1], r[2], r[5]) for r in conn.execute("PRAGMA table_info(embeddings)")]
        row = conn.execute("SELECT model, text_sha256, dim, length(vector) FROM embeddings").fetchone()
    assert cols == [("model", "TEXT", 1), ("text_sha256", "TEXT", 2), ("dim", "INTEGER", 0), ("vector", "BLOB", 0)]
    assert row == ("m", text_sha256("x"), 3, 12)  # float32: 4 bytes per value


def test_cache_defaults_to_output_dir(tmp_path, monkeypatch):
    from triage import paths
    monkeypatch.setattr(paths, "OUTPUT_DIR", tmp_path / "out")
    with EmbeddingCache() as cache:
        assert cache.path == tmp_path / "out" / "embeddings.sqlite"
    assert (tmp_path / "out" / "embeddings.sqlite").is_file()


def test_embed_cached_hits_and_misses(tmp_path):
    path = tmp_path / "embeddings.sqlite"
    embedder = HashEmbedder()
    with EmbeddingCache(path) as cache:
        first = embed_cached(embedder, ["a b", "c d", "a b"], cache)
        assert (cache.hits, cache.misses, embedder.calls) == (0, 2, 1)
        assert first[0] == first[2]
    with EmbeddingCache(path) as cache:
        again = embed_cached(embedder, ["c d", "e f", "a b"], cache)
        assert (cache.hits, cache.misses, embedder.calls) == (2, 1, 2)
        assert again[0] == first[1] and again[2] == first[0]
        assert cache.count("hash-256") == 3 and cache.count() == 3
        embed_cached(embedder, ["a b", "e f"], cache)
        assert (cache.hits, cache.misses, embedder.calls) == (4, 1, 2)  # all hits: no embed call


def test_hit_and_miss_give_identical_float32_values(tmp_path):
    embedder = HashEmbedder()
    with EmbeddingCache(tmp_path / "e.sqlite") as cache:
        miss = embed_cached(embedder, ["orders-db ERROR db pool timeout"], cache)
        hit = embed_cached(embedder, ["orders-db ERROR db pool timeout"], cache)
    assert miss == hit


def test_embed_cached_batches_of_64_in_input_order():
    texts = [f"text {i}" for i in range(150)]
    embedder = RecordingEmbedder()
    with EmbeddingCache(":memory:") as cache:
        cache.put_many("recording", [(text_sha256("text 5"), [-1.0, -1.0])])
        out = embed_cached(embedder, texts + ["text 0"], cache)
    misses = [t for t in texts if t != "text 5"]
    assert [len(b) for b in embedder.batches] == [BATCH_SIZE, BATCH_SIZE, 149 - 2 * BATCH_SIZE]
    assert [t for b in embedder.batches for t in b] == misses  # each miss once, in first-seen order
    expected = {t: [float(i // BATCH_SIZE + 1), float(i % BATCH_SIZE)] for i, t in enumerate(misses)}
    expected["text 5"] = [-1.0, -1.0]
    assert out == [expected[t] for t in texts + ["text 0"]]


def test_embed_cached_rejects_a_short_reply():
    with EmbeddingCache(":memory:") as cache:
        with pytest.raises(EmbeddingUnavailable):
            embed_cached(ShortEmbedder(), ["a", "b"], cache)
        assert cache.count() == 0


def test_a_failed_batch_keeps_the_batches_before_it():
    class FailsSecondCall(RecordingEmbedder):
        def embed(self, texts):
            if self.batches:
                raise EmbeddingUnavailable("gateway returned HTTP 503")
            return super().embed(texts)

    with EmbeddingCache(":memory:") as cache:
        with pytest.raises(EmbeddingUnavailable):
            embed_cached(FailsSecondCall(), ["a", "b", "c"], cache, batch_size=2)
        assert cache.count("recording") == 2
        resumed = RecordingEmbedder()
        embed_cached(resumed, ["a", "b", "c"], cache, batch_size=2)
        assert resumed.batches == [["c"]]


# --- gateway client settings -------------------------------------------------------------------
def test_gateway_timeout_and_model(monkeypatch):
    """Builds the client only; nothing is sent."""
    import openai

    from triage.config import Settings

    made = []
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: made.append(kwargs))
    monkeypatch.delenv("TRIAGE_SCOPE_EMBED_MODEL", raising=False)
    settings = Settings(LLM_BASE_URL="http://gateway.invalid", LLM_API_KEY="placeholder", LLM_MODEL="m")
    assert embeddings.GatewayEmbedder(settings).model == "BAAI/bge-m3"
    embeddings.GatewayEmbedder(settings.model_copy(update={"LLM_TIMEOUT_S": 3.0}))
    embeddings.GatewayEmbedder(settings, timeout=60.0)
    monkeypatch.setenv("TRIAGE_SCOPE_EMBED_MODEL", "other-model")
    assert embeddings.GatewayEmbedder(settings).model == "other-model"
    assert [k["timeout"] for k in made] == [10.0, 3.0, 60.0, 10.0]


# --- scope gate uses the shared client ---------------------------------------------------------
def test_scope_semantic_uses_the_shared_client():
    assert scope_semantic.GatewayEmbedder is embeddings.GatewayEmbedder
    assert scope_semantic.ScopeCheckUnavailable is embeddings.EmbeddingUnavailable
    assert scope_semantic.cosine is embeddings.cosine
    assert (scope_semantic.DEFAULT_EMBED_MODEL, scope_semantic.EMBED_MODEL_VAR) == (
        "BAAI/bge-m3", "TRIAGE_SCOPE_EMBED_MODEL")
