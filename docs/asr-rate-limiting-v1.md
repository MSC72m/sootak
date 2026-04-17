# ASR Rate Limiting v1

This document explains the current ASR limiter design, trade-offs, and tuning guidance.

## 1) Why Rate Limiting Exists

- Protect provider limits (RPM/TPM) to avoid 429 bursts.
- Keep queue workers stable under high fanout.
- Reduce error rate while preserving throughput.

Without limiter control, worker concurrency can overrun upstream provider quotas even when internal async logic is healthy.

## 2) High-Level Architecture

Current enforcement is hybrid:

- **Global (cross-instance) guard** via Redis atomic budget reservation.
- **Local (per-process) fallback** via in-memory token bucket.

Configuration source:

- DB table `asr_provider_limits` is source-of-truth.
- Config cache layers: memory -> Redis -> DB -> typed defaults.

## 3) Request Flow Diagram

```text
Chunk task starts
   |
   v
Estimate token cost (from file size)
   |
   v
Fetch limits (memory cache -> Redis cache -> DB -> defaults)
   |
   v
Try global Redis reservation (atomic Lua)
   |\
   | \__ success -> call ASR now
   |
   \____ denied  -> sleep until next budget window, retry
   |
   \____ Redis unavailable -> local in-process token bucket pacing
```

## 4) Cache and Invalidation Diagram

```text
Admin PUT/DELETE /v1/internal/admin/asr-limits
   |
   v
DB upsert/delete (source-of-truth)
   |
   v
Invalidate local memory cache (provider key)
   |
   v
Invalidate Redis config cache (provider key)
   |
   v
Next worker read reloads from DB and repopulates caches
```

## 5) Estimation Model

Current token estimate for audio calls:

- `estimated_tokens = max(min_tokens_per_request, file_size_mb * estimated_tokens_per_mb)`

Why this is used:

- Audio endpoints often do not expose an exact pre-request token number.
- A conservative estimate plus safety factor is practical and commonly used.

Key knobs:

- `ASR_ESTIMATED_TOKENS_PER_MB`
- `ASR_MIN_TOKENS_PER_REQUEST`
- `ASR_RATE_LIMIT_SAFETY_FACTOR`

## 6) Scope Semantics (Important)

- **Global mode enabled** (`ASR_GLOBAL_RATE_LIMIT_ENABLED=true`):
  - budgets are effectively cluster-wide when workers share Redis.
  - recommended for multi-instance production.

- **Global mode disabled** or Redis unavailable:
  - limiter falls back to per-process behavior.
  - still protects locally but may exceed true provider total when horizontally scaled.

## 7) Is This Necessary?

Short answer: yes for production.

- If provider limits are strict and worker concurrency is non-trivial, this is usually required.
- If traffic is low and worker count small, you can temporarily disable global mode and rely on local pacing.

## 8) Performance Impact and Why It Stays Efficient

- Cache hits avoid DB reads on hot path.
- Global reservation is one small Redis Lua call per ASR request.
- Most requests pass immediately when budget is available.
- Wait happens only when capacity is exhausted, which is preferable to repeated 429 failures.

Net effect in normal operation:

- slightly more control-plane overhead,
- materially lower upstream-limit error rate,
- smoother queue throughput.

## 9) Tuning Recommendations

Start conservative and increase gradually:

1. Set DB limits to provider contractual values.
2. Set `ASR_RATE_LIMIT_SAFETY_FACTOR` to `0.85 - 0.95`.
3. Keep `ASR_RATE_LIMIT_REFRESH_SEC` low (e.g., 3-5) for responsive tuning.
4. Observe queue lag, ASR 429 rate, and wait time.
5. Increase worker/task concurrency only when 429 rate remains low.

## 10) Best-Practice Operational Policy

- Treat DB limits as source-of-truth.
- Mutate limits only through internal admin endpoint.
- Keep Redis enabled in multi-instance environments.
- Log and monitor limiter wait time and reservation failures.
- Prefer controlled waiting over retry storms.

## 11) DB-Backed Metrics Collected

Current DB metrics include (minute buckets):

- `asr_limiter_wait_ms`
- `asr_estimated_tokens`
- `asr_global_reserve` with tag `result=ok|denied|fallback_local`
- `asr_local_wait_s`
- `worker_prepare_duration_ms` with `result=ok|error`
- `worker_prepare_chunk_count`
- `worker_chunk_duration_ms` with `result=ok|error`
- `worker_chunk_transcript_chars`

These are queryable via `GET /v1/internal/admin/metrics`.

Write-path behavior:

- Metrics are buffered in-memory queue.
- A background async flusher writes aggregated batches to DB every `METRICS_FLUSH_INTERVAL_SEC`.
- Flush interval is configurable (recommended 5-10 seconds).
- If queue is full, samples are dropped with warning logs to protect hot paths.
