"""Agent v32: v31 with a search_logs service filter and a rule for runbooks of other families."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import get_args

import pytest

from evaluation import harness, v32_check
from triage import graph
from triage.cli import build_parser
from triage.config import AGENT_BUDGETS, get_budget
from triage.embeddings import EmbeddingCache, HashEmbedder, Semantic
from triage.fake_llm import FakeLLM
from triage.guardrails import check_tool_call
from triage.llm import FAMILY_LINES, FAMILY_REPAIR_ERROR, build_system_prompt, family_is_invalid
from triage.schemas import Family, ToolCallAction
from triage.tools.search_logs import search_logs, search_logs_with_service

INCIDENT = "INC-004"
GOLDEN = Path(__file__).parent / "golden"
RULE = ("A runbook whose family is not in this list is reference material. If it fits best, "
        "report status inconclusive with family none.")
ACCEPTS = "search_logs accepts: incident_id, query, top_k, start, end, service"
OLDER = ("v1", "v2", "v3", "v31")


def test_v32_is_v31_with_the_two_new_settings():
    v31, v32 = get_budget("v31").model_dump(), get_budget("v32").model_dump()
    assert {k for k in v31 if v31[k] != v32[k]} == {"version", "search_logs_service", "reference_family_rule"}
    for version in OLDER:
        budget = AGENT_BUDGETS[version]
        assert not budget.search_logs_service and not budget.reference_family_rule


def test_v32_prompt_is_unchanged():
    expected = (GOLDEN / "system_prompt_v32.txt").read_bytes()
    assert build_system_prompt(AGENT_BUDGETS["v32"]).encode("utf-8") == expected


def test_v32_prompt_differs_from_v31_only_in_the_rule_and_search_logs():
    v31, v32 = (build_system_prompt(AGENT_BUDGETS[v]).splitlines() for v in ("v31", "v32"))
    diff = list(difflib.ndiff(v31, v32))
    removed = [line[2:] for line in diff if line.startswith("- ")]
    added = [line[2:] for line in diff if line.startswith("+ ")]
    assert added[0] == RULE and v32[v32.index(RULE) - 1].startswith("- none: ")
    assert len(added) == 3 and len(removed) == 2  # the rule, then search_logs' description and schema
    assert added[1].startswith(removed[0]) and "one service's lines" in added[1]
    old, new = json.loads(removed[1]), json.loads(added[2])
    assert new["properties"].pop("service")["default"] is None and new == old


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
    only = search_logs_with_service(sem, service="deployer", **args)
    assert services(only) == ["deployer"] * 2  # the incident's two deployer lines
    # Ranked among the service's own lines: filtering after ranking would keep the overall ranks.
    assert sorted(ev.data["search"]["rank"] for ev in only.evidence) == [1, 2]
    assert only.total_matched == 2 < search_logs_with_service(sem, **args).total_matched


def test_no_service_gives_the_v31_result():
    args = {"incident_id": INCIDENT, "query": "deploy release error"}
    old = search_logs(semantic(), **args)
    assert search_logs_with_service(semantic(), **args) == old
    assert search_logs_with_service(semantic(), service=None, **args) == old
    assert not search_logs(semantic(), service="deployer", **args).ok


@pytest.mark.parametrize("name", ["Checkout-API", "checkout", "nope"])
def test_service_must_be_an_exact_topology_name(name):
    result = search_logs_with_service(semantic(), incident_id=INCIDENT, query="error", service=name)
    assert not result.ok and "service must be one of" in result.error


def decide(make_state, version, **args):
    action = ToolCallAction(type="tool_call", tool="search_logs", args={"incident_id": INCIDENT, **args})
    return check_tool_call(action, make_state(INCIDENT, agent_version=version, max_tool_calls=8))


def test_guard_takes_service_under_v32_only(make_state):
    assert decide(make_state, "v32", query="503", service="deployer").allowed
    assert decide(make_state, "v31", query="503", service="deployer").reason == (
        'unexpected argument "service"; search_logs accepts: incident_id, query, top_k, start, end')
    assert not decide(make_state, "v3", query="503", service="deployer").allowed


def test_v32_refusals_list_service(make_state):
    assert decide(make_state, "v32", query="503", level="ERROR").reason == (
        f'unexpected argument "level"; {ACCEPTS}')
    text = decide(make_state, "v32", query="503", service="nope").reason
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


def run(tmp_path, llm, version="v32"):
    out = graph.investigate(INCIDENT, "What caused the incident?", llm=llm, mode="offline-scripted",
                            trace_dir=tmp_path, agent_version=version, review=False)
    return out, [json.loads(line) for line in out.trace_path.read_text().splitlines()]


def test_a_v32_run_searches_one_service(tmp_path):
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


def test_cli_and_harness_accept_v32(monkeypatch, tmp_path):
    args = build_parser().parse_args(["investigate", INCIDENT, "--question", "q", "--agent-version", "v32"])
    assert args.agent_version == "v32"
    calls = []
    monkeypatch.setattr(harness, "run_suite", lambda *a, **k: calls.append(a) or Path("x"))
    monkeypatch.setattr(harness, "print_summary", lambda path: None)
    harness.main(["--version", "v32"])
    assert calls[0][0] == "v32"


def test_v32_offline_run(tmp_path):
    out, events = run(tmp_path, FakeLLM())
    assert out.status == "draft_ready" and out.report.status == "diagnosed"
    assert any(e["event"] == "tool" and e["tool"] == "search_logs" for e in events)


# --------------------------------------------------------------------------- #
# The check script                                                            #
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def dev_run(tmp_path_factory):
    """A full offline v32 development run at 3 reps, relabelled as live, with c and d passing."""
    tmp = tmp_path_factory.mktemp("v32")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("triage.paths.OUTPUT_DIR", tmp / "output")
        path = harness.run_suite("v32", 3, "offline-scripted", results_dir=tmp / "results",
                                 trace_root=tmp / "traces", log=lambda line: None)
    data = {**json.loads(path.read_text()), "mode": "real-provider"}
    for i, r in enumerate(r for r in data["runs"] if r["kind"] == "diagnosis"):
        r["passed"] = i < 23
    for r in data["runs"]:
        if r["code"] == "WRONG_DIAGNOSIS":
            r["code"] = "ABSTAINED"
    return data


INVALID = {"event": "guard", "outcome": "invalid_arguments", "tool": "search_logs"}
FAMILY_EVENT = {"event": "parse", "outcome": "invalid_action", "family_error": True}


def check(data, tmp_path, capsys, added: dict[int, list[dict]] | None = None, status=None):
    """Run the script on a copy of `data`, with events added to the traces of some runs."""
    data = json.loads(json.dumps(data))
    for index, events in (added or {}).items():
        r = data["runs"][index]
        trace = harness.read_trace(Path(r["trace"]))
        trace[-1:-1] = events
        path = tmp_path / f"{r['run_id']}.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in trace))
        r["trace"] = str(path)
        if status:
            r["status"] = status
    path = tmp_path / "run_v32.json"
    path.write_text(json.dumps(data))
    code = v32_check.main([str(path)])
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "v32 run: run_v32.json"
    return code, {line.split()[1][0]: line for line in out[2:]}


def verdicts(lines) -> list[str]:
    return [lines[k].split()[0] for k in "abcd"]


def test_all_checks_pass_with_one_invalid_call_and_a_repaired_family_error(dev_run, tmp_path, capsys):
    code, lines = check(dev_run, tmp_path, capsys, {0: [INVALID], 1: [FAMILY_EVENT]})
    assert code == 0 and verdicts(lines) == ["PASS"] * 4
    assert "invalid_arguments: 1, in 1 of" in lines["a"]
    assert "0 of 1 runs with such an error" in lines["b"]


@pytest.mark.parametrize("added", [{0: [INVALID, INVALID]}, {0: [INVALID], 1: [INVALID]}])
def test_check_a_fails_on_a_second_invalid_call(dev_run, tmp_path, capsys, added):
    code, lines = check(dev_run, tmp_path, capsys, added)
    assert code == 1 and verdicts(lines) == ["FAIL", "PASS", "PASS", "PASS"]


def test_check_b_fails_on_validation_failed_after_a_family_error(dev_run, tmp_path, capsys):
    code, lines = check(dev_run, tmp_path, capsys, {0: [FAMILY_EVENT]}, status="validation_failed")
    assert code == 1 and verdicts(lines) == ["PASS", "FAIL", "PASS", "PASS"]
    assert "1 of 1 runs" in lines["b"] and dev_run["runs"][0]["case_id"] in lines["b"]


def test_validation_failed_without_a_family_error_passes_b(dev_run, tmp_path, capsys):
    other = {"event": "parse", "outcome": "invalid_action"}
    _, lines = check(dev_run, tmp_path, capsys, {0: [other]}, status="validation_failed")
    assert lines["b"].startswith("PASS")


def test_a_v31_result_is_not_scored_as_v32(dev_run, tmp_path, capsys):
    path = tmp_path / "run.json"
    path.write_text(json.dumps({**dev_run, "agent_version": "v31"}))
    with pytest.raises(SystemExit) as exc:
        v32_check.main([str(path)])
    assert exc.value.code == 2 and "not a v32 development run" in capsys.readouterr().err
