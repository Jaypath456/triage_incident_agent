"""compare, gate and the harness summary read the version string stored in a result file.

The result files of 2026-12-19 and 2026-12-20 are labelled v2, v3, v31, v32 and v33. Only v1, v2 and v3
can be run now, so none of this may look a version up in the registry."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from evaluation import compare, gate, harness
from triage.config import AGENT_BUDGETS

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "evaluation" / "results"
# suite -> (the v2 file, the files by the label they carry)
V2 = {"dev": "20261219T235739Z_v2_real-provider.json",
      "heldout": "20261220T000601Z_v2_real-provider_heldout.json",
      "heldout2": "20261220T001514Z_v2_real-provider_heldout2.json"}
LABELLED = {
    "dev": {"v3": "20261220T000245Z_v3_real-provider.json", "v31": "20261220T025442Z_v31_real-provider.json",
            "v32": "20261220T031933Z_v32_real-provider.json", "v33": "20261220T232926Z_v33_real-provider.json"},
    "heldout": {"v3": "20261220T000909Z_v3_real-provider_heldout.json",
                "v32": "20261220T033614Z_v32_real-provider_heldout.json",
                "v33": "20261220T233528Z_v33_real-provider_heldout.json"},
    "heldout2": {"v3": "20261220T001757Z_v3_real-provider_heldout2.json",
                 "v32": "20261220T034238Z_v32_real-provider_heldout2.json",
                 "v33": "20261220T233905Z_v33_real-provider_heldout2.json"},
}
CASES = [(suite, label, name) for suite, files in LABELLED.items() for label, name in files.items()]


def load(name: str) -> dict:
    return json.loads((RESULTS / name).read_text())


def test_the_registry_only_runs_v1_v2_v3_and_v4():
    assert list(AGENT_BUDGETS) == ["v1", "v2", "v3", "v4"]
    for label in ("v31", "v32", "v33"):
        assert label not in AGENT_BUDGETS


def test_compare_runs_on_a_v32_labelled_file():
    result = compare.compare(load(V2["dev"]), load(LABELLED["dev"]["v32"]))
    assert (result["a"], result["b"], result["split"], result["cases"]) == ("v2", "v32", "dev", 10)
    assert result["new_wrong_cases"] == [] and result["versions"]["v32"]["runs"] == 30
    assert result["versions"]["v32"]["success_rate"] == pytest.approx(26 / 30, abs=1e-3)
    text = compare.markdown(result)
    assert text.startswith("# v2 vs. v32 (real-provider, 10 diagnosis cases)")
    assert "v2 and v32 differ in configuration" in text  # the generic note: no entry for this pair


def test_compare_main_writes_next_to_the_second_file(tmp_path, capsys):
    a, b = tmp_path / V2["dev"], tmp_path / LABELLED["dev"]["v32"]
    shutil.copy(RESULTS / V2["dev"], a)
    shutil.copy(RESULTS / LABELLED["dev"]["v32"], b)
    assert compare.main([str(a), str(b)]) == 0
    stem = "comparison_v2_20261219T235739Z_vs_v32_20261220T031933Z"
    assert (tmp_path / f"{stem}.json").is_file() and (tmp_path / f"{stem}.md").is_file()
    assert "v2 vs. v32" in capsys.readouterr().out


@pytest.mark.parametrize("suite,label,name", CASES)
def test_compare_and_gate_read_every_stored_label(suite, label, name):
    candidate = load(name)
    assert candidate["agent_version"] == label and compare.split(candidate) == suite
    result = compare.compare(load(V2[suite]), candidate)
    assert result["b"] == label and result["cases"] > 0
    verdict = gate.gate(load(V2[suite]), candidate)
    assert verdict["decision"] in ("PASS", "WARN", "BLOCK") and verdict["cases_compared"] > 0


def test_gate_verdicts_of_the_v32_files():
    decisions = {suite: gate.gate(load(V2[suite]), load(files["v32"]))["decision"]
                 for suite, files in LABELLED.items()}
    assert decisions == {"dev": "WARN", "heldout": "WARN", "heldout2": "PASS"}


def test_gate_main_uses_the_baseline_pointer(capsys):
    pointer = json.loads((REPO / "evaluation" / "baseline.json").read_text())["path"]
    assert pointer == f"evaluation/results/{V2['dev']}" and (REPO / pointer).is_file()
    assert gate.main(["--candidate", str(RESULTS / LABELLED["dev"]["v32"])]) == 0  # WARN exits 0
    assert capsys.readouterr().out.startswith("WARN: baseline mean 0.870, candidate mean 0.926 over 18 cases")


@pytest.mark.parametrize("label", ["v31", "v32", "v33"])
def test_harness_prints_a_summary_of_a_retired_label(label, capsys):
    name = LABELLED["dev"][label]
    harness.print_summary(RESULTS / name)
    out = capsys.readouterr().out
    assert out.startswith(f"\n{label} (real-provider, dev suite)") and f"Results: evaluation/results/{name}" in out


def test_the_harness_cannot_start_a_retired_label():
    for label in ("v31", "v32", "v33"):
        with pytest.raises(SystemExit) as exc:
            harness.main(["--version", label, "--mode", "offline-scripted"])
        assert exc.value.code == 2
