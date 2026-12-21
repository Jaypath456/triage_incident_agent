"""search_runbooks tool: ranked runbook passages."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, StrictInt, ValidationError, field_validator, model_validator

from triage import paths
from triage.embeddings import (Embedder, EmbeddingCache, Semantic, cosine, embed_cached,
                               runbook_section_text)
from triage.errors import RunbookError
from triage.fusion import reciprocal_rank_fusion
from triage.paths import safe_join
from triage.schemas import DegradedToolResult, Evidence, StrictModel, ToolResult
from triage.tools.common import format_validation_error

TOOL_NAME = "search_runbooks"
DESCRIPTION = (
    "Search the versioned runbooks by keywords (symptoms, metric names, log event types, "
    "error text). Returns up to top_k runbooks ranked by term overlap, each with its best-"
    "matching section excerpt. Cite results as RB:<id>@<version>."
)
# v3: sections are ranked by fused lexical and embedding ranks.
HYBRID_DESCRIPTION = (
    "Search the versioned runbooks by keywords or a plain description (symptoms, metric names, "
    "log event types, error text). Returns up to top_k runbooks ranked by combined term and "
    "meaning similarity, each with its best-matching section excerpt. Cite results as RB:<id>@<version>."
)

# Read at call time so tests can point the loader at a temporary corpus.
RUNBOOKS_DIR: Path = paths.RUNBOOKS_DIR

REQUIRED_SECTIONS = ("Symptoms", "How to confirm", "Distinguish from", "Mitigation", "Escalation")
TITLE_FIELD = "title"
WEIGHTS: dict[str, float] = {
    TITLE_FIELD: 3.0,
    "How to confirm": 3.0,
    "Symptoms": 2.0,
    "Mitigation": 1.0,
    "Distinguish from": 0.5,  # mentions look-alike signals, so it must not dominate
    "Escalation": 0.5,
}
MAX_EXCERPT_CHARS = 600

STOPWORDS = frozenset(
    "a an and are as at be but by for from has have if in into is it its no not of on or "
    "so than that the then there these this to was were when where which while with".split()
)
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
_FRONT_MATTER_RE = re.compile(r"^([a-z_]+):\s*(.+?)\s*$")

# The report families, plus families that are reference material only (never a diagnosis).
RunbookFamily = Literal[
    "connection_pool_exhaustion", "disk_exhaustion", "dependency_failure", "deployment_regression",
    "cache_stampede", "certificate_expiry", "dns_resolution_failure", "memory_leak",
    "thread_pool_saturation", "slow_query_regression", "rate_limit_throttling",
]


class Runbook(StrictModel):
    id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    title: str = Field(min_length=1)
    version: str = Field(pattern=r"^\d+\.\d+$")
    family: RunbookFamily
    updated: date
    sections: dict[str, str]

    @model_validator(mode="after")
    def _sections_in_order(self) -> Self:
        if tuple(self.sections) != REQUIRED_SECTIONS:
            raise ValueError(
                f"sections must be exactly {list(REQUIRED_SECTIONS)} in order, got {list(self.sections)}"
            )
        empty = [name for name, body in self.sections.items() if not body.strip()]
        if empty:
            raise ValueError(f"empty sections: {empty}")
        return self

    @property
    def evidence_id(self) -> str:
        return f"RB:{self.id}@{self.version}"


# --------------------------------------------------------------------------- #
# Parsing                                                                     #
# --------------------------------------------------------------------------- #
def parse_runbook(text: str) -> dict[str, Any]:
    """Split front matter ("key: value" lines between ---) and "## " sections."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("missing front matter: first line must be ---")
    try:
        close = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ValueError("front matter is not closed with ---") from None

    meta: dict[str, Any] = {}
    for lineno, line in enumerate(lines[1:close], start=2):
        if not line.strip():
            continue
        match = _FRONT_MATTER_RE.match(line)
        if not match:
            raise ValueError(f"line {lineno}: front matter must be 'key: value'")
        key, value = match.groups()
        if key in meta:
            raise ValueError(f"line {lineno}: duplicate key {key!r}")
        meta[key] = value

    sections: dict[str, list[str]] = {}
    current: str | None = None
    for lineno, line in enumerate(lines[close + 1:], start=close + 2):
        if line.startswith("## "):
            current = line[3:].strip()
            if current in sections:
                raise ValueError(f"line {lineno}: duplicate section {current!r}")
            sections[current] = []
        elif current is None:
            if line.strip():
                raise ValueError(f"line {lineno}: text before the first ## section")
        else:
            sections[current].append(line)

    if "sections" in meta:
        raise ValueError("'sections' is not a valid front matter key")
    meta["sections"] = {name: "\n".join(body).strip() for name, body in sections.items()}
    return meta


