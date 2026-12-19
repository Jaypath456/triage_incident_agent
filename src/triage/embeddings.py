"""Text embeddings shared by the scope gate and retrieval.

- `GatewayEmbedder` calls the OpenAI-compatible embeddings endpoint on the configured gateway
  (default model BAAI/bge-m3). It is the client the semantic scope gate has always used.
- `HashEmbedder` is a deterministic, offline stand-in for tests and offline mode: hashed word and
  word-pair features, L2-normalised. It has no notion of meaning beyond shared words.
- `EmbeddingCache` keeps vectors in SQLite, keyed by (model, sha256(text)), so the corpus is
  embedded once (scripts/build_embeddings.py) and only queries are embedded at call time.

The text builders (`log_line_text`, `runbook_section_text`) fix what is embedded for each log line
and runbook section. The cache is keyed by that text, so the build script and the retrieval tools
must both use them.

One environment variable, TRIAGE_SCOPE_EMBED_MODEL, sets the gateway embedding model for both
retrieval and the scope gate.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import sqlite3
import struct
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from triage import paths

DEFAULT_EMBED_MODEL = "BAAI/bge-m3"
EMBED_MODEL_VAR = "TRIAGE_SCOPE_EMBED_MODEL"
EMBED_TIMEOUT_S = 10.0

HASH_DIM = 256
HASH_MODEL = f"hash-{HASH_DIM}"
BATCH_SIZE = 64
CACHE_NAME = "embeddings.sqlite"

_WORD_RE = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class EmbeddingUnavailable(Exception):
    """The embedding call failed; the message is safe to trace (no provider text)."""


# --------------------------------------------------------------------------- #
# Embedders                                                                   #
# --------------------------------------------------------------------------- #
class GatewayEmbedder:
    """OpenAI-compatible embeddings client on the same gateway. The key stays in the client."""

    def __init__(self, settings: Any | None = None, model: str | None = None,
                 timeout: float | None = None) -> None:
        """`timeout` is in seconds. Left out, it is the run-time limit: EMBED_TIMEOUT_S, or
        LLM_TIMEOUT_S if that is shorter."""
        from openai import OpenAI

        from triage.config import require_llm_settings

        settings = settings or require_llm_settings()
        self.model = model or os.environ.get(EMBED_MODEL_VAR, "").strip() or DEFAULT_EMBED_MODEL
        if timeout is None:
            timeout = min(EMBED_TIMEOUT_S, settings.LLM_TIMEOUT_S)
        self._client = OpenAI(base_url=settings.LLM_BASE_URL, api_key=settings.LLM_API_KEY,
                              timeout=timeout, max_retries=0)

    def embed(self, texts: list[str]) -> list[list[float]]:
        import openai

        try:
            response = self._client.embeddings.create(model=self.model, input=texts)
        except openai.APITimeoutError:
            raise EmbeddingUnavailable("embedding request timed out") from None
        except openai.APIConnectionError:
            raise EmbeddingUnavailable("could not connect to the gateway") from None
        except openai.APIStatusError as exc:  # provider text can quote the key; keep only the code
            raise EmbeddingUnavailable(f"gateway returned HTTP {exc.status_code}") from None
        vectors = [d.embedding for d in sorted(response.data, key=lambda d: d.index)]
        if len(vectors) != len(texts):
            raise EmbeddingUnavailable("gateway returned the wrong number of vectors")
        return vectors


def _feature(name: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(name.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % dim, (1.0 if value >> 63 else -1.0)


class HashEmbedder:
    """Deterministic fake: each word and each adjacent word pair adds +-1 to a hashed slot.

    Texts that share words point the same way; nothing else is captured. A text with no words
    gets the zero vector, whose cosine with anything is 0.
    """

    def __init__(self, dim: int = HASH_DIM) -> None:
        self.dim = dim
        self.model = f"hash-{dim}"
        self.calls = 0

    def _vector(self, text: str) -> list[float]:
        words = _WORD_RE.findall(text.lower())
        features = [f"w:{w}" for w in words] + [f"p:{a} {b}" for a, b in zip(words, words[1:])]
        vec = [0.0] * self.dim
        for name in features:
            slot, sign = _feature(name, self.dim)
            vec[slot] += sign
        norm = math.sqrt(sum(x * x for x in vec))
        return [x / norm for x in vec] if norm else vec

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [self._vector(t) for t in texts]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return dot / norm if norm else 0.0


# --------------------------------------------------------------------------- #
# Corpus text                                                                 #
# --------------------------------------------------------------------------- #
def log_line_text(record: Mapping[str, Any]) -> str:
    """The embedded text of one log line: '{service} {level} {event} {message}', unchanged.
    Splitting snake_case is left to the lexical side (the runbook tokenizer)."""
    return f"{record['service']} {record['level']} {record['event']} {record['message']}"


def runbook_section_text(title: str, section: str, body: str) -> str:
    """The embedded text of one runbook section: title and section name, then the body."""
    return f"{title}\n{section}\n{body}"


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def corpus_checksum(texts: Iterable[str]) -> str:
    """SHA-256 over the sorted, distinct text hashes, one per line."""
    hashes = sorted({text_sha256(t) for t in texts})
    return hashlib.sha256("\n".join(hashes).encode("ascii")).hexdigest()


# --------------------------------------------------------------------------- #
# Cache                                                                       #
# --------------------------------------------------------------------------- #
def default_cache_path() -> Path:
    # Read at call time so tests can point OUTPUT_DIR at a temporary directory.
    return Path(paths.OUTPUT_DIR) / CACHE_NAME


def _pack(vector: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def _unpack(blob: bytes, dim: int) -> list[float]:
    return list(struct.unpack(f"<{dim}f", blob))


class EmbeddingCache:
    """Vectors stored as little-endian float32, keyed by (model, sha256(text)).

    `hits` and `misses` count distinct texts looked up through embed_cached.
    Pass ":memory:" for a cache that is never written to disk.
    """

    _SCHEMA = ("CREATE TABLE IF NOT EXISTS embeddings ("
               "model TEXT NOT NULL, text_sha256 TEXT NOT NULL, dim INTEGER NOT NULL, "
               "vector BLOB NOT NULL, PRIMARY KEY (model, text_sha256))")
    _CHUNK = 500  # stays under SQLite's limit on query parameters

    def __init__(self, path: str | Path | None = None) -> None:
        target = default_cache_path() if path is None else path
        if str(target) != ":memory:":
            Path(target).parent.mkdir(parents=True, exist_ok=True)
        self.path = target
        self._conn = sqlite3.connect(str(target))
        self._conn.execute(self._SCHEMA)
        self._conn.commit()
        self.hits = 0
        self.misses = 0

    def get_many(self, model: str, hashes: Sequence[str]) -> dict[str, list[float]]:
        found: dict[str, list[float]] = {}
        unique = list(dict.fromkeys(hashes))
        for i in range(0, len(unique), self._CHUNK):
            chunk = unique[i:i + self._CHUNK]
            marks = ",".join("?" * len(chunk))
            rows = self._conn.execute(
                f"SELECT text_sha256, dim, vector FROM embeddings WHERE model = ? AND text_sha256 IN ({marks})",
                [model, *chunk])
            for digest, dim, blob in rows:
                found[digest] = _unpack(blob, dim)
        return found

    def put_many(self, model: str, items: Iterable[tuple[str, Sequence[float]]]) -> None:
        self._conn.executemany(
            "INSERT OR REPLACE INTO embeddings (model, text_sha256, dim, vector) VALUES (?, ?, ?, ?)",
            [(model, digest, len(vec), _pack(vec)) for digest, vec in items])
        self._conn.commit()

    def count(self, model: str | None = None) -> int:
        if model is None:
            return self._conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
        return self._conn.execute("SELECT COUNT(*) FROM embeddings WHERE model = ?", [model]).fetchone()[0]

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> EmbeddingCache:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def embed_cached(embedder: Embedder, texts: Sequence[str], cache: EmbeddingCache,
                 batch_size: int = BATCH_SIZE) -> list[list[float]]:
    """Vectors for `texts` in input order. Distinct misses are embedded in batches of
    `batch_size`, each batch stored as soon as it returns, so a failure keeps earlier batches.

    Every vector returned has been through float32 storage, so a hit and a miss give the
    same numbers. Raises EmbeddingUnavailable when the embedder fails.
    """
    digests = [text_sha256(t) for t in texts]
    found = cache.get_many(embedder.model, digests)
    first_text: dict[str, str] = {}
    for digest, text in zip(digests, texts):
        first_text.setdefault(digest, text)
    missing = [d for d in first_text if d not in found]
    cache.hits += len(first_text) - len(missing)
    cache.misses += len(missing)

    for i in range(0, len(missing), batch_size):
        batch = missing[i:i + batch_size]
        vectors = embedder.embed([first_text[d] for d in batch])
        if len(vectors) != len(batch):
            raise EmbeddingUnavailable("embedder returned the wrong number of vectors")
        cache.put_many(embedder.model, zip(batch, vectors))
        for digest, vec in zip(batch, vectors):
            found[digest] = _unpack(_pack(vec), len(vec))
    return [found[d] for d in digests]


@dataclass(frozen=True)
class Semantic:
    """What a run hands to a hybrid tool. Either part is None when embeddings cannot be used."""

    embedder: Embedder | None = None
    cache: EmbeddingCache | None = None
