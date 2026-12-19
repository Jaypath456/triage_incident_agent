---
id: memory-leak
title: Memory leak in checkout-api processes
version: 1.0
family: memory_leak
updated: 2026-12-19
---

## Symptoms
- mem_used_pct climbs slowly over many minutes or hours, often after a new release.
- Latency becomes uneven as garbage collection takes longer.
- A brief burst of 502 responses when a worker is killed and restarted, then recovery
  until memory fills again.

## How to confirm
- mem_used_pct rises steadily and does not return to baseline when traffic falls.
- memory_usage_high and gc_pause warnings from checkout-api, becoming more frequent.
- process_killed (exit code 137, out of memory) followed by service_restarted.
- Compare the growth rate before and after the last release to see when it began.

## Distinguish from
- Deployment regression is the nearest family, because a release can introduce the leak.
  A regression raises errors within minutes of the rollout with a repeating exception.
  A leak has a slow memory trend, no new exception type, and failures much later, only
  when the process runs out of memory. If there is no memory trend, do not call it a leak.

## Mitigation
- Restart workers in turn to buy time; this does not fix the cause.
- Return to the previous version if the growth started with a release.
- Capture a heap profile before restarting, and set a memory limit alert below the kill point.

## Escalation
- Page the checkout-api owner if restarts happen more than once an hour.
- Notify the release owner when the growth began with their version.
