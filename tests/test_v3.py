"""Agent v3: the search_logs service filter and the rule for runbooks of other families."""

from __future__ import annotations

import json
from pathlib import Path
from typing import get_args

import pytest

from evaluation import harness
from triage import graph
from triage.cli import build_parser
from triage.config import AGENT_BUDGETS
from triage.embeddings import EmbeddingCache, HashEmbedder, Semantic
from triage.fake_llm import FakeLLM
from triage.guardrails import check_tool_call
from triage.llm import FAMILY_LINES, FAMILY_REPAIR_ERROR, build_system_prompt, family_is_invalid
from triage.schemas import Family, ToolCallAction
from triage.tools.search_logs import search_logs

INCIDENT = "INC-004"
GOLDEN = Path(__file__).parent / "golden"
RULE = ("A runbook whose family is not in this list is reference material. If it fits best, "
        "report status inconclusive with family none.")
ACCEPTS = "search_logs accepts: incident_id, query, top_k, start, end, service"
OLDER = ("v1", "v2")


def test_v3_has_the_new_settings_and_the_older_versions_do_not():
    v3 = AGENT_BUDGETS["v3"]
    assert v3.detailed_argument_errors and v3.runbook_before_diagnosis and v3.reference_family_rule
    for version in OLDER:
        budget = AGENT_BUDGETS[version]
        assert not (budget.detailed_argument_errors or budget.runbook_before_diagnosis
                    or budget.reference_family_rule)


def test_v3_prompt_is_unchanged():
    expected = (GOLDEN / "system_prompt_v3.txt").read_bytes()
    assert build_system_prompt(AGENT_BUDGETS["v3"]).encode("utf-8") == expected


# --------------------------------------------------------------------------- #
# The service filter                                                          #
# --------------------------------------------------------------------------- #
def semantic() -> Semantic:
    return Semantic(HashEmbedder(), EmbeddingCache(":memory:"))


def services(result) -> list[str]:
    assert result.ok, result.error
    return [ev.data["service"] for ev in result.evidence]


@pytest.mark.parametrize("sem", [semantic(), Semantic()], ids=["hybrid", "lexical"])
def test_service_filter_applies_before_ranking(sem):
    args = {"incident_id": INCIDENT, "query": "deploy release error", "top_k": 5}
    only = search_logs(sem, service="deployer", **args)
    assert services(only) == ["deployer"] * 2  # the incident's two deployer lines
    # Ranked among the service's own lines: filtering after ranking would keep the overall ranks.
    assert sorted(ev.data["search"]["rank"] for ev in only.evidence) == [1, 2]
    assert only.total_matched == 2 < search_logs(sem, **args).total_matched


def test_no_service_means_every_service():
    args = {"incident_id": INCIDENT, "query": "deploy release error"}
    assert search_logs(semantic(), service=None, **args) == search_logs(semantic(), **args)
    assert len(set(services(search_logs(semantic(), top_k=20, **args)))) > 1


@pytest.mark.parametrize("name", ["Checkout-API", "checkout", "nope"])
def test_service_must_be_an_exact_topology_name(name):
    result = search_logs(semantic(), incident_id=INCIDENT, query="error", service=name)
    assert not result.ok and "service must be one of" in result.error


def decide(make_state, version, **args):
    action = ToolCallAction(type="tool_call", tool="search_logs", args={"incident_id": INCIDENT, **args})
    return check_tool_call(action, make_state(INCIDENT, agent_version=version, max_tool_calls=8))


def test_guard_takes_service_under_v3_only(make_state):
    assert decide(make_state, "v3", query="503", service="deployer").allowed
    assert decide(make_state, "v2", query="503", service="deployer").halt  # v2 has no search_logs


def test_v3_refusals_list_service(make_state):
    assert decide(make_state, "v3", query="503", level="ERROR").reason == (
        f'unexpected argument "level"; {ACCEPTS}')
    text = decide(make_state, "v3", query="503", service="nope").reason
    assert text.startswith('argument "service": service must be one of: ') and text.endswith(ACCEPTS)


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