def load_runbooks() -> list[Runbook]:
    """Load and validate every runbooks/*.md, sorted by id. Raises RunbookError naming the file."""
    base = Path(RUNBOOKS_DIR)
    names = sorted(p.name for p in base.glob("*.md") if p.is_file())
    if not names:
        raise RunbookError(f"no runbooks found in {base}")
    books: list[Runbook] = []
    for name in names:
        path = safe_join(base, name)
        try:
            book = Runbook.model_validate(parse_runbook(path.read_text(encoding="utf-8")))
        except (ValueError, UnicodeDecodeError) as exc:  # ValidationError is a ValueError
            raise RunbookError(f"malformed runbook {name}: {exc}") from exc
        if book.id != path.stem:
            raise RunbookError(f"malformed runbook {name}: id {book.id!r} must match the file name")
        books.append(book)
    for field in ("id", "family"):
        values = [getattr(b, field) for b in books]
        dupes = sorted({v for v in values if values.count(v) > 1})
        if dupes:
            raise RunbookError(f"duplicate runbook {field}: {dupes}")
    return sorted(books, key=lambda b: b.id)


# --------------------------------------------------------------------------- #
# v4: "Distinguish from" additions                                            #
# --------------------------------------------------------------------------- #
# Bullet lines that agent version v4 appends, in memory, to the end of a runbook's "Distinguish
# from" section, so the original runbooks name the families v4 can diagnose. The runbook files and
# their evidence IDs do not change, and no other version sees the lines.
V4_ADDITIONS_FILE = "distinguish_v4.json"
ADDITIONS_SECTION = "Distinguish from"


