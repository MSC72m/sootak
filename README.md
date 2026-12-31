## Sootak Voice Processing

FastAPI + Taskiq + RabbitMQ baseline for async voice transcription jobs.

Sootak turns voice messages and audio files into transcripts (with optional
AI summary/tasks/translation/chapters) inside **Bale** and **Telegram** bots
and a shared MiniApp/WebApp. Billing is credit-based (welcome credits,
plans, top-ups) with Zarinpal checkout in the MiniApp and Bale Wallet
in-bot invoices on Bale.

| Surface | Bale | Telegram |
| --- | --- | --- |
| Bot commands, status cards, result navigation | ✅ | ✅ |
| Voice/audio ingestion | ✅ (up to `BALE_MAX_UPLOAD_BYTES`) | ✅ ≤20 MiB via bot; larger files via MiniApp upload |
| MiniApp (history, detail, AI, billing) | ✅ | ✅ (same WebApp, Telegram initData auth) |
| In-bot payments | Bale Wallet invoice | — (deep-links to MiniApp → Zarinpal) |
| Zarinpal top-up/subscription | ✅ (MiniApp) | ✅ (MiniApp) |

License: **AGPL-3.0** — see [LICENSE](LICENSE). Security reporting:
[SECURITY.md](SECURITY.md). Contributing: [CONTRIBUTING.md](CONTRIBUTING.md).

### Architecture

- API ingests file upload and persists a transcription job.
- API uploads raw audio to S3-compatible storage.
- API enqueues `transcription.prepare.v1` for async processing.
- Worker consumes queue tasks and updates job state/events.

### Services

- `postgres`: source of truth for jobs/events.
- `rabbitmq`: Taskiq broker.
- `redis`: distributed cache for ASR rate-limit config.
- `app`: FastAPI service (serves built frontend at `/miniapp`).
- `worker`: Taskiq worker for transcription queues.
- `bale-ingress`: Bale bot ingress (Compose profile `bale`).
- `telegram-ingress`: Telegram bot ingress (Compose profile `telegram`).
- `scheduler`: cron jobs (credit/subscription expiry, token cleanup, payment reconciliation).

Bot ingress services are optional and off by default. Enable them with
`docker compose --profile bale --profile telegram up` (set
`BALE_BOT_TOKEN` / `TELEGRAM_BOT_TOKEN` first). The core stack (API, worker,
MiniApp) runs without any bot tokens.

**Note**: Frontend is built into the Docker image. For frontend development with hot-reload, use `docker-compose.dev.yml`.

### Environment Variables

