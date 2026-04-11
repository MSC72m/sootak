# Sootak S3 Integration v1

This document defines object storage structure and lifecycle for MVP.

## 1) Bucket Strategy

- Single bucket in MVP (default: `voice-messages`).
- Prefix-based isolation by artifact type and job.

## 2) Object Key Layout

Key template:

```text
raw/{yyyy}/{mm}/{job_id}/input.{ext}
chunks/{yyyy}/{mm}/{job_id}/{chunk_index_padded}.wav
manifests/{yyyy}/{mm}/{job_id}/manifest.json
analysis/{yyyy}/{mm}/{job_id}/analysis.log
outputs/{yyyy}/{mm}/{job_id}/raw_complete.txt
```

Examples:
- `raw/2026/04/job_01J.../input.ogg`
- `chunks/2026/04/job_01J.../000012.wav`

## 3) Required Metadata

Store object metadata where useful:
- `x-amz-meta-job-id`
- `x-amz-meta-user-id`
- `x-amz-meta-artifact-type` (`raw|chunk|manifest|analysis|output`)
- `x-amz-meta-created-at`

## 4) Access Policy

- Backend-only read/write with service credentials.
- Do not expose public bucket or direct client upload URLs in MVP.
- Optional pre-signed URLs can be added later for web optimization.

## 5) Integrity and Upload Rules

- Verify upload completion before enqueueing `job.prepare`.
- Capture size and MIME type in DB.
- For chunks, ensure deterministic naming by `chunk_index`.

## 6) Retention/Lifecycle Defaults

- Raw audio: 7 days.
- Chunks: 3 days after completion.
- Manifest/analysis logs: 30 days.
- Final outputs: 30 days (policy-configurable).

Lifecycle execution:
- Scheduled cleanup worker based on DB state + age.
- Never delete artifacts for non-terminal jobs.

## 7) Failure Handling

- If raw upload exists but DB create fails, mark object for orphan cleanup.
- If chunk export partially fails, keep completed chunks and retry failed indices.
- If final output upload fails, keep DB transcript text and retry output upload asynchronously.

## 8) Local Dev and Prod Compatibility

- MVP uses MinIO with S3-compatible API.
- Ensure code uses provider-agnostic S3 client settings:
  - endpoint URL configurable
  - path-style toggle configurable
  - region configurable

## 9) Operational Metrics

- upload success/failure rate by artifact type
- object write/read latency
- orphan object count
- lifecycle cleanup deletion count
