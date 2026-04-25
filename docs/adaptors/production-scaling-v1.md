# Production Scaling v1 (Telegram-Clone Bot Adapters)

## Purpose

Define the practical scaling architecture for the current adapter runtime.

Current lock:
- ingress mode remains long polling
- architecture remains async-first
- adapter state must be safe across multiple workers and multiple machines

## Runtime Topology

1. Adapter ingress service
- receives platform updates
- validates and deduplicates inbound events
- acknowledges callbacks quickly
- publishes normalized orchestration work

2. Adapter orchestrate workers
- poll backend status
- map backend state into adapter-facing UI state
- emit delivery work only when needed

3. Adapter delivery workers
- send/edit messages
- own platform-specific retry and rate-limit handling
- maintain canonical message ids through the shared state store

4. Core transcription workers
- upload ingest workers
- prepare workers
- chunk workers
- aggregate/state workers implicit in repository transitions

## Queue Usage Pattern

Recommended workload-oriented queues:
- `q.adapter.<platform>.orchestrate`
- `q.adapter.<platform>.delivery`
- `q.transcription.prepare`
- `q.transcription.chunk`

Guideline:
- do not create a queue per tiny UI action
- keep queue hops minimal

## Current Adapter State Model

The current system does not rely on in-process memory for authority.

Shared adapter state must include:
- canonical status message id
- stream message id
- stream segment count
- stream segment message ids
- stream segment current text / char count
- active transcription id per chat
- recent-last transcription pointer per chat
- last streamed revision
- last streamed full-text hash
- delivery idempotency keys

This state is backed by Redis in the current Bale runtime.

## Distributed Flush Coalescing

The old in-process-only throttle is not sufficient for multi-worker scale.

Current contract:
- a worker must claim a per-transcription flush window in shared state
- if another worker already owns the current flush window, later delivery intents should exit early
- after the flush window delay, the owner fetches the latest backend state and emits one canonical update

Result:
- duplicate edits are reduced across workers and machines
- bursty chunk completions collapse into bounded UI work

## Partial Streaming at Scale

Adapters should not rebuild full transcript messages from snapshots on every update.

Current preferred model:
- backend persists partial revisions
- adapters poll `partial-delta`
- adapters append only `delta_text`
- adapters open continuation messages when the current segment is full

Why this scales better:
- less text churn per edit
- lower risk of head/tail loss at message limits
- less redundant edit traffic
- deterministic replay after worker restarts

Important limitation:
- stored revisions are per contiguous assembly advance, not guaranteed one raw ASR chunk per revision
- if exact one-chunk-at-a-time visual stepping is required, the aggregate has to emit one stored revision per chunk advance

## Concurrency Policy

- use shared async HTTP clients
- keep ingress thin
- bound outbound edits per platform and per chat
- allow chunk workers to remain parallel
- do not serialize ASR execution per transcription just to improve UX

Current design direction:
- preserve throughput in chunk processing
- smooth user-visible delivery on the adapter side

## Prepare-Phase Performance

Prepare time can dominate early latency for large media.

Current implementation notes:
- chunk export is parallelized with a bounded thread pool
- prepare-stage metrics are emitted separately for:
  - raw media download
  - chunking total
  - chunk upload
  - artifact upload
  - chunk row creation
  - total prepare duration

This is the correct place to optimize prepare latency without compromising chunk concurrency.

## Reliability and Recovery

Required behaviors:
- worker guard clauses must stop work on canceled transcriptions
- orphan chunk recovery must be conservative
- terminal transcriptions must not be mutated by recovery
- remaining non-terminal chunks should be finalized on cancel

Current recovery behavior:
- uses `processing_started_at` plus internal idempotency claim age
- skips `completed|failed|canceled`
- invalidates status/partial cache when recovery changes state
- emits dedicated logs/metrics

## Operational Metrics

Important metrics currently expected in this area:
- `queue_lag`
- `time_to_first_text`
- `partial_fetch_latency`
- `cancel_latency`
- `delivery_error_rate`
- orphan recovery count
- prepare-stage timing metrics

Important logging dimensions:
- `trace_id`
- `chat_id`
- `transcription_id`
- `message_id`
- `chunk_id`
- `chunk_index`

## Deployment Shape

- one ingress process per platform token
- many orchestrate workers per platform
- many delivery workers per platform
- many transcription workers

All stateless processes can be replicated independently except the polling singleton per token.

## Future Upgrade Path

The current contracts are designed so webhook ingress can replace long polling later without changing:
- adapter orchestration contracts
- delivery semantics
- backend partial-delta semantics
- shared state store keys
