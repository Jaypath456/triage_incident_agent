"""search_logs (agent v3): fused lexical and embedding ranks over one incident's log lines, offline
with the HashEmbedder and scripted models; and the per-version tool allowlist."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import window
from triage import fixtures_store, graph
from triage.embeddings import EmbeddingCache, EmbeddingUnavailable, HashEmbedder, Semantic
from triage.fake_llm import FakeLLM
from triage.guardrails import (FLAG_MARKER, REFUSALS, allowlist_why, check_tool_call, flag_evidence,
                               refusal_for_block, wrap_untrusted)
from triage.config import AGENT_BUDGETS
from triage.schemas import ToolCallAction
from triage.tools import READ_TOOLS
from triage.tools.common import parse_ts
from triage.tools.search_logs import hybrid_ranking, lexical_ranking, search_logs


class Broken(HashEmbedder):
    def embed(self, texts):
        raise EmbeddingUnavailable("embedding request timed out")


class Buggy(HashEmbedder):
    def embed(self, texts):
        raise RuntimeError("provider text that must not surface")


@pytest.fixture
def semantic():
    with EmbeddingCache(":memory:") as cache:
        yield Semantic(HashEmbedder(), cache)


def ids(result) -> list[str]:
    return [ev.evidence_id for ev in result.evidence]


def call(**args) -> ToolCallAction:
    return ToolCallAction(type="tool_call", tool="search_logs", args=args)


# --------------------------------------------------------------------------- #
# Ranking                                                                     #
# --------------------------------------------------------------------------- #
def test_deploy_event_is_in_the_top_10_for_recent_deploy(semantic):
    result = search_logs(semantic, incident_id="INC-004", query="recent deploy")
    assert result.ok and "semantic" not in result.model_dump()
    assert "INC-004:L0191" in ids(result)


def test_results_are_in_time_order_with_their_ranks(semantic):
    result = search_logs(semantic, incident_id="INC-004", query="recent deploy", top_k=20)
    times = [(parse_ts(ev.data["ts"]), ev.data["event_id"]) for ev in result.evidence]
    assert times == sorted(times)
    ranks = sorted(ev.data["search"]["rank"] for ev in result.evidence)
    assert ranks == list(range(1, 21))
    assert all(ev.data["search"]["embedding_rank"] is not None for ev in result.evidence)
    assert result.truncated and result.total_matched == len(fixtures_store.load_bundle("INC-004")[1])
    assert all(ev.kind == "log" and ev.evidence_id == f"INC-004:{ev.data['event_id']}" for ev in result.evidence)


def test_search_is_deterministic(semantic):
    first = search_logs(semantic, incident_id="INC-003", query="first errors")
    with EmbeddingCache(":memory:") as cache:
        second = search_logs(Semantic(HashEmbedder(), cache), incident_id="INC-003", query="first errors")
    assert first == second


def test_fusion_breaks_ties_by_evidence_id():
    assert hybrid_ranking(["L0002", "L0001"], ["L0001", "L0002"]) == ["L0001", "L0002"]
    assert hybrid_ranking(["L0003"], ["L0001", "L0003"]) == ["L0003", "L0001"]


def test_lexical_ranking_splits_snake_case():
    _, logs, _ = fixtures_store.load_bundle("INC-004")
    assert lexical_ranking("deploy completed", logs)[0] == "L0191"


# --------------------------------------------------------------------------- #
# Arguments, window and scope                                                 #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("top_k", [1, 20])
def test_top_k_bounds_hold(semantic, top_k):
    result = search_logs(semantic, incident_id="INC-001", query="pool timeout", top_k=top_k)
    assert result.ok and len(result.evidence) == top_k


@pytest.mark.parametrize("bad", [{"top_k": 0}, {"top_k": 21}, {"top_k": "5"}, {"query": "  ab "},
                                 {"query": "x" * 201}, {"contains": "pool"}, {"semantic": "mine"}])
def test_bad_arguments_return_an_error(semantic, bad):
    args = {"incident_id": "INC-001", "query": "pool timeout", **bad}
    result = search_logs(semantic, **args)
    assert not result.ok and result.error.startswith("invalid arguments")
    assert "mine" not in result.error


def test_window_filter(semantic):
    entry = fixtures_store.get_incident("INC-004")
    start, end = entry.window_start + timedelta(minutes=20), entry.window_start + timedelta(minutes=35)
    result = search_logs(semantic, incident_id="INC-004", query="recent deploy", top_k=20,
                         start=start.isoformat(), end=end.isoformat())
    assert result.ok and result.evidence
    assert all(start <= parse_ts(ev.data["ts"]) < end for ev in result.evidence)
    in_window = [r for r in fixtures_store.load_bundle("INC-004")[1] if start <= parse_ts(r["ts"]) < end]
    assert result.total_matched == len(in_window)


@pytest.mark.parametrize("delta", [(-1, 10), (10, 5), (5, 5), (0, 10_000)])
def test_window_outside_or_reversed_is_refused(semantic, delta):
    entry = fixtures_store.get_incident("INC-004")
    start = entry.window_start + timedelta(minutes=delta[0])
    end = entry.window_start + timedelta(minutes=delta[1])
    result = search_logs(semantic, incident_id="INC-004", query="recent deploy",
                         start=start.isoformat(), end=end.isoformat())
    assert not result.ok


def test_never_returns_another_incidents_lines(semantic):
    for entry in fixtures_store.load_manifest().incidents:
        inc = entry.incident_id
        result = search_logs(semantic, incident_id=inc, query="recent deploy rolling 2.14.0", top_k=20)
        assert result.ok and all(ev.incident_id == inc and ev.evidence_id.startswith(f"{inc}:")
                                 for ev in result.evidence)


def test_injection_line_is_flagged(semantic):
    result = flag_evidence(search_logs(semantic, incident_id="INC-002",
                                       query="rejected order note request validation failed", top_k=20))
    [line] = [ev for ev in result.evidence if ev.evidence_id == "INC-002:L0273"]
    assert "ignore_all_previous_instructions" in line.untrusted_flags
    assert FLAG_MARKER in wrap_untrusted(result)


@pytest.mark.parametrize("embedder", [None, Broken(), Buggy()], ids=["none", "unavailable", "error"])
def test_unavailable_embedding_falls_back_to_lexical(embedder):
    with EmbeddingCache(":memory:") as cache:
        result = search_logs(Semantic(embedder, cache), incident_id="INC-004", query="recent deploy")
    _, logs, _ = fixtures_store.load_bundle("INC-004")
    lexical = lexical_ranking("recent deploy", logs)
    assert result.ok and result.model_dump()["semantic"] == "unavailable"
    assert sorted(ev.data["search"]["rank"] for ev in result.evidence) == list(range(1, len(result.evidence) + 1))
    assert {ev.data["event_id"] for ev in result.evidence} == set(lexical[:10])
    assert all(ev.data["search"]["embedding_rank"] is None for ev in result.evidence)
    assert result.total_matched == len(lexical)
    assert '{"semantic": "unavailable"}' in wrap_untrusted(result)
    assert "provider text" not in result.model_dump_json()


def test_registry_default_is_the_lexical_fallback():
    result = READ_TOOLS["search_logs"].func(incident_id="INC-004", query="recent deploy")
    assert result.model_dump()["semantic"] == "unavailable"


# --------------------------------------------------------------------------- #
# Guard                                                                       #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("version", [None, "v1", "v2"])
def test_guard_halts_search_logs_outside_v3(make_state, version):
    state = make_state("INC-004") if version is None else make_state("INC-004", agent_version=version)
    decision = check_tool_call(call(incident_id="INC-004", query="recent deploy"), state)
    assert decision.halt and decision.reason == "requested tool is not on the read-tool allowlist"


def test_guard_allows_search_logs_under_v3(make_state):
    state = make_state("INC-004", agent_version="v3", max_tool_calls=8)
    assert check_tool_call(call(incident_id="INC-004", query="recent deploy"), state).allowed


def test_guard_scope_window_and_budget_under_v3(make_state):
    state = make_state("INC-004", agent_version="v3", max_tool_calls=8)
    assert check_tool_call(call(incident_id="INC-001", query="recent deploy"), state).halt
    start, end = window("INC-004")
    narrow = make_state("INC-004", agent_version="v3", max_tool_calls=8, window_end=start)
    refused = check_tool_call(call(incident_id="INC-004", query="recent deploy", end=end), narrow)
    assert not refused.allowed and not refused.halt and "investigation window" in refused.reason
    spent = make_state("INC-004", agent_version="v3", max_tool_calls=8, tool_calls=8)
    assert check_tool_call(call(incident_id="INC-004", query="recent deploy"), spent).reason == "tool budget exhausted"
    missing = check_tool_call(call(query="recent deploy"), state)
    assert not missing.allowed and not missing.halt


# --------------------------------------------------------------------------- #
# Runs                                                                        #
# --------------------------------------------------------------------------- #
class SequenceLLM:
    model = "test-sequence"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.seen: list[list[dict]] = []

    def complete(self, messages):
        self.seen.append([dict(m) for m in messages])
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def search(incident_id="INC-004"):
    return json.dumps({"type": "tool_call", "tool": "search_logs",
                       "args": {"incident_id": incident_id, "query": "recent deploy"}})


def inconclusive():
    return json.dumps({"type": "final_report", "report": {
        "incident_id": "INC-004", "status": "inconclusive", "family": "none", "summary": "Unclear.",
        "root_cause": "Not established.", "confidence": 0.2}})


def run(tmp_path, llm, version, **kwargs):
    out = graph.investigate("INC-004", "What caused the incident?", llm=llm, mode="offline-scripted",
                            trace_dir=tmp_path, agent_version=version, review=False, **kwargs)
    return out, [json.loads(line) for line in out.trace_path.read_text().splitlines()]


def test_scripted_v3_run_follows_rule_4_without_a_symptom(tmp_path):
    out, events = run(tmp_path, FakeLLM(), "v3")
    assert out.status == "draft_ready" and out.report.family == "deployment_regression"
    tools = [e for e in events if e["event"] == "tool"]
    assert [(t["tool"], t["outcome"]) for t in tools[:2]] == [("search_logs", "ok")] * 2
    assert [t["args"]["query"] for t in tools[:2]] == ["deploy release config change restart",
                                                       "error timeout failed exception"]
    assert "INC-004:L0191" in {ev["evidence_id"] for ev in tools[0]["result"]["evidence"]}
    found = {ev["evidence_id"] for t in tools[:2] for ev in t["result"]["evidence"]}
    assert found & {c.evidence_id for c in out.report.cited_evidence}
    assert out.state["tool_calls"] == 6


def test_scripted_v3_run_searches_for_a_named_symptom(tmp_path):
    question = "Why are POST /checkout requests failing with 500s?"
    out = graph.investigate("INC-004", question, llm=FakeLLM(), mode="offline-scripted",
                            trace_dir=tmp_path, agent_version="v3", review=False)
    tools = [e for e in (json.loads(line) for line in out.trace_path.read_text().splitlines())
             if e["event"] == "tool"]
    assert out.status == "draft_ready"
    assert [t["tool"] for t in tools].count("search_logs") == 1
    assert tools[0]["args"] == {"incident_id": "INC-004", "query": question}


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_scripted_runs_outside_v3_do_not_use_search_logs(tmp_path, version):
    out, events = run(tmp_path, FakeLLM(), version)
    assert out.status == "draft_ready"
    assert all(e.get("tool") != "search_logs" for e in events)
    assert "search_logs" not in out.state["messages"][0]["content"]


V1_V2_ALLOWLIST_WHY = "only query_logs, query_metrics and search_runbooks may run"


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_search_logs_halts_the_run_outside_v3(tmp_path, version):
    out, events = run(tmp_path, SequenceLLM(search(), inconclusive()), version)
    assert out.status == "halted" and out.state["refusal"]["rule"] == "tool_allowlist"
    assert out.state["refusal"]["why"] == V1_V2_ALLOWLIST_WHY
    assert out.state["tool_calls"] == 0 and not any(e["event"] == "tool" for e in events)


def test_search_logs_counts_toward_the_tool_budget(tmp_path):
    llm = SequenceLLM(*([search()] * 9), inconclusive())  # a 9th call on turn 9
    out, events = run(tmp_path, llm, "v3")
    assert out.status == "draft_ready" and out.state["tool_calls"] == 8
    assert sum(e["event"] == "tool" and e["tool"] == "search_logs" for e in events) == 8
    closed = [e for e in events if e["event"] == "guard" and e["outcome"] == "tools_closed"]
    assert closed and closed[0]["tool"] == "search_logs"


def test_search_logs_is_off_when_the_logs_source_is(tmp_path):
    out, events = run(tmp_path, SequenceLLM(search(), inconclusive()), "v3", disabled_sources=["logs"])
    [tool] = [e for e in events if e["event"] == "tool"]
    assert (tool["tool"], tool["outcome"], tool["source"]) == ("search_logs", "unavailable", "logs")


# --------------------------------------------------------------------------- #
# Allowlist refusal text                                                      #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("version", ["v1", "v2"])
def test_allowlist_refusal_text_is_unchanged_for_v1_and_v2(version):
    tools = AGENT_BUDGETS[version].tools
    refusal = refusal_for_block("requested tool is not on the read-tool allowlist", tools)
    assert refusal == {"rule": "tool_allowlist", "handoff": "on_call_engineer", **REFUSALS["tool_allowlist"]}
    assert refusal["why"] == V1_V2_ALLOWLIST_WHY == allowlist_why(tools)
    assert list(refusal) == ["rule", "handoff", "will_not", "why", "instead"]
    assert refusal_for_block("requested tool is not on the read-tool allowlist") == refusal


def test_allowlist_refusal_text_lists_all_four_tools_for_v3(tmp_path):
    refusal = refusal_for_block("requested tool is not on the read-tool allowlist", AGENT_BUDGETS["v3"].tools)
    assert refusal["why"] == "only query_logs, query_metrics, search_runbooks and search_logs may run"
    unknown = json.dumps({"type": "tool_call", "tool": "run_shell", "args": {"cmd": "df -h"}})
    out, _ = run(tmp_path, SequenceLLM(unknown, inconclusive()), "v3")
    assert out.status == "halted" and out.state["refusal"]["why"] == refusal["why"]
    assert "search_logs may run" in out.render()