def report(**changes) -> str:
    body = {"incident_id": INCIDENT, "status": "inconclusive", "family": "none", "summary": "Unclear.",
            "root_cause": "Not established.", "confidence": 0.2}
    body.update(changes)
    return json.dumps({"type": "final_report", "report": body})


def run(tmp_path, llm, version="v3"):
    out = graph.investigate(INCIDENT, "What caused the incident?", llm=llm, mode="offline-scripted",
                            trace_dir=tmp_path, agent_version=version, review=False)
    return out, [json.loads(line) for line in out.trace_path.read_text().splitlines()]


def test_a_v3_run_searches_one_service(tmp_path):
    call = json.dumps({"type": "tool_call", "tool": "search_logs",
                       "args": {"incident_id": INCIDENT, "query": "deploy", "service": "deployer"}})
    out, events = run(tmp_path, SequenceLLM(call, report()))
    [tool] = [e for e in events if e["event"] == "tool"]
    assert tool["outcome"] == "ok" and out.status == "draft_ready"
    logs = out.state["evidence_ledger"].values()
    assert logs and {ev.data["service"] for ev in logs} == {"deployer"}


BAD_VALUE = "certificate_expiry"


def test_family_repair_text_lists_the_values_and_the_rule():
    assert FAMILY_REPAIR_ERROR == f"report.family must be one of: {', '.join(get_args(Family))}. {RULE}"
    assert set(get_args(Family)) == set(FAMILY_LINES)


def test_a_bad_family_gets_the_fixed_repair_text(tmp_path):
    llm = SequenceLLM(report(family=BAD_VALUE), report())
    out, events = run(tmp_path, llm)
    assert out.status == "draft_ready"
    repair = llm.seen[1][-1]["content"]
    assert FAMILY_REPAIR_ERROR in repair and BAD_VALUE not in repair
    [parse] = [e for e in events if e["event"] == "parse"]
    assert parse["family_error"] is True


@pytest.mark.parametrize("version", OLDER)
def test_older_versions_keep_the_repair_text_and_trace(tmp_path, version):
    llm = SequenceLLM(report(family=BAD_VALUE), report())
    _, events = run(tmp_path, llm, version)
    repair = llm.seen[1][-1]["content"]
    assert "Validation errors: Report does not match the final_report JSON schema.\n" in repair
    assert "reference material" not in repair
    assert not any("family_error" in e for e in events)


def test_other_schema_errors_do_not_mention_families(tmp_path):
    llm = SequenceLLM(report(confidence=7), report())
    _, events = run(tmp_path, llm)
    assert "reference material" not in llm.seen[1][-1]["content"]
    assert not any("family_error" in e for e in events)


def test_family_is_invalid():
    def action(**changes):
        return json.loads(report(**changes))

    assert family_is_invalid(action(family=BAD_VALUE))
    assert family_is_invalid(action(family=BAD_VALUE, confidence=7))
    assert not family_is_invalid(action()) and not family_is_invalid(action(confidence=7))


def test_a_second_bad_family_ends_validation_failed_and_is_marked(tmp_path):
    out, events = run(tmp_path, SequenceLLM(report(family=BAD_VALUE)))
    assert out.status == "validation_failed"
    assert [e["family_error"] for e in events if e["event"] == "parse"] == [True, True]


def test_cli_and_harness_accept_v3(monkeypatch, tmp_path):
    args = build_parser().parse_args(["investigate", INCIDENT, "--question", "q", "--agent-version", "v3"])
    assert args.agent_version == "v3"
    calls = []
    monkeypatch.setattr(harness, "run_suite", lambda *a, **k: calls.append(a) or Path("x"))
    monkeypatch.setattr(harness, "print_summary", lambda path: None)
    harness.main(["--version", "v3"])
    assert calls[0][0] == "v3"


def test_v3_offline_run(tmp_path):
    out, events = run(tmp_path, FakeLLM())
    assert out.status == "draft_ready" and out.report.status == "diagnosed"
    assert any(e["event"] == "tool" and e["tool"] == "search_logs" for e in events)