def load_additions(name: str = V4_ADDITIONS_FILE) -> dict[str, tuple[str, ...]]:
    """Runbook id -> lines to append, from a JSON file in the runbooks folder."""
    path = safe_join(Path(RUNBOOKS_DIR), name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RunbookError(f"malformed runbook additions {name}: {exc}") from exc
    if not isinstance(data, dict) or not all(
            isinstance(lines, list) and lines and all(isinstance(t, str) and t.strip() for t in lines)
            for lines in data.values()):
        raise RunbookError(f"malformed runbook additions {name}: expected {{runbook id: [non-empty lines]}}")
    return {book_id: tuple(lines) for book_id, lines in data.items()}


def with_additions(books: list[Runbook], additions: dict[str, tuple[str, ...]]) -> list[Runbook]:
    """Copies of `books` with each listed runbook's lines appended to its "Distinguish from"
    section as bullets. Runbooks not listed are returned as they are."""
    unknown = sorted(set(additions) - {b.id for b in books})
    if unknown:
        raise RunbookError(f"runbook additions name unknown runbook(s): {unknown}")
    out = []
    for book in books:
        lines = additions.get(book.id)
        if lines:
            body = book.sections[ADDITIONS_SECTION] + "\n" + "\n".join(f"- {line}" for line in lines)
            book = book.model_copy(update={"sections": {**book.sections, ADDITIONS_SECTION: body}})
        out.append(book)
    return out


def load_runbooks_v4() -> list[Runbook]:
    """The runbooks as agent version v4 sees them: with the "Distinguish from" additions."""
    return with_additions(load_runbooks(), load_additions())


# --------------------------------------------------------------------------- #
# Scoring                                                                     #
# --------------------------------------------------------------------------- #
def tokenize(text: str) -> list[str]:
    """Lowercase word tokens; snake_case names also yield their parts, minus stopwords."""
    out: list[str] = []
    for tok in _TOKEN_RE.findall(text.lower()):
        parts = tok.split("_")
        out.extend([tok, *parts] if len(parts) > 1 else [tok])
    return [t for t in out if t not in STOPWORDS]


def _fields(book: Runbook) -> dict[str, str]:
    return {TITLE_FIELD: book.title, **book.sections}


def _score(terms: set[str], counts: Counter[str], idf: dict[str, float]) -> float:
    return sum(idf[t] * (1.0 + math.log(counts[t])) for t in terms if counts[t])


def _field_scores(query: str, books: list[Runbook]) -> dict[str, dict[str, float]]:
    """Weighted lexical score of the title and of each section, per runbook id."""
    terms = set(tokenize(query))
    token_counts = {b.id: {f: Counter(tokenize(t)) for f, t in _fields(b).items()} for b in books}
    n = len(books)
    idf = {}
    for t in terms:
        df = sum(1 for b in books if any(c[t] for c in token_counts[b.id].values()))
        idf[t] = math.log(1.0 + n / df) if df else 0.0

    return {b.id: {f: WEIGHTS[f] * _score(terms, c, idf) for f, c in token_counts[b.id].items()}
            for b in books}


def rank(query: str, books: list[Runbook]) -> list[tuple[float, str, Runbook]]:
    """Return (score, best_section, runbook) with score > 0, best first, ties by id."""
    scores = _field_scores(query, books)
    ranked = []
    for book in books:
        per_field = scores[book.id]
        total = sum(per_field.values())
        if total <= 0:
            continue
        best = max(REQUIRED_SECTIONS, key=lambda s: (per_field[s], -REQUIRED_SECTIONS.index(s)))
        ranked.append((total, best, book))
    ranked.sort(key=lambda r: (-round(r[0], 9), r[2].id))
    return ranked


# --------------------------------------------------------------------------- #
# Section ranking: lexical, embedding and fused                               #
# --------------------------------------------------------------------------- #
# A section is keyed (evidence_id, position in REQUIRED_SECTIONS), so ties break by evidence id.
SectionKey = tuple[str, int]


def _keys(books: list[Runbook]) -> list[SectionKey]:
    return [(b.evidence_id, i) for b in books for i in range(len(REQUIRED_SECTIONS))]


def _by_score(scored: list[tuple[SectionKey, float]]) -> list[SectionKey]:
    return [key for key, _ in sorted(scored, key=lambda kv: (-round(kv[1], 9), kv[0]))]


def _lexical_sections(query: str, books: list[Runbook]) -> list[SectionKey]:
    """Sections with a lexical match, best first. The title score counts for every section."""
    scores = _field_scores(query, books)
    scored = [((b.evidence_id, i), scores[b.id][TITLE_FIELD] + scores[b.id][s])
              for b in books for i, s in enumerate(REQUIRED_SECTIONS)]
    return _by_score([(key, score) for key, score in scored if score > 0])


def section_vectors(books: list[Runbook], embedder: Embedder,
                    cache: EmbeddingCache) -> list[list[float]]:
    """One vector per section, in _keys order; only cache misses reach the embedder."""
    texts = [runbook_section_text(b.title, s, b.sections[s]) for b in books for s in REQUIRED_SECTIONS]
    return embed_cached(embedder, texts, cache)


def _embedding_sections(books: list[Runbook], query_vector: Sequence[float],
                        vectors: list[list[float]]) -> list[tuple[SectionKey, float]]:
    return [(key, cosine(query_vector, vec)) for key, vec in zip(_keys(books), vectors, strict=True)]


def _best_per_book(scored: list[tuple[SectionKey, float]],
                   books: list[Runbook]) -> list[tuple[float, str, Runbook]]:
    """Collapse a ranked section list: each runbook takes the place of its first section."""
    by_id = {b.evidence_id: b for b in books}
    best: dict[str, tuple[float, str, Runbook]] = {}
    for (evidence_id, i), score in scored:
        best.setdefault(evidence_id, (score, REQUIRED_SECTIONS[i], by_id[evidence_id]))
    return list(best.values())


def rank_embedding(books: list[Runbook], query_vector: Sequence[float],
                   vectors: list[list[float]]) -> list[tuple[float, str, Runbook]]:
    """(cosine, best_section, runbook), best first. Used by the retrieval evaluation."""
    scored = _embedding_sections(books, query_vector, vectors)
    cosines = dict(scored)
    return _best_per_book([(key, cosines[key]) for key in _by_score(scored)], books)


def rank_hybrid(query: str, books: list[Runbook], query_vector: Sequence[float],
                vectors: list[list[float]]) -> list[tuple[float, str, Runbook]]:
    """(fused score, best_section, runbook): reciprocal rank fusion over sections."""
    rankings = [_lexical_sections(query, books),
                _by_score(_embedding_sections(books, query_vector, vectors))]
    return _best_per_book(reciprocal_rank_fusion(rankings), books)


# --------------------------------------------------------------------------- #
# Tool                                                                        #
# --------------------------------------------------------------------------- #
class SearchRunbooksArgs(StrictModel):
    query: str = Field(min_length=3, max_length=200, description="Keywords or error text")
    top_k: StrictInt = Field(default=2, ge=1, le=4)

    @field_validator("query")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if len(value.strip()) < 3:
            raise ValueError("query must contain at least 3 non-space characters")
        return value


def _excerpt(text: str) -> str:
    if len(text) <= MAX_EXCERPT_CHARS:
        return text
    return text[: MAX_EXCERPT_CHARS - 3].rstrip() + "..."


def _parse_args(query: str | None, top_k: int, extra: dict[str, Any]) -> SearchRunbooksArgs | ToolResult:
    try:
        return SearchRunbooksArgs.model_validate({"query": query, "top_k": top_k, **extra})
    except ValidationError as exc:
        return ToolResult(tool=TOOL_NAME, ok=False, error=format_validation_error(exc))


def _result(ranked: list[tuple[float, str, Runbook]], top_k: int, digits: int = 3,
            result_type: type[ToolResult] = ToolResult) -> ToolResult:
    kept = ranked[:top_k]
    evidence = [
        Evidence(
            evidence_id=book.evidence_id,
            kind="runbook",
            incident_id=None,
            summary=f"{book.title} v{book.version}",
            data={
                "title": book.title,
                "version": book.version,
                "family": book.family,
                "section": section,
                "excerpt": _excerpt(book.sections[section]),
                # Always the full section, so look-alike families are separated even when
                # the best-matching excerpt comes from another section.
                "distinguish_from": book.sections["Distinguish from"],
                "score": round(score, digits),
            },
        )
        for score, section, book in kept
    ]
    return result_type(tool=TOOL_NAME, ok=True, evidence=evidence,
                       truncated=len(ranked) > len(kept), total_matched=len(ranked))


def search_runbooks(query: str | None = None, top_k: int = 2, **extra: Any) -> ToolResult:
    """Rank runbooks for a query. Bad arguments return ok=False; no matches is ok=True."""
    args = _parse_args(query, top_k, extra)
    if isinstance(args, ToolResult):
        return args
    return _result(rank(args.query, load_runbooks()), args.top_k)


def search_runbooks_hybrid(semantic: Semantic, /, query: str | None = None, top_k: int = 2,
                           **extra: Any) -> ToolResult:
    """search_runbooks ranked by fused lexical and embedding ranks. `semantic` comes from the run;
    it is positional-only, so a model argument of that name is only an unexpected argument.

    If embedding fails, the lexical ranking is returned, marked "semantic": "unavailable"."""
    args = _parse_args(query, top_k, extra)
    if isinstance(args, ToolResult):
        return args
    return _search_hybrid(semantic, load_runbooks(), args)


def search_runbooks_hybrid_v4(semantic: Semantic, /, query: str | None = None, top_k: int = 2,
                              **extra: Any) -> ToolResult:
    """v4: search_runbooks_hybrid over the runbooks with the "Distinguish from" additions. The
    output has the same fields; the "distinguish_from" field carries the extended section."""
    args = _parse_args(query, top_k, extra)
    if isinstance(args, ToolResult):
        return args
    return _search_hybrid(semantic, load_runbooks_v4(), args)


def _search_hybrid(semantic: Semantic, books: list[Runbook], args: SearchRunbooksArgs) -> ToolResult:
    if semantic.embedder is not None and semantic.cache is not None:
        try:
            vectors = section_vectors(books, semantic.embedder, semantic.cache)
            [query_vector] = semantic.embedder.embed([args.query])
        except Exception:  # any embedding or cache fault: lexical ranking still stands
            pass
        else:
            return _result(rank_hybrid(args.query, books, query_vector, vectors), args.top_k, digits=5)
    return _result(rank(args.query, books), args.top_k, result_type=DegradedToolResult)
