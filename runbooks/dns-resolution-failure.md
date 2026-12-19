---
id: dns-resolution-failure
title: DNS lookups failing for service hostnames
version: 1.0
family: dns_resolution_failure
updated: 2026-12-19
---

## Symptoms
- Calls from checkout-api to a named host fail immediately instead of hanging.
- error_rate_pct rises while latency_p95_ms stays low or even drops.
- Failures may come and go as cached name lookups expire at different times.

## How to confirm
- Error text says the host name could not be resolved or translated, or that there is a
  temporary failure in name resolution.
- The failure happens before any connection is opened, so the target records no matching
  requests or queries.
- db_query_latency_p95_ms, db_cpu_pct and db_pool_wait_ms stay at baseline.
- Resolve the name from app-01 and compare with another host; check recent DNS record or
  resolver changes.

## Distinguish from
- Dependency failure is the nearest family, because a dependency appears unreachable.
  There the database answers slowly: queries run long, time out and db_query_latency_p95_ms
  climbs. With a name lookup fault nothing is slow; calls are refused at once and the
  database itself never sees them.

## Mitigation
- Restore the missing or wrong record, or point app-01 at a working resolver.
- Restart or flush anything that cached a bad answer.
- Do not add retries without backoff; they multiply lookups against a struggling resolver.

## Escalation
- Page the platform team that runs internal DNS.
- Involve the owner of the unresolved host if its record was changed on purpose.
