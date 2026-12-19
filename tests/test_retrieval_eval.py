"""Week 4 retrieval metric: rank, precision@1, recall@2 and MRR for search_runbooks (no network)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from evaluation import retrieval_eval as rv  # noqa: E402
from triage.embeddings import EmbeddingUnavailable, HashEmbedder  # noqa: E402


def test_metrics_arithmetic():
    m = rv.metrics([1, 2, None, 4])
    assert m == {"n": 4, "precision_at_1": 0.25, "recall_at_2": 0.5, "mrr": round((1 + 0.5 + 0 + 0.25) / 4, 4)}
    assert rv.metrics([]) == {"n": 0}


def test_family_named_query_ranks_its_runbook_first():
    for family in ("connection_pool_exhaustion", "disk_exhaustion", "dependency_failure", "deployment_regression"):
        assert rv.rank_of(family.replace("_", " "), family) == 1


def test_symptom_set_skips_out_of_scope_and_is_deterministic():
    gold = rv.gold_families()
    first, second = rv.evaluate(rv.symptom_queries(), gold), rv.evaluate(rv.symptom_queries(), gold)
    assert first["overall"] == second["overall"]
    assert "INC-005" not in first["per_incident"] and first["overall"]["n"] == 12


@pytest.fixture
def results_dir(monkeypatch, tmp_path) -> Path:
    monkeypatch.setattr(rv, "RESULTS_DIR", tmp_path)
    return tmp_path


def written(results_dir: Path) -> tuple[str, dict]:
    [path] = results_dir.glob("retrieval_*.json")
    return path.name, json.loads(path.read_text())


def test_default_method_is_lexical_and_names_the_file(results_dir):
    assert rv.main([]) == 0
    name, data = written(results_dir)
    assert name == f"retrieval_lexical_{data['created_utc']}.json"
    assert (data["method"], data["embedder"], data["runbooks"]) == ("lexical", None, 11)
    assert data["symptom"] == rv.evaluate(rv.symptom_queries(), rv.gold_families())


@pytest.mark.parametrize("method", ["embedding", "hybrid"])
def test_method_flag_with_the_hash_embedder(method, results_dir):
    assert rv.main(["--method", method, "--embedder", "hash"]) == 0
    name, data = written(results_dir)
    assert name == f"retrieval_{method}_hash_{data['created_utc']}.json"
    assert (data["method"], data["embedder"]) == (method, "hash-256")
    assert data["symptom"]["overall"]["n"] == 12
    # Every runbook has a cosine rank, so the gold runbook is always somewhere in the list.
    assert all(row["rank"] for row in data["symptom"]["rows"])


def test_agent_queries_replay_from_an_earlier_retrieval_file(results_dir, tmp_path):
    source = tmp_path / "earlier.json"
    rows = [{"incident_id": "INC-002", "query": "disk full no space left", "family": "disk_exhaustion", "rank": 1}]
    source.write_text(json.dumps({"agent": {"rows": rows}}))
    assert rv.main(["--traces", str(source)]) == 0
    _, data = written(results_dir)
    assert data["agent"]["rows"] == rows and data["agent"]["source"] == str(source)


def test_embedding_failure_writes_no_file(results_dir, monkeypatch, capsys):
    class Broken(HashEmbedder):
        def embed(self, texts):
            raise EmbeddingUnavailable("embedding request timed out")

    monkeypatch.setattr(rv, "HashEmbedder", Broken)
    assert rv.main(["--method", "hybrid", "--embedder", "hash"]) == 1
    assert not list(results_dir.glob("retrieval_*"))
    assert "timed out" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# Logs                                                                        #
# --------------------------------------------------------------------------- #
def test_log_metrics_arithmetic():
    assert rv.log_metrics(["L1", "L2", "L3"], ["L2", "L9"]) == {"recall_at_10": 0.5, "first_key_rr": 0.5}
    assert rv.log_metrics(["L%d" % i for i in range(20)], ["L15"]) == {"recall_at_10": 0.0, "first_key_rr": round(1 / 16, 4)}
    assert rv.log_metrics([], ["L1"]) == {"recall_at_10": 0.0, "first_key_rr": 0.0}


def test_log_queries_per_incident():
    queries = rv.log_queries(["INC-004"])
    assert queries == [("INC-004", "generic", "What caused the incident?"),
                       ("INC-004", "symptom", "Why are POST /checkout requests failing with 500s?"),
                       ("INC-004", "plain", "recent deploy"), ("INC-004", "plain", "first errors"),
                       ("INC-004", "rule4", "deploy release config change restart"),
                       ("INC-004", "rule4", "error timeout failed exception")]


def test_logs_target_scores_every_method_with_the_hash_embedder(results_dir):
    assert rv.main(["--target", "logs", "--embedder", "hash"]) == 0
    name, data = written(results_dir)
    assert name == f"retrieval_logs_hash_{data['created_utc']}.json"
    logs = data["logs"]
    assert set(logs["overall"]) == {"first_page", "lexical", "embedding", "hybrid"}
    assert len(logs["rows"]) == 30 and set(logs["per_kind"]) == {"generic", "symptom", "plain", "rule4"}
    assert data["rule4_queries"] == ["deploy release config change restart", "error timeout failed exception"]
    assert logs["overall"]["first_page"]["recall_at_10"] == 0.0  # every key event is past line 10


def test_logs_target_rejects_runbook_flags(results_dir):
    with pytest.raises(SystemExit):
        rv.main(["--target", "logs", "--method", "hybrid"])


def test_fusion_check_and_union_recall_arithmetic():
    ranked = {"lexical": ["L3"], "embedding": ["L1", "L2", "L3"], "hybrid": ["L3", "L1", "L2"]}
    assert rv.fusion_check(ranked, 5, k=2) == {"lines": 5, "lexical_matched": 1, "lexical_zero": 4,
                                               "top_k_differ": 1, "top_k_same_order": False}
    assert rv.union_recall([["L1", "L2"], ["L2", "L3"]], ["L3", "L9"], k=2) == {"lines": 3, "found": ["L3"], "recall": 0.5}


def test_logs_diagnostics_print_and_write_nothing(results_dir, capsys):
    assert rv.main(["--target", "logs", "--embedder", "hash", "--diagnostics"]) == 0
    assert not list(results_dir.iterdir())
    out = capsys.readouterr().out
    assert "nothing written" in out and "L0191" in out
    diag = rv.diagnose_logs(rv.Semantic(*rv._open_embedder("hash")))
    assert len(diag["fusion"]) == 30 and list(diag["agent_view"]) == list(rv.AGENT_VIEW_INCIDENTS)
    # A query with no lexical match fuses to the embedding ranking alone.
    assert all(r["top_k_same_order"] for r in diag["fusion"] if r["lexical_matched"] == 0)


def test_diagnostics_flag_is_for_logs_only(results_dir):
    with pytest.raises(SystemExit):
        rv.main(["--diagnostics"])
