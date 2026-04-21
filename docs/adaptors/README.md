# Adapter Docs (Phase 3 Lock)

This section locks the shared bot adapter product/engineering design before implementation.

Scope:
- Bale-first adapter implementation.
- Shared UX and interaction contract for Telegram-clone adapters (Bale, Telegram, Rubika, Eita).
- Async-first runtime and scaling design.
- Cancellation consistency requirements across API, DB, queue, and workers.
- Mini app responsibility boundaries (docs now, implementation later).

Decision lock from product direction:
- Ingress mode for now: long polling.
- Language: Persian-first UX copy.
- Internal/backend contracts, code identifiers, queue names, logs, and metrics stay English.
- Canonical UI term: "درخواست رونویسی" (never show "job" in user-facing copy).
- Progress UX: single editable status card with 2-3 second throttled updates.
- Action set while running: refresh + cancel only (no pause/resume).
- Safir is out of scope for Phase 3 adapter runtime.

Terminology note:
- In this section, "adapter" means bot-platform connector (Bale/Telegram/Rubika/Eita).
- Web client is not part of this adapter runtime surface and can keep its own API/UI concerns.

Documents:
- `docs/adaptors/adapter-ux-contract-v1.md`
- `docs/adaptors/interaction-flow-v1.md`
- `docs/adaptors/cancellation-consistency-v1.md`
- `docs/adaptors/miniapp-boundary-v1.md`
- `docs/adaptors/production-scaling-v1.md`
- `docs/adaptors/bale-phase-3-implementation-plan-v1.md`
