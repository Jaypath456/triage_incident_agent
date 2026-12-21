"""Agent v4 in the UI: the version selector offers it, the default stays v3, the server accepts it."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

UI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(UI_DIR))

import server  # noqa: E402


class VersionSelector(unittest.TestCase):
    def test_server_accepts_v4_and_defaults_to_v3(self) -> None:
        self.assertEqual(server.AGENT_VERSIONS, ("v1", "v2", "v3", "v4"))
        self.assertEqual(server.DEFAULT_AGENT_VERSION, "v3")

    def test_the_select_has_v4_and_v3_stays_selected(self) -> None:
        html = (UI_DIR / "static" / "index.html").read_text(encoding="utf-8")
        select = re.search(r'<select id="agent-version">(.*?)</select>', html, re.DOTALL).group(1)
        options = re.findall(r'<option value="(v\d)"([^>]*)>', select)
        self.assertEqual([v for v, _ in options], ["v1", "v2", "v3", "v4"])
        self.assertEqual([v for v, attrs in options if "selected" in attrs], ["v3"])

    def test_a_v4_run_reaches_the_cli(self) -> None:
        base = {"mode": ["offline"], "incident": ["INC-004"], "question": ["What caused the incident?"]}
        run, error = server.validate_run({**base, "version": ["v4"]})
        self.assertIsNone(error)
        argv = server.run_argv("triage-ui-test", run)
        self.assertEqual(argv[argv.index("--agent-version") + 1], "v4")


if __name__ == "__main__":
    unittest.main()
