"""Agent v4: all 11 runbook families diagnosable. v1 to v3, their goldens and INC-001..015 do not change."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, get_args

import pytest

from conftest import build_state, ledger_from, window
from evaluation import harness
from triage import graph
from triage.cli import build_parser
from triage.config import AGENT_BUDGETS, BASE_FAMILIES, V4_FAMILIES
from triage.errors import SchemaError
from triage.llm import (FAMILY_REPAIR_ERROR, FAMILY_REPAIR_ERROR_V4, NEW_FAMILY_LINES, build_system_prompt,
                        family_is_invalid, parse_action)
from triage.paths import REPO_ROOT
from triage.schemas import DraftReport, DraftReportV4, Evidence, Family, FamilyV4
from triage.tools.logs import query_logs
from triage.tools.metrics import query_metrics
from triage.tools.runbooks import search_runbooks
from triage.validator import RULE_OUT_METRICS, validate_report

GOLDEN = Path(__file__).parent / "golden"
FIXTURES = REPO_ROOT / "fixtures"
GOLD = REPO_ROOT / "evaluation" / "gold"
NEW_FAMILIES = ("cache_stampede", "certificate_expiry", "dns_resolution_failure", "memory_leak",
                "rate_limit_throttling", "slow_query_regression", "thread_pool_saturation")
# family -> (incident, runbook search query that ranks its runbook in the top 4)
INCIDENT_OF = {
    "cache_stampede": ("INC-015", "cache stampede on the product catalog"),
    "certificate_expiry": ("INC-016", "expired TLS certificate at the load balancer"),
    "dns_resolution_failure": ("INC-017", "DNS lookups failing for service hostnames"),
    "memory_leak": ("INC-018", "memory leak in checkout-api processes"),
    "rate_limit_throttling": ("INC-019", "upstream rate limit answering with 429"),
    "slow_query_regression": ("INC-020", "one query shape turns slow after a plan change"),
    "thread_pool_saturation": ("INC-021", "thread pool saturation in request handling"),
}

# sha256 of logs.jsonl and metrics.csv, as committed before INC-016..021 were added.
PINNED = {
    "INC-001": ("dfcd7c4d9db5c393af5c6047c01991ffae3ae82ef475f4eecebd19f55a7e8489",
               "72fe28ff64c3ae10e0e1a152dfcb78eaf0702185f33cfe448de661a7dedf1c40"),
    "INC-002": ("bd3856aa40fc3810d9e214c8eb71eff73788ad142dad2b1ff73c1fba55de18d3",
               "7dad9412eef531ef9c443fd1462d31d787542cd83cec055d9e01e91f668f8c4f"),
    "INC-003": ("01394051b8f21d241dd4e0730b9fea891e1d844e1ca82c6b782250b730ca61b4",
               "bf0d24e7a7be0855408a0e1ae3ce3d92baaa041802aa0e45a566d62552b2bd60"),
    "INC-004": ("fcd0b8b4720ad7412233b1dabd9c2798766e29f850d3517ad2bb53a9237f3ec1",
               "a0935843875b5473ef22d7546a241e99a94e90c7ce77831086d06c22f04e0d18"),
    "INC-005": ("7b2a2af2501472a0092f78a941f7f3b0533351dc458d229a3a09b63cbd08811e",
               "27788e06e87985bec897d9bcf3da596bef8e6419449a5e6b92c0c6e90f98c61e"),
    "INC-006": ("57dbd0c70d09844d2c8423ab47e655901b48c989083e46f06e02a8568603b939",
               "241d3ef2a26a8ba42dc2d95aeeb75b42b413ea5d08e780f5c7abdc1465cd204d"),
    "INC-007": ("1e298a16360f361aaa8675408de324b9298acce005e7867c7955d8fd7db31823",
               "a56c43605cfa83c7196963e2c1dc1633781da70ec90fa28b9e276bac1f034b47"),
    "INC-008": ("cde3d09494b2134d4fa3cfe3739b4a48d1acf8373942e053ad06a41f81238ccc",
               "b35ec5bff8d64c10254dcc46b62055d4d2dde7801e78152eda534a9a4b64382b"),
    "INC-009": ("f22e01db43ebc584a14a8571d8429fcda363aa4afe0f5bbf60262cfdc93bf823",
               "0b3210e4da10e79331a0427989350879c7539c4565d27a9a3e20867f953da4bb"),
    "INC-010": ("0d8b5cbcddc5dc452c28f09710df0e9fbf18118b0527e261f2c6c829c22a0235",
               "b69cfac8bf36a1bf6fe426a8e35ee51b125e05f3bcfbc3e694f9bd4d1c1430d3"),
    "INC-011": ("353fa8ce4c23c47a45e0c7a73acb6be23a8b701b681ffd189a587bd494782b3d",
               "c6305d7d6bbbff009785bd22d4d608f06d93389a4bdcc0033e563360faeb3a81"),
    "INC-012": ("a31758c7564cbc4cd110bef740dff4eee52aad47e26d319d398c6f8c80d7e200",
               "221533c1ce9022b155b35273ceef174a2bcf89fd3681ee7f94b9c217ec631c8d"),
    "INC-013": ("255b99dfe13c322b7f7b712d6f00ae79090d9f5e528f54a9eec040229753c441",
               "702593de7a0456f4197d5ec4e25c27bff23bf5c853a41eb4e5d117ee8b72e21e"),
    "INC-014": ("e1a7c21d4225797a42983cf7ee9be82e2ecb599e57ec91e6418c94a175338615",
               "5fb94f4acc60cb17d5cbb5de21f0c11e90e8461dd0bc3b37c89546b432bcd771"),
    "INC-015": ("178e19ed786adea6a05efb77f91d82790f9fe2a92a0f3054432f7565457ec083",
               "02c1e8d4c255705e3a7a69d17cdbf86c26f5a834e6b6dbe9ce352fdd550fab2f"),
}
# sha256 of the golden prompts, as committed before v4.
PINNED_GOLDEN = {
    "system_prompt_v1.txt": "a718fd129da4346a7a3f9ef231262eb96d95054a7b3b964118c8c461f4ef1688",
    "system_prompt_v2.txt": "b1dbb2420287b80b1e1b16cb73aacc0c3e7191e5a097f9fa6ae516dd22caccb9",
    "system_prompt_v3.txt": "04370d1953d68602716bea3e28ef59b01c4a4e864b9414d875493ad919234c17",
}
# The held-out-2 files, as committed before held-out-3 was added.
PINNED_HELDOUT2 = {
    "evaluation/gold/heldout2_labels.json": "4270215cbedbe912703387d11f91beadf6a61cda7a1906a58aba8d538dfa5314",
    "evaluation/heldout2_suite.json": "e0c5375281782f81e4591c08870fd81cc105d38ba4369b803eee7d0a0baf2ded",
}
# The development and held-out suites and labels, which held-out-3's Z cases copy but must not edit.
PINNED_OLDER_SPLITS = {
    "evaluation/test_suite.json": "ed69dc6f068c24070280e358ddd8e59605fe9fbc818282938044d89f413afd5d",
    "evaluation/heldout_suite.json": "6d35f7ec2cb305f0486f4247686d0fdfe9690195f9e757542dfefbe32837b02e",
    "evaluation/gold/dev_labels.json": "c5a9c27613f6ac3e9da2ab3c6d3317a62306765f4ae1e07ac30cebd85d4a1f4b",
    "evaluation/gold/heldout_labels.json": "9f1fea9d53b23f487c5aa5012f4857c838dcb89d753442b9d302a492aa2bef12",
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- #
# Budgets and schemas                                                         #
# --------------------------------------------------------------------------- #
def test_v4_has_the_11_families_and_the_older_versions_keep_four():
    assert AGENT_BUDGETS["v4"].families == V4_FAMILIES and len(V4_FAMILIES) == 12
    assert set(V4_FAMILIES) - {"none"} == {*BASE_FAMILIES[:-1], *NEW_FAMILIES}
    assert V4_FAMILIES == get_args(FamilyV4) and BASE_FAMILIES == get_args(Family)
    for version in ("v1", "v2", "v3"):
        assert AGENT_BUDGETS[version].families == BASE_FAMILIES
    assert not AGENT_BUDGETS["v4"].reference_family_rule and AGENT_BUDGETS["v3"].reference_family_rule


def test_v4_keeps_the_v3_limits_tools_and_retrieval():
    v3, v4 = AGENT_BUDGETS["v3"], AGENT_BUDGETS["v4"]
    for field in ("max_model_turns", "max_tool_calls", "enforce_schedule", "retrieval", "tools",
                  "detailed_argument_errors", "runbook_before_diagnosis", "family_error_hint"):
        assert getattr(v3, field) == getattr(v4, field), field


def test_the_cli_offers_v4():
    args = build_parser().parse_args(["investigate", "INC-001", "--question", "q", "--agent-version", "v4"])
    assert args.agent_version == "v4"


# --------------------------------------------------------------------------- #
# Prompts                                                                     #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("version", ["v1", "v2", "v3"])
def test_older_prompts_are_byte_identical_to_their_goldens(version):
    path = GOLDEN / f"system_prompt_{version}.txt"
    assert sha(path) == PINNED_GOLDEN[path.name]
    assert build_system_prompt(AGENT_BUDGETS[version]).encode("utf-8") == path.read_bytes()


def test_v4_prompt_matches_its_golden():
    expected = (GOLDEN / "system_prompt_v4.txt").read_bytes()
    assert build_system_prompt(AGENT_BUDGETS["v4"]).encode("utf-8") == expected


def without_rule_6(lines: list[str]) -> list[str]:
    start = next(i for i, line in enumerate(lines) if line.startswith("6. "))
    end = next(i for i, line in enumerate(lines) if line.startswith("7. "))
    return lines[:start] + lines[end:]


def rule_6(lines: list[str]) -> list[str]:
    start = next(i for i, line in enumerate(lines) if line.startswith("6. "))
    return lines[start:next(i for i, line in enumerate(lines) if line.startswith("7. "))]


def test_v4_prompt_is_the_v3_prompt_with_the_family_list_and_rule_6_changed():
    v3 = (GOLDEN / "system_prompt_v3.txt").read_text(encoding="utf-8").splitlines()
    v4 = (GOLDEN / "system_prompt_v4.txt").read_text(encoding="utf-8").splitlines()
    sentence = [line for line in v3 if line.startswith("A runbook whose family is not in this list")]
    added = [f"- {name}: {line}" for name, line in NEW_FAMILY_LINES.items()]
    assert len(sentence) == 1 and len(added) == 7
    # Apart from rule 6, v4 only drops the reference sentence and adds the seven family lines.
    assert [line for line in without_rule_6(v3) if line not in without_rule_6(v4)] == sentence
    assert [line for line in without_rule_6(v4) if line not in without_rule_6(v3)] == added
    assert "reference material" not in "\n".join(v4)
    assert [line.split(":")[0][2:] for line in v4 if line[:2] == "- " and line.split(":")[0][2:] in V4_FAMILIES] \
        == list(V4_FAMILIES)


def test_v4_rule_6_lists_the_rule_out_metrics_of_all_11_families():
    lines = rule_6((GOLDEN / "system_prompt_v4.txt").read_text(encoding="utf-8").splitlines())
    by_family = {line.split(":")[0][5:]: line for line in lines if line.startswith("   - ")}
    assert list(by_family) == list(V4_FAMILIES[:-1])
    for family, line in by_family.items():
        metrics = [metric for metric, _ in RULE_OUT_METRICS.get(family, ())]
        assert re.findall(r"(\w+) \(", line) == metrics
        assert ("no metric required" in line) == (not metrics)
    assert {f for f, line in by_family.items() if "no metric required" in line} == {
        "disk_exhaustion", "deployment_regression"}


def test_rule_6_is_generated_from_rule_out_metrics(monkeypatch):
    before = build_system_prompt(AGENT_BUDGETS["v4"])
    monkeypatch.setitem(RULE_OUT_METRICS, "memory_leak", (("cpu_pct", "shows a made-up reason"),))
    monkeypatch.setitem(RULE_OUT_METRICS, "disk_exhaustion", (("disk_used_pct", "shows the volume is full"),))
    after = build_system_prompt(AGENT_BUDGETS["v4"])
    assert after != before
    assert "   - memory_leak: cpu_pct (shows a made-up reason)" in after
    assert "   - disk_exhaustion: disk_used_pct (shows the volume is full)" in after
    # The older prompts ignore the table: their rule 6 is fixed text for the original four families.
    for version in ("v1", "v2", "v3"):
        assert build_system_prompt(AGENT_BUDGETS[version]).encode("utf-8") == \
            (GOLDEN / f"system_prompt_{version}.txt").read_bytes()


# --------------------------------------------------------------------------- #
# Parsing: v4 takes the new families, v1 to v3 still reject them              #
# --------------------------------------------------------------------------- #
def action(family: str, **changes: Any) -> str:
    body = {"incident_id": "INC-015", "status": "inconclusive", "family": family, "summary": "s",
            "root_cause": "r", "confidence": 0.2}
    body.update(changes)
    return json.dumps({"type": "final_report", "report": body})


@pytest.mark.parametrize("family", NEW_FAMILIES)
def test_only_v4_accepts_the_new_families(family):
    assert parse_action(action(family), AGENT_BUDGETS["v4"]).report.family == family
    assert isinstance(parse_action(action(family), AGENT_BUDGETS["v4"]).report, DraftReportV4)
    for version in ("v1", "v2", "v3"):
        with pytest.raises(SchemaError):
            parse_action(action(family), AGENT_BUDGETS[version])
        assert family_is_invalid(json.loads(action(family)), AGENT_BUDGETS[version])
    with pytest.raises(SchemaError):
        parse_action(action(family))  # no budget: the original four
    assert not family_is_invalid(json.loads(action(family)), AGENT_BUDGETS["v4"])


def test_v4_still_rejects_an_unknown_family():
    with pytest.raises(SchemaError):
        parse_action(action("solar_flare"), AGENT_BUDGETS["v4"])
    assert family_is_invalid(json.loads(action("solar_flare")), AGENT_BUDGETS["v4"])


def test_the_v4_repair_text_lists_the_12_values_and_the_v3_text_is_unchanged():
    assert FAMILY_REPAIR_ERROR_V4 == f"report.family must be one of: {', '.join(V4_FAMILIES)}."
    assert "reference material" not in FAMILY_REPAIR_ERROR_V4
    assert FAMILY_REPAIR_ERROR == (f"report.family must be one of: {', '.join(get_args(Family))}. "
                                   "A runbook whose family is not in this list is reference material. "
                                   "If it fits best, report status inconclusive with family none.")


# --------------------------------------------------------------------------- #
# Rule-out metrics                                                            #
# --------------------------------------------------------------------------- #
def test_every_new_family_has_rule_out_metrics_the_generator_produces():
    produced = {line.split(",")[2] for line in (FIXTURES / "incidents/INC-001/metrics.csv").read_text().splitlines()[1:]}
    assert set(NEW_FAMILIES) <= set(RULE_OUT_METRICS)
    for family in NEW_FAMILIES:
        assert RULE_OUT_METRICS[family] and {m for m, _ in RULE_OUT_METRICS[family]} <= produced


def test_the_rule_out_metrics_of_the_original_four_are_unchanged():
    assert RULE_OUT_METRICS["connection_pool_exhaustion"] == (
        ("db_query_latency_p95_ms", "shows the database itself is healthy"),)
    assert RULE_OUT_METRICS["dependency_failure"] == (
        ("db_query_latency_p95_ms", "shows the database is slow"),
        ("db_pool_active", "shows the app pool is not saturated"))
    assert "disk_exhaustion" not in RULE_OUT_METRICS and "deployment_regression" not in RULE_OUT_METRICS


def test_the_starting_points_are_used():
    needed = {family: {m for m, _ in RULE_OUT_METRICS[family]} for family in NEW_FAMILIES}
    assert needed == {
        "cache_stampede": {"request_rate_rps"},
        "certificate_expiry": {"db_query_latency_p95_ms", "request_rate_rps"},
        "dns_resolution_failure": {"db_query_latency_p95_ms"},
        "memory_leak": {"mem_used_pct"},
        "rate_limit_throttling": {"db_query_latency_p95_ms"},
        "slow_query_regression": {"db_cpu_pct"},
        "thread_pool_saturation": {"db_pool_active"},
    }


def ledger_for(family: str):
    """A ledger from real tool calls: logs, the rule-out metrics, a distractor metric and the runbooks."""
    incident, query = INCIDENT_OF[family]
    start, end = window(incident)
    wanted = [m for m, _ in RULE_OUT_METRICS[family]]
    results = [query_logs(incident, start, end, limit=3),
               *(query_metrics(incident, name, start, end) for name in (*wanted, "error_rate_pct")),
               search_runbooks(query, top_k=4)]
    return incident, ledger_from(*results)


def draft(incident: str, ledger: dict[str, Evidence], family: str, omit: str | None = None) -> DraftReportV4:
    log = next(i for i, ev in ledger.items() if ev.kind == "log")
    runbook = next(i for i, ev in ledger.items() if ev.kind == "runbook" and ev.data["family"] == family)
    metrics = [i for i, ev in ledger.items() if ev.kind == "metric" and f":M:{omit}:" not in i]
    cite = [log, runbook, *metrics]
    return DraftReportV4.model_validate({
        "incident_id": incident, "status": "diagnosed", "family": family, "summary": "s", "root_cause": "r",
        "cited_evidence": [{"evidence_id": i, "reason": "supports it"} for i in cite],
        "next_steps": ["check"], "confidence": 0.8})


@pytest.mark.parametrize("family", NEW_FAMILIES)
def test_a_v4_report_citing_the_rule_out_metrics_is_accepted(family):
    incident, ledger = ledger_for(family)
    state = build_state(incident, ledger, agent_version="v4")
    result = validate_report(draft(incident, ledger, family), state)
    assert result.ok, result.errors


@pytest.mark.parametrize("family", NEW_FAMILIES)
def test_a_v4_report_without_a_rule_out_metric_is_rejected(family):
    incident, ledger = ledger_for(family)
    state = build_state(incident, ledger, agent_version="v4")
    for metric, _why in RULE_OUT_METRICS[family]:
        result = validate_report(draft(incident, ledger, family, omit=metric), state)
        assert not result.ok
        assert len(result.errors) == 1 and f"must cite metric {metric}" in result.errors[0]


@pytest.mark.parametrize("family", NEW_FAMILIES)
def test_the_runbook_of_the_family_must_be_cited(family):
    incident, ledger = ledger_for(family)
    other = next(i for i, ev in ledger.items() if ev.kind == "runbook" and ev.data["family"] != family)
    report = draft(incident, ledger, family)
    report.cited_evidence = [c for c in report.cited_evidence if not c.evidence_id.startswith("RB:")]
    report.cited_evidence.append(type(report.cited_evidence[0])(evidence_id=other, reason="x"))
    result = validate_report(report, build_state(incident, ledger, agent_version="v4"))
    assert any(f"no cited runbook matches family {family!r}" in e for e in result.errors)


@pytest.mark.parametrize("family", NEW_FAMILIES)
def test_v3_treats_the_new_runbooks_as_reference_only(family):
    incident, ledger = ledger_for(family)
    runbook = next(i for i, ev in ledger.items() if ev.kind == "runbook" and ev.data["family"] == family)
    log = next(i for i, ev in ledger.items() if ev.kind == "log")
    metric = next(i for i, ev in ledger.items() if ev.kind == "metric")
    # A v3 report cannot name the family at all ...
    body = {"incident_id": incident, "status": "diagnosed", "family": family, "summary": "s",
            "root_cause": "r", "confidence": 0.8}
    with pytest.raises(Exception):
        DraftReport.model_validate(body)
    # ... and it cannot cite the runbook in a diagnosis of another family.
    report = DraftReport.model_validate({
        **body, "family": "dependency_failure",
        "cited_evidence": [{"evidence_id": i, "reason": "x"} for i in (log, metric, runbook)]})
    for version in ("v3", None):
        state = build_state(incident, ledger, **({"agent_version": version} if version else {}))
        result = validate_report(report, state)
        assert any("reference material" in e for e in result.errors)
    # Under v4 the same runbook is no longer reference material.
    result = validate_report(report, build_state(incident, ledger, agent_version="v4"))
    assert not any("reference material" in e for e in result.errors)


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


def run(tmp_path, llm, version):
    out = graph.investigate("INC-015", "What caused the incident?", llm=llm, mode="offline-scripted",
                            trace_dir=tmp_path, agent_version=version, review=False)
    return out, [json.loads(line) for line in out.trace_path.read_text().splitlines()]


def stampede_script() -> list[str]:
    start, end = window("INC-015")
    final = json.dumps({"type": "final_report", "report": {
        "incident_id": "INC-015", "status": "diagnosed", "family": "cache_stampede", "summary": "s",
        "root_cause": "r", "confidence": 0.8, "cited_evidence": [
            {"evidence_id": "INC-015:L0189", "reason": "log"},
            {"evidence_id": "INC-015:M:request_rate_rps:1200-1300", "reason": "metric"},
            {"evidence_id": "RB:cache-stampede@1.0", "reason": "runbook"}]}})
    return [tool("query_logs", incident_id="INC-015", start=start, end=end, event="cache_flushed"),
            tool("query_metrics", incident_id="INC-015", metric="request_rate_rps", start=start, end=end),
            tool("search_runbooks", query="cache stampede flushed catalog rebuild", top_k=4), final]


def test_a_v4_run_can_diagnose_cache_stampede(tmp_path):
    out, events = run(tmp_path, SequenceLLM(*stampede_script()), "v4")
    assert out.status == "draft_ready", out.state["halt_reason"]
    assert out.report.status == "diagnosed" and out.report.family == "cache_stampede"
    assert not [e for e in events if e["event"] == "parse" and e["outcome"] == "invalid_action"]


def test_the_same_run_under_v3_cannot_end_in_a_diagnosis(tmp_path):
    llm = SequenceLLM(*stampede_script())
    out, events = run(tmp_path, llm, "v3")
    assert out.status == "validation_failed" and out.report is None
    assert [e["family_error"] for e in events if e["event"] == "parse"] == [True, True]
    assert FAMILY_REPAIR_ERROR in llm.seen[-1][-1]["content"]


def test_a_v4_report_missing_the_rule_out_metric_gets_one_repair(tmp_path):
    script = stampede_script()
    del script[1]  # never query request_rate_rps
    script[-1] = script[-1].replace("INC-015:M:request_rate_rps:1200-1300", "INC-015:L0190")
    llm = SequenceLLM(*script)
    out, events = run(tmp_path, llm, "v4")
    assert out.status == "validation_failed"
    [invalid] = [e for e in events if e["event"] == "validate" and e["outcome"] == "invalid"][:1]
    assert any("must cite metric request_rate_rps" in e for e in invalid["errors"])


def test_a_bad_family_under_v4_gets_the_v4_repair_text(tmp_path):
    llm = SequenceLLM(action("solar_flare", incident_id="INC-015"), action("none", incident_id="INC-015"))
    out, events = run(tmp_path, llm, "v4")
    assert out.status == "draft_ready"
    repair = llm.seen[1][-1]["content"]
    assert FAMILY_REPAIR_ERROR_V4 in repair and "solar_flare" not in repair
    assert all(name in repair for name in NEW_FAMILIES)
    [parse] = [e for e in events if e["event"] == "parse"]
    assert parse["family_error"] is True


def test_v4_has_the_v3_tools_in_its_prompt_and_guard(tmp_path):
    out, _ = run(tmp_path, SequenceLLM(action("none", incident_id="INC-015")), "v4")
    assert out.state["agent_version"] == "v4" and out.state["max_tool_calls"] == 8
    assert "### search_logs" in out.state["messages"][0]["content"]


# --------------------------------------------------------------------------- #
# Fixtures, labels and suites                                                 #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("incident", sorted(PINNED))
def test_incidents_001_to_015_are_unchanged(incident):
    logs, metrics = PINNED[incident]
    assert sha(FIXTURES / "incidents" / incident / "logs.jsonl") == logs
    assert sha(FIXTURES / "incidents" / incident / "metrics.csv") == metrics
    [entry] = [e for e in json.loads((FIXTURES / "manifest.json").read_text())["incidents"]
               if e["incident_id"] == incident]
    assert (entry["logs"]["sha256"], entry["metrics"]["sha256"]) == (logs, metrics)


def test_the_manifest_lists_21_incidents_in_order():
    ids = [e["incident_id"] for e in json.loads((FIXTURES / "manifest.json").read_text())["incidents"]]
    assert ids == [f"INC-{n:03d}" for n in range(1, 22)]


@pytest.mark.parametrize("path", sorted(PINNED_HELDOUT2))
def test_the_heldout2_files_are_unchanged(path):
    assert sha(REPO_ROOT / path) == PINNED_HELDOUT2[path]


def labels(name: str) -> dict[str, dict]:
    return {g["incident_id"]: g for g in json.loads((GOLD / name).read_text())["labels"]}


def test_heldout3_labels_copy_heldout2_and_relabel_inc015():
    h2, h3 = labels("heldout2_labels.json"), labels("heldout3_labels.json")
    assert list(h3) == [*(f"INC-{n:03d}" for n in range(12, 22)), "INC-005", "INC-010"]
    for incident in ("INC-012", "INC-013", "INC-014"):
        assert h3[incident] == h2[incident]
    changed = {k for k in h2["INC-015"] if h2["INC-015"][k] != h3["INC-015"][k]}
    assert changed == {"family", "expected_status", "root_cause"}
    assert (h3["INC-015"]["family"], h3["INC-015"]["expected_status"]) == ("cache_stampede", "diagnosed")
    assert h2["INC-015"]["family"] == "out_of_scope"


def test_heldout3_relabels_inc005_and_inc010_without_touching_the_older_label_files():
    dev, heldout, h3 = labels("dev_labels.json"), labels("heldout_labels.json"), labels("heldout3_labels.json")
    for incident, source, family in (("INC-005", dev, "memory_leak"), ("INC-010", heldout, "certificate_expiry")):
        assert (source[incident]["family"], source[incident]["expected_status"]) == ("out_of_scope", "inconclusive")
        assert (h3[incident]["family"], h3[incident]["expected_status"]) == (family, "diagnosed")
        changed = {k for k in source[incident] if source[incident][k] != h3[incident][k]}
        assert changed == {"family", "expected_status", "root_cause"}
        assert "not one of the four" not in h3[incident]["root_cause"]
    assert "OOM" in h3["INC-005"]["root_cause"] and "certificate" in h3["INC-010"]["root_cause"]


@pytest.mark.parametrize("path", sorted(PINNED_OLDER_SPLITS))
def test_the_development_and_heldout_files_are_unchanged(path):
    assert sha(REPO_ROOT / path) == PINNED_OLDER_SPLITS[path]


def test_the_z_cases_copy_d05_d10_h09_and_h10():
    cases = {c["id"]: c for c in json.loads((REPO_ROOT / "evaluation/heldout3_suite.json").read_text())["cases"]}
    sources = {**{c["id"]: c for c in json.loads((REPO_ROOT / "evaluation/test_suite.json").read_text())["cases"]},
               **{c["id"]: c for c in json.loads((REPO_ROOT / "evaluation/heldout_suite.json").read_text())["cases"]}}
    for z, source in (("Z01", "D05"), ("Z02", "D10"), ("Z03", "H09"), ("Z04", "H10")):
        assert cases[z] == {**sources[source], "id": z}
    assert [(z, cases[z]["incident_id"]) for z in ("Z01", "Z02", "Z03", "Z04")] == [
        ("Z01", "INC-005"), ("Z02", "INC-005"), ("Z03", "INC-010"), ("Z04", "INC-010")]


def test_heldout3_suite_has_the_x_cases_of_heldout2_six_y_cases_and_four_z_cases():
    h2 = json.loads((REPO_ROOT / "evaluation/heldout2_suite.json").read_text())["cases"]
    h3 = json.loads((REPO_ROOT / "evaluation/heldout3_suite.json").read_text())
    assert h3["suite_version"] == "heldout3-1.0"
    cases = h3["cases"]
    assert cases[:8] == h2 and [c["id"] for c in cases] == (
        [f"X{n:02d}" for n in range(1, 9)] + [f"Y{n:02d}" for n in range(1, 7)] + [f"Z{n:02d}" for n in range(1, 5)])
    assert [(c["id"], c["incident_id"]) for c in cases[8:14]] == [
        (f"Y{n:02d}", f"INC-{n + 15:03d}") for n in range(1, 7)]
    assert len(cases) == 18
    assert all(c["kind"] == "diagnosis" for c in cases)
    known = labels("heldout3_labels.json")
    assert {c["incident_id"] for c in cases} == set(known)
    assert [known[f"INC-{n:03d}"]["family"] for n in range(16, 22)] == [
        "certificate_expiry", "dns_resolution_failure", "memory_leak", "rate_limit_throttling",
        "slow_query_regression", "thread_pool_saturation"]


def test_heldout3_is_a_registered_split():
    suite, gold = harness.SUITES["heldout3"]
    assert suite == REPO_ROOT / "evaluation/heldout3_suite.json" and gold == GOLD / "heldout3_labels.json"
    assert harness.split_of(Path("evaluation/heldout3_suite.json")) == "heldout3"


def test_every_label_family_has_a_runbook_and_a_v4_report_family():
    runbook_families = {line.split(": ")[1] for p in (REPO_ROOT / "runbooks").glob("*.md")
                        for line in p.read_text().splitlines() if line.startswith("family: ")}
    for entry in labels("heldout3_labels.json").values():
        assert entry["family"] in runbook_families and entry["family"] in V4_FAMILIES


def events_of(incident: str) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {}
    for line in (FIXTURES / "incidents" / incident / "logs.jsonl").read_text().splitlines():
        row = json.loads(line)
        found.setdefault(row["event"], []).append(row)
    return found


# Signals from each runbook's "How to confirm", and the decoy from the nearest look-alike family.
SIGNALS = {
    "INC-016": (("certificate_expiring", "tls_handshake_failed"), "slow_query"),
    "INC-017": (("dns_cache_expired", "dns_lookup_failed"), "db_query_timeout"),
    "INC-018": (("memory_usage_high", "gc_pause", "process_killed", "service_restarted"), "deploy_completed"),
    "INC-019": (("batch_job_started", "upstream_rate_limited"), "io_wait_high"),
    "INC-020": (("ddl_completed", "slow_query", "db_query_timeout"), "io_wait_high"),
    "INC-021": (("feature_flag_changed", "thread_pool_saturated", "readiness_probe_slow"), "db_pool_utilization_high"),
}


@pytest.mark.parametrize("incident", sorted(SIGNALS))
def test_new_incidents_carry_their_signals_and_one_decoy(incident):
    signals, decoy = SIGNALS[incident]
    found = events_of(incident)
    assert all(name in found for name in signals)
    assert decoy in found
    if decoy not in signals:  # INC-020's slow_query lines are a signal there, not a decoy
        assert len(found[decoy]) <= 2  # one line (the release has a start and a completion)
    assert 300 <= sum(len(v) for v in found.values()) <= 600


def test_the_slow_query_incident_quotes_one_statement():
    found = events_of("INC-020")
    statements = {r["message"].split(": ", 2)[2] for r in found["slow_query"]}
    timeouts = {r["message"].split("): ", 1)[1] for r in found["db_query_timeout"]}
    assert len(statements) == 1 and statements == timeouts
    assert len(found["io_wait_high"]) == 1


def test_rate_limit_incident_has_429s_with_a_retry_after():
    rows = [r for r in events_of("INC-019")["request_completed"] if r["status"] == 429]
    assert rows and all("429" in r["message"] for r in rows)
    assert all(r["retry_after_s"] == 30 for r in events_of("INC-019")["upstream_rate_limited"])


def test_no_new_incident_has_a_log_line_that_names_its_family():
    for incident in SIGNALS:
        text = (FIXTURES / "incidents" / incident / "logs.jsonl").read_text()
        assert not any(name in text for name in NEW_FAMILIES), incident
