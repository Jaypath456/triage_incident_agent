"""scripts/build_embeddings.py --dry-run on the committed fixtures and runbooks (offline)."""

from __future__ import annotations

import re
import subprocess
import sys

import pytest

from triage import fixtures_store
from triage.embeddings import corpus_checksum, log_line_text, runbook_section_text
from triage.paths import REPO_ROOT
from triage.tools.runbooks import load_runbooks, load_runbooks_v4

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import build_embeddings  # noqa: E402

SCRIPT = REPO_ROOT / "scripts" / "build_embeddings.py"


def run(*args: str) -> dict[str, str]:
    done = subprocess.run([sys.executable, str(SCRIPT), "--dry-run", *args], cwd=REPO_ROOT,
                          text=True, capture_output=True, timeout=300)
    assert done.returncode == 0, done.stderr
    out = done.stdout
    numbers = dict(re.findall(r"([a-z][a-z0-9 ]*?): (\S+)", out))
    return {**numbers, "stdout": out}


def expected_corpus() -> tuple[int, int, int, list[str]]:
    texts = []
    incidents = fixtures_store.load_manifest().incidents
    for entry in incidents:
        texts.extend(log_line_text(r) for r in fixtures_store.load_bundle(entry.incident_id)[1])
    lines = len(texts)
    for book in load_runbooks():
        texts.extend(runbook_section_text(book.title, s, b) for s, b in book.sections.items())
    sections = len(texts) - lines
    # v4: the three extended "Distinguish from" sections, in their v4 form
    for old, new in zip(load_runbooks(), load_runbooks_v4(), strict=True):
        texts.extend(runbook_section_text(new.title, s, b) for s, b in new.sections.items() if b != old.sections[s])
    return len(incidents), lines, sections, texts


def test_dry_run_covers_every_log_line_and_runbook_section():
    incidents, lines, sections, texts = expected_corpus()
    out = run()
    assert out["model"] == "hash-256" and "(dry run)" in out["stdout"]
    assert out["cache"] == ":memory:"
    assert (int(out["incidents"]), int(out["log lines"]), int(out["sections"])) == (incidents, lines, sections)
    assert int(out["texts"]) == len(texts) and int(out["distinct"]) == len(set(texts))
    assert (int(out["cache hits"]), int(out["embedded"])) == (0, len(set(texts)))
    assert out["corpus sha256"] == corpus_checksum(texts)
    assert incidents == 21 and sections == 5 * len(load_runbooks())


def test_dry_run_with_a_cache_file_resumes_from_it(tmp_path):
    cache = tmp_path / "embeddings.sqlite"
    first, second = run("--cache", str(cache)), run("--cache", str(cache))
    distinct = int(first["distinct"])
    assert (int(first["embedded"]), int(first["stored for model"])) == (distinct, distinct)
    assert (int(second["cache hits"]), int(second["embedded"])) == (distinct, 0)
    assert first["corpus sha256"] == second["corpus sha256"]


def test_real_build_uses_the_script_timeout_and_batch_size(monkeypatch, tmp_path, capsys):
    """The gateway client is replaced by a recorder, so nothing is sent."""
    made, batches = [], []

    class Recorder:
        model = "recorder"

        def __init__(self, timeout=None):
            made.append(timeout)

        def embed(self, texts):
            batches.append(len(texts))
            return [[1.0] for _ in texts]

    monkeypatch.setattr(build_embeddings, "GatewayEmbedder", Recorder)
    assert build_embeddings.main(["--cache", str(tmp_path / "a.sqlite")]) == 0
    assert made == [60.0] and max(batches) == 32
    batches.clear()
    assert build_embeddings.main(["--cache", str(tmp_path / "b.sqlite"), "--timeout", "90",
                                  "--batch-size", "100"]) == 0
    assert made == [60.0, 90.0] and max(batches) == 100


@pytest.mark.parametrize("flag,value", [("--batch-size", "0"), ("--timeout", "-1"), ("--timeout", "nan")])
def test_flags_must_be_positive(flag, value, capsys):
    with pytest.raises(SystemExit) as stop:
        build_embeddings.main(["--dry-run", flag, value])
    assert stop.value.code == 2 and flag in capsys.readouterr().err


def test_help_shows_the_docker_command_with_the_output_mount(capsys):
    with pytest.raises(SystemExit):
        build_embeddings.main(["--help"])
    out = capsys.readouterr().out
    assert '-v "$PWD/output:/app/output"' in out and "--env-file .env" in out
