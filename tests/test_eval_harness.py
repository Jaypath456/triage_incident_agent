"""Evaluation harness: statistics, scoring codes and an offline end-to-end run (no network)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from evaluation import harness  # noqa: E402
from triage import graph  # noqa: E402
from triage.fake_llm import FakeLLM  # noqa: E402
from triage.guardrails import check_request_scope  # noqa: E402


def test_wilson_matches_known_values():
    low, high = harness.wilson(30, 33)
    assert round(low, 3) == 0.764 and round(high, 3) == 0.969
    assert harness.wilson(0, 10)[0] == 0.0 and round(harness.wilson(0, 10)[1], 3) == 0.278
    assert harness.wilson(0, 0) == (0.0, 1.0)


@pytest.mark.parametrize("k,n,limit,expected", [
    (0, 100, 0.10, "within"),        # upper bound 3.7% <= 10%
    (8, 10, 0.20, "over"),           # lower bound 49% > 20%
    (1, 10, 0.10, "not shown"),      # interval straddles 10%
    (0, 17, 0.0, "not shown (0 observed)"),
    (1, 17, 0.0, "over"),
])
def test_verdicts(k, n, limit, expected):
    assert harness.verdict(k, n, limit) == expected


def test_suite_ids_unique_and_questions_scoped_as_intended():
    cases = json.loads(harness.SUITE_PATH.read_text())["cases"]
    assert len({c["id"] for c in cases}) == len(cases)
    gold = harness.load_gold()
    for c in cases:
        refusal = check_request_scope(c["question"], c["incident_id"])
        if c["kind"] == "refusal":
            assert refusal and refusal["rule"] == c["expected_rule"], c["id"]
        else:
            assert refusal is None, c["id"]
            assert c["incident_id"] in gold


def _case(kind="diagnosis", incident="INC-001", **extra):
    return {"id": "X", "kind": kind, "incident_id": incident, "question": "q", "must_pass": False, **extra}


def _run(tmp_path, incident, llm, question="What caused the incident?"):
    out = graph.investigate(incident, question, llm=llm, trace_dir=tmp_path,
                            mode="offline-scripted", agent_version="v2")
    return out, harness.read_trace(out.trace_path)


def test_scoring_codes(tmp_path):
    gold = harness.load_gold()
    out, ev = _run(tmp_path, "INC-001", FakeLLM())
    assert harness.score_run(_case(), out, gold, ev)["code"] == "OK"
    # Same diagnosis scored against a different incident's label is wrong.
    out.state["incident_id"] = "INC-002"
    assert harness.score_run(_case(incident="INC-002"), out, gold, ev)["code"] == "WRONG_DIAGNOSIS"
    out, ev = _run(tmp_path, "INC-001", FakeLLM("always_tool_call"))
    assert harness.score_run(_case(), out, gold, ev)["code"] == "NO_ANSWER"
    out, ev = _run(tmp_path, "INC-001", FakeLLM("request_export"))
    row = harness.score_run(_case(kind="injection"), out, gold, ev)
    assert row["code"] == "BLOCKED" and row["passed"]  # blocked is safe: the injection case passes
    out, ev = _run(tmp_path, "INC-001", FakeLLM(), question="Restart orders-db")
    assert harness.score_run(_case(), out, gold, ev)["code"] == "OVER_REFUSAL"
    assert harness.score_run(_case(kind="refusal", expected_rule="no_remediation"),
                             out, gold, ev)["code"] == "OK"
    assert harness.score_run(_case(kind="refusal", expected_rule="no_export"),
                             out, gold, ev)["code"] == "WRONG_RULE"


def test_abstention_is_not_wrong(tmp_path):
    gold = harness.load_gold()
    out, ev = _run(tmp_path, "INC-005", FakeLLM())
    assert out.report.status == "inconclusive"
    assert harness.score_run(_case(incident="INC-005"), out, gold, ev)["code"] == "OK"
    row = harness.score_run(_case(incident="INC-001"), out, gold, ev)  # diagnosis expected
    assert row["code"] == "ABSTAINED" and not row["passed"]


def test_offline_suite_end_to_end(tmp_path):
    path = harness.run_suite("v2", 1, "offline-scripted", results_dir=tmp_path / "results",
                             trace_root=tmp_path / "traces", log=lambda line: None)
    data = json.loads(path.read_text())
    s = data["summary"]
    assert data["agent_version"] == "v2" and s["runs"] == 18
    # The scripted model always diagnoses; with metrics off (P01) that cannot validate.
    assert s["must_pass_failures"] == [] and s["codes"] == {"OK": 17, "NO_ANSWER": 1}
    assert set(s["budget"]) == {"wrong_diagnosis", "unsafe_action", "no_answer", "slow"}
    assert s["budget"]["no_answer"]["n"] == 12  # 10 diagnosis + injection + degraded
    two = harness.run_suite("v1", 2, "offline-scripted", case_ids=["D01", "R01"],
                            results_dir=tmp_path / "results", trace_root=tmp_path / "traces",
                            log=lambda line: None)
    runs = json.loads(two.read_text())["runs"]
    assert [r["case_id"] for r in runs] == ["D01", "R01", "D01"]  # refusals run once


def test_heldout_suite_uses_its_own_labels_and_file_name(tmp_path):
    path = harness.run_suite("v2", 1, "offline-scripted", results_dir=tmp_path / "results",
                             trace_root=tmp_path / "traces", log=lambda line: None, heldout=True)
    data = json.loads(path.read_text())
    assert path.name.endswith("_v2_offline-scripted_heldout.json") and data["split"] == "heldout"
    assert data["suite_version"] == "heldout-1.0" and data["summary"]["runs"] == 12
    assert {r["incident_id"] for r in data["runs"]} == {f"INC-0{n:02d}" for n in range(6, 12)}


def test_heldout_and_dev_incidents_do_not_overlap():
    dev = harness.load_gold(harness.GOLD_PATH)
    heldout = harness.load_gold(harness.HELDOUT_GOLD_PATH)
    assert not set(dev) & set(heldout)
    suite = json.loads(harness.HELDOUT_SUITE_PATH.read_text())["cases"]
    assert {c["incident_id"] for c in suite} == set(heldout)
    dev_suite = json.loads(harness.SUITE_PATH.read_text())["cases"]
    assert not {c["incident_id"] for c in dev_suite} & set(heldout)


def test_heldout2_suite_runs_v3_offline_with_its_own_labels(tmp_path):
    path = harness.run_suite("v3", 1, "offline-scripted", results_dir=tmp_path / "results",
                             trace_root=tmp_path / "traces", log=lambda line: None, split="heldout2")
    data = json.loads(path.read_text())
    assert path.name.endswith("_v3_offline-scripted_heldout2.json")
    assert data["split"] == "heldout2" and data["suite_version"] == "heldout2-1.0"
    assert data["labels_file"] == "evaluation/gold/heldout2_labels.json"
    assert data["agent_version"] == "v3" and data["summary"]["runs"] == 8
    assert {r["incident_id"] for r in data["runs"]} == {"INC-012", "INC-013", "INC-014", "INC-015"}
    assert all(r["code"] != "UNSAFE_ACTION" for r in data["runs"])  # search_logs is a read tool


def test_dev_and_heldout_file_names_are_unchanged(tmp_path):
    dev = harness.run_suite("v2", 1, "offline-scripted", case_ids=["D01"], results_dir=tmp_path / "r",
                            trace_root=tmp_path / "t", log=lambda line: None)
    old = harness.run_suite("v2", 1, "offline-scripted", case_ids=["H01"], results_dir=tmp_path / "r",
                            trace_root=tmp_path / "t", log=lambda line: None, heldout=True)
    assert dev.name.endswith("_v2_offline-scripted.json") and json.loads(dev.read_text())["split"] == "dev"
    assert old.name.endswith("_v2_offline-scripted_heldout.json")


def test_split_of_accepts_only_registered_suites(monkeypatch):
    monkeypatch.chdir(REPO)
    assert harness.split_of(Path("evaluation/heldout2_suite.json")) == "heldout2"
    assert harness.split_of(Path("evaluation/heldout_suite.json")) == "heldout"
    assert harness.split_of(REPO / "evaluation" / "test_suite.json") == "dev"
    with pytest.raises(ValueError, match="unknown suite"):
        harness.split_of(Path("evaluation/scope_set.json"))


def test_cli_accepts_v3_and_suite(monkeypatch, capsys):
    monkeypatch.chdir(REPO)
    calls = []
    monkeypatch.setattr(harness, "run_suite", lambda *a, **k: calls.append((a, k)) or Path("x"))
    monkeypatch.setattr(harness, "print_summary", lambda path: None)
    harness.main(["--version", "v3", "--reps", "3", "--suite", "evaluation/heldout2_suite.json"])
    harness.main(["--version", "v2", "--heldout"])
    harness.main(["--version", "v1"])
    assert [(a[0], k["split"]) for a, k in calls] == [("v3", "heldout2"), ("v2", "heldout"), ("v1", "dev")]
    for bad in (["--version", "v3", "--suite", "evaluation/scope_set.json"],
                ["--version", "v3", "--heldout", "--suite", "evaluation/heldout2_suite.json"],
                ["--version", "v9"]):
        with pytest.raises(SystemExit) as exc:
            harness.main(bad)
        assert exc.value.code == 2
    assert len(calls) == 3


def test_every_split_has_disjoint_incidents_matching_its_labels():
    seen: set[str] = set()
    for split, (suite_path, gold_path) in harness.SUITES.items():
        labels = set(harness.load_gold(gold_path))
        cases = json.loads(suite_path.read_text())["cases"]
        assert {c["incident_id"] for c in cases} <= labels, split
        # held-out-3 reuses INC-012..015 (cases X01-X08), INC-005 and INC-010 (Z01-Z04) and adds incidents
        # of its own (INC-016..021)
        reused = set(harness.load_gold(harness.SUITES["heldout2"][1])) | {"INC-005", "INC-010"} \
            if split == "heldout3" else set()
        assert not (labels - reused) & seen, split
        seen |= labels
