# Interaction Flow v1 (Shared Bot Adapters)

## Purpose

Define the end-to-end user interaction flow shared by Telegram-like adapters, updated with Matsurify-inspired page navigation.

## Canonical User Flow

1. User enters the bot or sends media
2. Bot validates input and creates `درخواست رونویسی`
3. Bot creates one editable status card
4. Bot may create one transcript placeholder message
5. Backend runs upload -> prepare -> chunk -> assembly pipeline
6. Bot edits the same status card as progress changes
7. Bot replaces the placeholder with the first real transcript delta when available
8. Bot appends later transcript deltas by editing the current stream segment or opening continuation segments if the current one is full
9. Request reaches terminal state: `تکمیل شد | ناموفق | لغو شد`
10. Bot edits the status card to its final form and stops incremental streaming
11. **Completed path**: bot creates/edits a nav card showing category entry points (`📄 متن`, `✨ پردازش`, `📤 خروجی`, `ℹ️ جزئیات`)
12. User taps a category button -> bot edits the same nav card to show that subpage
13. User taps a concrete action (خلاصه, ترجمه, etc.) -> bot sends a separate result message
14. User taps `🔙 برگشت` -> bot edits nav card back to result root
15. User taps `🏠 خانه` -> bot returns to welcome/orientation message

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
- backend state remains the source of truth
- UI state is a projection rendered from backend status plus adapter-side message state

## State Transition Rules

- `idle -> intake_validating`: user sends valid media or starts a new request
- `intake_validating -> uploading`: upload session initiated
- `uploading -> queued`: upload completed and transcription created
- `queued -> processing`: prepare worker accepted
- `processing -> partial_available`: first contiguous partial revision exists
- `processing|partial_available -> completed`: aggregate reaches completion
- `processing|partial_available -> failed`: aggregate reaches terminal failure
- `uploading|queued|processing|partial_available -> canceled`: cancel accepted

Terminal states:
- `completed`
- `failed`
- `canceled`

## Command and Button Behavior Matrix

`/new`
- prompts for a new media submission

`/status`
- returns active request status if it exists
- otherwise falls back to the latest known request with localized labels and latest snippet

`/history`
- returns recent requests as a list page with per-item entry points
- each item opens a detail page with same category buttons as result root

`/cancel`
- accepts cancel against the active request
- adapter must acknowledge quickly
- final UI state must be shown on the same status card

`بروزرسانی وضعیت`
- triggers immediate backend refresh outside the normal flush window

## Status Card Contract

One request owns one canonical editable status message.

The status card is responsible for:
- localized stage/status label
- progress summary
- short latest snippet
- last update time
- action buttons (scoped to current state)

**Completion**: the status card shows only category entry points, not concrete actions.
Concrete actions are scoped to the nav card subpages.

## Nav Card Contract (Post-Completion)

After a transcription completes, a separate canonical editable nav card manages result browsing.

Rules:
- One nav card per chat (not per transcription).
- Edited on each navigation action; never auto-updated.
- Root page shows category entry points.
- Each subpage shows scoped concrete actions + back + home.
- No billing/support buttons on the nav card.

## Transcript Stream Contract

The transcript stream is a second channel.

Current behavior:
- no transcript text is shown until a contiguous partial revision exists
- the first real delta replaces the placeholder text
- later deltas append in order
- if platform-safe message length would be exceeded, the adapter creates a continuation message and keeps appending there

Guarantees:
- transcript order matches contiguous assembled chunk order
- no already-sent transcript text is discarded because of message limits
- continuation messages remain part of the same logical request stream

## Edit and Flush Policy

Status card:
- coalesced into a bounded flush window during running states
- forced on terminal transitions

Transcript stream:
- advances by assembled partial revision, not by arbitrary chunk completion
- one flush window should emit at most one visible stream append sequence
- if several backend events arrive quickly, the adapter should render the newest revision only once for that window

Nav card:
- only user-triggered navigation actions edit it
- no automatic flush

## Idempotency and Replay Safety

Inbound:
- deduplicate repeated platform updates
- deduplicate callback/query actions

Outbound:
- deduplicate status delivery intents
- deduplicate flush-window claims
- bind replacement messages as the new canonical ids if fallback replacement is required

## Platform Limits Handling

The formatter/delivery layer must enforce:
- max message text length
- max button layout
- callback-data limits
- edit-rate constraints

Required behavior when text would overflow:
- keep the current segment intact
- create a new continuation message
- append the remaining text there

Never trim the head or silently drop the tail.

## Anti-Patterns Forbidden

- new message per progress tick
- full transcript re-send on every update
- long-running I/O in update handlers
- in-memory-only state as source of truth
- out-of-band transcript branches for the same request
- raw internal ids or enum values in user-facing history/status text
- attaching every possible action to the completed status card
- mixing billing with result delivery
- history as a command dump instead of a list page
