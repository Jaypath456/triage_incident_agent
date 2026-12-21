# Incident Triage UI

A local web front end for the triage agent. The server uses only the Python standard library
and the page is plain HTML, CSS and JavaScript.

## Start

From the repository root:

```bash
docker build -t triage:latest .
python3 ui/server.py
```

Open http://127.0.0.1:8765 (`--port` changes the port). Runs use the image named by
`TRIAGE_IMAGE`, default `triage:latest`.

The server binds to 127.0.0.1 only and never reads `.env`: for live runs and the gateway check it
passes the file's path to `docker run --env-file`. Offline runs and review decisions get no env
file and no network. Runs and decisions mount `logs/` (traces) and `output/` (paused runs and
approved reports).

## The form

It opens on INC-001 with the question "What caused the incident?".

- **Agent version:** v1, v2 or v3 (default). v3 has `search_logs`, hybrid runbook ranking and the
  rule-out auto-fetch: when a draft is rejected only because a required metric was never
  queried, the agent queries it once before the repair turn, outside the tool budget. The
  selection overrides `TRIAGE_AGENT_VERSION` in `.env`.
- **Demo inputs:** D06 (full run), P01 (metrics off) and R01 (refused). D06 and P01 keep the
  question "What caused the 503 errors?" because they mirror suite cases.
- **Disable sources:** switches off logs, metrics or runbooks for the run.

## Modes

- **Live** runs `investigate` against your endpoint in Docker and follows the trace in `logs/`.
- **Offline** does the same with the scripted model. Its scope check uses the keyword rules only.
- **Replay** plays a saved trace from `evaluation/traces/` or `logs/`; nothing is re-run. It also
  shows the test cases of one results file from `evaluation/results/`, by default the one named
  in `evaluation/baseline.json`.

One run at a time, stopped after 300 s.

An auto-fetch appears as an `[auto-fetch]` line in the **Progress** box of Live and Offline runs.
In the **Steps** list, and in Replay, it looks like an ordinary `query_metrics` call; expand the
step to see `auto_fetch: true`.

A diagnosed or inconclusive draft pauses at **Awaiting review**. Enter a reviewer name and
approve and export it, or reject it with a reason. A run can be decided once, within 24 hours.

## Tabs

- **Run:** workflow graph, budget meters, steps and the report.
- **Evidence:** baseline results, failure budget and the v1 vs v2 comparison.
- **Guardrails:** the source of `src/triage/guardrails.py`.

## Tests

```bash
python3 -m unittest discover -s ui/tests -v
```

The tests never start Docker.
