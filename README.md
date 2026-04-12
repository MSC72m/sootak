## Sootak Voice Processing

FastAPI + Taskiq + RabbitMQ baseline for async voice transcription jobs.

### Architecture

- API ingests file upload and persists a transcription job.
- API uploads raw audio to S3-compatible storage (MinIO in local dev).
- API enqueues `transcription.prepare.v1` for async processing.
- Worker consumes queue tasks and updates job state/events.

### Services

- `postgres`: source of truth for jobs/events.
- `rabbitmq`: Taskiq broker.
- `minio`: local S3-compatible object storage.
- `app`: FastAPI service.
- `worker`: Taskiq worker for transcription queues.

### Environment Variables

- `POSTGRES_DSN` (default `postgresql+asyncpg://postgres:postgres@localhost:5432/sootak`)
- `RABBITMQ_URL` (default `amqp://admin:admin@localhost:5672/`)
- `QUEUE_NAME_PREPARE` (default `q.transcription.prepare`)
- `QUEUE_NAME_CHUNK` (default `q.transcription.chunk`)
- `S3_BUCKET_NAME` (default `voice-messages`)
- `S3_REGION` (default `us-east-1`)
- `S3_ACCESS_KEY_ID` (default `minioadmin`)
- `S3_SECRET_ACCESS_KEY` (default `minioadmin`)
- `S3_ENDPOINT_URL` (default `http://minio:9000`)
- `S3_ADDRESSING_STYLE` (default `path`)
- `CHUNK_MIN_SEC`, `CHUNK_TARGET_SEC`, `CHUNK_MAX_SEC`
- `CHUNK_SEARCH_RADIUS_SEC`, `CHUNK_SILENCE_NOISE_DB`, `CHUNK_SILENCE_MIN_DURATION_SEC`
- `USE_MIRROR` (`true|false`, default `false`)
- `RUNFLARE_DEBIAN_MIRROR` (default `http://mirror-linux.runflare.com/debian`)
- `RUNFLARE_PYPI_MIRROR` (default `https://mirror-pypi.runflare.com/simple`)
- `RUNFLARE_DOCKER_MIRROR` (host docker daemon mirror hint)
- `RABBITMQ_IMAGE`, `MINIO_IMAGE`, `MINIO_MC_IMAGE` (optional image mirror overrides)

### Run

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

### API

- `POST /v1/transcriptions` with multipart `file` and `source_channel` to create job.
- `GET /v1/transcriptions/{transcription_id}` for status/progress.
- `GET /v1/transcriptions/{transcription_id}/partial` for progressive transcript revisions.
- `GET /v1/transcriptions/{transcription_id}/result` for final raw transcript.
- `GET /health` for health check.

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
