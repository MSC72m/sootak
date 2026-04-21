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
- `q.adapter.<platform>.orchestrate` (for example: `q.adapter.bale.orchestrate`)
- `q.adapter.<platform>.delivery` (for example: `q.adapter.bale.delivery`)
- optional `q.adapter.<platform>.ingress` if you choose to queue normalized updates
- existing transcription queues (`q.transcription.prepare`, `q.transcription.chunk`)

Do not create queue-per-micro-step.

Latency note:
- Keep queue hops minimal in MVP to avoid unnecessary latency.
- Recommended minimal path:
  - ingress process -> `q.adapter.<platform>.orchestrate`
  - orchestrator calls backend + emits delivery intents to `q.adapter.<platform>.delivery` only when needed
- Avoid extra queues for simple command routing.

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

Per-platform scaling model:
- Each platform gets its own worker pools and queue names.
- You can scale Bale and Telegram independently (for example Bale workers 10 -> 30).
- Effective throughput increases near-linearly until external bottlenecks (platform limits, DB, network, ASR budget) dominate.
- Always tune with metrics; do not assume exact 3x under every load profile.

## FAQ from Design Session

### 1) If ASR processing is already in backend workers, what does bot side scale?

Bot runtime is not only CRUD. It handles high-volume I/O orchestration:
- update intake and dedupe,
- media/reference handling,
- upload control-plane orchestration,
- transcription lifecycle polling,
- edit-based live status delivery,
- callback handling (`لغو درخواست`, refresh),
- outbound retry and rate-limit control.

These are queue-friendly, retryable, horizontally scalable workloads.

### 2) Why queue bot work at all?

Because long polling ingress should stay thin. Queue-backed workers provide:
- spike buffering,
- bounded retry/backoff and DLQ,
- horizontal scaling by adding workers,
- stable ingress latency during traffic peaks.

### 3) Are three adapter queues too much and high-latency?

They can be if used blindly. For MVP, keep minimal queue path:
- ingress -> orchestrate queue,
- orchestrator -> delivery queue only when rendering/sending is needed.

Optional ingress queue is not mandatory in early rollout.

### 4) Can we scale by only increasing worker count?

Yes, this design supports horizontal scale by increasing per-platform workers
(for example Bale 10 -> 30 workers). Throughput usually increases close to linearly
until one bottleneck dominates (platform API limits, DB contention, network, ASR budgets).

### 5) Do we support per-adapter independent scaling?

Yes. Each platform has dedicated queues and worker pools
(`q.adapter.bale.*`, `q.adapter.telegram.*`, ...).
This allows scaling Bale and Telegram separately based on load profile.

### 6) Why use "adapter" naming if web client has separate APIs?

Here, adapter means platform connector runtime (Bale/Telegram/Rubika/Eita).
Web client is not part of this adapter worker topology and can evolve with its own API surface.

### 7) Can we run bot via Taskiq directly?

Use Taskiq for orchestration and delivery workers.
Do not run the long polling cursor loop as a queued task.
Keep polling as a dedicated ingress process and offload heavy/retryable work to Taskiq.

### 8) How do mini apps scale, and can we avoid re-implementing each platform UI?

Mini apps scale mostly as web applications:
- CDN/static asset caching,
- stateless backend API scaling,
- queue-backed async workloads for heavy processing.

To avoid duplication, keep one shared frontend and isolate platform differences in a provider layer.
See `docs/adaptors/miniapp-boundary-v1.md` for the shared UI + provider abstraction approach.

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

- process A: adapter ingress (long polling, per platform token)
- process B..N: adapter orchestrator workers (per platform)
- process C..M: adapter delivery workers (per platform)
- process D..K: transcription workers

All stateless processes can be replicated independently except polling singleton per token.

## Future Upgrade Path

When needed, move ingress from long polling to webhook without changing worker contracts:
- keep normalized internal command schema stable,
- only ingress transport changes.

This preserves implementation investment and lowers migration risk.
