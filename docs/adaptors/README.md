# Adapter Docs

This section documents the shared bot-adapter runtime and UX contract after Phase 3, updated with the Matsurify-inspired page navigation model.

Scope:
- Bale and Telegram adapter implementations on a shared core (`modules/clients/base`); Rubika/Eita are contract-only today.
- Shared UX and interaction contract for Telegram-clone adapters (Bale, Telegram, Rubika, Eita).
- Async-first runtime and scaling design.
- Cancellation consistency requirements across API, DB, queue, and workers.
- Mini app responsibility boundaries (implemented; see `docs/adaptors/miniapp-boundary-v1.md`).

Decision lock from product direction:
- Ingress mode for now: long polling.
- Language: Persian-first UX copy.
- Internal/backend contracts, code identifiers, queue names, logs, and metrics stay English.
- Canonical UI term: "درخواست رونویسی" (never show "job" in user-facing copy).
- Progress UX: one editable status card plus one or more transcript stream messages.
- Action set while running: refresh + cancel only (no pause/resume).
- Result UX: paged inline nav card with category entry points, not flat concrete actions.
- Billing is separate from result delivery.
- History is an inventory-first list with per-item entry points.
- Safir is out of scope for Phase 3 adapter runtime.

Terminology note:
- In this section, "adapter" means bot-platform connector (Bale/Telegram/Rubika/Eita).
- Web client is not part of this adapter runtime surface and can keep its own API/UI concerns.

Current runtime notes:
- The status card and transcript stream are separate channels.
- Adapters should prefer backend partial-delta revisions over snapshot polling when they need deterministic incremental transcript delivery.
- The Bale implementation now preserves all streamed text across message-length limits by opening continuation messages instead of trimming the text body.
- Update coalescing is distributed and Redis-backed; it is not an in-process only throttle anymore.
- Post-completion navigation uses one canonical editable nav card per chat for result browsing, with back/home on every subpage.
- Completed status card no longer shows flat action buttons; instead it shows category entry points.

Documents:
- `docs/adaptors/adapter-ux-contract-v1.md`
- `docs/adaptors/interaction-flow-v1.md`
- `docs/adaptors/cancellation-consistency-v1.md`
- `docs/adaptors/miniapp-boundary-v1.md`
- `docs/adaptors/production-scaling-v1.md`
- `docs/adaptors/bale-phase-3-implementation-plan-v1.md`
