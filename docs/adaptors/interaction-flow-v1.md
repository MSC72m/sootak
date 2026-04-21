# Interaction Flow v1 (Shared Bot Adapters)

## Purpose

Define the end-to-end user interaction flow shared by all Telegram-clone adapters.

## Canonical User Flow

1. User enters bot (`/start` or sends audio/voice/file).
2. Bot validates input and creates `درخواست رونویسی`.
3. Bot shows one editable status card.
4. Backend runs upload + transcription pipeline.
5. Bot edits same card every 2-3 seconds as progress/partial changes.
6. Request reaches terminal state (`تکمیل شد` | `ناموفق` | `لغو شد`).
7. Bot shows terminal actions (result/history/new request/mini app).

## Interaction States (UI-Level)

- `idle`
- `intake_validating`
- `uploading`
- `queued`
- `processing`
- `partial_available`
- `completed`
- `failed`
- `canceled`

Mapping note:
- UI state maps to backend transcription/upload states.
- Backend remains source of truth; UI state is a projection.

## State Transition Rules

- `idle -> intake_validating`: user sends valid media or `/new`.
- `intake_validating -> uploading`: upload session initiated.
- `uploading -> queued`: upload completed and transcription created.
- `queued -> processing`: prepare worker accepted.
- `processing -> partial_available`: first contiguous partial exists.
- `processing|partial_available -> completed`: all required chunks done.
- `processing|partial_available -> failed`: failure policy threshold reached.
- `uploading|queued|processing|partial_available -> canceled`: user/API cancellation accepted.

Terminal states:
- `completed`, `failed`, `canceled`.

## Command and Button Behavior Matrix

`/new`:
- Creates a new flow prompt and expects media input.

`/status`:
- Returns current active request card snapshot.

`/history`:
- Returns paginated recent requests with status badges.

`/cancel` or `لغو درخواست`:
- Initiates cancel call to backend.
- Must return immediate user ack and then reflect final canceled state once persisted.

`بروزرسانی وضعیت`:
- Triggers immediate refresh outside throttle window.

`نمایش متن کامل`:
- Available only for completed requests.

`باز کردن در مینی اپ`:
- Deep-link to dashboard/result context.

## Edit-Based Streaming Contract

- One request => one primary editable message.
- Use edit operations for status and partial snippet updates.
- Enforce 2-3 second throttle for non-terminal updates.
- If edit fails repeatedly due to platform constraints:
  - fallback to sending one replacement message,
  - bind new message as canonical status card,
  - avoid repetitive fallback loops.

## Idempotency and Replay Safety

Inbound:
- Deduplicate repeated update deliveries by platform update id.
- Deduplicate callback actions by callback/query id.

Outbound:
- Deduplicate message edit/send intents by request state revision.
- Ensure retries do not duplicate user-visible actions.

## Platform Limits Handling

The shared formatter strategy must enforce:
- max text length,
- max button count/layout,
- per-platform callback data limits,
- update/edit rate limits.

Platform-specific constraints are implemented in adapter formatter/transport only.

## Anti-Patterns Forbidden

- New message per progress tick.
- Long-running I/O inside update handler.
- In-memory-only state as source of truth.
- Cross-module leakage of platform SDK objects into domain logic.
- Unbounded async fanout.
