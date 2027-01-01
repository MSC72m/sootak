# Sootak Architecture

## 1. Purpose

This document is the repo-level architecture overview for Sootak.

It is meant to answer:

- what the system is,
- what runs where,
- how the major parts interact,
- which boundaries matter,
- where future AI features should fit.

This document should be read alongside:

- `docs/archive/final-spec.md` (historical)
- `docs/api-contracts-v1.md`
- `docs/internal-schemas-v1.md`
- `.agents/agents.md`
- module `MODULE.md` files

---

## 2. Architecture Style

Sootak is a **modular monolith** with a **layered + event-driven hybrid** structure.

That means:

- one main codebase,
- clear module boundaries,
- synchronous HTTP/API entrypoints,
- asynchronous queue-driven processing for long-running work,
- shared infrastructure services rather than separate microservices per concern.

Core design intent:

- keep the system simple enough to evolve,
- keep long-audio processing reliable,
- isolate client-specific behavior from core transcription logic,
- add expensive AI as separate user-triggered jobs rather than bloating the raw path.

---

## 3. Main Runtime Components

Core runtime components today:

- FastAPI app
- Taskiq worker(s)
- Postgres
- RabbitMQ
- Redis
- S3-compatible object storage
- Bale ingress and Bale chat integration
- Bale mini app frontend

High-level responsibilities:

- FastAPI: API contracts, auth endpoints, mini app endpoints, health/admin endpoints
- Worker: background processing for transcription and billing-related async work
- Postgres: source of truth for domain state
- RabbitMQ: async transport for background tasks
- Redis: shared state and coordination support
- S3: raw audio and chunk artifacts
- Bale integration: chatbot and platform-specific delivery/orchestration

---

## 4. Major User/System Flows

## 4.1 Transcription flow

1. Client uploads audio through upload endpoints or Bale-origin ingest path.
2. Upload session is finalized.
3. `POST /v1/transcriptions` creates transcription work from an upload session.
4. Prepare work is queued.
5. Audio is chunked.
6. Chunk transcription jobs run asynchronously.
7. Partial transcript is assembled in contiguous order.
8. Status/partial/result APIs expose progress.
9. Bale chat surfaces progress and partial transcript updates for Bale users.

## 4.2 Bale chatbot flow

1. User sends media or commands in Bale.
2. Bale ingress and worker services map input into backend operations.
3. Backend APIs are used for upload/transcription lifecycle.
4. Status and stream updates are rendered back into Bale messages.
5. Mini app deep links are offered for account flows today and product-management flows later.

## 4.3 Mini app flow

1. Bale WebApp opens mini app.
2. Init/auth data is exchanged for backend JWT.
3. Frontend calls backend mini app endpoints.
4. Current views focus on balance, usage, plans, transactions, and purchase flow.

## 4.4 Billing flow

1. User has plan and/or credits.
2. Usage is recorded for transcription and future AI features.
3. Balance and entitlement data is exposed to mini app and chat surfaces.
4. Payment flows can add credits or activate plans.

---

## 5. Layering Rules

Expected layer direction:

- API / client adapters
- application services
- domain models / rules
- infrastructure adapters and repositories

Rules:

- routers stay thin
- domain logic does not belong in controllers or chat handlers
- client-specific logic stays in client modules
- repositories and ports mediate persistence and external dependencies
- infrastructure should not redefine business rules

---

## 6. Module Boundary Summary

## 6.1 `transcription`

Owns raw transcription lifecycle and transcript state.

## 6.2 `audio_chunking`

Owns deterministic chunk planning/export.

## 6.3 `billing`

Owns credits, plans, usage, payments, and entitlements.

## 6.4 `clients/base`

Owns shared client abstractions.

## 6.5 `clients/bale` and `clients/telegram`

Thin platform bindings over the shared core in `clients/base` (command
service, delivery, backend API client, ingress dispatcher, formatters):
bot construction, platform config, and — for Bale only — wallet payment
flows. The `@botfather` setup for Telegram mirrors the Bale flow in
`docs/testing-miniapp-in-bale.md` (add a Telegram section there).

## 6.6 `auth`

Owns mini app/provider-backed auth exchange and token validation.

## 6.7 `miniapp`

