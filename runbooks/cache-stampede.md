---
id: cache-stampede
title: Cache stampede on the product catalog
version: 1.0
family: cache_stampede
updated: 2026-12-19
---

## Symptoms
- latency_p95_ms and error_rate_pct jump together, shortly after a cached item expires
  or the cache is flushed or refreshed.
- Many requests arrive for the same data at once and each one rebuilds it from orders-db.
- The spike can fade without action once the cache is warm again, then repeat on the next expiry.

## How to confirm
- cache_refresh events (or a flush) in checkout-api just before the onset.
- slow_query warnings from orders-db repeat one identical catalog read many times in a
  few seconds.
- db_query_latency_p95_ms and db_cpu_pct rise only after the cache event, not before it.
- request_rate_rps at checkout-api is roughly flat: the extra load is on the database,
  not from more customers.

## Distinguish from
- Dependency failure is the nearest family, since orders-db looks slow in both. In a
  stampede the database is a victim: the slowdown starts right after a cache event, is
  dominated by one repeated read, and clears as the cache refills. A failing dependency
  is slow across many statements and has its own trigger on the database side.

## Mitigation
- Let one request rebuild an expired entry while the others wait or get the old value.
- Add random jitter to expiry times so that entries do not expire together.
- Warm the cache before sending traffic back after a flush.

## Escalation
- Page the checkout-api owner if the spike repeats on every expiry.
- Tell the orders-db owner if database CPU stays high after the cache is warm.
