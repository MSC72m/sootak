# Bale Phase 3 Implementation Plan v1

## Phase Goal

Deliver Bale-first adapter with shared contract-compatible UX and production-ready runtime behavior.

## Locked Decisions

- Bale adapter path is Telegram-compatible bot API style (Safir out of scope).
- Ingress mode is long polling for now.
- UX is Persian-first.
- Backend and internal engineering surfaces remain English.
- Canonical UI entity is `درخواست رونویسی`.
- Live updates use editable status cards with 2-3 second throttle.
- Running-state action supports cancel (no pause/resume).

## Scope

In scope:
- Bale adapter ingress and transport integration.
- Shared adapter core abstractions for future adapters.
- Upload-to-transcription orchestration reuse of canonical APIs.
- Polling/status partial/result rendering in bot UX.
- Cancellation support end-to-end.

Out of scope:
- Safir integration.
- mini app implementation (docs boundary only in this phase).
- workspace/team features.

## Architecture Plan

1. Shared adapter base module
- normalized update model,
- command dispatcher,
- formatter strategy,
- delivery port with retries and dedupe,
- state projection helpers.

2. Bale adapter module
- Bale-specific ingress/delivery client,
- Bale formatter constraints,
- callback parsing and action mapping.

3. Orchestration integration
- call existing `/v1/uploads/*` and `/v1/transcriptions` flows,
- use existing status/partial/result polling endpoints.

## Cancellation Work Package (mandatory)

- implement cancel API endpoint,
- add service use-case and repository transition guardrails,
- add worker canceled-state checks,
- emit `job.canceled.v1` event,
- align schema/model with `canceled_at`.

Reference:
- `docs/adaptors/cancellation-consistency-v1.md`

## UX Work Package (Updated: Matsurify-Inspired Page Navigation)

- implement command and button set from shared UX contract,
- implement single editable status card policy,
- implement 2-3 second edit throttle + force terminal edit,
- implement error action mapping and recovery copy,
- Nav card: post-completion category entry points instead of flat concrete actions,
- Nav card: paged inline subpages (text, AI, export, details) with back/home,
- History: list page with per-item entry points, not command dump,
- Billing: separate from result delivery,
- Reply keyboard: top-level sections only.

Reference:
- `docs/adaptors/adapter-ux-contract-v1.md`
- `docs/adaptors/interaction-flow-v1.md`

## Scaling Work Package

- bot ingress process (long polling),
- per-platform Taskiq worker queues for orchestration and delivery,
- bounded async concurrency and rate limits,
- metrics and logs for operational scale.

Reference:
- `docs/adaptors/production-scaling-v1.md`

## Test Plan

Unit:
- adapter command/action routing,
- formatter truncation and button layout,
- throttle and dedupe logic.

Integration:
- media intake -> upload -> transcription -> final card,
- partial update edit sequence,
- cancellation race scenarios.

Contract:
- API cancel response behavior,
- queue payload version compatibility,
- shared adapter contract compliance.

## Definition of Done (Phase 3)

- Bale adapter flow operational end-to-end on canonical backend APIs.
- Shared adapter contract exists and is reused by Bale implementation.
- Persian UX contract is implemented and stable.
- Edit-throttled live updates operate at 2-3 second cadence.
- Cancellation is consistent across API/DB/queue/workers.
- Scaling baseline with queue-backed adapter workers is in place.
