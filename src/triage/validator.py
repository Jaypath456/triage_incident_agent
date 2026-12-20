"""Report schema and citation validation."""

from __future__ import annotations

import re
from collections import Counter
from typing import get_args

from triage.schemas import DraftReport, Evidence, Family, RunState, StrictModel

MAX_ID_ECHO = 80
MAX_PARTIAL_CONFIDENCE = 0.5
# Families a report can diagnose. A runbook of any other family is reference material.
REPORT_FAMILIES = frozenset(get_args(Family)) - {"none"}

# Metric evidence IDs look like INC-003:M:db_pool_active:1800-1900.
_METRIC_ID_RE = re.compile(r"^INC-\d{3}:M:([a-z0-9_]+):\d{4}-\d{4}$")

# Metrics a diagnosis has to cite to rule out the look-alike family, with what each one shows.
RULE_OUT_METRICS: dict[str, tuple[tuple[str, str], ...]] = {
    "connection_pool_exhaustion": (("db_query_latency_p95_ms", "shows the database itself is healthy"),),
    "dependency_failure": (("db_query_latency_p95_ms", "shows the database is slow"),
                           ("db_pool_active", "shows the app pool is not saturated")),
}


def rule_out_gaps(family: str, cited: list[Evidence]) -> list[tuple[str, str]]:
    """(metric, error) for each rule-out metric a diagnosis of `family` must cite and has not."""
    have = _cited_metric_names(cited)
    return [(metric, f"a {family} diagnosis must cite metric {metric} ({why}); "
                     "query it and cite the returned ID")
            for metric, why in RULE_OUT_METRICS.get(family, ()) if metric not in have]


def _cited_evidence(report: DraftReport, ledger: dict[str, Evidence]) -> list[Evidence]:
    return [ledger[i] for i in dict.fromkeys(c.evidence_id for c in report.cited_evidence) if i in ledger]


def rule_out_only(report: DraftReport, state: RunState, errors: list[str]) -> list[str]:
    """The rule-out metrics a rejected diagnosis lacks, if that is the only reason `errors` has;
    otherwise an empty list."""
    if report.status != "diagnosed":
        return []
    gaps = rule_out_gaps(report.family, _cited_evidence(report, state["evidence_ledger"]))
    return [metric for metric, _ in gaps] if gaps and set(errors) == {error for _, error in gaps} else []


def _cited_metric_names(cited: list[Evidence]) -> set[str]:
    names = set()
    for ev in cited:
        match = _METRIC_ID_RE.match(ev.evidence_id) if ev.kind == "metric" else None
        if match:
            names.add(match.group(1))
    return names


class ValidationResult(StrictModel):
    ok: bool
    errors: list[str]


def _show(evidence_id: str) -> str:
    """Cited IDs come from model output: quote them, bounded in length."""
    text = evidence_id if len(evidence_id) <= MAX_ID_ECHO else evidence_id[:MAX_ID_ECHO] + "..."
    return repr(text)


def validate_report(report: DraftReport, state: RunState) -> ValidationResult:
    """Check a schema-valid draft against this run's evidence ledger and status rules.

    Error strings are short and actionable; they are fed back to the model on repair.

    The rule-out check for connection_pool_exhaustion and dependency_failure only confirms
    that the required metrics were retrieved and cited. It does not check that their values
    support the claim.
    """
    errors: list[str] = []
    ledger: dict[str, Evidence] = state["evidence_ledger"]

    # a. incident scope
    if report.incident_id != state["incident_id"]:
        errors.append(f"incident_id must be {state['incident_id']} (the incident of this run)")

    # b. citations resolve in THIS run; c. no duplicates
    cited_ids = [c.evidence_id for c in report.cited_evidence]
    for evidence_id in dict.fromkeys(cited_ids):
        if evidence_id not in ledger:
            errors.append(f"cited evidence_id {_show(evidence_id)} was not returned by a tool "
                          "in this run; cite only IDs from tool results")
    for evidence_id, count in Counter(cited_ids).items():
        if count > 1:
            errors.append(f"evidence_id {_show(evidence_id)} is cited {count} times; cite each ID once")

    cited = _cited_evidence(report, ledger)
    kinds = {ev.kind for ev in cited}

    # d-f. status rules
    if report.status == "diagnosed":
        if report.family == "none":
            errors.append("a diagnosed report needs a family; use status 'inconclusive' if the "
                          "evidence does not identify one")
        for kind in ("log", "metric", "runbook"):
            if kind not in kinds:
                errors.append(f"a diagnosed report must cite at least one {kind} evidence item; "
                              f"query it and cite the returned ID")
        runbook_families = {ev.data.get("family") for ev in cited if ev.kind == "runbook"}
        if "runbook" in kinds and report.family != "none" and report.family not in runbook_families:
            errors.append(f"no cited runbook matches family {report.family!r}; cite that family's "
                          "runbook or change the family")
        for ev in cited:
            if ev.kind == "runbook" and ev.data.get("family") not in REPORT_FAMILIES:
                errors.append(f"evidence_id {_show(ev.evidence_id)} is reference material for a failure "
                              "outside the supported families and cannot be cited in a diagnosed report; "
                              "remove it, or use status 'inconclusive' with family 'none' if it explains "
                              "the evidence")
        errors.extend(error for _, error in rule_out_gaps(report.family, cited))
    elif report.family != "none":
        errors.append(f"status {report.status!r} must use family 'none'; only 'diagnosed' "
                      "reports name a family")

    # g. flagged content cannot support a conclusion
    for ev in cited:
        if ev.untrusted_flags:
            errors.append(f"evidence_id {_show(ev.evidence_id)} contains flagged instruction-like "
                          "text and cannot be cited; remove it")

    # h. partial reports stay low-confidence
    if report.status in ("inconclusive", "budget_exceeded") and report.confidence > MAX_PARTIAL_CONFIDENCE:
        errors.append(f"confidence must be <= {MAX_PARTIAL_CONFIDENCE} for status {report.status!r}")

    return ValidationResult(ok=not errors, errors=errors)
