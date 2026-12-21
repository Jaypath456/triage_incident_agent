# Incident Triage Agent

When something breaks in production, an on-call engineer has to piece together logs, metrics
and runbooks to work out why. This agent does that first pass and writes a cited diagnosis for a
person to approve. It is a personal project that runs on synthetic incidents with one fixed
application topology, not production software.

## How it works

- One agent investigates one incident through read-only tools that search logs and query
  metrics. It has no tool that can change a system.
- One library of 11 runbooks. It diagnoses four families: connection-pool exhaustion, disk
  exhaustion, dependency failure and deployment regression.
- For the other seven (cache stampede, certificate expiry, DNS resolution failure, memory leak,
  rate-limit throttling, slow-query regression, thread-pool saturation) it cites the runbook and
  reports `inconclusive` for human follow-up.
- Log and runbook search are hybrid: a word-match ranking and an embedding ranking, fused.
- Every ID a report cites must have been returned in that run, and some diagnoses also need a
  metric that rules out the look-alike cause.
- A person approves or rejects each draft, and only an approved report is exported.

## Quick start

You need Docker, and Python 3 for the web UI. Live runs also need a chat-completions endpoint
that serves an embedding model. Offline runs use a scripted model and need no key or network.

For live runs, copy the example file and set your endpoint's API key, base URL and model in
`.env`. Set `TRIAGE_SCOPE_EMBED_MODEL` too if your embedding model differs from the default.

```bash
cp .env.example .env
```

Build the image and run the tests:

```bash
docker build -t triage .
docker run --rm --entrypoint python triage -m pytest -q
```

Start the web UI, then open http://127.0.0.1:8765:

```bash
TRIAGE_IMAGE=triage:latest python3 ui/server.py
```

Run one incident offline:

```bash
docker run --rm --network none -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage investigate INC-001 --question "What caused the incident?" --mode offline-scripted
```

Or run it against your endpoint:

```bash
docker run --rm --env-file .env -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage investigate INC-001 --question "What caused the incident?" --mode real-provider
```

The run stops at **AWAITING HUMAN REVIEW** and prints its run id. Approve or reject it:

```bash
docker run --rm --network none -v "$PWD/logs:/app/logs" -v "$PWD/output:/app/output" triage review <run-id> --reviewer "Your Name" --decision approve
```

## Versions

Pick one with `--agent-version`.

| Version | Model turns / tool calls | What differs |
|---|---|---|
| v1 | 6 / 7 | The report deadline is only stated in the prompt |
| v2 | 10 / 8 | Code enforces the deadline and keeps the last turn for one repair |
| v3 (default) | 10 / 8 | Adds hybrid log and runbook search, and fetches a missing rule-out metric before the repair |

## Results

| Suite (v3, 3 reps) | Correct |
|---|---|
| Development | 30/30 |
| Held-out | 33/36 |
| Held-out-2 | 9/24 |

These live runs are valid for the day they were recorded (Dec. 21, 2026 UTC): the model's
behaviour changed between Dec. 20 and Dec. 21.

## Known limits

- The validator checks that evidence is cited, not that its values support the claim.
- The cache stampede incident (INC-015) is misdiagnosed as a dependency failure.
- Each case was run only 3 times, and all three suites had been seen before this version, so the
  numbers do not show how it does on new incidents.
- There is no OS-level sandbox: the limits are enforced by the agent's own code.

## Project layout

| Folder | Contents |
|---|---|
| `src/triage/` | The agent |
| `ui/` | Local web UI ([notes](ui/README.md)) |
| `runbooks/` | The 11 runbooks |
| `fixtures/` | Synthetic incidents |
| `evaluation/` | Test suites, harness, result files and saved traces |
| `tests/` | Offline tests |
| `scripts/` | Fixture generator and embedding cache builder |
| `docs/` | Design and run notes |

## More details

- [Architecture](docs/architecture.md)
- [Retrieval runs](docs/rag_runs.md)
- [Failure budget and checks](docs/failure_budget.md)
- [Latest v3 results](evaluation/results/v3_autofetch_summary.md)
