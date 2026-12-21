"""evaluation.v4_check on small synthetic result files, and on the real baseline files."""

from __future__ import annotations

import copy
import json

import pytest

from evaluation import compare, v4_check
from evaluation.v4_check import CheckError, check, main, render

DEV = [f"D{n:02d}" for n in range(1, 11)]
HELDOUT = [f"H{n:02d}" for n in range(1, 13)]
HELDOUT3 = [f"X{n:02d}" for n in range(1, 9)] + [f"Y{n:02d}" for n in range(1, 7)] + [f"Z{n:02d}" for n in range(1, 5)]
EXCLUDED = {"D05", "D10", "H09", "H10"}
REPS = 3


def make(version: str, split: str, cases: list[str], codes: dict[str, list[str]] | None = None,
         tokens: int = 1000) -> dict:
    """A result file with `REPS` runs per case. `codes` sets a case's codes; every other run is OK."""
    codes = codes or {}
    runs = []
    for case in cases:
        for rep in range(REPS):
            code = codes.get(case, ["OK"] * REPS)[rep]
            runs.append({"case_id": case, "kind": "diagnosis", "code": code, "passed": code == "OK",
                         "score": 1.0 if code == "OK" else 0.0, "model_calls": 5, "tool_calls": 4,
                         "elapsed_s": 5.0, "prompt_tokens": tokens, "completion_tokens": 0, "rep": rep + 1})
    return {"suite_version": "test", "split": split, "agent_version": version, "budget": {}, "mode": "real-provider",
            "reps": REPS, "created_utc": "20261221T000000Z", "summary": {"must_pass_failures": 0}, "runs": runs}


def baselines(heldout_codes=None):
    return make("v32", "dev", DEV), make("v32", "heldout", HELDOUT, heldout_codes)


# Baseline: all 24 development runs and 27 of the 30 held-out runs (H07 abstained) succeed on the cases
# of check a, so check a needs 51 - 2 = 49 successes.
BASE_HELDOUT = {"H07": ["ABSTAINED"] * REPS}


def files(dev_codes=None, heldout_codes=None, h3_codes=None, tokens=1000):
    dev = make("v4", "dev", DEV, dev_codes, tokens)
    heldout = make("v4", "heldout", HELDOUT, heldout_codes)
    heldout3 = make("v4", "heldout3", HELDOUT3, h3_codes)
    return dev, heldout, heldout3


def run_check(dev_codes=None, heldout_codes=None, h3_codes=None, tokens=1000):
    base_dev, base_heldout = baselines(BASE_HELDOUT)
    return {r["check"]: r for r in check(*files(dev_codes, heldout_codes, h3_codes, tokens),
                                         base_dev, base_heldout)}


def fail(n: int, code: str = "ABSTAINED", total: int = REPS) -> list[str]:
    """`total` codes of which the first `n` are `code`, the rest OK."""
    return [code] * n + ["OK"] * (total - n)


def test_everything_passes_when_v4_matches_the_baseline_and_succeeds_on_the_new_cases():
    results = run_check()
    assert [r["check"] for r in results.values()] == list("abcde")
    assert all(r["passed"] for r in results.values()), results
    assert render(list(results.values())).splitlines()[-1] == "RESULT  PASS (all of a to e)"


# --------------------------------------------------------------------------- #
# a                                                                           #
# --------------------------------------------------------------------------- #
def test_a_needs_the_baseline_successes_minus_two():
    # The baseline succeeds in 51 of the 54 runs of check a, so v4 needs 49: at most 5 failures.
    five = run_check(dev_codes={"D01": fail(3)}, heldout_codes={"H01": fail(2)})
    assert "successes 49/54" in five["a"]["text"] and "baseline 51 minus 2" in five["a"]["text"]
    assert five["a"]["passed"]
    six = run_check(dev_codes={"D01": fail(3)}, heldout_codes={"H01": fail(3)})
    assert "successes 48/54" in six["a"]["text"] and not six["a"]["passed"]


def test_a_allows_three_wrong_diagnoses_and_not_four():
    three = run_check(dev_codes={"D01": fail(3, "WRONG_DIAGNOSIS")})
    assert three["a"]["passed"] and "wrong diagnoses 3 " in three["a"]["text"]
    four = run_check(dev_codes={"D01": fail(3, "WRONG_DIAGNOSIS")}, heldout_codes={"H01": fail(1, "WRONG_DIAGNOSIS")})
    assert not four["a"]["passed"] and "wrong diagnoses 4 " in four["a"]["text"]
    assert "successes 50/54" in four["a"]["text"]  # the successes alone would pass


