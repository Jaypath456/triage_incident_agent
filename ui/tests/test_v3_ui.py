"""Agent v3 in the UI: search_logs ranks in tool steps, the version selector, and the guardrails jump."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

UI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(UI_DIR))

import server  # noqa: E402
import viewmodel as vm  # noqa: E402

ROOT = UI_DIR.parent
V3_TRACE = ROOT / "evaluation" / "traces" / "v3_failure_analysis" / "D04_v3_diagnosed.jsonl"


class SearchLogsRanks(unittest.TestCase):
    def setUp(self) -> None:
        self.events = vm.read_trace(V3_TRACE)
        self.searches = [e for e in self.events if e["event"] == "tool" and e.get("tool") == "search_logs"]

    def test_each_returned_line_has_its_three_ranks(self) -> None:
        self.assertEqual(len(self.searches), 2)
        for event in self.searches:
            ranks = vm.step_for(0, event)["search_ranks"]
            self.assertFalse(ranks["embedding_unavailable"])
            evidence = event["result"]["evidence"]
            self.assertEqual([r["evidence_id"] for r in ranks["rows"]], [e["evidence_id"] for e in evidence])
            for row, ev in zip(ranks["rows"], evidence):
                search = ev["data"]["search"]
                self.assertEqual((row["rank"], row["lexical_rank"], row["embedding_rank"]),
                                 (search["rank"], search["lexical_rank"], search["embedding_rank"]))

    def test_deploy_lines_rank_first_for_the_change_query(self) -> None:
        [change] = [e for e in self.searches if e["args"]["query"] == "deploy release config change restart"]
        rows = {r["evidence_id"]: r for r in vm.step_for(0, change)["search_ranks"]["rows"]}
        self.assertEqual(rows["INC-004:L0178"]["rank"], 1)
        self.assertEqual(rows["INC-004:L0178"]["event"], "deploy_started")
        self.assertEqual(rows["INC-004:L0191"]["rank"], 2)

    def test_other_events_have_no_ranks(self) -> None:
        others = [e for e in self.events if not (e["event"] == "tool" and e.get("tool") == "search_logs")]
        self.assertTrue(others)
        for event in others:
            self.assertIsNone(vm.step_for(0, event)["search_ranks"])

    def test_degraded_result_is_marked(self) -> None:
        event = {"event": "tool", "tool": "search_logs", "outcome": "ok", "result": {
            "tool": "search_logs", "ok": True, "semantic": "unavailable", "evidence": [
                {"evidence_id": "INC-004:L0191", "data": {"search": {"rank": 1, "lexical_rank": 1,
                                                                    "embedding_rank": None}}}]}}
        ranks = vm.step_for(0, event)["search_ranks"]
        self.assertTrue(ranks["embedding_unavailable"])
        self.assertIsNone(ranks["rows"][0]["embedding_rank"])

    def test_step_detail_renders_the_table(self) -> None:
        js = (UI_DIR / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("searchRanksTable(step.search_ranks)", js)
        for header in ('"Rank"', '"Lexical"', '"Embedding"'):
            self.assertIn(header, js)


class VersionSelector(unittest.TestCase):
    BASE = {"mode": ["offline"], "incident": ["INC-004"], "question": ["What caused the incident?"]}

    def test_default_is_v3(self) -> None:
        run, error = server.validate_run(dict(self.BASE))
        self.assertIsNone(error)
        self.assertEqual(run["version"], "v3")
        argv = server.run_argv("triage-ui-test", run)
        self.assertEqual(argv[argv.index("--agent-version") + 1], "v3")

    def test_each_version_reaches_the_cli(self) -> None:
        for version in ("v1", "v2", "v3"):
            run, error = server.validate_run({**self.BASE, "version": [version]})
            self.assertIsNone(error)
            argv = server.run_argv("triage-ui-test", run)
            self.assertEqual(argv[argv.index("--agent-version") + 1], version)
            self.assertEqual(argv.count("--agent-version"), 1)

    def test_unknown_versions_are_rejected(self) -> None:
        for bad in ("v0", "V3", "v31", "v32", "v33", "", "v3; rm -rf /", "--help"):
            run, error = server.validate_run({**self.BASE, "version": [bad]})
            self.assertIsNone(run, bad)
            self.assertTrue(error)

    def test_form_offers_every_version_with_the_default_selected(self) -> None:
        html = (UI_DIR / "static" / "index.html").read_text(encoding="utf-8")
        select = html.split('<select id="agent-version">', 1)[1].split("</select>", 1)[0]
        self.assertEqual(re.findall(r'<option value="(v\d+)"', select), list(server.AGENT_VERSIONS))
        self.assertEqual(re.findall(r'<option value="(v\d+)" selected>', select), [server.DEFAULT_AGENT_VERSION])
        # The form lives in the run panel used by Live and Offline, not in Replay.
        self.assertIn('id="agent-version"', html.split('<div id="form-run">', 1)[1].split('<div id="form-replay"', 1)[0])

    def test_run_request_sends_the_version(self) -> None:
        js = (UI_DIR / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('version: $("#agent-version").value', js)

    def test_form_starts_with_the_generic_question(self) -> None:
        self.assertEqual(server.DEFAULT_QUESTION, "What caused the incident?")
        self.assertIn(server.DEFAULT_INCIDENT, [i["id"] for i in server.manifest_incidents()])
        run, error = server.validate_run({"mode": ["offline"], "incident": [server.DEFAULT_INCIDENT],
                                          "question": [server.DEFAULT_QUESTION]})
        self.assertIsNone(error)
        js = (UI_DIR / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('$("#question").value = c.default_question;', js)


class GuardrailsJump(unittest.TestCase):
    def test_allowed_tools_is_a_jump_target(self) -> None:
        payload = server.source_payload()
        self.assertIn("allowed_tools", [j["name"] for j in payload["jumps"]])


if __name__ == "__main__":
    unittest.main()
