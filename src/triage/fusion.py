"""Reciprocal rank fusion: combine several rankings of the same items without tuning weights."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

RRF_K = 60


def reciprocal_rank_fusion(rankings: Sequence[Sequence[Any]], k: int = RRF_K) -> list[tuple[Any, float]]:
    """(key, score) pairs, best first, where score sums 1 / (k + rank) over the rankings that
    contain the key (ranks start at 1). Ties go to the smaller key: an evidence id, or a tuple
    that starts with one."""
    scores: dict[Any, float] = {}
    for ranking in rankings:
        for position, key in enumerate(ranking, 1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + position)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
