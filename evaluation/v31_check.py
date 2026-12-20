"""The four checks on a v31 development run (docs/failure_budget.md, agent v31 addendum).

    python -m evaluation.v31_check evaluation/results/<UTC time>_v31_real-provider.json

Reads the result file and the run traces it names (logs/eval/...), and prints PASS or FAIL for
each check with its counts. The result must be a live development run at 3 reps that holds the
same cases and reps as the v2 run it is compared with.

Exit code: 0 all four pass, 1 at least one fails, 2 the files cannot be checked.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evaluation import compare
from evaluation.harness import RESULTS_DIR, read_trace
from triage.paths import REPO_ROOT

V2_RUN = RESULTS_DIR / "20261219T235739Z_v2_real-provider.json"
MIN_SUCCESSES = 23
REPS = 3

Traces = dict[str, list[dict[str, Any]]]  # run_id -> trace events


class CheckError(ValueError):
    """The files cannot be checked; nothing is reported as passed or failed."""


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str

    def line(self) -> str:
        return f"{'PASS' if self.passed else 'FAIL'}  {self.name}) {self.detail}"


SPLIT_NAMES = {"dev": "development", "heldout": "held-out", "heldout2": "held-out-2"}


def require_comparable(data: dict[str, Any], v2: dict[str, Any], version: str = "v31",
                       split: str = "dev") -> None:
    """A partial, scripted or other-suite run could pass the checks without meaning anything."""
    wanted = {"agent_version": version, "mode": "real-provider", "reps": REPS,
              "suite_version": v2["suite_version"]}
    wrong = [f"{key} is {data.get(key)!r}, not {value!r}" for key, value in wanted.items()
             if data.get(key) != value]
    if compare.split(data) != split:
        wrong.append(f"it is not a {SPLIT_NAMES[split]} suite run")
    if wrong:
        raise CheckError(f"not a {version} {SPLIT_NAMES[split]} run: " + "; ".join(wrong))
    runs = sorted((r["case_id"], r["rep"]) for r in data["runs"])
    if runs != sorted((r["case_id"], r["rep"]) for r in v2["runs"]):
        raise CheckError("the run does not hold the same cases and reps as the v2 run")


def load_traces(data: dict[str, Any]) -> Traces:
    traces: Traces = {}
    for run in data["runs"]:
        path = REPO_ROOT / run["trace"]  # an absolute trace path is used as it is
        if not path.is_file():
            raise CheckError(f"missing trace for {run['case_id']} rep {run['rep']}: {run['trace']}")
        events = read_trace(path)
        if not events or events[-1].get("event") != "terminal":
            raise CheckError(f"incomplete trace for {run['case_id']} rep {run['rep']}: {run['trace']}")
        traces[run["run_id"]] = events
    return traces


def label(run: dict[str, Any]) -> str:
    return f"{run['case_id']} rep {run['rep']}"


def listed(items: list[str]) -> str:
    return f" ({', '.join(items)})" if items else ""


def guard_events(events: list[dict[str, Any]], outcome: str, tool: str) -> int:
    return sum(e["event"] == "guard" and e["outcome"] == outcome and e.get("tool") == tool for e in events)


def invalid_searches(data: dict[str, Any], traces: Traces) -> dict[str, int]:
    """Refused search_logs calls per run, for the runs that had any."""
    return {label(r): n for r in data["runs"]
            if (n := guard_events(traces[r["run_id"]], "invalid_arguments", "search_logs"))}


def invalid_searches_detail(invalid: dict[str, int], runs: int) -> str:
    return (f"search_logs guard events with invalid_arguments: {sum(invalid.values())}, "
            f"in {len(invalid)} of {runs} runs{listed(list(invalid))}")


def outcome_checks(data: dict[str, Any], v2: dict[str, Any]) -> list[Check]:
    """Checks c and d, the same for v31 and v32."""
    diagnosis = [r for r in data["runs"] if r["kind"] == "diagnosis"]
    successes = sum(r["passed"] for r in diagnosis)

    def wrong(result: dict[str, Any]) -> set[str]:  # every kind of case, not only diagnosis
        return {r["case_id"] for r in result["runs"] if r["code"] == "WRONG_DIAGNOSIS"}

    new_wrong = sorted(wrong(data) - wrong(v2))
    return [
        Check("c", successes >= MIN_SUCCESSES,
              f"diagnosis successes: {successes}/{len(diagnosis)} (at least {MIN_SUCCESSES} needed)"),
        Check("d", not new_wrong,
              f"cases with a WRONG_DIAGNOSIS run and none in the v2 run: {len(new_wrong)}{listed(new_wrong)}"),
    ]


def run_checks(data: dict[str, Any], v2: dict[str, Any], traces: Traces) -> list[Check]:
    runs = data["runs"]
    invalid = invalid_searches(data, traces)
    diagnosed = [r for r in runs if r["report_status"] == "diagnosed"]
    unsearched = [label(r) for r in diagnosed
                  if not guard_events(traces[r["run_id"]], "allowed", "search_runbooks")]
    return [
        Check("a", not invalid, invalid_searches_detail(invalid, len(runs))),
        Check("b", not unsearched,
              f"runs with a diagnosed report and an allowed search_runbooks call: "
              f"{len(diagnosed) - len(unsearched)} of {len(diagnosed)}{listed(unsearched)}"),
        *outcome_checks(data, v2),
    ]


def report(argv: list[str] | None, version: str, description: str | None,
           checks_of: Callable[[dict[str, Any], dict[str, Any], Traces], list[Check]]) -> int:
    """The command line of a version's check script."""
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("result", type=Path, help=f"a {version} development result file")
    args = parser.parse_args(argv)
    try:
        data, v2 = compare.load(args.result), compare.load(V2_RUN)
        require_comparable(data, v2, version)
        checks = checks_of(data, v2, load_traces(data))
    except (CheckError, OSError, json.JSONDecodeError, KeyError) as exc:
        parser.error(str(exc))
    print(f"{version} run: {args.result.name}\nv2 run:  {V2_RUN.name}")
    for check in checks:
        print(check.line())
    return 0 if all(c.passed for c in checks) else 1


def main(argv: list[str] | None = None) -> int:
    return report(argv, "v31", __doc__, run_checks)


if __name__ == "__main__":
    raise SystemExit(main())
