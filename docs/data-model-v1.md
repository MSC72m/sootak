# Sootak Data Model v1

This is the simplified, complete logical model for implementation.
It includes core transcription, AI runs, users, and billing scaffolding.

## 1) Core Entities

- `User`
  - internal account identity.
- `ClientAccount`
  - maps external channel user identity (bale/web/telegram/rubika) to internal user.
- `Transcription`
  - async transcription request and aggregate state.
- `TranscriptionChunk`
  - chunk unit for transcription workers.
- `Output`
  - text outputs (`raw_partial`, `raw_complete`, later AI outputs).
- `AiRun`
  - user-triggered AI processing run (`summary`, `tasks`, `translation`).
- `IdempotencyRecord`
  - dedupe for API requests and internal messages.
- `UsageCounter`
  - metering for billing and policy checks.

Billing scaffolding entities:
- `Plan`
- `Subscription`
- `WalletLedgerEntry`
- `PaymentIntent`
- `PaymentTransaction`

Chunking integration entity:
- `AudioChunkManifest`

## 2) Relationships

- `User` 1..N `ClientAccount`
- `User` 1..N `Transcription`
- `Transcription` 1..N `TranscriptionChunk`
- `Transcription` 1..N `Output`
- `Transcription` 1..N `AiRun`
- `Transcription` 1..1 `AudioChunkManifest`
- `User` 1..N `Subscription`
- `User` 1..N `WalletLedgerEntry`
- `User` 1..N `PaymentIntent`
- `PaymentIntent` 1..N `PaymentTransaction`

## 3) State Models

## 3.1 Transcription Status

- `queued`
- `processing`
- `partial_available`
- `completed`
- `failed`
- `canceled`

## 3.2 Chunk Status

- `pending`
- `processing`
- `done`
- `failed`
- `canceled`

## 3.3 AI Run Status

- `queued`
- `processing`
- `completed`
- `failed`
- `canceled`

## 4) Output Types

MVP default:
- `raw_partial`
- `raw_complete`

User-triggered:
- `summary`
- `tasks`
- `translation`

## 5) Aggregate Fields on `Transcription`

For fast polling reads:
- `chunk_total`
- `chunk_done`
- `chunk_failed`
- `assembled_until_chunk`
- `partial_revision`
- `partial_text`
- `raw_complete_text`

## 6) API Naming Projection

- API `transcription_id` maps to internal transcription primary key.
- API `ai_run_id` maps to `AiRun` primary key.

No duplicate resources are required for naming differences.

## 7) Billing and Entitlement Model (Scaffold)

- `Plan` defines limits and feature flags.
- `Subscription` attaches active plan to user.
- `UsageCounter` feeds entitlement checks.
- `WalletLedgerEntry` is append-only.
- `PaymentIntent` and `PaymentTransaction` are ready for later Zarinpal activation.

## 8) Retention Policy (Defaults)

- raw audio: 7 days
- chunk files: 3 days after completion
- transcripts and outputs: 30 days
- usage and job events: 90 days
- idempotency records: 7 days

## 9) Concurrency Notes

- Aggregation watermark updates must be monotonic.
- Chunk completion updates must be transactional.
- Idempotency keys must be unique within scope.