Owns mini app frontend and management-oriented UX.

## 6.8 `intelligence`

Fully implemented: summary/tasks/translation/chapters generation pipelines with entitlement gating and reserve/settle/release billing (see `docs/features/` and `modules/intelligence`). Shared by the MiniApp endpoints and both bot adapters via the common command service.

---

## 7. Platform Layer Summary

## 7.1 `platform/db`

SQLAlchemy base/session infrastructure.

## 7.2 `platform/queue`

Taskiq/RabbitMQ broker, publisher, worker wiring, and queue contracts.

## 7.3 `platform/asr`

ASR provider access and rate-limit control.

## 7.4 `platform/storage`

Object storage access for raw audio and chunk artifacts.

## 7.5 `platform/redis`

Redis primitives (`RedisClient`, raise-on-outage semantics) plus the
ASR Redis store under `platform/asr`.

## 7.6 `platform/metrics`

Operational metric recording.

## 7.7 `app/bootstrap` (composition root)

Composition root: shared provider construction and process-level singleton
accessors wiring modules to platform adapters.

---

## 8. Current Contracts And State Sources

Important contract docs:

- `docs/api-contracts-v1.md`
- `docs/internal-schemas-v1.md`
- `docs/data-model-v1.md`
- `docs/db-schema-v1.md`

Important state/canonical behavior rules:

- upload and transcription are separate concerns
- polling is the current source of truth for transcript retrieval
- raw path supports `raw_partial` and `raw_complete`
- expensive AI outputs are intended to be decoupled jobs

---

## 9. What Is Implemented Versus Planned

## 9.1 Implemented strongly

- upload lifecycle
- transcription lifecycle
- partial/final transcript retrieval
- Bale chat progress/status loop
- mini app auth and billing/account views
- billing/credits/payment scaffolding

## 9.2 Planned but not yet fully materialized

- summary
- tasks
- translation
- chaptering
- ask-this-audio Q&A
- transcript history and result management inside mini app
- preference management for AI behavior

This distinction matters when planning new work.

---

## 10. Where Future AI Features Should Fit

Future AI output generation should not be bolted onto the raw transcription path.

Recommended placement:

- raw transcription remains in `transcription`
- user-triggered post-processing belongs in a dedicated `ai` or carefully-defined `intelligence` module
- billing meters AI usage
- Bale exposes AI actions in chat
- mini app shows AI outputs and user preferences

Design rule:

- keep transcription as the base artifact,
- keep AI features as separate jobs and outputs.

---

## 11. Current Architectural Strengths

- clear product wedge around long-audio processing
- queue-based async flow for expensive work
- explicit API surface for uploads/transcriptions
- decent module separation in core backend areas
- real chatbot and mini app surfaces already exist

---

## 12. Current Architectural Risks

- documentation drift between old plans and current direction (mitigated by `docs/README.md` index + archive)
- provider variance: ASR/LLM gateways can 5xx or rate-limit; mitigated by fallback chain, transport retries, and queue redelivery
- sandbox variance: Zarinpal sandbox intermittently 5xxs during payer confirmation (covered by retry/skip semantics in live tests)
- bot platform divergence: Bale-only wallet payments vs Telegram deeplink checkout must be kept in mind when adding platform features (shared core in `modules/clients/base` minimizes drift)

---

## 13. Evolution Rules

When changing architecture:

1. prefer simpler changes over new layers,
2. keep client-specific behavior out of core domain modules,
3. preserve upload/transcription boundary,
4. preserve raw transcription vs AI post-processing boundary,
5. update docs and tests when contracts change,
6. add new abstractions only after a real second use case exists.

---

## 14. Practical Reading Order For New Contributors

1. `docs/archive/project-onboarding-takeover-v1.md`
2. `AGENT.md`
3. `.agents/agents.md`
4. this file
5. `docs/archive/final-spec.md` (historical)
6. `docs/api-contracts-v1.md`
7. relevant module `MODULE.md`
8. relevant code and tests

---

## 15. Final Summary

Sootak should be understood as:

- a real long-audio transcription system,
- with a real Bale chat interaction loop,
- a partially complete mini app,
- and a planned but not yet fully realized AI product layer.

The architecture should continue evolving by reinforcing boundaries, not by adding more complexity.