- `POSTGRES_DSN` (default `postgresql+asyncpg://postgres:postgres@localhost:5432/sootak`)
- `RABBITMQ_URL` (default `amqp://admin:admin@localhost:5672/`)
- `QUEUE_NAME_PREPARE` (default `q.transcription.prepare`)
- `QUEUE_NAME_CHUNK` (default `q.transcription.chunk`)
- `QUEUE_NAME_ADAPTER_BALE_ORCHESTRATE` (default `q.adapter.bale.orchestrate`)
- `QUEUE_NAME_ADAPTER_BALE_DELIVERY` (default `q.adapter.bale.delivery`)
- `QUEUE_NAME_ADAPTER_BALE_MEDIA_INGEST` (default `q.adapter.bale.media.ingest`)
- `QUEUE_BROKER_QOS` (default `100`)
- `WORKER_PROCESSES`, `WORKER_MAX_ASYNC_TASKS`, `WORKER_MAX_PREFETCH`, `WORKER_PREPARE_IO_FANOUT`
- `S3_BUCKET_NAME` (default `voice-messages`)
- `S3_REGION` (default `us-east-1`)
- `S3_ACCESS_KEY_ID` (default `minioadmin`)
- `S3_SECRET_ACCESS_KEY` (default `minioadmin`)
- `S3_ENDPOINT_URL` (default `http://minio:9000`)
- `S3_ADDRESSING_STYLE` (default `path`)
- `S3_BOOTSTRAP_BUCKET_ON_STARTUP` (default `false` in code, enabled in compose)
- `CHUNK_MIN_SEC`, `CHUNK_TARGET_SEC`, `CHUNK_MAX_SEC`
- `CHUNK_SEARCH_RADIUS_SEC`
- `ASR_SILERO_VAD_*`, `ASR_FORCED_SPLIT_OVERLAP_SEC`
- `ASR_RATE_LIMIT_ENABLED` (default `true`)
- `ASR_RATE_LIMIT_REFRESH_SEC` (default `3`)
- `ASR_DEFAULT_REQUESTS_PER_MINUTE` (default `500`)
- `ASR_DEFAULT_TOKENS_PER_MINUTE` (default `500000`)
- `ASR_DEFAULT_BURST_REQUESTS` (default `20`)
- `ASR_RATE_LIMIT_SAFETY_FACTOR` (default `1.0`)
- `ASR_ESTIMATED_TOKENS_PER_MB` (default `25000`)
- `ASR_MIN_TOKENS_PER_REQUEST` (default `200`)
- `ASR_GLOBAL_RATE_LIMIT_ENABLED` (default `true`)
- `REDIS_ENABLED` (default `false`)
- `REDIS_HOST`, `REDIS_PORT`, `REDIS_DB`, `REDIS_PASSWORD`
- `BALE_BOT_TOKEN`
- `BALE_API_BASE_URL` (default `https://tapi.bale.ai`)
- `BALE_API_FILE_BASE_URL` (default `https://tapi.bale.ai`)
- `BALE_BACKEND_API_BASE_URL` (default `http://app:8000` in Docker network)
- `BALE_BACKEND_API_TIMEOUT_SEC` (default `30`)
- `BALE_INGRESS_POLL_TIMEOUT_SEC` (default `30`)
- `BALE_INGRESS_UPDATE_BATCH_LIMIT` (default `100`)
- `BALE_ORCHESTRATE_POLL_INTERVAL_SEC` (default `2.5`)
- `BALE_STATUS_MIN_EDIT_INTERVAL_SEC` (default `0.75`)
- `BALE_MINIAPP_URL` (default empty, example `http://127.0.0.1:8000/miniapp`)
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_INTERNAL_SECRET` (shared secret for backend→API telegram-token calls; falls back to `TELEGRAM_BOT_TOKEN`)
- `TELEGRAM_API_BASE_URL` (default `https://api.telegram.org`)
- `TELEGRAM_API_FILE_BASE_URL` (default `https://api.telegram.org`)
- `TELEGRAM_BACKEND_API_BASE_URL` (default `http://app:8000` in Docker network)
- `TELEGRAM_BACKEND_API_TIMEOUT_SEC` (default `60`)
- `TELEGRAM_INGRESS_POLL_TIMEOUT_SEC` (default `30`)
- `TELEGRAM_INGRESS_UPDATE_BATCH_LIMIT` (default `100`)
- `TELEGRAM_ORCHESTRATE_POLL_INTERVAL_SEC` (default `2.5`)
- `TELEGRAM_STATUS_MIN_EDIT_INTERVAL_SEC` (default `0.75`)
- `TELEGRAM_MAX_UPLOAD_BYTES` (default `20971520` — Bot API `getFile` ceiling)
- `TELEGRAM_MINIAPP_URL` (default empty)
- `JWT_SECRET` (required in prod; startup fails fast on the insecure default when `APP_ENV=prod`)
- `INTERNAL_ADMIN_SECRET` (required in prod; gates `/v1/internal/admin/*` via `X-Internal-Admin-Token`)
- `ZARINPAL_MERCHANT_ID`, `ZARINPAL_SANDBOX`, `ZARINPAL_CALLBACK_URL`
- `AI_API_KEY`, `AI_API_BASE_URL`, `AI_MODEL` (AI features + transcript cleanup)
- `METRICS_DB_ENABLED` (default `true`)
- `METRICS_FLUSH_INTERVAL_SEC` (default `10`, recommended `5-10`)
- `METRICS_QUEUE_MAXSIZE` (default `10000`)
- `USE_MIRROR` (`true|false`, default `false`)
- `RUNFLARE_DEBIAN_MIRROR` (default `http://mirror-linux.runflare.com/debian`)
- `RUNFLARE_PYPI_MIRROR` (default `https://mirror-pypi.runflare.com/simple`)
- `RUNFLARE_DOCKER_MIRROR` (host docker daemon mirror hint)
- `RABBITMQ_IMAGE` (optional image mirror override)

### Run

Start all services with Docker Compose:

```bash
# Build and start (frontend is built into the image)
docker-compose up --build

# Or run in background
docker-compose up -d

# View logs
docker-compose logs -f app
```

