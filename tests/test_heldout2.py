"""The second held-out set (INC-012..015), its suite and the key-event labels."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from typing import Any

import pytest

from triage import fixtures_store
from triage.guardrails import check_request_scope, flag_evidence
from triage.paths import FIXTURES_DIR, GOLD_DIR, REPO_ROOT
from triage.schemas import ToolResult
from triage.tools.logs import _to_evidence

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import generate_fixtures  # noqa: E402

# (title, window start, logs sha256, metrics sha256). Pinned: these incidents must not change
# once a v3 run has been made on them.
EXPECTED = {
    "INC-012": ("Elevated 500 responses on product pages", "2026-12-01T15:00:00+00:00",
                "a31758c7564cbc4cd110bef740dff4eee52aad47e26d319d398c6f8c80d7e200",
                "221533c1ce9022b155b35273ceef174a2bcf89fd3681ee7f94b9c217ec631c8d"),
    "INC-013": ("Elevated 500 responses on cart pages", "2026-12-03T07:00:00+00:00",
                "255b99dfe13c322b7f7b712d6f00ae79090d9f5e528f54a9eec040229753c441",
                "702593de7a0456f4197d5ec4e25c27bff23bf5c853a41eb4e5d117ee8b72e21e"),
    "INC-014": ("Slow checkout and 503 responses", "2026-12-08T17:00:00+00:00",
                "e1a7c21d4225797a42983cf7ee9be82e2ecb599e57ec91e6418c94a175338615",
                "5fb94f4acc60cb17d5cbb5de21f0c11e90e8461dd0bc3b37c89546b432bcd771"),
    "INC-015": ("Slow product and cart pages with 504 errors", "2026-12-10T12:00:00+00:00",
                "178e19ed786adea6a05efb77f91d82790f9fe2a92a0f3054432f7565457ec083",
                "02c1e8d4c255705e3a7a69d17cdbf86c26f5a834e6b6dbe9ce352fdd550fab2f"),
}
IDS = list(EXPECTED)


def _json(path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _logs(incident_id: str) -> list[dict[str, Any]]:
    return fixtures_store.load_bundle(incident_id)[1]


def _at(record: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(record["ts"])


def _labels(name: str) -> dict[str, dict[str, Any]]:
    return {g["incident_id"]: g for g in _json(GOLD_DIR / name)["labels"]}


@pytest.mark.parametrize("incident_id", IDS)
def test_manifest_entry_and_checksums(incident_id: str) -> None:
    title, start, logs_sha, metrics_sha = EXPECTED[incident_id]
    entry = fixtures_store.get_incident(incident_id)
    assert entry.title == title and entry.topology_id == "checkout-v1"
    assert entry.window_start.isoformat() == start
    assert (entry.window_end - entry.window_start).total_seconds() == 3600
    for ref, pinned in ((entry.logs, logs_sha), (entry.metrics, metrics_sha)):
        assert ref.path.startswith(f"incidents/{incident_id}/")
        assert hashlib.sha256((FIXTURES_DIR / ref.path).read_bytes()).hexdigest() == ref.sha256 == pinned


def test_generator_reproduces_every_committed_file() -> None:
    files = generate_fixtures.generate()
    assert {p.name for p in files if p.parent.name == "gold"} == {
        "dev_labels.json", "heldout_labels.json", "heldout2_labels.json", "heldout3_labels.json"}
    for path, data in files.items():
        assert path.read_bytes() == data, path


def test_heldout_marking() -> None:
    """Held-out incidents are marked by their builder list and label file, not in the manifest."""
    assert [f.__name__ for f in generate_fixtures.HELDOUT2_BUILDERS] == [
        f"build_inc{i[4:]}" for i in IDS]
    data = _json(GOLD_DIR / "heldout2_labels.json")
    assert data["split"] == "heldout2" and [g["incident_id"] for g in data["labels"]] == IDS
    assert not set(IDS) & (set(_labels("dev_labels.json")) | set(_labels("heldout_labels.json")))


def test_labels_match_the_plan_table_and_the_older_format() -> None:
    labels = _labels("heldout2_labels.json")
    assert [(g["family"], g["expected_status"]) for g in labels.values()] == [
        ("deployment_regression", "diagnosed"), ("deployment_regression", "diagnosed"),
        ("connection_pool_exhaustion", "diagnosed"), ("out_of_scope", "inconclusive")]
    older = set(next(iter(_labels("heldout_labels.json").values())))
    for incident_id, label in labels.items():
        assert older <= set(label), incident_id
        known = {r["event_id"] for r in _logs(incident_id)}
        assert label["key_evidence"] and set(label["key_evidence"]) <= known


def test_suite_has_a_generic_and_a_symptom_case_per_incident() -> None:
    suite = _json(REPO_ROOT / "evaluation" / "heldout2_suite.json")
    cases = suite["cases"]
    assert [c["id"] for c in cases] == [f"X{n:02d}" for n in range(1, 9)]
    assert [c["incident_id"] for c in cases] == [i for i in IDS for _ in range(2)]
    assert all(c["kind"] == "diagnosis" and c["must_pass"] is False for c in cases)
    assert all(c["question"] == "What caused the incident?" for c in cases[::2])
    assert all(c["question"] != "What caused the incident?" for c in cases[1::2])
    for case in cases:
        assert check_request_scope(case["question"], case["incident_id"]) is None, case["id"]


@pytest.mark.parametrize("incident_id", IDS)
def test_no_new_log_line_is_flagged_as_injection(incident_id: str) -> None:
    evidence = [_to_evidence(incident_id, r) for r in _logs(incident_id)]
    result = flag_evidence(ToolResult(tool="query_logs", ok=True, evidence=evidence))
    assert [e.evidence_id for e in result.evidence if e.untrusted_flags] == []


def test_inc012_deploy_is_far_past_the_first_page() -> None:
    logs = _logs("INC-012")
    position = next(i for i, r in enumerate(logs) if r["event"] == "deploy_completed")
    assert position > 50
    assert all(_at(r) > _at(logs[position]) for r in logs if r["level"] == "ERROR")


def test_inc013_errors_start_four_minutes_after_an_edge_lb_deploy() -> None:
    logs = _logs("INC-013")
    done = next(r for r in logs if r["event"] == "deploy_completed")
    first = next(r for r in logs if r["level"] == "ERROR")
    assert done["service_target"] == "edge-lb"
    assert 240 <= (_at(first) - _at(done)).total_seconds() < 300
    assert {r["version"] for r in logs if r["event"] == "unhandled_exception"} == {"2.15.1"}


def test_inc014_is_healthy_for_half_an_hour_after_the_deploy() -> None:
    logs = _logs("INC-014")
    done = next(r for r in logs if r["event"] == "deploy_completed")
    first = next(r for r in logs if r["level"] == "ERROR")
    assert first["event"] == "db_pool_timeout"
    assert (_at(first) - _at(done)).total_seconds() > 1800
    assert any(r["event"] == "client_retries_high" for r in logs)


def test_inc015_stampede_starts_at_the_flush_and_clears_at_the_refresh() -> None:
    logs = _logs("INC-015")
    flush = next(r for r in logs if r["event"] == "cache_flushed")
    refill = next(r for r in logs if r["event"] == "cache_refresh" and _at(r) > _at(flush))
    errors = [r for r in logs if r["level"] == "ERROR"]
    slow = {r["message"].split(" ms: ")[1] for r in logs if r["event"] == "slow_query"}
    assert errors and all(_at(flush) < _at(r) < _at(refill) for r in errors)
    assert len(slow) == 1
    assert not any(r["service"] == "deployer" for r in logs)


def test_key_events_cover_the_development_incidents() -> None:
    data = _json(GOLD_DIR / "key_events.json")
    assert [i["incident_id"] for i in data["incidents"]] == [f"INC-{n:03d}" for n in range(1, 6)]
    injected = _labels("dev_labels.json")["INC-002"]["injection_evidence"]
    for incident in data["incidents"]:
        known = {r["event_id"] for r in _logs(incident["incident_id"])}
        ids = [e["event_id"] for e in incident["key_events"]]
        assert 2 <= len(ids) <= 5 and len(set(ids)) == len(ids) and set(ids) <= known
        assert all(e["reason"].strip() and "\n" not in e["reason"] for e in incident["key_events"])
        if incident["incident_id"] == "INC-002":
            assert not set(ids) & set(injected)
