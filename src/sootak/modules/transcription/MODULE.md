# Module: Transcription

## Responsibility

Owns the raw transcription lifecycle:

- upload session attachment,
- transcription creation,
- job state transitions,
- partial transcript progression,
- final raw transcript completion,
- cancellation,
- chunk-oriented worker orchestration.

## Non-responsibilities

- expensive post-processing AI outputs such as summary/tasks/translation,
- billing policy decisions,
- Bale-specific chat formatting or deep links,
- mini app presentation logic.

## Public Interfaces

- HTTP routes under `/v1/transcriptions`
- upload-to-transcription handoff from `/v1/uploads`
- `TranscriptionService`
- `TranscriptionRepository` and worker repository contracts
- queue publisher contracts for prepare/chunk/Bale adapter messages

## Domain Concepts

- `Transcription`
- `UploadSession`
- `TranscriptionStatus`
- partial revision and contiguous assembly watermark
- chunk totals, completion, and failure counts

## Invariants

- transcription creation stays decoupled from direct file upload transport
- `assembled_until_chunk` is monotonic
- `raw_complete` is emitted only when completion policy is satisfied
- partial outputs are based on contiguous completed chunk ranges only
- cancel must prevent later non-terminal work from continuing logical progress
- idempotent create and worker handling must tolerate retries

## Side Effects

- creates and updates transcription rows
- appends transcription events
- binds upload sessions to transcription ids
- publishes prepare/chunk/orchestration messages
- updates cache-backed status/partial reads when enabled

## Failure Modes

- upload session missing or not uploaded
- duplicate create request
- stale/orphaned chunk work
- chunk failure causing incomplete or failed transcription
- final result requested before completion
- cancellation race with ongoing worker execution

## Dependencies

- `audio_chunking`
- storage layer
- queue publisher
- cache
- Bale adapter orchestration path for Bale-origin transcriptions

## Testing Strategy

- unit tests for state/progress rules and idempotent create behavior
- integration tests for upload -> create -> partial -> final lifecycle
- worker tests for stale chunk recovery and cancellation handling
- contract tests for partial and partial-delta response semantics

## Operational Notes

- this module is latency-sensitive and should stay async-first
- avoid repeated serialization and validation in hot polling paths
- keep raw path cheap and deterministic; heavy AI belongs elsewhere

## Common Pitfalls

- leaking platform-specific behavior into domain/application logic
- adding expensive AI rewriting to raw transcription path
- breaking upload/transcription boundary by coupling the APIs
- emitting partial text for non-contiguous chunk completion
