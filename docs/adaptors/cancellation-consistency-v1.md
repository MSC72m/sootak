# Cancellation Consistency v1

## Purpose

Define cancellation behavior so it is consistent across:
- API,
- application services,
- DB state,
- queue processing,
- worker execution,
- adapter UX projection.

## Product Contract

User action:
- `لغو درخواست` button or `/cancel` command.

Canonical backend endpoint:
- `POST /v1/transcriptions/{transcription_id}/cancel`

Expected response:
- `202` with `status: canceled` when accepted or already canceled.

## State and Transition Rules

Cancelable states:
- `uploading`
- `queued`
- `processing`
- `partial_available`

Non-cancelable terminal states:
- `completed`
- `failed`
- `canceled`

Behavior rules:
- cancel is idempotent,
- canceled is terminal,
- no later worker update may transition canceled request to completed/failed.

## Persistence Rules

On successful cancel transition (atomic):
- set `transcriptions.status = canceled`
- set `progress_percentage = 100`
- set `canceled_at` timestamp
- update `updated_at`
- append `job.canceled.v1` event with reason/source metadata

Data model requirement:
- `transcriptions.canceled_at` must exist (schema + ORM model aligned).

## Worker Coordination Rules

### Prepare worker

Must check canceled state:
- before chunk planning/upload starts,
- before chunk rows are created,
- before chunk messages are published.

If canceled:
- no-op exit,
- mark internal idempotency message completed with no side effects.

### Chunk worker

Must check canceled state:
- before ASR call,
- before writing chunk done/failed updates.

If canceled:
- skip ASR call if possible,
- do not mutate aggregate progress toward completion,
- exit safely and idempotently.

## Repository Guardrails

Guard mutation methods against canceled state:
- `mark_processing`
- `mark_chunk_done`
- `mark_chunk_failed`

If transcription is canceled:
- return early / no-op,
- do not update status away from canceled,
- do not increment completion counters that imply forward processing.

## API Consistency Rules

`GET /v1/transcriptions/{id}`:
- must return `status: canceled` as soon as persisted.

`GET /v1/transcriptions/{id}/partial`:
- may return last persisted partial snapshot with canceled status.

`GET /v1/transcriptions/{id}/result`:
- should return conflict/not-ready for canceled unless product explicitly enables partial-as-result behavior.

## Adapter UX Consistency

Upon cancel action:
1. immediate user ack: "درخواست لغو شد، در حال اعمال..."
2. poll for authoritative backend status
3. edit card to terminal `لغو شد`
4. show next actions (`رونویسی جدید`, `تاریخچه`, `باز کردن داشبورد`)

No optimistic terminal success without backend confirmation.

## Observability

Must log and measure:
- cancel request count,
- cancel acceptance latency,
- cancel propagation latency to workers,
- late-worker-write prevented count,
- canceled-after-partial ratio.

## Test Matrix (Required)

Unit:
- cancel use-case transition table.
- repository no-op guards under canceled state.

Integration:
- cancel during upload/queued/processing/partial.
- race: cancel while chunk workers in-flight.
- ensure final state remains canceled under retries.

Contract:
- cancel endpoint idempotency and response codes.
