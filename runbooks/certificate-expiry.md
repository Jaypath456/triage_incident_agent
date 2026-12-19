---
id: certificate-expiry
title: Expired TLS certificate at the load balancer
version: 1.0
family: certificate_expiry
updated: 2026-12-19
---

## Symptoms
- Clients suddenly cannot connect to the checkout host name; browsers report an invalid
  certificate.
- Traffic reaching checkout-api falls, while the application itself looks idle and healthy.

## How to confirm
- edge-lb logs tls_handshake_failed errors saying the certificate has expired.
- A certificate_expiring warning from edge-lb may appear earlier and states the expiry time.
- The first handshake error lines up with that expiry time.
- request_rate_rps drops sharply, because rejected clients never send a request.
- latency and database metrics for the requests that still get through stay at baseline.

## Distinguish from
- Dependency failure is the nearest family, as both make checkout unusable. An expired
  certificate breaks the connection in front of the application: there are no slow
  queries, no query timeouts and no 504s, and db_query_latency_p95_ms is flat. A broken
  dependency shows requests that arrive and then stall or fail behind checkout-api.

## Mitigation
- Install a renewed certificate on edge-lb and reload it.
- Check the full chain and the host name from outside before closing the incident.
- Automate renewal and alert several weeks ahead of expiry.

## Escalation
- Page the platform on-call who owns edge-lb; this cannot be fixed in the application.
- Inform support, since customers see a security warning.
