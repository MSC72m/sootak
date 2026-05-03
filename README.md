## Sootak Voice Processing

FastAPI + Taskiq + RabbitMQ baseline for async voice transcription jobs.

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
- `bale-ingress`: Bale bot ingress service for handling updates.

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
- `CHUNK_SEARCH_RADIUS_SEC`, `CHUNK_SILENCE_NOISE_DB`, `CHUNK_SILENCE_MIN_DURATION_SEC`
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

Run Bale ingress locally:

```bash
uv run python -m sootak.modules.clients.bale.ingress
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
- `GET /miniapp` for simplified management mini-app demo (`history|billing|result` views).
- `GET /health` for health check.
- `PUT /v1/internal/admin/asr-limits` to upsert ASR provider limits.
- `GET /v1/internal/admin/asr-limits/{provider}` to inspect effective limits.
- `DELETE /v1/internal/admin/asr-limits/{provider}` to remove provider-specific override.
- `GET /v1/internal/admin/metrics` to query DB-backed operational metrics.

### Bale Mini App Integration

The project includes a React-based mini app for Bale messenger. For detailed requirements and setup instructions, see [docs/bale-miniapp-requirements.md](docs/bale-miniapp-requirements.md).

**Quick Setup:**
1. Configure your bot via [@botfather](https://t.me/botfather)
2. Set `BALE_MINIAPP_URL` environment variable
3. Ensure CSP headers allow Bale domains (automatically configured)
4. Test locally with `docker-compose up`

**Test in Bale with one command:**
```bash
./scripts/test_in_bale.sh
```

This script will:
- Start Docker Compose services
- Verify backend and miniapp are running
- Start ngrok tunnel
- Display the URL to configure in @botfather

**Manual testing**: See [Testing Miniapp in Bale](docs/testing-miniapp-in-bale.md) for complete guide.

### ASR Limiting Docs

- See `docs/asr-rate-limiting-v1.md` for architecture, diagrams, and tuning guidance.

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
- Linting (ruff)
- Type checking (mypy)
- Unit tests
- Integration tests
- Test coverage reporting
- Frontend build and linting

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
