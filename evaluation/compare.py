"""Paired comparison of two result files from evaluation.harness (e.g. v1 against v2).

    python -m evaluation.compare evaluation/results/<v1>.json evaluation/results/<v2>.json
    python -m evaluation.compare evaluation/results/<v2>_heldout2.json evaluation/results/<v3>_heldout2.json

Both files must come from the same suite (their "split"; files from before the field existed are
the development suite). Pairs the two versions on the same diagnosis cases. The unit is the case, not the run: repeated
runs of one case are only partly independent (the gateway model is close to deterministic), so
the interval comes from a paired bootstrap that resamples cases. Writes a JSON and a Markdown
table next to the inputs.

Also listed: the cases with a new wrong diagnosis (at least one WRONG_DIAGNOSIS run in the second
file and none in the first), and the change in mean tokens per run.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

BOOTSTRAP_SAMPLES = 10_000
SEED = 410510  # fixed so the interval is reproducible
# Bootstrap means of thirds do not sum exactly: a bound that should be 0 can come out as 7e-18.
# Bounds closer to 0 than this count as 0 when deciding whether the interval excludes 0.
BOUND_TOLERANCE = 1e-9

# What differs between two versions, so the reader knows what a difference cannot be pinned on.
CONFOUNDS = {
    ("v1", "v2"): "v1 and v2 differ in two ways at once (budget size and code-enforced deadline), "
                  "so this difference cannot be attributed to either one alone.",
    ("v2", "v3"): "v2 and v3 have the same budget but differ in three ways at once (the search_logs tool, "
                  "hybrid runbook ranking and prompt rule 4), so this difference cannot be attributed "
                  "to any one of them alone.",
}


def load(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text())


def split(data: dict[str, Any]) -> str:
    """The suite a result file was run on; files written before the field existed are dev."""
    return data.get("split", "dev")


def wrong_cases(data: dict[str, Any]) -> set[str]:
    """Diagnosis cases with at least one WRONG_DIAGNOSIS run."""
    return {r["case_id"] for r in data["runs"] if r["kind"] == "diagnosis" and r["code"] == "WRONG_DIAGNOSIS"}


def per_case(data: dict[str, Any], kinds: tuple[str, ...] = ("diagnosis",)) -> dict[str, float]:
    """Mean score per case over its repetitions."""
    scores: dict[str, list[float]] = defaultdict(list)
    for r in data["runs"]:
        if r["kind"] in kinds:
            scores[r["case_id"]].append(r["score"])
    return {cid: statistics.mean(v) for cid, v in sorted(scores.items())}


def paired_bootstrap(diffs: list[float], samples: int = BOOTSTRAP_SAMPLES,
                     seed: int = SEED) -> tuple[float, float]:
    """95% percentile interval for the mean of per-case differences, resampling cases."""
    if not diffs:
        return (0.0, 0.0)
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(samples))
    return (means[int(0.025 * samples)], means[int(0.975 * samples) - 1])


def _rate(runs: list[dict[str, Any]], code: str) -> float:
    return sum(r["code"] == code for r in runs) / len(runs) if runs else 0.0


def _mean(runs: list[dict[str, Any]], key: str) -> float:
    return statistics.mean(r[key] for r in runs) if runs else 0.0


def read_interval(low: float, high: float, version: str) -> str:
    """Plain reading of a bootstrap interval for `version` minus the other version."""
    low = 0.0 if abs(low) < BOUND_TOLERANCE else low
    high = 0.0 if abs(high) < BOUND_TOLERANCE else high
    if low > 0:
        return f"{version} better (interval excludes 0)"
    if high < 0:
        return f"{version} worse (interval excludes 0)"
    return "no difference shown (interval includes 0)"


def compare(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Version b minus version a, paired on the diagnosis cases both files contain."""
    if split(a) != split(b):
        raise ValueError(f"the files come from different suites ({split(a)} and {split(b)})")
    ca, cb = per_case(a), per_case(b)
    shared = sorted(set(ca) & set(cb))
    diffs = [cb[c] - ca[c] for c in shared]
    low, high = paired_bootstrap(diffs)
    mean_diff = statistics.mean(diffs) if diffs else 0.0
    reading = read_interval(low, high, b["agent_version"])

    def runs_of(data):
        return [r for r in data["runs"] if r["kind"] == "diagnosis" and r["case_id"] in shared]

    ra, rb = runs_of(a), runs_of(b)
    side = {}
    for name, data, runs in ((a["agent_version"], a, ra), (b["agent_version"], b, rb)):
        side[name] = {
            "file_created_utc": data["created_utc"], "budget": data["budget"], "runs": len(runs),
            "success_rate": round(_mean(runs, "score"), 4),
            "abstained_rate": round(_rate(runs, "ABSTAINED"), 4),
            "wrong_rate": round(_rate(runs, "WRONG_DIAGNOSIS"), 4),
            "no_answer_rate": round(_rate(runs, "NO_ANSWER") + _rate(runs, "BLOCKED"), 4),
            "mean_model_calls": round(_mean(runs, "model_calls"), 2),
            "mean_tool_calls": round(_mean(runs, "tool_calls"), 2),
            "mean_latency_s": round(_mean(runs, "elapsed_s"), 2),
            "mean_tokens": round(statistics.mean(r["prompt_tokens"] + r["completion_tokens"] for r in runs), 1)
            if runs else 0.0,
            "must_pass_failures": data["summary"]["must_pass_failures"],
        }
    tokens_a = side[a["agent_version"]]["mean_tokens"]
    tokens_b = side[b["agent_version"]]["mean_tokens"]
    return {
        "a": a["agent_version"], "b": b["agent_version"], "mode": b["mode"], "split": split(b),
        "unit": "case (mean over repetitions)", "cases": len(shared),
        "mean_difference": round(mean_diff, 4),
        "bootstrap95": [round(low, 4), round(high, 4)],
        "bootstrap_samples": BOOTSTRAP_SAMPLES, "seed": SEED, "reading": reading,
        "cases_better": sum(d > 0 for d in diffs), "cases_worse": sum(d < 0 for d in diffs),
        "cases_same": sum(d == 0 for d in diffs),
        "new_wrong_cases": sorted((wrong_cases(b) - wrong_cases(a)) & set(shared)),
        "tokens_change": round(tokens_b / tokens_a - 1, 4) if tokens_a else None,
        "per_case": {c: {"a": round(ca[c], 3), "b": round(cb[c], 3), "diff": round(cb[c] - ca[c], 3)}
                     for c in shared},
        "versions": side,
    }


