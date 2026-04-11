## Sootak Voice Processing

FastAPI ingest API + Celery worker pipeline for voice messages.

### Architecture

- API ingests file upload.
- API uploads raw audio to S3-compatible storage.
- API enqueues an event-driven Celery chain.
- Workers download from S3, normalize with ffmpeg, transcribe with Whisper, then store result JSON back to S3.

### Services

- `rabbitmq`: Celery broker.
- `minio`: local S3-compatible object storage.
- `app`: FastAPI service.
- `worker`: Celery worker for transcription queue.

### Environment Variables

- `CELERY_BROKER_URL` (default `amqp://admin:admin@rabbitmq:5672//`)
- `CELERY_RESULT_BACKEND` (default `rpc://`)
- `CELERY_TASK_QUEUE_TRANSCRIPTION` (default `transcription`)
- `S3_BUCKET_NAME` (default `voice-messages`)
- `S3_REGION` (default `us-east-1`)
- `S3_ACCESS_KEY_ID` (default `minioadmin`)
- `S3_SECRET_ACCESS_KEY` (default `minioadmin`)
- `S3_ENDPOINT_URL` (default `http://minio:9000`)
- `S3_ADDRESSING_STYLE` (default `path`)
- `WHISPER_MODEL_NAME` (default `base`)
- `RUNFLARE_APT_MIRROR` (optional build arg for apt mirror override)
- `RABBITMQ_IMAGE`, `MINIO_IMAGE`, `MINIO_MC_IMAGE` (optional image mirror overrides)

### Run

```bash
docker compose up --build
```

### API

- `POST /v1/messages/ingest` with multipart `file` to upload + enqueue.
- `GET /v1/tasks/{task_id}` to check Celery task state and result.
- `GET /health` for health check.

### Notes About Mirrors

I could not reach `runflare.com` from this environment due to TLS/network errors, so mirror integration is implemented as configurable overrides:

- Docker image mirror: set `RABBITMQ_IMAGE`, `MINIO_IMAGE`, `MINIO_MC_IMAGE`.
- Apt mirror: set `RUNFLARE_APT_MIRROR` at build time.
