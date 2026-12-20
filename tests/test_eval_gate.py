"""Regression gate and paired comparison, on synthetic result files (no network)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from evaluation import compare, gate  # noqa: E402


def results(scores: dict[str, list[float]], must_pass: set[str] = frozenset(), version="v2",
            budget=(10, 8, True)) -> dict:
    runs = []
    for case, values in scores.items():
        for rep, score in enumerate(values, 1):
            runs.append({"case_id": case, "rep": rep, "kind": "refusal" if case.startswith("R") else "diagnosis",
                         "must_pass": case in must_pass, "passed": score == 1.0, "score": score,
                         "code": "OK" if score == 1.0 else "ABSTAINED", "model_calls": 5, "tool_calls": 4,
                         "elapsed_s": 4.0, "prompt_tokens": 1000, "completion_tokens": 100})
    return {"agent_version": version, "mode": "real-provider", "created_utc": "T",
            "budget": {"max_model_turns": budget[0], "max_tool_calls": budget[1], "enforce_schedule": budget[2]},
            "summary": {"must_pass_failures": sorted({r["case_id"] for r in runs if r["must_pass"] and not r["passed"]})},
            "runs": runs}


BASE = {"D01": [1, 1, 1], "D02": [1, 1, 0], "D03": [1, 1, 1], "D04": [0, 0, 0], "R01": [1]}


def test_identical_results_pass():
    assert gate.gate(results(BASE, {"R01"}), results(BASE, {"R01"}))["decision"] == "PASS"


def test_must_pass_failure_blocks_even_if_mean_improves():
    cand = {**BASE, "D04": [1, 1, 1], "R01": [0]}
    out = gate.gate(results(BASE, {"R01"}), results(cand, {"R01"}))
    assert out["decision"] == "BLOCK" and "R01" in out["reasons"][0]


def test_missing_must_pass_case_blocks():
    cand = {k: v for k, v in BASE.items() if k != "R01"}
    assert gate.gate(results(BASE, {"R01"}), results(cand))["decision"] == "BLOCK"


def test_large_mean_drop_blocks():
    cand = {**BASE, "D01": [0, 0, 0], "D03": [0, 0, 0]}  # mean drops by 0.4
    assert gate.gate(results(BASE, {"R01"}), results(cand, {"R01"}))["decision"] == "BLOCK"


def test_single_case_collapse_warns():
    cand = {**BASE, "D03": [0, 0, 0]}  # with 10 cases: D03 drops by 1.0, the mean by 0.1
    out = gate.gate(results({**BASE, "D05": [1], "D06": [1], "D07": [1], "D08": [1], "D09": [1]}, {"R01"}),
                    results({**cand, "D05": [1], "D06": [1], "D07": [1], "D08": [1], "D09": [1]}, {"R01"}))
    assert out["decision"] == "WARN" and "D03" in out["case_drops"]


def test_small_mean_drop_warns():
    many = {f"D{i:02d}": [1, 1, 1] for i in range(1, 11)} | {"R01": [1]}
    cand = {**many, "D01": [1, 0, 0]}  # mean drop 0.667/11 = 0.061 > 0.05; case drop 0.667 > 0.5
    out = gate.gate(results(many, {"R01"}), results(cand, {"R01"}))
    assert out["decision"] == "WARN"


def test_gate_cli_exit_codes(tmp_path):
    base, bad = tmp_path / "base.json", tmp_path / "bad.json"
    base.write_text(json.dumps(results(BASE, {"R01"})))
    bad.write_text(json.dumps(results({**BASE, "R01": [0]}, {"R01"})))
    run = lambda cand: subprocess.run([sys.executable, "-m", "evaluation.gate", "--baseline", str(base),  # noqa: E731
                                       "--candidate", str(cand)], cwd=REPO, text=True, capture_output=True)
    ok, blocked = run(base), run(bad)
    assert ok.returncode == 0 and ok.stdout.startswith("PASS")
    assert blocked.returncode == 1 and blocked.stdout.startswith("BLOCK")


def test_baseline_pointer_names_a_real_results_file():
    pointer = json.loads((REPO / "evaluation" / "baseline.json").read_text())
    assert (REPO / pointer["path"]).is_file()


def test_bootstrap_is_reproducible_and_brackets_the_mean():
    diffs = [0.0, 0.0, 1.0, 0.33, -0.33, 0.0, 0.67, 0.0, 0.0, 0.0]
    low, high = compare.paired_bootstrap(diffs)
    assert (low, high) == compare.paired_bootstrap(diffs)
    assert low <= sum(diffs) / len(diffs) <= high
    assert compare.paired_bootstrap([0.0] * 10) == (0.0, 0.0)


def test_compare_pairs_on_cases_and_reads_the_interval():
    v1 = results({"D01": [1, 1, 1], "D02": [0, 0, 0], "D03": [0, 0, 0], "R01": [1]}, version="v1", budget=(6, 7, False))
    v2 = results({"D01": [1, 1, 1], "D02": [1, 1, 1], "D03": [1, 1, 1], "R01": [1]})
    out = compare.compare(v1, v2)
    assert out["cases"] == 3 and out["mean_difference"] == pytest.approx(2 / 3, abs=1e-3)
    assert out["cases_better"] == 2 and out["cases_same"] == 1
    assert out["bootstrap95"][0] >= 0
    text = compare.markdown(out)
    assert "| Correct diagnosis | 33% | 100% |" in text and "cannot be attributed" in text


def _with(data: dict, split: str | None = None, version: str | None = None, created: str | None = None,
          wrong: tuple[str, ...] = (), tokens: int | None = None) -> dict:
    """Copy of a synthetic results file with its suite, version, wrong cases or tokens changed."""
    data = json.loads(json.dumps(data))
    if split is not None:
        data["split"] = split
    if version is not None:
        data["agent_version"] = version
    if created is not None:
        data["created_utc"] = created
    for r in data["runs"]:
        if r["case_id"] in wrong and r["rep"] == 1:
            r.update(code="WRONG_DIAGNOSIS", score=0.0, passed=False)
        if tokens is not None:
            r["prompt_tokens"], r["completion_tokens"] = tokens, 0
    return data


def test_gate_refuses_files_from_different_suites(tmp_path):
    base = results(BASE, {"R01"})
    with pytest.raises(ValueError, match="different suites"):
        gate.gate(base, _with(base, split="heldout2"))
    assert gate.gate(_with(base, split="heldout2"), _with(base, split="heldout2"))["decision"] == "PASS"
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(base))
    b.write_text(json.dumps(_with(base, split="heldout2")))
    run = subprocess.run([sys.executable, "-m", "evaluation.gate", "--baseline", str(a), "--candidate", str(b)],
                         cwd=REPO, text=True, capture_output=True)
    assert run.returncode == 2 and "different suites" in run.stdout


def test_gate_v3_candidate_against_v2_baseline():
    base = results(BASE, {"R01"})
    cand = _with(results({**BASE, "D04": [1, 1, 0]}, {"R01"}), version="v3")
    out = gate.gate(base, cand)
    assert out["decision"] == "PASS" and out["candidate_mean"] > out["baseline_mean"]


def test_compare_v2_v3_lists_new_wrong_cases_and_token_change():
    v2 = _with(results(BASE), wrong=("D02",), tokens=1000)
    v3 = _with(results(BASE), version="v3", wrong=("D02", "D03"), tokens=1250)
    out = compare.compare(v2, v3)
    assert out["new_wrong_cases"] == ["D03"]  # D02 was already wrong under v2
    assert out["tokens_change"] == pytest.approx(0.25)
    text = compare.markdown(out)
    assert "| Cases with a new wrong diagnosis (v3 wrong, v2 never) | | D03 |" in text
    assert "| Change in mean tokens per run (v3 vs. v2) | | +25% |" in text
    assert "search_logs" in text and "budget size" not in text


def test_compare_refuses_different_suites_and_names_the_split(tmp_path):
    v2 = _with(results(BASE), split="heldout2", created="T1")
    v3 = _with(results(BASE), split="heldout2", version="v3", created="T2")
    with pytest.raises(ValueError, match="different suites"):
        compare.compare(results(BASE), v3)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(v2))
    b.write_text(json.dumps(v3))
    run = subprocess.run([sys.executable, "-m", "evaluation.compare", str(a), str(b)],
                         cwd=REPO, text=True, capture_output=True)
    assert run.returncode == 0, run.stderr
    stem = tmp_path / "comparison_v2_T1_vs_v3_T2_heldout2"
    assert stem.with_suffix(".json").is_file() and stem.with_suffix(".md").is_file()
    assert "heldout2 suite" in stem.with_suffix(".md").read_text()


def test_interval_bound_within_rounding_of_zero_counts_as_zero(monkeypatch):
    # Seen on held-out-2: the exact lower bound is 0, the float sum gave 6.9e-18.
    assert compare.read_interval(6.9e-18, 0.6667, "v3") == "no difference shown (interval includes 0)"
    assert compare.read_interval(-0.6667, -6.9e-18, "v3") == "no difference shown (interval includes 0)"
    assert compare.read_interval(0.0333, 0.6667, "v3") == "v3 better (interval excludes 0)"
    assert compare.read_interval(-0.6667, -0.0333, "v3") == "v3 worse (interval excludes 0)"
    monkeypatch.setattr(compare, "paired_bootstrap", lambda diffs: (6.9e-18, 0.6667))
    out = compare.compare(results(BASE), _with(results(BASE), version="v3"))
    assert out["reading"] == "no difference shown (interval includes 0)"
    assert out["bootstrap95"] == [0.0, 0.6667]
