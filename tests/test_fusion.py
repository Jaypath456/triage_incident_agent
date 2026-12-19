"""Reciprocal rank fusion on hand-made rankings."""

from __future__ import annotations

from triage.fusion import RRF_K, reciprocal_rank_fusion


def test_scores_add_across_rankings():
    fused = reciprocal_rank_fusion([["a", "b", "c"], ["b", "c", "a"]])
    assert RRF_K == 60
    assert [key for key, _ in fused] == ["b", "a", "c"]
    assert dict(fused) == {"a": 1 / 61 + 1 / 63, "b": 1 / 62 + 1 / 61, "c": 1 / 63 + 1 / 62}


def test_key_in_one_ranking_only_gets_one_term():
    fused = reciprocal_rank_fusion([["a"], ["b", "a"]])
    assert fused == [("a", 1 / 61 + 1 / 62), ("b", 1 / 61)]


def test_ties_are_broken_by_evidence_id():
    ids = ["INC-004:L0200", "INC-004:L0100"]
    fused = reciprocal_rank_fusion([ids, ids[::-1]])
    assert fused[0][1] == fused[1][1]
    assert [key for key, _ in fused] == sorted(ids)


def test_empty_rankings():
    assert reciprocal_rank_fusion([]) == []
    assert reciprocal_rank_fusion([[], ["a"]]) == [("a", 1 / 61)]
