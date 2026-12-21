#!/usr/bin/env python3
"""Fill the embedding cache for every log line of every registered incident and every runbook
section, so that retrieval only has to embed the query at call time. The runbook sections agent
version v4 extends with runbooks/distinguish_v4.json are embedded in their v4 form as well.

Usage (from the repository root):
    python scripts/build_embeddings.py              # gateway model; needs the LLM settings
    python scripts/build_embeddings.py --dry-run    # offline HashEmbedder, nothing written
    python scripts/build_embeddings.py --cache PATH # another cache file
    --timeout SECONDS (default 60) and --batch-size N (default 32) tune the gateway requests.

The cache defaults to output/embeddings.sqlite. Texts already cached for the model are not
embedded again, so a run that stops part way can be repeated. The corpus checksum is a SHA-256
over the sorted, distinct text hashes: the same fixtures and runbooks always give the same value.
"""

from __future__ import annotations

import argparse
import sys

from triage import fixtures_store
from triage.embeddings import (EmbeddingCache, EmbeddingUnavailable, GatewayEmbedder, HashEmbedder,
                               corpus_checksum, embed_cached, log_line_text, runbook_section_text)
from triage.errors import ConfigError
from triage.tools.runbooks import load_runbooks, load_runbooks_v4

# Bulk requests get more time than the run-time query embedding, and smaller batches.
DEFAULT_TIMEOUT_S = 60.0
DEFAULT_BATCH_SIZE = 32

DOCKER_HELP = """\
real build in Docker (output/ is not part of the image, so mount it to keep the cache):
  docker build -t triage .
  docker run --rm --env-file .env -v "$PWD/output:/app/output" \\
      --entrypoint python triage scripts/build_embeddings.py
"""


def _positive(kind):
    def parse(text: str):
        value = kind(text)
        if not 0 < value < float("inf"):
            raise argparse.ArgumentTypeError(f"must be a positive number, got {text!r}")
        return value
    parse.__name__ = kind.__name__  # argparse names the type in its error message
    return parse


def corpus() -> tuple[dict[str, int], list[str]]:
    """(counts, texts): every log line of every incident, every runbook section, then the v4 form
    of each section that the v4 "Distinguish from" additions change."""
    texts: list[str] = []
    incidents = fixtures_store.load_manifest().incidents
    for entry in incidents:
        _entry, logs, _metrics = fixtures_store.load_bundle(entry.incident_id)
        texts.extend(log_line_text(record) for record in logs)
    log_lines = len(texts)
    books = load_runbooks()
    for book in books:
        texts.extend(runbook_section_text(book.title, name, body) for name, body in book.sections.items())
    sections = len(texts) - log_lines
    for old, new in zip(books, load_runbooks_v4(), strict=True):
        texts.extend(runbook_section_text(new.title, name, body) for name, body in new.sections.items()
                     if body != old.sections[name])
    counts = {"incidents": len(incidents), "log_lines": log_lines, "runbooks": len(books),
              "runbook_sections": sections, "v4_sections": len(texts) - log_lines - sections,
              "texts": len(texts), "distinct_texts": len(set(texts))}
    return counts, texts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog=DOCKER_HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true",
                        help="use the offline HashEmbedder and an in-memory cache unless --cache is given")
    parser.add_argument("--cache", help="cache file (default: output/embeddings.sqlite)")
    parser.add_argument("--timeout", type=_positive(float), default=DEFAULT_TIMEOUT_S, metavar="SECONDS",
                        help="time limit for each embedding request (default: %(default)g)")
    parser.add_argument("--batch-size", type=_positive(int), default=DEFAULT_BATCH_SIZE, metavar="N",
                        help="texts per embedding request (default: %(default)d)")
    args = parser.parse_args(argv)

    if args.dry_run:
        embedder = HashEmbedder()
        cache_path = args.cache or ":memory:"
    else:
        try:
            embedder = GatewayEmbedder(timeout=args.timeout)
        except ConfigError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        cache_path = args.cache

    counts, texts = corpus()
    with EmbeddingCache(cache_path) as cache:
        try:
            embed_cached(embedder, texts, cache, batch_size=args.batch_size)
        except EmbeddingUnavailable as exc:
            print(f"error: {exc} (batches already embedded are kept; run again to resume)", file=sys.stderr)
            return 1
        stored = cache.count(embedder.model)
        hits, misses, where = cache.hits, cache.misses, cache.path

    print(f"model: {embedder.model}{' (dry run)' if args.dry_run else ''}")
    print(f"cache: {where}")
    print(f"incidents: {counts['incidents']}  log lines: {counts['log_lines']}")
    print(f"runbooks: {counts['runbooks']}  sections: {counts['runbook_sections']}")
    print(f"v4 extended sections: {counts['v4_sections']}")
    print(f"texts: {counts['texts']}  distinct: {counts['distinct_texts']}")
    print(f"cache hits: {hits}  embedded: {misses}  stored for model: {stored}")
    print(f"corpus sha256: {corpus_checksum(texts)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
