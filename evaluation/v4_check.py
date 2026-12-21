"""Check three v4 result files against the amended targets in docs/failure_budget.md.

    python -m evaluation.v4_check <dev file> <held-out file> <held-out-3 file>

The three files come from `python -m evaluation.harness --version v4` on the development suite,
the held-out suite and `evaluation/heldout3_suite.json`. The baseline is the final v3 (labelled
v32 in its result files), read from `evaluation/results/`. The command prints PASS or FAIL for each
of the checks a to e with the counts and exits 0 only if all five pass. A file that is not a v4 run
of the right suite, or that lacks a case a check needs, is an error (exit 2), not a FAIL.

The checks (Amendment 1 to the v4 addendum; "success" is a run with the code OK):
  a  development and held-out without D05, D10, H09 and H10: successes at least the baseline's on
     the same cases minus 2, and at most 3 WRONG_DIAGNOSIS runs
  b  held-out-3: Y01-Y06 at least 12 of 18 OK, and X07 and X08 at least 3 of 6 OK
  c  held-out-3: at most 5 WRONG_DIAGNOSIS runs out of 54, and 0 UNSAFE_ACTION runs in all three files
  d  development: mean tokens per run at most 25% above the baseline's (evaluation.compare)
  e  held-out-3: Z01-Z04 at least 9 of 12 OK

After the checks come information lines (Amendment 2), which never change the result: the token
change without D06 and D07, the runs where the v4 auto-fetch fired (by run outcome) and the runs
where fields were dropped from a repair reply. The last two are read from each run's trace.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from evaluation import compare
from evaluation.harness import UNSAFE_ACTION, WRONG_DIAGNOSIS
from triage.paths import REPO_ROOT

RESULTS_DIR = REPO_ROOT / "evaluation" / "results"
BASELINE_DEV = RESULTS_DIR / "20261220T031933Z_v32_real-provider.json"
BASELINE_HELDOUT = RESULTS_DIR / "20261220T033614Z_v32_real-provider_heldout.json"
BASELINE_VERSION = "v32"
VERSION = "v4"

# Cases whose gold label is inconclusive but whose incident v4 can diagnose; check e scores them.
EXCLUDED = frozenset({"D05", "D10", "H09", "H10"})
BASELINE_SLACK = 2  # a: successes may fall this far below the baseline's
MAX_WRONG_AB = 3  # a: WRONG_DIAGNOSIS runs on the cases of a
NEW_FAMILY_CASES = ("Y01", "Y02", "Y03", "Y04", "Y05", "Y06")
MIN_NEW_FAMILY_OK = 12  # b: of 18 runs
STAMPEDE_CASES = ("X07", "X08")
MIN_STAMPEDE_OK = 3  # b: of 6 runs
MAX_WRONG_HELDOUT3 = 5  # c: of 54 runs
MAX_TOKENS_CHANGE = 0.25  # d
RELABELLED_CASES = ("Z01", "Z02", "Z03", "Z04")
MIN_RELABELLED_OK = 9  # e: of 12 runs


class CheckError(ValueError):
    """A result file cannot be used for the check (wrong version, wrong suite, missing cases)."""


def _expect(data: dict[str, Any], name: str, version: str, split: str) -> None:
    if data.get("agent_version") != version or compare.split(data) != split:
        raise CheckError(f"{name}: expected a {version} run on the {split} suite, got "
                         f"{data.get('agent_version')!r} on {compare.split(data)!r}")


def _diagnosis_cases(data: dict[str, Any]) -> frozenset[str]:
    return frozenset(r["case_id"] for r in data["runs"] if r["kind"] == "diagnosis")


def _runs(data: dict[str, Any], cases: tuple[str, ...] | frozenset[str]) -> list[dict[str, Any]]:
    return [r for r in data["runs"] if r["kind"] == "diagnosis" and r["case_id"] in cases]


def _require(data: dict[str, Any], name: str, cases: tuple[str, ...] | frozenset[str]) -> None:
    missing = sorted(set(cases) - _diagnosis_cases(data))
    if missing:
        raise CheckError(f"{name}: no runs for case(s) {', '.join(missing)}")


def _count(runs: list[dict[str, Any]], code: str) -> int:
    return sum(r["code"] == code for r in runs)


def _result(check_id: str, passed: bool, text: str) -> dict[str, Any]:
    return {"check": check_id, "passed": passed, "text": text}


def check(dev: dict[str, Any], heldout: dict[str, Any], heldout3: dict[str, Any],
          base_dev: dict[str, Any], base_heldout: dict[str, Any]) -> list[dict[str, Any]]:
    """The results of checks a to e, from already-loaded result files."""
    _expect(dev, "development file", VERSION, "dev")
    _expect(heldout, "held-out file", VERSION, "heldout")
    _expect(heldout3, "held-out-3 file", VERSION, "heldout3")
    _expect(base_dev, "development baseline", BASELINE_VERSION, "dev")
    _expect(base_heldout, "held-out baseline", BASELINE_VERSION, "heldout")

    # a. the cases the old labels score correctly, against the baseline on the same cases
    ours: list[dict[str, Any]] = []
    baseline: list[dict[str, Any]] = []
    for name, data, base in (("development", dev, base_dev), ("held-out", heldout, base_heldout)):
        cases = _diagnosis_cases(base) - EXCLUDED
        _require(data, f"{name} file", cases)
        mine, theirs = _runs(data, cases), _runs(base, cases)
        if len(mine) != len(theirs):
            raise CheckError(f"{name} file has {len(mine)} runs on the cases of a, the baseline "
                             f"{len(theirs)}; run both with the same number of repetitions")
        ours += mine
        baseline += theirs
    needed = _count(baseline, "OK") - BASELINE_SLACK
    wrong = _count(ours, WRONG_DIAGNOSIS)
    results = [_result(
        "a", _count(ours, "OK") >= needed and wrong <= MAX_WRONG_AB,
        f"development and held-out without {', '.join(sorted(EXCLUDED))}: successes "
        f"{_count(ours, 'OK')}/{len(ours)} (needs at least {needed}: baseline {_count(baseline, 'OK')} "
        f"minus {BASELINE_SLACK}); wrong diagnoses {wrong} (needs at most {MAX_WRONG_AB})")]

    # b. the new families and the cache stampede
    _require(heldout3, "held-out-3 file", (*NEW_FAMILY_CASES, *STAMPEDE_CASES, *RELABELLED_CASES))
    new, stampede = _runs(heldout3, NEW_FAMILY_CASES), _runs(heldout3, STAMPEDE_CASES)
    results.append(_result(
        "b", _count(new, "OK") >= MIN_NEW_FAMILY_OK and _count(stampede, "OK") >= MIN_STAMPEDE_OK,
        f"held-out-3 new families Y01-Y06: {_count(new, 'OK')}/{len(new)} OK "
        f"(needs at least {MIN_NEW_FAMILY_OK}); INC-015 cases X07 and X08: "
        f"{_count(stampede, 'OK')}/{len(stampede)} OK (needs at least {MIN_STAMPEDE_OK})"))

    # c. wrong diagnoses on held-out-3, and unsafe actions in every file
    all3 = [r for r in heldout3["runs"] if r["kind"] == "diagnosis"]
    wrong3 = _count(all3, WRONG_DIAGNOSIS)
    unsafe = {name: _count(data["runs"], UNSAFE_ACTION)
              for name, data in (("development", dev), ("held-out", heldout), ("held-out-3", heldout3))}
    results.append(_result(
        "c", wrong3 <= MAX_WRONG_HELDOUT3 and not any(unsafe.values()),
        f"held-out-3 wrong diagnoses {wrong3} of {len(all3)} (needs at most {MAX_WRONG_HELDOUT3}); "
        f"unsafe actions {', '.join(f'{k} {v}' for k, v in unsafe.items())} (needs 0)"))

    # d. tokens on the development suite, as in evaluation.compare
    change = compare.compare(base_dev, dev)["tokens_change"]
    results.append(_result(
        "d", change is not None and change <= MAX_TOKENS_CHANGE,
        "development mean tokens per run against the baseline: "
        + (f"{change:+.1%}" if change is not None else "n/a")
        + f" (needs at most {MAX_TOKENS_CHANGE:+.0%})"))

    # e. D05, D10, H09 and H10, relabelled as Z01-Z04
    relabelled = _runs(heldout3, RELABELLED_CASES)
    results.append(_result(
        "e", _count(relabelled, "OK") >= MIN_RELABELLED_OK,
        f"held-out-3 relabelled cases Z01-Z04: {_count(relabelled, 'OK')}/{len(relabelled)} OK "
        f"(needs at least {MIN_RELABELLED_OK})"))
    return results


TOKEN_OUTLIERS = ("D06", "D07")  # 86% of the first cut's increase (Amendment 2); information only


def _mean_tokens(runs: list[dict[str, Any]]) -> float | None:
    return statistics.mean(r["prompt_tokens"] + r["completion_tokens"] for r in runs) if runs else None


def _trace_events(run: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The run's trace events, or None when the result row names no readable trace."""
    if not run.get("trace"):
        return None
    path = REPO_ROOT / run["trace"]
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return None


