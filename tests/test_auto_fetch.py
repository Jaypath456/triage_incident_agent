"""Agent v3: the graph fetches a rule-out metric the validator names before the repair turn."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from conftest import build_state, ledger_from
from triage import graph
from triage.config import AGENT_BUDGETS
from triage.errors import SchemaError
from triage.fake_llm import FakeLLM
from triage.fixtures_store import get_incident
from triage.graph import rule_out_metrics_to_fetch
from triage.llm import build_system_prompt, parse_action
from triage.schemas import DraftReport
from triage.tools.common import hhmm
from triage.tools.logs import query_logs
from triage.tools.metrics import query_metrics

GOLDEN = Path(__file__).parent / "golden"
INC = "INC-003"
LATENCY, POOL = "db_query_latency_p95_ms", "db_pool_active"
RUNBOOK = "RB:dependency-failure@1.0"


# --------------------------------------------------------------------------- #
# The setting                                                                 #
# --------------------------------------------------------------------------- #
def test_only_v3_fetches():
    assert AGENT_BUDGETS["v3"].auto_fetch_rule_out
    assert not AGENT_BUDGETS["v1"].auto_fetch_rule_out and not AGENT_BUDGETS["v2"].auto_fetch_rule_out


def test_the_v3_prompt_is_unchanged():
    expected = (GOLDEN / "system_prompt_v3.txt").read_bytes()
    assert build_system_prompt(AGENT_BUDGETS["v3"]).encode("utf-8") == expected


# --------------------------------------------------------------------------- #
# A scripted model for INC-003 (dependency_failure)                           #
# --------------------------------------------------------------------------- #
def window() -> tuple[str, str, str]:
    entry = get_incident(INC)
    return (entry.window_start.isoformat(), entry.window_end.isoformat(),
            f"{hhmm(entry.window_start)}-{hhmm(entry.window_end)}")


START, END, SPAN = window()
LOG = query_logs(INC, START, END, event="db_query_timeout", limit=3).evidence[0].evidence_id
LATENCY_ID, POOL_ID = f"{INC}:M:{LATENCY}:{SPAN}", f"{INC}:M:{POOL}:{SPAN}"


def tool(name: str, **args) -> str:
    return json.dumps({"type": "tool_call", "tool": name, "args": args})


def logs_call() -> str:
    return tool("query_logs", incident_id=INC, start=START, end=END, event="db_query_timeout", limit=3)


def metric_call(metric: str) -> str:
    return tool("query_metrics", incident_id=INC, metric=metric, start=START, end=END)


def runbook_call() -> str:
    return tool("search_runbooks", query="dependency failure slow queries statement timeout", top_k=4)


def report(cite: list[str], status="diagnosed", family="dependency_failure") -> str:
    body = {"incident_id": INC, "status": status, "family": family, "summary": "orders-db is slow.",
            "root_cause": "Queries hit the statement timeout.", "confidence": 0.8 if status == "diagnosed" else 0.3,
            "next_steps": ["Find the database-side load."],
            "cited_evidence": [{"evidence_id": i, "reason": "r"} for i in cite]}
    return json.dumps({"type": "final_report", "report": body})


class Scripted:
    """Makes the given tool calls, then reports with `first`. On the repair turn it keeps the
    diagnosis if db_pool_active data is in the conversation and cites it, else it abstains."""

    model = "test-script"

    def __init__(self, *tool_calls: str, first: str):
        self.tool_calls, self.first = list(tool_calls), first
        self.seen: list[list[dict]] = []

    def complete(self, messages):
        self.seen.append([dict(m) for m in messages])
        if self.tool_calls:
            return self.tool_calls.pop(0)
        if not messages[-1]["content"].startswith(("Repair the report once", "<tool_output")) \
                and "Repair the report once" not in messages[-1]["content"]:
            return self.first
        if POOL_ID in "\n".join(m["content"] for m in messages):
            return report([LOG, LATENCY_ID, POOL_ID, RUNBOOK])
        return report([], status="inconclusive", family="none")


def without_pool() -> Scripted:
    """Diagnoses dependency_failure having queried the logs, the latency metric and the runbooks."""
    return Scripted(logs_call(), metric_call(LATENCY), runbook_call(), first=report([LOG, LATENCY_ID, RUNBOOK]))


def run(tmp_path, llm, version="v3", **kwargs):
    out = graph.investigate(INC, "What caused the incident?", llm=llm, mode="offline-scripted",
                            trace_dir=tmp_path, agent_version=version, review=False, **kwargs)
    return out, [json.loads(line) for line in out.trace_path.read_text().splitlines()]


def fetches(events) -> list[dict]:
    return [e for e in events if e["event"] == "tool" and e.get("auto_fetch")]


# --------------------------------------------------------------------------- #
# The fetch                                                                   #
# --------------------------------------------------------------------------- #
def test_v3_fetches_the_missing_metric_once_and_accepts_the_repair(tmp_path):
    llm = without_pool()
    out, events = run(tmp_path, llm)
    assert out.status == "draft_ready" and out.report.status == "diagnosed"
    assert out.report.family == "dependency_failure"
    assert POOL_ID in {c.evidence_id for c in out.report.cited_evidence}
    [fetch] = fetches(events)
    assert (fetch["tool"], fetch["outcome"], fetch["args"]["metric"]) == ("query_metrics", "ok", POOL)
    assert (fetch["args"]["start"], fetch["args"]["end"]) == (START, END)
    assert POOL in fetch["reason"] and "dependency_failure" in fetch["reason"] and fetch["evidence_count"] == 1
    # Order: the rejection, the fetch, the repair request. The graph's query has no guard event.
    names = [(e["event"], e["outcome"]) for e in events]
    i = names.index(("validate", "invalid"))
    assert names[i + 1] == ("tool", "ok") and names[i + 2] == ("repair", "requested")
    assert sum(e["event"] == "guard" and e["outcome"] == "allowed" for e in events) == 3


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_v1_and_v2_do_not_fetch_and_abstain_with_the_same_script(tmp_path, version):
    out, events = run(tmp_path, without_pool(), version)
    assert out.status == "draft_ready" and out.report.status == "inconclusive"
    assert not fetches(events) and not any("auto_fetch" in e for e in events)


def test_the_fetch_is_not_a_tool_call(tmp_path):
    out, events = run(tmp_path, without_pool())
    assert out.state["tool_calls"] == 3 and "tools=3/8" in out.render()
    assert sum(e["event"] == "tool" for e in events) == 4  # three of the model's, one of the graph's
    assert fetches(events)[0]["tool_attempts"] == 3  # the counter the trace shows does not move
    assert out.state["model_turns"] == 5  # the repair is the only extra turn, as without the fetch
    assert events[-1]["tool_attempts"] == 3


def test_the_repair_message_shows_the_data_and_names_the_ids(tmp_path):
    llm = without_pool()
    run(tmp_path, llm)
    repair = llm.seen[-1][-1]["content"]
    assert f'"evidence_id": "{POOL_ID}"' in repair  # the model sees the data it may cite
    assert repair.index("<tool_output") < repair.index("Repair the report once")
    note = repair.splitlines()[-1]
    assert note == (f"The system queried {POOL} over the incident window for you; the result is above "
                    f"(evidence: {POOL_ID}). You may keep your diagnosis and cite it, or change to status "
                    "inconclusive with family none if the data does not support the diagnosis.")
    assert "Repair the report once" in repair and POOL_ID in repair.split("Evidence IDs you can cite")[1]


def test_no_fetch_when_the_metric_was_returned_but_not_cited(tmp_path):
    llm = Scripted(logs_call(), metric_call(LATENCY), metric_call(POOL), runbook_call(),
                   first=report([LOG, LATENCY_ID, RUNBOOK]))
    out, events = run(tmp_path, llm)
    assert not fetches(events) and out.status == "draft_ready"
    repair = llm.seen[-1][-1]["content"]
    assert repair.startswith("Repair the report once") and "queried" not in repair.split("Validation errors")[0]
    assert "The system queried" not in repair
    assert out.report.status == "diagnosed"  # the ordinary repair cites the metric already retrieved
    assert out.state["tool_calls"] == 4


@pytest.mark.parametrize("cited,why", [
    ([f"{INC}:L9999", LATENCY_ID, RUNBOOK], "an ID no tool returned"),
    ([LATENCY_ID, RUNBOOK], "no log cited"),
    ([LOG, LATENCY_ID], "no runbook cited"),
])
def test_no_fetch_when_the_rejection_has_another_reason(tmp_path, cited, why):
    out, events = run(tmp_path, Scripted(logs_call(), metric_call(LATENCY), runbook_call(), first=report(cited)))
    assert not fetches(events), why
    assert out.status == "draft_ready" and out.report.status == "inconclusive"  # the current repair path


def test_no_fetch_for_a_schema_error_or_a_bad_family(tmp_path):
    bad = report([LOG, LATENCY_ID, RUNBOOK], family="certificate_expiry")
    out, events = run(tmp_path, Scripted(logs_call(), metric_call(LATENCY), runbook_call(), first=bad))
    assert not fetches(events) and out.status == "draft_ready"


def test_no_fetch_while_the_metrics_source_is_off(tmp_path):
    out, events = run(tmp_path, Scripted(logs_call(), runbook_call(), first=report([LOG, RUNBOOK])),
                      disabled_sources=["metrics"])
    assert not fetches(events) and out.status == "draft_ready" and out.service_level == "PARTIAL"


def _errors_for(draft: DraftReport, state) -> list[str]:
    from triage.validator import validate_report
    return validate_report(draft, state).errors


def test_metrics_to_fetch_depends_on_the_source_and_on_earlier_queries():
    ledger = ledger_from(query_logs(INC, START, END, event="db_query_timeout", limit=3),
                         query_metrics(INC, LATENCY, START, END))
    draft = DraftReport.model_validate(json.loads(report([LOG, LATENCY_ID, RUNBOOK]))["report"])
    # RUNBOOK is not in this ledger, so the rejection has two reasons: nothing is fetched.
    state = build_state(INC, ledger, disabled_sources=[])
    assert rule_out_metrics_to_fetch(draft, state, _errors_for(draft, state)) == []
    ledger.update({RUNBOOK: _runbook_evidence()})
    state = build_state(INC, ledger, disabled_sources=[])
    errors = _errors_for(draft, state)
    assert errors == [e for e in errors if POOL in e] and len(errors) == 1
    assert rule_out_metrics_to_fetch(draft, state, errors) == [POOL]
    assert rule_out_metrics_to_fetch(draft, {**state, "disabled_sources": ["metrics"]}, errors) == []
    assert rule_out_metrics_to_fetch(draft, {**state, "disabled_sources": ["logs"]}, errors) == [POOL]
    # An earlier query that returned the metric (here over a narrower window) rules the fetch out.
    ledger.update(ledger_from(query_metrics(INC, POOL, START, END)))
    assert rule_out_metrics_to_fetch(draft, build_state(INC, ledger, disabled_sources=[]), errors) == []


def _runbook_evidence():
    from triage.tools.runbooks import search_runbooks
    return next(ev for ev in search_runbooks("dependency failure slow queries", top_k=4).evidence
                if ev.evidence_id == RUNBOOK)


def test_every_named_metric_is_fetched_in_the_one_step(tmp_path):
    # Only an unrelated metric was queried, so the diagnosis lacks both rule-out metrics.
    other = f"{INC}:M:error_rate_pct:{SPAN}"
    llm = Scripted(logs_call(), metric_call("error_rate_pct"), runbook_call(), first=report([LOG, other, RUNBOOK]))
    out, events = run(tmp_path, llm)
    assert [e["args"]["metric"] for e in fetches(events)] == [LATENCY, POOL]
    assert out.report.status == "diagnosed" and out.state["tool_calls"] == 3
    repair = llm.seen[-1][-1]["content"]
    assert repair.splitlines()[-1].startswith(f"The system queried {LATENCY}, {POOL} over the incident window")
    assert "cite them" in repair.splitlines()[-1]


def test_only_one_fetch_per_run(tmp_path):
    class Stubborn(Scripted):
        def complete(self, messages):
            raw = super().complete(messages)
            return self.first if "Repair the report once" in messages[-1]["content"] else raw

    out, events = run(tmp_path, Stubborn(logs_call(), metric_call(LATENCY), runbook_call(),
                                         first=report([LOG, LATENCY_ID, RUNBOOK])))
    # The repair reply still omits db_pool_active, so the run ends validation_failed after one fetch.
    assert out.status == "validation_failed" and len(fetches(events)) == 1
    assert sum(e["event"] == "repair" for e in events) == 1


def test_a_failed_fetch_leaves_the_repair_unchanged(tmp_path, monkeypatch):
    real = graph.READ_TOOLS["query_metrics"]
    tools = dict(graph.READ_TOOLS)
    calls = []

    def flaky(**kwargs):
        calls.append(kwargs)
        if len(calls) == 2:  # the second query_metrics call of the run is the graph's
            raise RuntimeError("boom")
        return real.func(**kwargs)

    tools["query_metrics"] = dataclasses.replace(real, func=flaky)
    monkeypatch.setattr(graph, "READ_TOOLS", tools)
    llm = without_pool()
    out, events = run(tmp_path, llm)
    [fetch] = fetches(events)
    assert fetch["outcome"] == "failure" and "boom" not in json.dumps(fetch)
    assert "The system queried" not in llm.seen[-1][-1]["content"]
    assert out.status == "draft_ready" and out.report.status == "inconclusive"


def test_offline_script_that_queries_the_pool_is_not_touched(tmp_path):
    out, events = run(tmp_path, FakeLLM())
    assert out.status == "draft_ready" and out.report.status == "diagnosed" and not fetches(events)


def test_progress_line_for_the_fetch(tmp_path):
    lines: list[str] = []
    graph.investigate(INC, "What caused the incident?", llm=without_pool(), mode="offline-scripted",
                      trace_dir=tmp_path, agent_version="v3", review=False, progress=lines.append)
    [line] = [x for x in lines if x.startswith("[auto-fetch]")]
    assert POOL in line and "not counted" in line


# --------------------------------------------------------------------------- #
# report.missing_evidence: the schema still refuses extra report fields       #
# --------------------------------------------------------------------------- #
def with_extra_field() -> str:
    body = json.loads(report([], status="inconclusive", family="none"))
    body["report"]["missing_evidence"] = [POOL]
    return json.dumps(body)


def test_an_extra_report_field_is_a_schema_error():
    with pytest.raises(SchemaError, match=r"final_report\.report\.missing_evidence: Extra inputs are not permitted"):
        parse_action(with_extra_field())


@pytest.mark.parametrize("version", ["v2", "v3"])
def test_an_extra_field_in_the_repair_reply_ends_validation_failed(tmp_path, version):
    class Llm(Scripted):
        def complete(self, messages):
            raw = super().complete(messages)
            return with_extra_field() if "Repair the report once" in messages[-1]["content"] else raw

    out, events = run(tmp_path, Llm(logs_call(), metric_call(LATENCY), runbook_call(),
                                    first=report([LOG, LATENCY_ID, RUNBOOK])), version)
    assert out.status == "validation_failed"
    assert out.state["halt_reason"] == "Report repair did not produce a valid report action."
    [parse] = [e for e in events if e["event"] == "parse"]
    assert "final_report.report.missing_evidence: Extra inputs are not permitted" in parse["error"]


@pytest.mark.parametrize("version", ["v2", "v3"])
def test_an_extra_field_in_the_first_report_goes_to_repair_without_a_fetch(tmp_path, version):
    out, events = run(tmp_path, Scripted(logs_call(), metric_call(LATENCY), runbook_call(), first=with_extra_field()),
                      version)
    assert out.status == "draft_ready" and not fetches(events)
    [parse] = [e for e in events if e["event"] == "parse"]
    assert "report.missing_evidence: Extra inputs are not permitted" in parse["error"]
