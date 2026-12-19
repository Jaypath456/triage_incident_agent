---
id: thread-pool-saturation
title: Thread pool saturation in request handling
version: 1.0
family: thread_pool_saturation
updated: 2026-12-19
---

## Symptoms
- Requests queue inside checkout-api: latency_p95_ms grows for all routes, including
  routes that never touch the database.
- 503 or 504 responses once the queue overflows or callers give up.

## How to confirm
- All request worker threads are busy and the backlog keeps growing.
- cpu_pct is high and cpu_throttled warnings appear, or threads are blocked on a slow
  in-process task.
- db_pool_active stays below db_pool_max and db_pool_wait_ms stays low.
- db_query_latency_p95_ms is normal.
- request_rate_rps or the cost per request went up before the onset.

## Distinguish from
- Connection pool exhaustion is the nearest family: both are a full resource with a
  queue in front of it. For connections, db_pool_active is pinned at db_pool_max and
  db_pool_timeout events name the pool. For worker threads, connections are still free,
  there are no pool timeouts, and static or health routes slow down too.

## Mitigation
- Shed load or add application instances to drain the backlog.
- Move heavy work such as large exports off the request threads.
- Set timeouts on blocking calls so that a stuck task releases its thread.

## Escalation
- Page the checkout-api owner if the backlog does not drain within 10 minutes.
- Involve the platform team if the CPU limit needs to change.
