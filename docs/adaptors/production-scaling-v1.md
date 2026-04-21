# Production Scaling v1 (Telegram-Clone Bot Adapters)

## Purpose

Define practical scaling architecture for adapter runtime in MVP direction.

Current lock:
- ingress mode for now is long polling.
- architecture must remain async-first and production-ready.

## Key Question: Can We Use RabbitMQ/Taskiq for Bot Scaling?

Short answer: yes, and this is the recommended design.

Guideline:
- Do not run long polling loop itself as a Taskiq task.
- Run long polling as dedicated adapter ingress process.
- Offload heavy and retryable work to Taskiq workers via RabbitMQ.

Why:
- polling loop needs stable, continuous update cursor control,
- queue workers are ideal for fanout, retries, backpressure, and horizontal scaling,
- this cleanly separates ingress from processing.

## Recommended Runtime Topology

1. Adapter Ingress Service (long polling)
- receives platform updates,
- performs lightweight validation + dedupe,
- publishes normalized commands/events to queue,
- sends immediate UX ack when needed.

2. Adapter Orchestrator Workers (Taskiq)
- execute upload->transcription orchestration,
- poll backend transcription status,
- prepare rendered UI card updates,
- schedule edit intents with throttle policy.

3. Delivery Workers (Taskiq)
- send/edit platform messages,
- apply retry/backoff/rate-limits,
- enforce idempotent outbound behavior.

4. Core Transcription Workers (already existing)
- prepare worker,
- chunk worker,
- optional aggregate worker later.

## Queue Usage Pattern

Use workload-oriented queues:
- `q.adapter.ingress` (optional internal normalization)
- `q.adapter.orchestrate`
- `q.adapter.delivery`
- existing transcription queues (`q.transcription.prepare`, `q.transcription.chunk`)

Do not create queue-per-micro-step.

## Async and Concurrency Policy

- Use async-native adapter library (recommended: aiogram v3 style runtime for compatible adapters).
- Use shared async HTTP clients and SDK clients as singletons.
- Bound outbound edit/send concurrency by platform and by chat.
- Use semaphores/fanout limits for I/O-heavy adapter tasks.
- Never perform long media download/upload directly in update handler.

## Long Polling Scaling Notes

- A single bot token typically expects one active long-polling consumer for ordered updates.
- Horizontal scale is achieved mainly by queue-backed workers, not many polling consumers.
- Keep ingress thin; scale worker fleets aggressively.

## State and Idempotency Requirements

Inbound idempotency keys:
- platform update id,
- callback query id,
- adapter action correlation id.

Outbound idempotency keys:
- transcription_id + ui_revision,
- message_edit intent key.

State store:
- persistent DB/Redis-backed state only,
- no in-memory-only authority.

## Backpressure and Reliability

- apply queue-level retry policies with bounded backoff,
- send poison messages to DLQ,
- implement per-platform delivery throttles,
- protect provider APIs with limiter budgets.

## Observability for Scaling

Required metrics:
- ingress update lag,
- queue depth by adapter queue,
- delivery success/failure/edit-rate-limit counts,
- time from user update to first status card,
- cancel propagation latency,
- duplicate update suppression count.

Required logging dimensions:
- `trace_id`, `adapter`, `platform`, `user_id`, `chat_id`, `transcription_id`, `message_id`.

## Deployment Shape (MVP)

- process A: adapter ingress (long polling)
- process B..N: adapter orchestrator workers
- process C..M: adapter delivery workers
- process D..K: transcription workers

All stateless processes can be replicated independently except polling singleton per token.

## Future Upgrade Path

When needed, move ingress from long polling to webhook without changing worker contracts:
- keep normalized internal command schema stable,
- only ingress transport changes.

This preserves implementation investment and lowers migration risk.