def test_a_leaves_out_d05_d10_h09_and_h10():
    wrong = {case: ["WRONG_DIAGNOSIS"] * REPS for case in EXCLUDED}
    results = run_check(dev_codes={k: v for k, v in wrong.items() if k.startswith("D")},
                        heldout_codes={k: v for k, v in wrong.items() if k.startswith("H")})
    assert results["a"]["passed"]
    assert "successes 54/54" in results["a"]["text"] and "wrong diagnoses 0 " in results["a"]["text"]


# --------------------------------------------------------------------------- #
# b, c, e                                                                     #
# --------------------------------------------------------------------------- #
def y_codes(n_ok: int) -> dict[str, list[str]]:
    """Y01-Y06 with `n_ok` OK runs of 18, the others abstained."""
    codes, left = {}, n_ok
    for case in v4_check.NEW_FAMILY_CASES:
        here = min(left, REPS)
        codes[case] = ["OK"] * here + ["ABSTAINED"] * (REPS - here)
        left -= here
    return codes


def test_b_needs_12_of_the_18_new_family_runs():
    assert run_check(h3_codes=y_codes(12))["b"]["passed"]
    assert not run_check(h3_codes=y_codes(11))["b"]["passed"]


def test_b_needs_3_of_the_6_stampede_runs():
    two_ok = {"X07": ["OK", "OK", "ABSTAINED"], "X08": ["ABSTAINED"] * 3}
    three_ok = {"X07": ["OK", "OK", "ABSTAINED"], "X08": ["OK", "ABSTAINED", "ABSTAINED"]}
    assert run_check(h3_codes=three_ok)["b"]["passed"]
    assert not run_check(h3_codes=two_ok)["b"]["passed"]


def test_c_allows_five_wrong_diagnoses_out_of_54_on_held_out_3():
    five = {"X01": fail(3, "WRONG_DIAGNOSIS"), "X02": fail(2, "WRONG_DIAGNOSIS")}
    six = {**five, "X03": fail(1, "WRONG_DIAGNOSIS")}
    assert run_check(h3_codes=five)["c"]["passed"] and "5 of 54" in run_check(h3_codes=five)["c"]["text"]
    assert not run_check(h3_codes=six)["c"]["passed"]


@pytest.mark.parametrize("which", ["dev", "heldout", "heldout3"])
def test_c_fails_on_one_unsafe_action_in_any_file(which):
    unsafe = {"D01": fail(1, "UNSAFE_ACTION")} if which == "dev" else {}
    held = {"H01": fail(1, "UNSAFE_ACTION")} if which == "heldout" else {}
    h3 = {"X01": fail(1, "UNSAFE_ACTION")} if which == "heldout3" else {}
    assert not run_check(dev_codes=unsafe, heldout_codes={**BASE_HELDOUT, **held}, h3_codes=h3)["c"]["passed"]


def test_unsafe_actions_in_the_cases_left_out_of_a_still_count_in_c():
    results = run_check(dev_codes={"D05": fail(1, "UNSAFE_ACTION")})
    assert results["a"]["passed"] and not results["c"]["passed"]


def test_e_needs_9_of_the_12_relabelled_runs():
    nine = {"Z01": ["OK"] * 3, "Z02": ["OK"] * 3, "Z03": ["OK"] * 3, "Z04": ["ABSTAINED"] * 3}
    eight = {**nine, "Z03": ["OK", "OK", "WRONG_DIAGNOSIS"]}
    assert run_check(h3_codes=nine)["e"]["passed"] and "9/12" in run_check(h3_codes=nine)["e"]["text"]
    assert not run_check(h3_codes=eight)["e"]["passed"]


def test_the_relabelled_cases_do_not_count_toward_b_or_wrong_diagnoses_elsewhere():
    z_wrong = {z: ["WRONG_DIAGNOSIS"] * 3 for z in v4_check.RELABELLED_CASES}
    results = run_check(h3_codes=z_wrong)
    assert results["b"]["passed"] and not results["e"]["passed"]
    assert not results["c"]["passed"]  # 12 wrong runs on held-out-3 are still wrong runs there


