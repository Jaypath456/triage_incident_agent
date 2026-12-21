"""Agent v4 fixes after the first v4 run (Amendment 2): auto-fetch of missing rule-out metrics,
field cleanup on the repair turn and the "Distinguish from" additions. v1 to v3 keep none of them."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest

from conftest import build_state, ledger_from, window
from triage import graph
from triage.config import AGENT_BUDGETS
from triage.embeddings import EmbeddingCache, HashEmbedder, Semantic
from triage.graph import AUTO_FETCH_NOTE, auto_fetch_metrics
from triage.paths import REPO_ROOT
from triage.schemas import DraftReportV4
from triage.tools.logs import query_logs
from triage.tools.metrics import query_metrics
from triage.tools.runbooks import (load_additions, load_runbooks, load_runbooks_v4, search_runbooks,
                                   search_runbooks_hybrid, search_runbooks_hybrid_v4)
from triage.validator import validate_report

RUNBOOKS = REPO_ROOT / "runbooks"
ADDITIONS = {
    "dependency-failure": (
        "Slow query regression: the slow_query lines all repeat one statement text and other statements keep "
        "their usual speed, often right after a ddl_completed event or an index change. A failing database is "
        "slow across many statements.",
        "Cache stampede: look for cache_flushed, cache_refresh or cache_miss events just before onset and "
        "slow_query lines repeating one catalog read, while request_rate_rps stays flat. The database is a "
        "victim and recovers as the cache refills.",
        "Certificate expiry, DNS resolution failure and rate limit throttling also break checkout, but nothing "
        "is slow: db_query_latency_p95_ms stays at baseline. Look for tls_handshake_failed, name resolution "
        "errors or 429 responses.",
    ),
    "connection-pool-exhaustion": (
        "Thread pool saturation: requests queue on worker threads while db_pool_active stays below "
        "db_pool_max with no db_pool_timeout events, and routes that never touch the database slow down too.",
    ),
    "deployment-regression": (
        "Memory leak: a release can start a leak, but then mem_used_pct climbs slowly and failures come much "
        "later as process_killed or service_restarted, with no repeating new exception.",
    ),
}
# search_runbooks output under v3 (lexical, then hybrid with the HashEmbedder), as sha256 of its JSON,
# recorded before the v4 additions were written.
V3_SEARCH = [
    ('timed out waiting for a connection from pool', 2, "81acab8dfcf00a17d35a87d800250b2c40038e65cc6593199bd895cb25c5e0e1",
     "c2adbb597f004b8fb2d8356eef292c5fff3a542d31aa97f29e6aa2f22d2547d2"),
    ('timed out waiting for a connection from pool', 4, "5bc8ce6c061cc8e82aeed8d6f2d9bbedf84583d1208679c0a350d84dbd8de4a5",
     "15716d607a87d9d89ae291f324842f17c7c5989f5226ae7a5c1f2e5115e8fd3e"),
    ('certificate expired TLS handshake failed', 2, "88ea2a96780a565a2f233d62b441cc4b8cbd818eb0f61f1b737f62d411929186",
     "35b1ee7be389ffd2b2dd93e27c8c9ac8fa9b4549b0123a5686abe3b4b3d3c871"),
    ('certificate expired TLS handshake failed', 4, "f3ef1d630caf4a8c673dc0bd8ef9f3280458e20543c9db3fa33bdfd581099ef3",
     "f5a2bfdf6756f82d0efa1a7e34aba0fc10f20d805905d682144bd7db48a398a9"),
    ('dependency_failure orders-db slow query latency', 2, "d239ff2903962ac870c31208b13cb69443f150df7766e541a37dd140e08fff2b",
     "004f182c4ad59ee6e4fef75137d1efbac77f078bf3c1f232128b7566ce9591fb"),
    ('dependency_failure orders-db slow query latency', 4, "60bb565dcca6eea7bf54d8f9492d8111a5fab3c0e002a5e3da391716069aac37",
     "efedfdc48e501c48c2fff15604e42c419afeb90d761fdb49e720df9a391c5521"),
    ('cache stampede flushed catalog', 2, "0876dc2182c13a4226af38926b79bdc9b63d8e02be5d358ae06675d27fa02a1c",
     "716f2bfcdb1d0da23a988fd368d4e8974bef066b55d79022c3012e3cbdca7f08"),
    ('cache stampede flushed catalog', 4, "0876dc2182c13a4226af38926b79bdc9b63d8e02be5d358ae06675d27fa02a1c",
     "f707250e5cc7fc8d641c136354d19e4d8447baa73fca8d9814a86b8f94394445"),
    ('memory leak OOM killed restart', 2, "8bd2a794651a176de59e81b440ad8d5956e62ac036df45b6f5ae61023cd1c50c",
     "318eee1fc0e597d72f9e281751a118f59713a2d8c36fe3d0a2739520d547a459"),
    ('memory leak OOM killed restart', 4, "448ddfa904e4484b212964fa1eb8a1a8379b0deb1fe6589820f390875230eed8",
     "d957acefa38d3d34449292b2823066aa4f44ebe01d6ae665b660bcafada891ac"),
    ('429 too many requests retry-after', 2, "10d71281f95d5b0fedc6068c046ad0c2ac75074cd8e0a627b83224d4564397f7",
     "bbded6ba7ab9f88d308f732951ac083ec182cb47f64ad18672471bd62f91f114"),
    ('429 too many requests retry-after', 4, "e62ae48fdce71788e9e3b709a091ff84774b3b17a300bdfbcb35461d9dfa86b2",
     "f490930ac479cdb609796041c26be4b72f21095e8afd194146f39df8c2afd003"),
    ('thread pool saturation worker queue', 2, "89806e282ceb18c4760cf3dc3721449459c73a7785ff9368a018e1440f95e526",
     "c43b6b86c37ff8d75f363fc3bf7d9ba24bebb542f265f8cf489ad6b7a658ee14"),
    ('thread pool saturation worker queue', 4, "63fa53606e26e7fbd9dacc888f26a635bb178a620ad8434c91bf32f77f3b1270",
     "cfecb04d04ab4ebe90bbc551df09fafe4eea49bf6a3a26d903cfacec33c76784"),
    ('deploy release new exception', 2, "05b6f05a01ad9340315bf6af61b59f5303f3b4bf916cb36d72a9a186ca940a08",
     "043171e4dbe8e0dc43a16651d59944d8b4c46a317d06aeeb432e95a1ab938872"),
    ('deploy release new exception', 4, "8c2749ef5b2e7c0feed8fa3bfa48e435f9e6d7a6d2a42439383986467d857ea3",
     "d8486b0709f87cf812a875f05c9782987d27fc1d3c95d99c184b885ea563a5ff"),
]
# The runbook files, as they were before the v4 additions.
RUNBOOK_FILES = {
    "cache-stampede.md": "b06027d01b189a4471533fbca0ff51db2c1aab3d32582c869fe8d0369d56646e",
    "certificate-expiry.md": "59dfc3ccfacb718cedeac5a2edbc67e5eb2f9e07b5fbf8ad2c83ee567d74587c",
    "connection-pool-exhaustion.md": "6af6d785d38a055f9f3fac4bf151e2dc7a85c8c8e7cefa7c054b413b99094daf",
    "dependency-failure.md": "87803b924e2821058186f1fc691b9758728e1257ea5dd6df223476b607e8b635",
    "deployment-regression.md": "8fedc67d81f78232fc7d3cf0c4b4d30ed52c0353521999a988e568d3d6c9da9b",
    "disk-exhaustion.md": "65555652c33e90a601c895bee05d6a31996cf89b7b91f559e112188bc96e855c",
    "dns-resolution-failure.md": "375713b57cf6d1795aa9f5ddad9549fc1a2dd9b23be90807b7d90d4cb30e04e2",
    "memory-leak.md": "97ce92b5c635df6553beab9fe3c7452d54a3bc63ed16caf193e2018aee9393af",
    "rate-limit-throttling.md": "722623d19ae0f47089b971bdb4242f49109a88be7920a2fa33849f1fbb9d1ac3",
    "slow-query-regression.md": "dd620e236db76bfafc7a7407cd450ac2ffa47b7472473e9ed04b8a6d8025a602",
    "thread-pool-saturation.md": "fd7f68f27322494e353c1d4a232b42ffe44d35e963d7488fe9b968d82039213d",
}


# --------------------------------------------------------------------------- #
# Runs                                                                        #
# --------------------------------------------------------------------------- #
class SequenceLLM:
    model = "test-sequence"

    def __init__(self, *responses: str) -> None:
        self.responses = list(responses)
        self.seen: list[list[dict]] = []

    def complete(self, messages):
        self.seen.append([dict(m) for m in messages])
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def tool(name: str, **args: Any) -> str:
    return json.dumps({"type": "tool_call", "tool": name, "args": args})


def final(incident: str, cite: list[str], status: str = "diagnosed", family: str = "none",
          extra: dict | None = None, action_extra: dict | None = None, **changes: Any) -> str:
    report = {"incident_id": incident, "status": status, "family": family, "summary": "s",
              "root_cause": "r", "confidence": 0.8 if status == "diagnosed" else 0.3,
              "cited_evidence": [{"evidence_id": i, "reason": "x"} for i in cite], **changes, **(extra or {})}
    return json.dumps({"type": "final_report", "report": report, **(action_extra or {})})


def run(tmp_path, incident: str, llm, version: str = "v4", **kwargs):
    lines: list[str] = []
    out = graph.investigate(incident, "What caused the incident?", llm=llm, mode="offline-scripted",
                            trace_dir=tmp_path, agent_version=version, review=False, progress=lines.append,
                            **kwargs)
    events = [json.loads(line) for line in out.trace_path.read_text().splitlines()]
    return out, events, lines


def fetched(events) -> list[dict]:
    return [e for e in events if e["event"] == "tool" and e.get("auto_fetch") is True]


# INC-016: certificate expiry, 08:00-09:00 UTC.
CERT_LOG, CERT_RB = "INC-016:L0159", "RB:certificate-expiry@1.0"
CERT_RATE = "INC-016:M:request_rate_rps:0800-0900"
CERT_LATENCY = "INC-016:M:db_query_latency_p95_ms:0800-0900"
CERT_ERRORS = "INC-016:M:error_rate_pct:0800-0900"


def cert_calls(*metrics: str) -> list[str]:
    start, end = window("INC-016")
    return [tool("query_logs", incident_id="INC-016", start=start, end=end, event="tls_handshake_failed", limit=1),
            *(tool("query_metrics", incident_id="INC-016", metric=m, start=start, end=end) for m in metrics),
            tool("search_runbooks", query="expired TLS certificate at the load balancer", top_k=2)]


def cert_draft(*metric_ids: str) -> str:
    return final("INC-016", [CERT_LOG, *metric_ids, CERT_RB], family="certificate_expiry")


# --------------------------------------------------------------------------- #
# Auto-fetch                                                                  #
# --------------------------------------------------------------------------- #
def test_a_certificate_draft_missing_latency_gets_one_fetch_and_is_accepted(tmp_path):
    llm = SequenceLLM(*cert_calls("request_rate_rps"), cert_draft(CERT_RATE),
                      cert_draft(CERT_RATE, CERT_LATENCY))
    out, events, lines = run(tmp_path, "INC-016", llm)
    assert out.status == "draft_ready", out.state["halt_reason"]
    assert (out.report.status, out.report.family) == ("diagnosed", "certificate_expiry")
    [fetch] = fetched(events)
    assert fetch["args"]["metric"] == "db_query_latency_p95_ms" and fetch["outcome"] == "ok"
    assert "db_query_latency_p95_ms" in fetch["reason"] and "certificate_expiry" in fetch["reason"]
    repair = llm.seen[-1][-1]["content"]
    assert CERT_LATENCY in repair and AUTO_FETCH_NOTE in repair
    assert repair.index("Evidence IDs: " + CERT_LATENCY) > 0
    [line] = [line for line in lines if line.startswith("[auto-fetch]")]
    assert line.startswith("[auto-fetch] query_metrics metric=db_query_latency_p95_ms: ok, 1 evidence")


def test_the_fetch_does_not_count_as_a_tool_call(tmp_path):
    llm = SequenceLLM(*cert_calls("request_rate_rps"), cert_draft(CERT_RATE),
                      cert_draft(CERT_RATE, CERT_LATENCY))
    out, events, _ = run(tmp_path, "INC-016", llm)
    model_calls = [e for e in events if e["event"] == "tool" and not e.get("auto_fetch")]
    assert out.state["tool_calls"] == len(model_calls) == 3
    assert fetched(events)[0]["tool_attempts"] == 3  # the counter does not move
    assert out.state["max_tool_calls"] == 8


def test_a_draft_missing_two_metrics_fetches_both_in_one_step(tmp_path):
    llm = SequenceLLM(*cert_calls("error_rate_pct"), cert_draft(CERT_ERRORS),
                      cert_draft(CERT_ERRORS, CERT_RATE, CERT_LATENCY))
    out, events, _ = run(tmp_path, "INC-016", llm)
    assert out.status == "draft_ready" and out.report.family == "certificate_expiry"
    assert [e["args"]["metric"] for e in fetched(events)] == ["db_query_latency_p95_ms", "request_rate_rps"]
    assert out.state["auto_fetch_done"] and out.state["auto_fetch_ids"] == [CERT_LATENCY, CERT_RATE]
    repair = llm.seen[-1][-1]["content"]
    assert repair.count(AUTO_FETCH_NOTE) == 1 and CERT_LATENCY in repair and CERT_RATE in repair


def test_no_fetch_when_the_metric_was_returned_but_not_cited(tmp_path):
    llm = SequenceLLM(*cert_calls("request_rate_rps", "db_query_latency_p95_ms"), cert_draft(CERT_RATE),
                      final("INC-016", [CERT_LOG], status="inconclusive"))
    out, events, lines = run(tmp_path, "INC-016", llm)
    assert not fetched(events) and not any(line.startswith("[auto-fetch]") for line in lines)
    assert AUTO_FETCH_NOTE not in llm.seen[-1][-1]["content"]
    assert out.status == "draft_ready" and out.report.status == "inconclusive"


def test_no_fetch_for_another_rejection_reason(tmp_path):
    llm = SequenceLLM(*cert_calls("request_rate_rps"), cert_draft(CERT_RATE, "INC-016:L9999"),
                      final("INC-016", [CERT_LOG], status="inconclusive"))
    out, events, _ = run(tmp_path, "INC-016", llm)
    [invalid] = [e for e in events if e["event"] == "validate" and e["outcome"] == "invalid"]
    assert any("db_query_latency_p95_ms" in err for err in invalid["errors"])  # still missing, but ...
    assert not fetched(events)  # ... another error means no fetch
    assert AUTO_FETCH_NOTE not in llm.seen[-1][-1]["content"]


def test_no_fetch_when_the_metrics_source_is_disabled():
    start, end = window("INC-016")
    ledger = ledger_from(query_logs("INC-016", start, end, event="tls_handshake_failed", limit=1),
                         query_metrics("INC-016", "request_rate_rps", start, end),
                         search_runbooks("expired TLS certificate at the load balancer", top_k=2))
    report = DraftReportV4.model_validate(json.loads(cert_draft(CERT_RATE))["report"])
    on = build_state("INC-016", ledger, agent_version="v4", disabled_sources=[])
    errors = validate_report(report, on).errors
    assert auto_fetch_metrics(report, on, errors) == (["db_query_latency_p95_ms"], None)
    off = build_state("INC-016", ledger, agent_version="v4", disabled_sources=["metrics"])
    assert auto_fetch_metrics(report, off, errors) == ([], "metrics source disabled for this run")
    done = build_state("INC-016", ledger, agent_version="v4", disabled_sources=[], auto_fetch_done=True)
    assert auto_fetch_metrics(report, done, errors) == ([], None)  # one fetch step per run


def test_a_run_with_metrics_disabled_never_fetches(tmp_path):
    llm = SequenceLLM(*cert_calls("request_rate_rps"), cert_draft(),
                      final("INC-016", [CERT_LOG], status="inconclusive"))
    out, events, _ = run(tmp_path, "INC-016", llm, disabled_sources=["metrics"])
    assert not fetched(events) and out.status == "draft_ready"


def test_the_fetched_data_may_still_end_inconclusive(tmp_path):
    llm = SequenceLLM(*cert_calls("request_rate_rps"), cert_draft(CERT_RATE),
                      final("INC-016", [CERT_LOG, CERT_LATENCY], status="inconclusive"))
    out, events, _ = run(tmp_path, "INC-016", llm)
    assert len(fetched(events)) == 1 and out.report.status == "inconclusive"


# INC-003: dependency failure, 18:00-19:00 UTC. A dependency_failure draft without db_pool_active.
def dependency_script() -> list[str]:
    start, end = window("INC-003")
    return [tool("query_logs", incident_id="INC-003", start=start, end=end, event="db_query_timeout", limit=1),
             tool("query_metrics", incident_id="INC-003", metric="db_query_latency_p95_ms", start=start, end=end),
             tool("search_runbooks", query="statement timeout slow queries database latency", top_k=2)]


def test_v3_has_no_auto_fetch(tmp_path):
    start, end = window("INC-003")
    ledger = ledger_from(query_logs("INC-003", start, end, event="db_query_timeout", limit=1),
                         query_metrics("INC-003", "db_query_latency_p95_ms", start, end))
    log = next(i for i, ev in ledger.items() if ev.kind == "log")
    metric = next(i for i, ev in ledger.items() if ev.kind == "metric")
    draft = final("INC-003", [log, metric, "RB:dependency-failure@1.0"], family="dependency_failure")
    for version, expected in (("v3", 0), ("v4", 1)):
        llm = SequenceLLM(*dependency_script(), draft, final("INC-003", [log], status="inconclusive"))
        out, events, lines = run(tmp_path / version, "INC-003", llm, version)
        assert len(fetched(events)) == expected, version
        assert ("[auto-fetch]" in "\n".join(lines)) == bool(expected)
        assert (AUTO_FETCH_NOTE in llm.seen[-1][-1]["content"]) == bool(expected)
        assert out.state["tool_calls"] == 3


# --------------------------------------------------------------------------- #
# Field cleanup on the repair turn                                            #
# --------------------------------------------------------------------------- #
def bad_then(reply: str) -> SequenceLLM:
    """A first draft that fails validation (a fabricated ID), then `reply` on the repair turn."""
    return SequenceLLM(final("INC-015", ["INC-015:L9999"], status="inconclusive"), reply)


@pytest.mark.parametrize("extra", [{"notes": "n"}, {"missing_evidence": ["db_pool_active"]},
                                   {"notes": "n", "missing_evidence": "x"}])
def test_a_repair_reply_with_extra_report_fields_is_accepted_and_logged(tmp_path, extra):
    out, events, lines = run(tmp_path, "INC-015", bad_then(final("INC-015", [], status="inconclusive", extra=extra)))
    assert out.status == "draft_ready" and out.report.status == "inconclusive"
    [dropped] = [e for e in events if e["event"] == "parse" and e["outcome"] == "fields_dropped"]
    assert dropped["dropped"] == [f"report.{k}" for k in extra] and dropped["valid"] is True
    assert any(line.startswith("[repair] dropped fields not in the report schema: report.") for line in lines)


def test_an_extra_action_level_field_is_dropped_too(tmp_path):
    reply = final("INC-015", [], status="inconclusive", action_extra={"notes": "n"})
    out, events, _ = run(tmp_path, "INC-015", bad_then(reply))
    assert out.status == "draft_ready"
    assert [e["dropped"] for e in events if e["outcome"] == "fields_dropped"] == [["notes"]]


def test_a_wrong_type_in_a_known_field_still_fails(tmp_path):
    reply = final("INC-015", [], status="inconclusive", extra={"notes": "n"}, confidence="high")
    out, events, lines = run(tmp_path, "INC-015", bad_then(reply))
    assert out.status == "validation_failed" and out.report is None
    [dropped] = [e for e in events if e["outcome"] == "fields_dropped"]
    assert dropped["valid"] is False
    assert any("still not valid" in line for line in lines)


def test_known_fields_are_not_renamed_or_coerced(tmp_path):
    reply = final("INC-015", [], status="inconclusive", extra={"Confidence": 0.2}, confidence=None)
    out, _, _ = run(tmp_path, "INC-015", bad_then(reply))
    assert out.status == "validation_failed"  # "Confidence" is dropped, not taken for "confidence"


def test_a_first_draft_with_extra_fields_behaves_as_before(tmp_path):
    script = (final("INC-015", [], status="inconclusive", extra={"notes": "n"}),
              final("INC-015", [], status="inconclusive"))
    seen = {}
    for version in ("v3", "v4"):
        out, events, _ = run(tmp_path / version, "INC-015", SequenceLLM(*script), version)
        assert out.status == "draft_ready"
        assert not [e for e in events if e["outcome"] == "fields_dropped"]
        seen[version] = [(e["event"], e["outcome"]) for e in events]
    assert seen["v3"] == seen["v4"]


def test_v3_has_no_field_cleanup(tmp_path):
    out, events, _ = run(tmp_path, "INC-015", bad_then(final("INC-015", [], status="inconclusive",
                                                             extra={"notes": "n"})), "v3")
    assert out.status == "validation_failed"
    assert not [e for e in events if e["outcome"] == "fields_dropped"]


# --------------------------------------------------------------------------- #
# "Distinguish from" additions                                                #
# --------------------------------------------------------------------------- #
def sha(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def test_the_additions_file_has_exactly_the_agreed_lines():
    assert load_additions() == ADDITIONS


def test_v4_runbook_text_contains_the_additions():
    v3 = {b.id: b for b in load_runbooks()}
    for book in load_runbooks_v4():
        lines = ADDITIONS.get(book.id, ())
        expected = v3[book.id].sections["Distinguish from"] + "".join(f"\n- {line}" for line in lines)
        assert book.sections["Distinguish from"] == expected
        assert {k: v for k, v in book.sections.items() if k != "Distinguish from"} == \
            {k: v for k, v in v3[book.id].sections.items() if k != "Distinguish from"}
        assert book.evidence_id == v3[book.id].evidence_id


def test_v4_search_output_carries_the_extended_section_with_the_same_ids():
    sem = Semantic(HashEmbedder(), EmbeddingCache(":memory:"))
    query = "statement timeout slow queries database latency"
    v4 = search_runbooks_hybrid_v4(sem, query, top_k=4)
    v3 = search_runbooks_hybrid(Semantic(HashEmbedder(), EmbeddingCache(":memory:")), query, top_k=4)
    dep = next(ev for ev in v4.evidence if ev.evidence_id == "RB:dependency-failure@1.0")
    assert all(f"- {line}" in dep.data["distinguish_from"] for line in ADDITIONS["dependency-failure"])
    assert "dependency-failure" in {ev.evidence_id[3:-4] for ev in v3.evidence}
    assert not any("Slow query regression:" in ev.data["distinguish_from"] for ev in v3.evidence)


@pytest.mark.parametrize("query,top_k,lexical,hybrid", V3_SEARCH)
def test_v3_search_runbooks_output_is_byte_identical(query, top_k, lexical, hybrid):
    assert sha(search_runbooks(query, top_k=top_k).model_dump(mode="json")) == lexical
    sem = Semantic(HashEmbedder(), EmbeddingCache(":memory:"))
    assert sha(search_runbooks_hybrid(sem, query, top_k=top_k).model_dump(mode="json")) == hybrid


def test_the_runbook_files_on_disk_are_unchanged():
    on_disk = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(RUNBOOKS.glob("*.md"))}
    assert on_disk == RUNBOOK_FILES


def test_runs_see_the_additions_under_v4_only(tmp_path):
    call = tool("search_runbooks", query="statement timeout slow queries database latency", top_k=2)
    texts = {}
    for version in ("v3", "v4"):
        out, _, _ = run(tmp_path / version, "INC-003", SequenceLLM(call, final("INC-003", [], status="inconclusive")),
                        version)
        texts[version] = out.state["evidence_ledger"]["RB:dependency-failure@1.0"].data["distinguish_from"]
    assert "Slow query regression:" in texts["v4"] and "Slow query regression:" not in texts["v3"]
    assert texts["v4"].startswith(texts["v3"])


# --------------------------------------------------------------------------- #
# Isolation                                                                   #
# --------------------------------------------------------------------------- #
def test_only_v4_has_the_fixes():
    for version in ("v1", "v2", "v3"):
        budget = AGENT_BUDGETS[version]
        assert not (budget.auto_fetch or budget.repair_field_cleanup or budget.distinguish_additions)
    v4 = AGENT_BUDGETS["v4"]
    assert v4.auto_fetch and v4.repair_field_cleanup and v4.distinguish_additions


@pytest.mark.parametrize("version", ["v1", "v2", "v3"])
def test_older_repair_messages_have_no_auto_fetch_part(version):
    state = build_state("INC-001", {}, agent_version=version, validation_errors=["x"])
    assert AUTO_FETCH_NOTE not in graph.repair_message(state)
