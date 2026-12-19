---
id: slow-query-regression
title: One query shape turns slow after a plan change
version: 1.0
family: slow_query_regression
updated: 2026-12-19
---

## Symptoms
- A few routes become slow or return 504 while the rest of checkout works normally.
- latency_p95_ms rises in step with traffic to the affected routes.

## How to confirm
- slow_query warnings from orders-db all show the same statement text; other statements
  keep their usual durations.
- db_query_timeout errors in checkout-api quote only that statement.
- Look for a change that can flip the plan just before onset: ddl_completed, a dropped or
  invalid index, stale statistics or a bulk load.
- lock_wait warnings point to blocking rather than a bad plan; check both.
- db_pool_active stays below db_pool_max.

## Distinguish from
- Dependency failure is the nearest family, and the two share slow_query and timeout
  events. A failing database is slow for everything, with db_cpu_pct or io_wait_high
  showing a shared resource under strain. Here a single statement is slow and reads that
  do not use it stay fast.

## Mitigation
- Refresh table statistics or restore the missing index for the affected statement.
- Temporarily disable the feature that issues the query if the fix will take a while.
- Compare the execution plan with a known good one before closing.

## Escalation
- Page the orders-db owner (DBA on call) with the statement text and first slow time.
- Notify whoever ran the schema change, if there was one.
