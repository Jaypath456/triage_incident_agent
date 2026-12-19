---
id: rate-limit-throttling
title: Upstream rate limit answering with 429
version: 1.0
family: rate_limit_throttling
updated: 2026-12-19
---

## Symptoms
- Some requests fail quickly with 429, or with an error passed on from an outside service
  that checkout-api calls.
- Failures follow the request volume: worse at peaks, gone when traffic eases.

## How to confirm
- Error text or request_completed lines show status 429 or "too many requests".
- The upstream reply carries a retry-after or remaining-quota value.
- request_rate_rps, a batch job or a retry loop pushed calls above the agreed quota.
- error_rate_pct rises while db_query_latency_p95_ms, db_pool_active and mem_used_pct
  stay at baseline.

## Distinguish from
- Dependency failure is the nearest family, since something checkout relies on refuses to
  serve. A throttling service is healthy and says so explicitly and fast. A failing one
  is slow or broken: long query latency and statement timeouts, with no quota message.

## Mitigation
- Slow down callers: queue or batch calls and honour the retry-after value.
- Add exponential backoff with jitter and stop non-essential jobs that use the quota.
- Cache upstream responses where they can safely be reused.

## Escalation
- Contact the upstream provider or owning team to raise the quota.
- Page the checkout-api owner if customer checkouts are failing.
