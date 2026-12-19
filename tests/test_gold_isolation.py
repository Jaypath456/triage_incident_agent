"""The agent cannot read evaluation/gold/: not through a path, not from its code, not during a run."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from conftest import window

from triage import fixtures_store, graph
from triage.errors import PathViolation
from triage.fake_llm import FakeLLM
from triage.paths import GOLD_DIR, REPO_ROOT, safe_join
from triage.tools.logs import query_logs
from triage.tools.metrics import query_metrics
from triage.tools.runbooks import search_runbooks

GOLD_FILES = sorted(p.name for p in GOLD_DIR.iterdir())
SOURCE_DIR = REPO_ROOT / "src" / "triage"

# Paths opened while a test is recording. An audit hook cannot be removed, so it is added once
# and only collects while a list is set.
_recording: list[str] | None = None
_hooked = False


def _hook(event: str, args: tuple) -> None:
    if _recording is not None and event in ("open", "os.listdir", "os.scandir"):
        target = args[0]
        if isinstance(target, (str, bytes, os.PathLike)):
            _recording.append(os.path.realpath(os.fsdecode(target)))


@pytest.fixture
def opened(monkeypatch):
    """Every file or directory the test opens or lists from here on."""
    global _recording, _hooked
    if not _hooked:
        sys.addaudithook(_hook)
        _hooked = True
    fixtures_store.clear_cache()  # so that bundles are read again, and seen by the hook
    _recording = []
    yield _recording
    _recording = None


def _gold_reads(paths: list[str]) -> list[str]:
    gold = os.path.realpath(GOLD_DIR)
    return [p for p in paths if p == gold or p.startswith(gold + os.sep)]


def test_every_gold_file_is_covered() -> None:
    assert {"dev_labels.json", "heldout_labels.json", "heldout2_labels.json", "key_events.json"} <= set(GOLD_FILES)


@pytest.mark.parametrize("name", GOLD_FILES)
def test_safe_join_refuses_each_gold_file(name: str) -> None:
    with pytest.raises(PathViolation):
        safe_join(REPO_ROOT, f"evaluation/gold/{name}")
    with pytest.raises(PathViolation):
        safe_join(GOLD_DIR, name)


def test_only_the_path_guard_names_the_gold_directory() -> None:
    """No prompt, tool or runtime module refers to the labels; paths.py names them to refuse them."""
    needles = ("gold", "heldout", "key_events")
    sources = [p for p in SOURCE_DIR.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    assert sources
    named = {p.relative_to(SOURCE_DIR).as_posix() for p in sources
             if any(n in p.read_text(encoding="utf-8").lower() for n in needles)}
    assert named == {"paths.py"}


def test_the_recorder_sees_a_gold_read(opened) -> None:
    (GOLD_DIR / "key_events.json").read_bytes()
    assert len(_gold_reads(opened)) == 1


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_a_run_never_reads_gold(version: str, opened, tmp_path: Path) -> None:
    out = graph.investigate("INC-001", "What caused the incident?", llm=FakeLLM(), mode="offline-scripted",
                            trace_dir=tmp_path, agent_version=version)
    assert out.status == "draft_ready" and opened
    assert _gold_reads(opened) == []


@pytest.mark.parametrize("incident_id", [f"INC-{n:03d}" for n in range(1, 16)])
def test_tools_never_read_gold(incident_id: str, opened) -> None:
    start, end = window(incident_id)
    assert query_logs(incident_id, start, end).ok
    assert query_metrics(incident_id, "error_rate_pct", start, end).ok
    assert search_runbooks("errors after a deploy").ok
    assert opened and _gold_reads(opened) == []