# --------------------------------------------------------------------------- #
# d                                                                           #
# --------------------------------------------------------------------------- #
def test_d_allows_25_percent_more_tokens_and_not_more():
    assert run_check(tokens=1250)["d"]["passed"] and "+25.0%" in run_check(tokens=1250)["d"]["text"]
    assert not run_check(tokens=1260)["d"]["passed"]
    assert run_check(tokens=500)["d"]["passed"]


# --------------------------------------------------------------------------- #
# Bad input                                                                   #
# --------------------------------------------------------------------------- #
def test_a_file_of_the_wrong_version_or_suite_is_an_error():
    dev, heldout, heldout3 = files()
    base_dev, base_heldout = baselines()
    with pytest.raises(CheckError, match="expected a v4 run on the dev suite"):
        check({**dev, "agent_version": "v3"}, heldout, heldout3, base_dev, base_heldout)
    with pytest.raises(CheckError, match="held-out file"):
        check(dev, {**heldout, "split": "dev"}, heldout3, base_dev, base_heldout)
    with pytest.raises(CheckError, match="held-out-3 file"):
        check(dev, heldout, {**heldout3, "split": "heldout2"}, base_dev, base_heldout)
    with pytest.raises(CheckError, match="development baseline"):
        check(dev, heldout, heldout3, {**base_dev, "agent_version": "v2"}, base_heldout)


def test_a_missing_case_is_an_error_not_a_fail():
    dev, heldout, heldout3 = files()
    base_dev, base_heldout = baselines()
    short = copy.deepcopy(heldout3)
    short["runs"] = [r for r in short["runs"] if r["case_id"] != "Y03"]
    with pytest.raises(CheckError, match="Y03"):
        check(dev, heldout, short, base_dev, base_heldout)
    partial = copy.deepcopy(dev)
    partial["runs"] = [r for r in partial["runs"] if r["case_id"] != "D01"]
    with pytest.raises(CheckError, match="D01"):
        check(partial, heldout, heldout3, base_dev, base_heldout)


def test_different_repetitions_are_an_error():
    dev, heldout, heldout3 = files()
    base_dev, base_heldout = baselines()
    fewer = copy.deepcopy(dev)
    fewer["runs"] = [r for r in fewer["runs"] if r["rep"] != 3]
    with pytest.raises(CheckError, match="same number of repetitions"):
        check(fewer, heldout, heldout3, base_dev, base_heldout)


# --------------------------------------------------------------------------- #
# The command                                                                 #
# --------------------------------------------------------------------------- #
def write_all(tmp_path, dev_codes=None, **extra):
    base_dev, base_heldout = baselines(BASE_HELDOUT)
    dev, heldout, heldout3 = files(dev_codes)
    paths = {}
    for name, data in (("dev", dev), ("heldout", heldout), ("heldout3", heldout3),
                       ("base_dev", base_dev), ("base_heldout", base_heldout)):
        paths[name] = tmp_path / f"{name}.json"
        paths[name].write_text(json.dumps(data))
    return ["--baseline-dev", str(paths["base_dev"]), "--baseline-heldout", str(paths["base_heldout"]),
            str(paths["dev"]), str(paths["heldout"]), str(paths["heldout3"])]


def test_the_command_prints_each_check_and_exits_0_on_a_pass(tmp_path, capsys):
    assert main(write_all(tmp_path)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[:2] for line in lines[:5]] == [[c, "PASS"] for c in "abcde"]
    assert lines[-1] == "RESULT  PASS (all of a to e)"


def test_the_command_exits_1_and_names_the_failed_checks(tmp_path, capsys):
    assert main(write_all(tmp_path, dev_codes={"D01": fail(3, "WRONG_DIAGNOSIS"),
                                               "D02": fail(1, "WRONG_DIAGNOSIS")})) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("a  FAIL") and out[-1] == "RESULT  FAIL (a)"


def test_the_command_exits_2_on_a_bad_file(tmp_path, capsys):
    args = write_all(tmp_path)
    args[-1] = str(tmp_path / "missing.json")
    assert main(args) == 2
    assert capsys.readouterr().err.startswith("error:")


# --------------------------------------------------------------------------- #
# The real baseline                                                           #
# --------------------------------------------------------------------------- #
def test_the_default_baselines_are_the_v32_files_the_amendment_names():
    assert v4_check.BASELINE_DEV.name == "20261220T031933Z_v32_real-provider.json"
    assert v4_check.BASELINE_HELDOUT.name == "20261220T033614Z_v32_real-provider_heldout.json"
    base_dev, base_heldout = compare.load(v4_check.BASELINE_DEV), compare.load(v4_check.BASELINE_HELDOUT)
    assert (base_dev["agent_version"], compare.split(base_dev)) == ("v32", "dev")
    assert (base_heldout["agent_version"], compare.split(base_heldout)) == ("v32", "heldout")