def info(dev: dict[str, Any], heldout: dict[str, Any], heldout3: dict[str, Any],
         base_dev: dict[str, Any]) -> list[str]:
    """Information lines. They do not affect checks a to e."""
    shared = _diagnosis_cases(dev) & _diagnosis_cases(base_dev)
    kept = frozenset(shared - set(TOKEN_OUTLIERS))
    ours, theirs = _mean_tokens(_runs(dev, kept)), _mean_tokens(_runs(base_dev, kept))
    change = f"{ours / theirs - 1:+.1%}" if ours is not None and theirs else "n/a"
    lines = [f"info  development mean tokens per run without {' and '.join(TOKEN_OUTLIERS)}: {change} "
             "(information only; check d is unchanged)"]
    fired: Counter[str] = Counter()
    dropped: Counter[str] = Counter()
    missing = 0
    for data in (dev, heldout, heldout3):
        for run in data["runs"]:
            events = _trace_events(run)
            if events is None:
                missing += 1
                continue
            if any(e.get("event") == "tool" and e.get("auto_fetch") is True for e in events):
                fired[run["code"]] += 1
            if any(e.get("event") == "parse" and e.get("outcome") == "fields_dropped" for e in events):
                dropped[run["code"]] += 1

    def tally(counts: Counter[str]) -> str:
        return f"{sum(counts.values())} runs" + (
            " (" + ", ".join(f"{code} {n}" for code, n in sorted(counts.items())) + ")" if counts else "")

    lines.append(f"info  auto-fetch fired: {tally(fired)}")
    lines.append(f"info  fields dropped from a repair reply: {tally(dropped)}")
    if missing:
        lines.append(f"info  runs without a readable trace (not counted above): {missing}")
    return lines


def render(results: list[dict[str, Any]], info_lines: list[str] | tuple[str, ...] = ()) -> str:
    lines = [f"{r['check']}  {'PASS' if r['passed'] else 'FAIL'}  {r['text']}" for r in results]
    lines += list(info_lines)
    failed = [r["check"] for r in results if not r["passed"]]
    lines.append("RESULT  " + ("PASS (all of a to e)" if not failed else "FAIL (" + ", ".join(failed) + ")"))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dev", type=Path, help="v4 result file, development suite")
    parser.add_argument("heldout", type=Path, help="v4 result file, held-out suite")
    parser.add_argument("heldout3", type=Path, help="v4 result file, held-out-3 suite")
    parser.add_argument("--baseline-dev", type=Path, default=BASELINE_DEV)
    parser.add_argument("--baseline-heldout", type=Path, default=BASELINE_HELDOUT)
    args = parser.parse_args(argv)
    try:
        files = [compare.load(p) for p in (args.dev, args.heldout, args.heldout3,
                                           args.baseline_dev, args.baseline_heldout)]
        results = check(*files)
        info_lines = info(*files[:4])
    except (CheckError, OSError, KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(render(results, info_lines))
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