This will start:
- Backend API at `http://localhost:8000`
- Mini app at `http://localhost:8000/miniapp` (built frontend served by backend)
- PostgreSQL, RabbitMQ, Redis, and worker services

**For frontend development with hot-reload:**

```bash
# Start with dev override
docker-compose -f docker-compose.yml -f docker-compose.dev.yml up

# Frontend dev server: http://localhost:3000
# Backend + miniapp: http://localhost:8000/miniapp
```

**To test in Bale messenger:**

See [Testing Miniapp in Bale](docs/testing-miniapp-in-bale.md) for complete guide.

Quick steps:
1. Start services: `docker-compose up`
2. Expose via tunnel: `ngrok http 8000`
3. Configure bot: `/setminiapp` in @botfather with ngrok URL
4. Open bot in Bale and test

For production builds:

```bash
DOCKER_BUILDKIT=1 docker build \
  --build-arg USE_MIRROR=true \
  --build-arg APT_MIRROR=http://mirror.kernel.ir/debian \
  --build-arg APT_SECURITY_MIRROR=http://mirror.kernel.ir/debian-security \
  --build-arg PYPI_MIRROR=https://repo.ito.gov.ir/python \
  --build-arg PYPI_EXTRA_MIRROR= \
  -t sootak:latest .

DOCKER_BUILDKIT=1 docker run -d
```

Run a bot ingress locally:

```bash
uv run python -m sootak.modules.clients.bale.ingress      # Bale (needs BALE_BOT_TOKEN)
uv run python -m sootak.modules.clients.telegram.ingress  # Telegram (needs TELEGRAM_BOT_TOKEN)
```

### API

- `POST /v1/uploads/initiate` to start direct upload session.
- `POST /v1/uploads/{upload_id}/parts/sign` to sign multipart upload parts.
- `POST /v1/uploads/{upload_id}/progress` to report upload progress.
- `POST /v1/uploads/{upload_id}/complete` to finalize upload.
- `POST /v1/transcriptions` with `upload_id` to create transcription job.
- `GET /v1/transcriptions/{transcription_id}` for status/progress.
- `GET /v1/transcriptions/{transcription_id}/partial` for progressive transcript revisions.
- `GET /v1/transcriptions/{transcription_id}/result` for final raw transcript.
- `GET /miniapp` for the MiniApp (Bale + Telegram WebApp: history, transcript detail/AI, upload, billing).
- `POST /v1/miniapp/transcriptions/{id}/cancel`, `DELETE /v1/miniapp/transcriptions/{id}` (owner-only).
- `GET /v1/miniapp/transactions/{id}` for purchase-status polling.
- `GET /health` for health check.
- `PUT /v1/internal/admin/asr-limits` to upsert ASR provider limits.
- `GET /v1/internal/admin/asr-limits/{provider}` to inspect effective limits.
- `DELETE /v1/internal/admin/asr-limits/{provider}` to remove provider-specific override.
- `GET /v1/internal/admin/metrics` to query DB-backed operational metrics.

### Mini App Integration (Bale + Telegram)

The project includes a React-based mini app that runs inside both Bale and
Telegram (platform is auto-detected from the WebApp SDK; auth exchanges
Bale or Telegram `initData` accordingly). It provides history, transcript
detail with live status/AI polling and copy/download, direct audio upload
(multipart to S3 — used for files too large for the Telegram Bot API),
balance/usage, plans, Zarinpal (and, on Bale only, Bale Wallet) purchase,
transactions, and receipts.

Telegram MiniApp setup: create the bot with @BotFather, set
`TELEGRAM_BOT_TOKEN`, run with `--profile telegram`, and attach the MiniApp
URL (`/app` command or BotFather WebApp config) pointing at your public
`https://<host>/miniapp`.

**Deploy on VPS**: See [docs/deployment.md](docs/deployment.md) - Complete guide for production deployment

**Local Development**: See [QUICK_START.md](QUICK_START.md) - Local testing and development

**Requirements**: See [docs/bale-miniapp-requirements.md](docs/bale-miniapp-requirements.md) - Bale integration checklist

### Monitoring (Prometheus)

`GET /metrics` exposes Prometheus text metrics: HTTP rate/latency by route,
process CPU/memory/uptime, queue-lag gauges (from the operational metrics
store), and transcription job counts by status. Set `PROMETHEUS_TOKEN` to
require an `X-Prometheus-Token` header on scrapes.

