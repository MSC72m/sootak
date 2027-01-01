# Service-Level Objectives (SLOs)

Objectives are measured from the same Prometheus series the Grafana
dashboard shows (`http_requests_total`, `http_request_duration_seconds`);
recording rules live in `monitoring/recording-rules.yml` and burn-rate
alerts in `monitoring/alerts.yml` (`sootak-slo` group).

| Objective (30-day window) | Target | Measurement |
|---|---|---|
| HTTP availability (non-5xx ratio) | 99.9% | `sootak:http_availability:ratio3d` (and 1h/6h fast windows) |
| HTTP latency: share of requests ≤ 1s | ≥ 95% | `sootak:http_latency_burn:ratio1h` (burn vs 5% bad budget) |
| Queue lag: latest observed per queue | p95-equivalent ≤ 60s | `sootak:queue_lag_seconds:max5m` (alert at >120s for 5m) |
| Dead-lettered queue tasks | 0 sustained | `queue_task{event="dead_lettered"}` (alerts on any in latest minute) |

## Burn-rate alerts

Multi-window burn alerts follow the Google SRE workbook pattern against
the 99.9% availability objective (allowed bad ratio 0.1%):

- **Fast burn (critical):** 1h burn > 14.4 — ~2% of the 30-day budget
  consumed within the hour. Page immediately; expect user-visible harm.
- **Slow burn (warning):** 6h burn > 6 — budget drains in days. Fix
  within the working day.
- **Latency burn (warning):** 1h latency burn > 14.4 against the
  95%-within-1s objective.

## Error-budget policy

- Budget remaining > 50%: ship features normally.
- Budget remaining 10–50%: prioritize reliability fixes alongside features.
- Budget exhausted: freeze non-essential deploys until the 30-day window
  recovers; only reliability fixes and emergency changes ship.
- A fast-burn page overrides feature work regardless of remaining budget.

Budgets are computed from the recording rules above; review monthly
against the Grafana overview dashboard and adjust objectives only by
changing this document and the rules together.
