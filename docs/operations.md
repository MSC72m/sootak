# Operations Runbook

Day-2 operations for the Sootak backend: alert response, backups, secret
rotation, edge TLS, and log interpretation. Deployment itself lives in
[`docs/deployment.md`](deployment.md).

## Monitoring stack

```bash
docker compose --profile monitoring up -d   # Prometheus :9090, Grafana :3001, Alertmanager :9093 (localhost-bound)
```

- Grafana admin password comes from `GRAFANA_ADMIN_PASSWORD` (set it in
  `.env` before first boot; default `admin` is for local dev only).
- If `PROMETHEUS_TOKEN` is set on the app, add the matching
  `X-Prometheus-Token` header under `http_headers` in
  `monitoring/prometheus.yml`, or scrapes will 401 (target shows DOWN).
- Alertmanager's default receiver is a placeholder webhook
  (`http://127.0.0.1:5001/alert` in `monitoring/alertmanager.yml`) —
  replace it with your Slack/PagerDuty bridge before relying on alerts.

## Alert response

| Alert | First checks |
|---|---|
| `InstanceDown` | `docker compose ps` (app crash-loop?), `docker compose logs app`, `/health/live` from inside the app network. |
| `High5xxRate` | API logs filtered by route; check the Grafana 5xx panel for the failing route, then Postgres/RabbitMQ health. |
| `HttpLatencyP95High` | Check queue lag and ASR latency panels to distinguish downstream slowness from app saturation; check host CPU. |
| `QueueLagHigh` | Worker replicas (`docker compose ps worker`), RabbitMQ queue depths (management UI :15672), poison messages in `taskiq.dead_letter`. |
| `QueueDeadLettered` | Inspect dead-lettered payloads (task name + error in headers/body); fix the cause, replay manually after deploy. |
| `QueueFailuresSpiking` / `OperationalAlertsSpiking` | Worker logs by task name; permanent delivery rejections mean bot-API blocks (user blocked the bot) — expected at low volume, investigate spikes. |

## Logs

One stdout handler per process, configured by `common/logging_setup.py`:

- `LOG_LEVEL` (default `INFO`), `LOG_FORMAT=text|json`.
- Production (`APP_ENV=prod`) defaults to JSON lines: `ts`, `level`,
  `logger`, `msg`, plus structured extras (`trace_id`, `chat_id`,
  `transcription_id`, `message_id`, `operation`, …) and `exception`
  when a traceback is logged. Ship stdout to your aggregator as-is.

## Edge TLS (optional Compose profile)

```bash
EDGE_DOMAIN=api.example.com docker compose --profile edge up -d
```

Caddy terminates TLS (automatic certificates) and reverse-proxies to
`app:8000` with security headers. Keep the app port private in
production; only 80/443 exposed.

## Backups and restore

```bash
./scripts/backup_postgres.sh                       # pg_dump (custom format) -> backups/
docker compose exec minio mc mirror local/voice-messages ./backups/minio-$(date +%F)
CONFIRM_RESTORE=1 ./scripts/restore_postgres.sh backups/postgres-<ts>.dump
```

Retention defaults to 14 days (`BACKUP_RETENTION_DAYS`). **Rehearse a
restore into a scratch database before you need one** — an untested
backup is a hope, not a backup. MinIO objects and Postgres must be
restored from the same point in time for transcription rows to resolve
their audio.

## Secret rotation

Secrets live in `.env` (see `.env.example`). Rotation order matters —
change consumers before producers where downtime would hurt:

1. `PROMETHEUS_TOKEN`: update `monitoring/prometheus.yml` header and
   reload Prometheus (`docker compose restart prometheus`), then the app.
2. `JWT_SECRET`: rotating invalidates all outstanding session tokens
   (users re-authenticate via init-data exchange) — announce a window.
3. Bot tokens / ASR keys: set new values in `.env`, restart affected
   services (`docker compose up -d` picks up env changes); old tokens
   are revoked at the provider after the new ones are verified live.
4. Database credentials: update `POSTGRES_PASSWORD` and `POSTGRES_DSN`
   together; the app reads its DSN from settings at startup.

## Load smoke

```bash
python scripts/load_test.py --base-url https://api.example.com \
    --concurrency 20 --duration 15 --path /health/live --path /metrics
```

Reports p50/p95/p99 + error rate as JSON and exits non-zero above the
error threshold. This probes the unauthenticated edge only; sustained
transcription load testing requires a seeded staging environment.