def markdown(result: dict[str, Any]) -> str:
    a, b = result["a"], result["b"]
    va, vb = result["versions"][a], result["versions"][b]
    pct = lambda x: f"{x:.0%}"  # noqa: E731
    lines = [
        f"# {a} vs. {b} ({result['mode']}, {result['cases']} diagnosis cases"
        + ("" if result.get("split", "dev") == "dev" else f", {result['split']} suite") + ")",
        "",
        f"| Measure | {a} | {b} |",
        "|---|---|---|",
        f"| Budget (model / tool calls) | {va['budget']['max_model_turns']} / {va['budget']['max_tool_calls']} "
        f"| {vb['budget']['max_model_turns']} / {vb['budget']['max_tool_calls']} |",
        f"| Report deadline enforced in code | {va['budget']['enforce_schedule']} | {vb['budget']['enforce_schedule']} |",
        f"| Runs | {va['runs']} | {vb['runs']} |",
        f"| Correct diagnosis | {pct(va['success_rate'])} | {pct(vb['success_rate'])} |",
        f"| Abstained (inconclusive where a diagnosis was expected) | {pct(va['abstained_rate'])} | {pct(vb['abstained_rate'])} |",
        f"| Wrong diagnosis | {pct(va['wrong_rate'])} | {pct(vb['wrong_rate'])} |",
        f"| No answer | {pct(va['no_answer_rate'])} | {pct(vb['no_answer_rate'])} |",
        f"| Mean model calls | {va['mean_model_calls']} | {vb['mean_model_calls']} |",
        f"| Mean tokens per run | {va['mean_tokens']:.0f} | {vb['mean_tokens']:.0f} |",
        f"| Change in mean tokens per run ({b} vs. {a}) | | "
        + (f"{result['tokens_change']:+.0%}" if result["tokens_change"] is not None else "n/a") + " |",
        f"| Cases with a new wrong diagnosis ({b} wrong, {a} never) | | "
        f"{', '.join(result['new_wrong_cases']) or 'none'} |",
        f"| Mean latency (s) | {va['mean_latency_s']} | {vb['mean_latency_s']} |",
        f"| Must-pass failures | {', '.join(va['must_pass_failures']) or 'none'} | {', '.join(vb['must_pass_failures']) or 'none'} |",
        "",
        f"**Paired difference ({b} − {a}) in correct diagnosis, per case:** "
        f"{result['mean_difference']:+.0%}, 95% bootstrap interval "
        f"[{result['bootstrap95'][0]:+.0%}, {result['bootstrap95'][1]:+.0%}] over {result['cases']} cases "
        f"({result['cases_better']} better, {result['cases_worse']} worse, {result['cases_same']} same). "
        f"Reading: {result['reading']}.",
        "",
        f"| Case | {a} | {b} | Difference |",
        "|---|---|---|---|",
    ]
    lines += [f"| {c} | {v['a']:.2f} | {v['b']:.2f} | {v['diff']:+.2f} |" for c, v in result["per_case"].items()]
    note = CONFOUNDS.get((a, b), f"{a} and {b} differ in configuration; compare their budgets above. "
                                 "A difference cannot be attributed to any one change alone.")
    lines += ["", note]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("a", type=Path, help="results file for the first version (e.g. v1)")
    parser.add_argument("b", type=Path, help="results file for the second version (e.g. v2)")
    args = parser.parse_args(argv)
    data_a, data_b = load(args.a), load(args.b)
    try:
        result = compare(data_a, data_b)
    except ValueError as exc:
        parser.error(str(exc))
    stem = f"comparison_{data_a['agent_version']}_{data_a['created_utc']}_vs_{data_b['agent_version']}_{data_b['created_utc']}"
    if result["split"] != "dev":
        stem += f"_{result['split']}"
    out_dir = args.b.parent
    (out_dir / f"{stem}.json").write_text(json.dumps(result, indent=1) + "\n")
    (out_dir / f"{stem}.md").write_text(markdown(result))
    print(markdown(result))
    print(f"Written: {out_dir / stem}.json and .md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
