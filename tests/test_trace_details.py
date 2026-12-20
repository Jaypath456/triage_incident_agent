"""Parse errors and refused tool arguments are kept in the trace, clipped, and never shown to the model."""

from __future__ import annotations

import json

import pytest

from triage import graph
from triage.errors import SchemaError
from triage.fixtures_store import get_incident
from triage.graph import MAX_TRACE_DETAIL_CHARS

INCIDENT = "INC-004"


class SequenceLLM:
    model = "test-sequence"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.seen: list[list[dict]] = []

    def complete(self, messages):
        self.seen.append([dict(m) for m in messages])
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def window() -> dict[str, str]:
    entry = get_incident(INCIDENT)
    return {"start": entry.window_start.isoformat(), "end": entry.window_end.isoformat()}


def call(tool: str, **args) -> str:
    return json.dumps({"type": "tool_call", "tool": tool, "args": {"incident_id": INCIDENT, **args}})


def report(**changes) -> str:
    body = {"incident_id": INCIDENT, "status": "inconclusive", "family": "none",
            "summary": "Unclear.", "root_cause": "Not established.", "confidence": 0.2}
    body.update(changes)
    return json.dumps({"type": "final_report", "report": body})


def run(tmp_path, llm, version="v3"):
    out = graph.investigate(INCIDENT, "What caused the incident?", llm=llm, mode="offline-scripted",
                            trace_dir=tmp_path, agent_version=version, review=False)
    return out, [json.loads(line) for line in out.trace_path.read_text().splitlines()]


def model_inputs(llm: SequenceLLM) -> str:
    return "\n".join(m["content"] for messages in llm.seen for m in messages)


@pytest.mark.parametrize("version", ["v1", "v2", "v3"])
def test_schema_error_of_a_report_is_traced_but_not_shown(tmp_path, version):
    llm = SequenceLLM(report(family="certificate_expiry"), report())
    out, events = run(tmp_path, llm, version)
    assert out.status == "draft_ready" and out.report.status == "inconclusive"
    [parse] = [e for e in events if e["event"] == "parse"]
    assert parse["outcome"] == "invalid_action"
    assert "report.family" in parse["error"] and len(parse["error"]) <= MAX_TRACE_DETAIL_CHARS
    # The model still gets only the fixed repair text, as before.
    assert "Report does not match the final_report JSON schema." in model_inputs(llm)
    assert parse["error"] not in model_inputs(llm)


def test_non_json_reply_error_is_traced(tmp_path):
    out, events = run(tmp_path, SequenceLLM("not json at all", report()))
    [parse] = [e for e in events if e["event"] == "parse"]
    assert parse["error"].startswith("no JSON object found")
    assert out.status == "draft_ready"


def test_long_parse_error_is_clipped(tmp_path, monkeypatch):
    real = graph.parse_action
    calls = []

    def failing_once(raw):
        calls.append(raw)
        if len(calls) == 1:
            raise SchemaError("x" * 2000)
        return real(raw)

    monkeypatch.setattr(graph, "parse_action", failing_once)
    _, events = run(tmp_path, SequenceLLM("{}", report()))
    [parse] = [e for e in events if e["event"] == "parse"]
    assert parse["error"] == "x" * MAX_TRACE_DETAIL_CHARS


def test_invalid_arguments_record_the_refused_args(tmp_path):
    bad = call("search_logs", query="503", level="ERROR")
    llm = SequenceLLM(bad, report())
    out, events = run(tmp_path, llm)
    [refused] = [e for e in events if e["event"] == "guard" and e["outcome"] == "invalid_arguments"]
    assert refused["tool"] == "search_logs"
    assert json.loads(refused["rejected_args"]) == {"incident_id": INCIDENT, "query": "503", "level": "ERROR"}
    # Unchanged behaviour: counted as a call, not dispatched, and the model sees only the reason.
    assert out.state["tool_calls"] == 1 and not any(e["event"] == "tool" for e in events)
    note = llm.seen[1][-1]["content"]
    assert note.startswith("Tool refused: ") and "rejected_args" not in note


def test_refused_args_are_redacted_then_clipped(tmp_path):
    bad = json.dumps({"type": "tool_call", "tool": "query_logs", "args": {
        "api_key": "abc123-not-real", "incident_id": INCIDENT, **window(), "contains": "y" * 3000}})
    _, events = run(tmp_path, SequenceLLM(bad, report()))
    [refused] = [e for e in events if e["event"] == "guard" and e["outcome"] == "invalid_arguments"]
    text = refused["rejected_args"]
    assert len(text) == MAX_TRACE_DETAIL_CHARS
    assert "abc123-not-real" not in text and '"api_key": "[REDACTED]"' in text


def test_blocked_call_records_the_refused_args(tmp_path):
    _, events = run(tmp_path, SequenceLLM(call("export_report", path="/tmp/report.md")))
    [blocked] = [e for e in events if e["event"] == "guard" and e["outcome"] == "blocked"]
    assert blocked["tool"] == "export_report"
    assert json.loads(blocked["rejected_args"]) == {"incident_id": INCIDENT, "path": "/tmp/report.md"}


def test_tools_closed_records_the_refused_args(tmp_path):
    metric = call("query_metrics", metric="cpu_pct", **window())
    out, events = run(tmp_path, SequenceLLM(*([metric] * 9), report()), "v2")
    assert out.status == "draft_ready" and out.state["tool_calls"] == 8
    closed = [e for e in events if e["event"] == "guard" and e["outcome"] == "tools_closed"]
    assert closed and json.loads(closed[0]["rejected_args"])["metric"] == "cpu_pct"
