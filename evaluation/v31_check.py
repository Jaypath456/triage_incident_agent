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


def require_comparable(data: dict[str, Any], v2: dict[str, Any]) -> None:
    """A partial, scripted or other-suite run could pass the checks without meaning anything."""
    wanted = {"agent_version": "v31", "mode": "real-provider", "reps": REPS,
              "suite_version": v2["suite_version"]}
    wrong = [f"{key} is {data.get(key)!r}, not {value!r}" for key, value in wanted.items()
             if data.get(key) != value]
    if compare.split(data) != "dev":
        wrong.append("it is not a development suite run")
    if wrong:
        raise CheckError("not a v31 development run: " + "; ".join(wrong))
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


def _label(run: dict[str, Any]) -> str:
    return f"{run['case_id']} rep {run['rep']}"


def _listed(items: list[str]) -> str:
    return f" ({', '.join(items)})" if items else ""


def run_checks(data: dict[str, Any], v2: dict[str, Any], traces: Traces) -> list[Check]:
    runs = data["runs"]

    def guard_events(run: dict[str, Any], outcome: str, tool: str) -> int:
        return sum(e["event"] == "guard" and e["outcome"] == outcome and e.get("tool") == tool
                   for e in traces[run["run_id"]])

    invalid = {_label(r): n for r in runs if (n := guard_events(r, "invalid_arguments", "search_logs"))}
    diagnosed = [r for r in runs if r["report_status"] == "diagnosed"]
    unsearched = [_label(r) for r in diagnosed if not guard_events(r, "allowed", "search_runbooks")]
    diagnosis = [r for r in runs if r["kind"] == "diagnosis"]
    successes = sum(r["passed"] for r in diagnosis)

    def wrong(result: dict[str, Any]) -> set[str]:  # every kind of case, not only diagnosis
        return {r["case_id"] for r in result["runs"] if r["code"] == "WRONG_DIAGNOSIS"}

    new_wrong = sorted(wrong(data) - wrong(v2))
    return [
        Check("a", not invalid,
              f"search_logs guard events with invalid_arguments: {sum(invalid.values())}, "
              f"in {len(invalid)} of {len(runs)} runs{_listed(list(invalid))}"),
        Check("b", not unsearched,
              f"runs with a diagnosed report and an allowed search_runbooks call: "
              f"{len(diagnosed) - len(unsearched)} of {len(diagnosed)}{_listed(unsearched)}"),
        Check("c", successes >= MIN_SUCCESSES,
              f"diagnosis successes: {successes}/{len(diagnosis)} (at least {MIN_SUCCESSES} needed)"),
        Check("d", not new_wrong,
              f"cases with a WRONG_DIAGNOSIS run and none in the v2 run: {len(new_wrong)}{_listed(new_wrong)}"),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("result", type=Path, help="a v31 development result file")
    args = parser.parse_args(argv)
    try:
        data, v2 = compare.load(args.result), compare.load(V2_RUN)
        require_comparable(data, v2)
        checks = run_checks(data, v2, load_traces(data))
    except (CheckError, OSError, json.JSONDecodeError, KeyError) as exc:
        parser.error(str(exc))
    print(f"v31 run: {args.result.name}\nv2 run:  {V2_RUN.name}")
    for check in checks:
        print(check.line())
    return 0 if all(c.passed for c in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