Local stack: `docker compose --profile monitoring up` starts Prometheus
(:9090, `monitoring/prometheus.yml`) and Grafana (:3001, dashboard
`monitoring/grafana-dashboard.json`).

### Payments without a merchant account (Zarinpal sandbox)

Set `ZARINPAL_SANDBOX=true` and any random UUID as `ZARINPAL_MERCHANT_ID`:
Zarinpal's official sandbox accepts it without KYC, so the full
request → StartPay → verify flow works end-to-end (covered live by
`tests/integration/payment/test_zarinpal_adapter_live.py`).

### ASR Documentation

- See `docs/asr-rate-limiting-v1.md` for rate-limit architecture and tuning.
- See `docs/asr-quality-pipeline-v1.md` for the long-audio quality pipeline, provider fallback, context budgets, operations, and OpenWhispr mechanism audit.

### Notes About Mirrors

Mirror integration is controlled by `USE_MIRROR`:

- If `USE_MIRROR=true`, Docker build uses:
  - Debian/apt mirror from `RUNFLARE_DEBIAN_MIRROR`
  - pip/uv mirror from `RUNFLARE_PYPI_MIRROR`
- If `USE_MIRROR=false`, default upstream mirrors are used.
- For Docker registry mirrors, configure your host daemon mirror with `RUNFLARE_DOCKER_MIRROR`.

### Tests

```bash
uv run pytest -q
```

For comprehensive testing documentation, see [docs/testing.md](docs/testing.md).

#### Running Tests Locally

```bash
# Run all tests
pytest

# Run specific test category
pytest -m unit          # Unit tests only
pytest -m integration   # Integration tests only
pytest -m e2e          # End-to-end tests only
pytest -m security     # Security tests only

# Run with coverage
pytest --cov=src/sootak --cov-report=html

# Run in parallel
pytest -n auto
```

#### Test Coverage

The project enforces minimum coverage thresholds:
- Auth module: 80%
- Billing module: 80%
- API endpoints: 70%
- Overall: 60%

### CI/CD

The project uses GitHub Actions for continuous integration and deployment.

#### GitHub Actions Workflows

**Continuous Integration** (`.github/workflows/ci.yml`):
- Runs on all pull requests and pushes to main/dev branches
- Secret scanning (gitleaks, full history)
- Linting (ruff)
- Type checking (mypy)
- Unit, integration (Docker-backed Postgres/MinIO/RabbitMQ/Redis via testcontainers), and e2e tests against a fake Bot-API server for both Bale and Telegram
- Test coverage reporting
- Frontend build and linting

Live-network tests (real AI provider, real Zarinpal sandbox) are opt-in and
never run by default: `SOOTAK_LIVE_AI_TESTS=1 uv run pytest -m live`.

Full-stack smoke (Compose stack + fake ASR + real worker pipeline):

```bash
./scripts/smoke.sh
python3 scripts/smoke_live_bots.py   # with real bot tokens set; see docs/live-smoke-checklist.md
```

Frontend tests: `npm test` in `src/sootak/modules/miniapp/frontend` (Vitest).

**Docker Build and Publish** (`.github/workflows/docker-publish.yml`):
- Builds Docker image on release tags
- Publishes to Docker registry
- Includes frontend assets in image

#### Deployment

For deployment instructions, see [docs/deployment.md](docs/deployment.md).

**Quick Deploy:**

```bash
# Deploy backend
./scripts/deploy_backend.sh

# Deploy frontend
./scripts/deploy_frontend.sh
```

#### Deployment Checklist

Before deploying to production:

1. **Pre-Deployment**
   - [ ] All tests pass locally
   - [ ] Code review completed
   - [ ] Coverage thresholds met
   - [ ] No security warnings
   - [ ] Database migrations tested

2. **Deployment**
   - [ ] Run deployment script
   - [ ] Verify health checks pass
   - [ ] Check application logs
   - [ ] Verify API endpoints respond

3. **Post-Deployment**
   - [ ] Monitor error rates
   - [ ] Check database performance
   - [ ] Verify user-facing features
   - [ ] Monitor resource usage

#### Rollback

If deployment fails:

```bash
# Rollback to previous version
./scripts/deploy_backend.sh --rollback

# Or manually
docker pull <previous-image>
docker-compose up -d
```
