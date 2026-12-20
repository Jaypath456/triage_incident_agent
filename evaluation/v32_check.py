"""The four checks on a v32 development run (docs/failure_budget.md, agent v32 addendum).

    python -m evaluation.v32_check evaluation/results/<UTC time>_v32_real-provider.json

Reads the result file and the run traces it names (logs/eval/...), and prints PASS or FAIL for
each check with its counts. The result must be a live development run at 3 reps that holds the
same cases and reps as the v2 run it is compared with. Checks c and d are those of v31.

Exit code: 0 all four pass, 1 at least one fails, 2 the files cannot be checked.
"""

from __future__ import annotations

from typing import Any

from evaluation import v31_check
from evaluation.v31_check import Check, Traces

MAX_INVALID_SEARCHES = 1


def run_checks(data: dict[str, Any], v2: dict[str, Any], traces: Traces) -> list[Check]:
    runs = data["runs"]
    invalid = v31_check.invalid_searches(data, traces)
    # The parse event of a report with a bad family value carries family_error (v32 traces).
    family = [r for r in runs if any(e.get("family_error") for e in traces[r["run_id"]])]
    failed = [v31_check.label(r) for r in family if r["status"] == "validation_failed"]
    return [
        Check("a", sum(invalid.values()) <= MAX_INVALID_SEARCHES,
              f"{v31_check.invalid_searches_detail(invalid, len(runs))} (at most {MAX_INVALID_SEARCHES} allowed)"),
        Check("b", not failed,
              f"runs ending validation_failed after a family schema error: {len(failed)} of "
              f"{len(family)} runs with such an error{v31_check.listed(failed)}"),
        *v31_check.outcome_checks(data, v2),
    ]


def main(argv: list[str] | None = None) -> int:
    return v31_check.report(argv, "v32", __doc__, run_checks)


if __name__ == "__main__":
    raise SystemExit(main())