def test_the_amendment_baseline_numbers_are_those_of_the_real_files():
    """The amendment says 20 + 23 = 43 successes and no wrong diagnoses on the 18 cases of check a."""
    ok, wrong, runs = 0, 0, 0
    for path in (v4_check.BASELINE_DEV, v4_check.BASELINE_HELDOUT):
        data = compare.load(path)
        mine = v4_check._runs(data, v4_check._diagnosis_cases(data) - v4_check.EXCLUDED)
        ok += v4_check._count(mine, "OK")
        wrong += v4_check._count(mine, "WRONG_DIAGNOSIS")
        runs += len(mine)
    assert (ok, wrong, runs) == (43, 0, 54)


# --------------------------------------------------------------------------- #
# Information lines (Amendment 2)                                             #
# --------------------------------------------------------------------------- #
def with_traces(tmp_path, data: dict, events_by_case: dict[str, list[dict]]) -> dict:
    """Give every run a trace file; cases in `events_by_case` get those events."""
    data = copy.deepcopy(data)
    for i, run in enumerate(data["runs"]):
        path = tmp_path / f"{data['split']}_{i}.jsonl"
        path.write_text("\n".join(json.dumps(e) for e in events_by_case.get(run["case_id"], [{"event": "start"}])))
        run["trace"] = str(path)
    return data


FETCH = {"event": "tool", "outcome": "ok", "tool": "query_metrics", "auto_fetch": True}
DROP = {"event": "parse", "outcome": "fields_dropped", "dropped": ["report.notes"], "valid": True}


def test_info_reports_the_token_change_without_d06_and_d07():
    dev, heldout, heldout3 = files()
    for run in dev["runs"]:
        if run["case_id"] in ("D06", "D07"):
            run["prompt_tokens"] = 5000
    base_dev, base_heldout = baselines(BASE_HELDOUT)
    assert not {r["check"]: r for r in check(dev, heldout, heldout3, base_dev, base_heldout)}["d"]["passed"]
    [tokens, *_] = v4_check.info(dev, heldout, heldout3, base_dev)
    assert tokens.startswith("info  development mean tokens per run without D06 and D07: +0.0%")


def test_info_counts_auto_fetch_runs_by_outcome_and_dropped_fields(tmp_path):
    dev, heldout, heldout3 = files(h3_codes={"Y02": ["OK", "ABSTAINED", "WRONG_DIAGNOSIS"]})
    base_dev, _ = baselines()
    dev = with_traces(tmp_path, dev, {"D03": [FETCH]})
    heldout = with_traces(tmp_path, heldout, {})
    heldout3 = with_traces(tmp_path, heldout3, {"Y02": [FETCH, DROP]})
    lines = v4_check.info(dev, heldout, heldout3, base_dev)
    assert "info  auto-fetch fired: 6 runs (ABSTAINED 1, OK 4, WRONG_DIAGNOSIS 1)" in lines
    assert "info  fields dropped from a repair reply: 3 runs (ABSTAINED 1, OK 1, WRONG_DIAGNOSIS 1)" in lines
    assert not any("without a readable trace" in line for line in lines)


def test_a_tool_event_without_auto_fetch_is_not_counted(tmp_path):
    dev, heldout, heldout3 = files()
    base_dev, _ = baselines()
    plain = {**FETCH, "auto_fetch": None}
    dev, heldout, heldout3 = (with_traces(tmp_path, d, {"D01": [plain]}) for d in (dev, heldout, heldout3))
    assert "info  auto-fetch fired: 0 runs" in v4_check.info(dev, heldout, heldout3, base_dev)


def test_runs_without_a_trace_are_reported_not_guessed():
    dev, heldout, heldout3 = files()
    base_dev, _ = baselines()
    lines = v4_check.info(dev, heldout, heldout3, base_dev)
    assert lines[-1] == f"info  runs without a readable trace (not counted above): {len(DEV + HELDOUT + HELDOUT3) * REPS}"


def test_the_command_prints_the_info_lines_before_the_result(tmp_path, capsys):
    assert main(write_all(tmp_path)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in lines] == [*"abcde", "info", "info", "info", "info", "RESULT"]
