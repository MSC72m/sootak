# Sootak Project Onboarding And Takeover Guide v1

## 1. Purpose

This document is for a new developer taking over Sootak under an aggressive assumption:

**assume the project was heavily AI-generated, not fully reviewed line by line, and must now be understood, stabilized, and evolved deliberately.**

This is not just an intro doc.
It is a handoff map for:

- what the project is,
- what exists,
- what docs matter,
- what modules own,
- what files are important,
- what patterns are established,
- where the likely risks are,
- how to continue safely.

---

## 2. Project Summary

Sootak is currently a modular-monolith backend and client system for:

- long-audio upload,
- async transcription,
- progressive partial transcript delivery,
- final raw transcript retrieval,
- Bale chatbot integration,
- Bale mini app integration,
- billing/credits/payment scaffolding.

Strategically, the product is moving toward:

- chatbot-first interaction,
- mini app for management and preferences,
- long-audio understanding features,
- AI outputs such as summary/tasks/translation,
- consumer-first voice/audio workflows.

Current reality:

- transcription is real and implemented,
- Bale chat loop is real and implemented,
- mini app exists but is mostly billing/account management,
- AI product layer is planned but not yet fully implemented.

---

## 3. How To Read This Repo Safely

If you are taking over this codebase, do not assume:

- all docs are perfectly current,
- all code paths were manually reviewed,
- all abstractions are necessary,
- passing tests means architecture is sound,
- planned features are already wired.

Instead, use this sequence:

1. read this document,
2. read `AGENT.md`,
3. read `.agents/agents.md`,
4. read product and architecture docs,
5. read the relevant `MODULE.md`,
6. read the actual code for the boundary you are touching,
7. read the tests for that area,
8. only then make changes.

---

## 4. Current Product Direction

The most current product-direction docs added during this session are:

- `docs/ai-product-direction-v1.md`
- `docs/ai-build-roadmap-v1.md`
- `docs/chatbot-miniapp-prd-v1.md`
- `docs/spec-driven-development-crash-course-v1.md`
- `docs/ai-engineering-playbook-v1.md`

High-level product thesis:

- chatbot-first,
- long-audio first,
- individual users first,
- better long-audio UX,
- faster time to value,
- mini app for management,
- web app later.

Important caution:

- this product direction is newer than some older implementation docs,
- not all code is aligned to it yet.

---

## 5. Source Of Truth Hierarchy

When docs or code conflict, use this priority order unless the team explicitly decides otherwise:

1. current user instruction / approved decision,
2. explicit API and schema contracts,
3. `.agents/agents.md`,
4. newest product-direction and roadmap docs,
5. module-local `MODULE.md`,
6. tests that clearly encode intended behavior,
7. older implementation notes,
8. comments in code.

If two high-priority sources conflict, stop and resolve it explicitly.

---

## 6. Repo Map

## 6.1 Root files and directories

Important root entries:

- `AGENT.md`
- `.agents/`
- `docs/`
- `src/`
- `tests/`
- `scripts/`
- `alembic/`
- `docker-compose.yml`
- `docker-compose.dev.yml`
- `docker-compose.deploy.yml`
- `Dockerfile`
- `pyproject.toml`
- `README.md`
- `QUICK_START.md`
- `VPS_DEPLOYMENT.md`
- `UPDATE_SERVER.md`

## 6.2 Root file purpose map

| Path | Purpose |
|---|---|
| `AGENT.md` | short AI contributor entrypoint |
| `.agents/agents.md` | detailed repo engineering rules |
| `README.md` | project overview, run instructions, API summary |
| `pyproject.toml` | dependencies, linting, typing, test config |
| `main.py` | likely root launcher entrypoint |
| `docker-compose.yml` | core local stack |
| `docker-compose.dev.yml` | frontend dev override |
| `docker-compose.deploy.yml` | deployment-oriented compose |
| `Dockerfile` | container build |
| `alembic/` | database migrations |
| `scripts/` | utility/bootstrap/deploy/test scripts |
| `src/` | application source |
| `tests/` | unit/integration/e2e/security tests |

---

## 7. Documentation Map

The repo has many docs. They are not all equal.

## 7.1 Most important docs first

Read these first:

- `README.md`
- `docs/final-spec.md`
- `docs/project-initial-specs.md`
- `docs/api-contracts-v1.md`
- `docs/data-model-v1.md`
- `docs/db-schema-v1.md`
- `docs/internal-schemas-v1.md`
- `docs/audio_chunking_spec.md`
- `docs/testing.md`
- `.agents/agents.md`
- `docs/spec-driven-development-crash-course-v1.md`
- `docs/ai-engineering-playbook-v1.md`

## 7.2 Product direction docs

- `docs/ai-product-direction-v1.md`
- `docs/ai-build-roadmap-v1.md`
- `docs/chatbot-miniapp-prd-v1.md`

Use these when shaping future features.

## 7.3 Operational / infra docs

- `docs/deployment.md`
- `docs/s3-integration-v1.md`
- `docs/asr-rate-limiting-v1.md`
- `VPS_DEPLOYMENT.md`
- `QUICK_START.md`
- `UPDATE_SERVER.md`

## 7.4 Bale / adapter docs

- `docs/bale-miniapp-requirements.md`
- `docs/testing-miniapp-in-bale.md`
- `docs/upload-client-adapter-strategy-v1.md`
- `docs/adaptors/README.md`
- `docs/adaptors/interaction-flow-v1.md`
- `docs/adaptors/adapter-ux-contract-v1.md`
- `docs/adaptors/miniapp-boundary-v1.md`
- `docs/adaptors/cancellation-consistency-v1.md`
- `docs/adaptors/production-scaling-v1.md`
- `docs/adaptors/bale-phase-3-implementation-plan-v1.md`

## 7.5 Implementation-history docs

- `docs/implementation-phases.md`
- `docs/implementation-docs/investigation-notes.md`
- `docs/implementation-docs/partial-results-system-v1.md`
- `docs/implementation-docs/status-report.md`

Treat these as useful context, not always current truth.

---

## 8. Runtime Architecture Overview

Main runtime components:

- FastAPI app
- Taskiq worker(s)
- Postgres
- RabbitMQ
- Redis
- S3-compatible storage
- Bale ingress / Bale chat integration
- Mini app frontend served via backend

Main architectural style:

- modular monolith,
- layered boundaries,
- event-driven async jobs,
- polling-first transcript retrieval.

Current architecture intent is documented in:

- `docs/final-spec.md`
- `.agents/agents.md`

---

## 9. Source Tree Map

## 9.1 `src/sootak/app/`

Purpose:

- app bootstrap,
- FastAPI assembly,
- routers,
- API schemas,
- dependencies,
- middleware,
- error handling.

Important files:

- `src/sootak/app/main.py`
- `src/sootak/app/api/main.py`
- `src/sootak/app/api/dependencies.py`
- `src/sootak/app/api/error_handlers.py`
- `src/sootak/app/api/schemas.py`
- `src/sootak/app/api/schemas_uploads.py`
- `src/sootak/app/api/schemas_billing.py`
- `src/sootak/app/api/schemas_admin.py`
- routers under `src/sootak/app/api/routers/`

Router file map:

- `uploads.py` -> upload lifecycle endpoints
- `transcriptions.py` -> transcription lifecycle endpoints
- `miniapp_auth.py` -> mini app auth exchange/validate/revoke
- `miniapp_billing.py` -> mini app billing/account endpoints
- `admin.py` -> admin metrics and ASR limit endpoints
- `bale_payment.py` -> Bale payment callback path
- `health.py` -> health check

## 9.2 `src/sootak/modules/`

Purpose:

- business modules and client integrations.

Current module set:

- `transcription`
- `audio_chunking`
- `billing`
- `clients`
- `auth`
- `miniapp`
- `intelligence`

Important note:

- `intelligence` currently appears to be a placeholder namespace, not a full AI product module.

## 9.3 `src/sootak/platform/`

Purpose:

- infrastructure adapters and runtime services.

Current areas:

- `db`
- `queue`
- `asr`
- `storage`
- `cache`
- `redis`
- `metrics`
- `coordination`
- `streams`
- `container`

## 9.4 `src/sootak/common/`

Purpose:

- shared config and utilities.

Important files include:

- `config.py`
- `ids.py`
- `errors.py`
- `contracts.py`
- `async_runtime.py`

---

## 10. Module Ownership Map

## 10.1 Transcription module

Docs:

- `src/sootak/modules/transcription/MODULE.md`

Owns:

- raw transcription lifecycle,
- upload session attachment,
- partial and final transcript states,
- cancellation,
- worker orchestration for transcription path.

Key files:

- `domain/entities.py`
- `domain/enums.py`
- `domain/events.py`
- `domain/failures.py`
- `domain/progress.py`
- `domain/value_objects.py`
- `application/services.py`
- `application/upload_service.py`
- `application/worker_services.py`
- `application/contracts.py`
- `application/upload_contracts.py`
- `infrastructure/models.py`
- `infrastructure/repositories.py`
- `infrastructure/event_store.py`

## 10.2 Audio chunking module

Primary role:

- deterministic chunk planning and export for long audio.

Key files:

- `config.py`
- `planner.py`
- `service.py`
- `manifest.py`
- `exporter.py`
- `ffmpeg_analysis.py`
- `pyav_analysis.py`

Primary docs:

- `docs/audio_chunking_spec.md`

## 10.3 Billing module

Docs:

- `src/sootak/modules/billing/MODULE.md`

Owns:

- credits,
- plans,
- subscriptions,
- usage events,
- transactions,
- payments,
- entitlement checks.

Key files:

- `domain/entities.py`
- `domain/enums.py`
- `domain/value_objects.py`
- `domain/ports.py`
- `application/services.py`
- `application/payment_service.py`
- `application/entitlement_service.py`
- `infrastructure/models.py`
- `infrastructure/repositories.py`
- `infrastructure/payment_gateway.py`
- `infrastructure/payment_adapters.py`
- `workers/payment_worker.py`
- `workers/usage_worker.py`
- `workers/notification_worker.py`
- `workers/scheduled_jobs.py`

## 10.4 Clients module

Subareas:

- `clients/base`
- `clients/bale`

`clients/base` owns:

- shared adapter abstractions,
- base contracts,
- formatter interfaces,
- state store behavior,
- ingest and service abstractions.

Important files:

- `contracts.py`
- `adapter.py`
- `formatter.py`
- `ingest.py`
- `state_store.py`
- `service.py`

`clients/bale` owns:

- Bale chatbot,
- Bale message delivery,
- Bale backend API bridge,
- command handling,
- Bale-specific orchestration.

Docs:

- `src/sootak/modules/clients/bale/MODULE.md`

Key files:

- `backend_api.py`
- `delivery.py`
- `formatter.py`
- `service.py`
- `worker_services.py`
- `ingress.py`
- `commands/app.py`
- `commands/balance.py`
- `commands/plans.py`

## 10.5 Auth module

Owns:

- Bale mini app auth validation and token exchange,
- user identity bridging,
- auth repositories and ports.

Key files:

- `application/auth_service.py`
- `domain/ports.py`
- `infrastructure/repositories.py`
- `infrastructure/adapters/bale_adapter.py`
- `presentation/schemas.py`

## 10.6 Miniapp module

Docs:

- `src/sootak/modules/miniapp/MODULE.md`

Owns:

- mini app frontend,
- management-oriented user views,
- current billing/account presentation flows.

Key files:

- `frontend/README.md`
- `frontend/src/App.tsx`
- `frontend/src/services/apiClient.ts`
- `frontend/src/services/baleWebApp.ts`
- `frontend/src/contexts/AuthContext.tsx`
- `frontend/src/views/BalanceView.tsx`
- `frontend/src/views/UsageView.tsx`
- `frontend/src/views/PlansView.tsx`
- `frontend/src/views/TransactionView.tsx`
- `frontend/src/views/PurchaseView.tsx`

## 10.7 Intelligence module

Current state:

- placeholder namespace,
- not yet the full AI product module.

Implication:

- future AI work should be designed carefully before using this namespace or introducing a new `ai` module.

---

## 11. Platform Layer Map

## 11.1 Database

- `platform/db/base.py`
- `platform/db/session.py`

Purpose:

- SQLAlchemy base/session management.

## 11.2 Queue

- `platform/queue/broker.py`
- `platform/queue/publisher.py`
- `platform/queue/contracts.py`
- `platform/queue/worker.py`

Purpose:

- Taskiq + RabbitMQ integration,
- worker wiring,
- queue publishing.

## 11.3 ASR

- `platform/asr/openai_api.py`
- `platform/asr/factory.py`
- `platform/asr/contracts.py`
- `platform/asr/call_limiter.py`
- limit repositories and fallback files

Purpose:

- ASR provider integration and rate limiting.

## 11.4 Storage

- `platform/storage/s3.py`
- `platform/storage/chunk_config.py`
- `platform/storage/bootstrap.py`

Purpose:

- object storage and chunk/file artifact management.

## 11.5 Cache and Redis

- `platform/cache/*`
- `platform/redis/*`

Purpose:

- caching and shared coordination state.

## 11.6 Metrics / coordination / streams

- `platform/metrics/store.py`
- `platform/coordination/lock_repository.py`
- `platform/streams/stream_repository.py`

Purpose:

- operational metrics,
- locking/coordination,
- stream/progressive delivery infrastructure.

## 11.7 Container providers

- `platform/container/providers.py`

Purpose:

- infrastructure object construction and dependency provisioning.

---

## 12. Test Suite Map

The test suite is broad and should be treated as a navigation aid, not only a gate.

Main areas:

- `tests/app/`
- `tests/audio_chunking/`
- `tests/clients/`
- `tests/integration/`
- `tests/modules/billing/`
- `tests/queue/`
- `tests/security/`
- `tests/transcription/`
- `tests/e2e/`

Important support files:

- `tests/conftest.py`
- `tests/fixtures/database.py`
- `tests/factories/auth_factories.py`
- `tests/factories/billing_factories.py`

How to use tests during onboarding:

1. find the module you want to change,
2. read the relevant tests before changing code,
3. note where tests are missing,
4. do not assume current tests cover all edge cases.

---

## 13. Current Product Surface Reality

This is important for onboarding.

### What is real today

- long-audio transcription infrastructure
- progressive partial transcript APIs
- Bale chat status and transcript loop
- mini app auth and billing/account screens
- credit and payment scaffolding

### What is planned but not fully real yet

- summary generation
- tasks extraction
- translation outputs
- chaptering/topic outputs
- ask-this-audio Q&A
- mini app transcript history and transcript detail
- mini app preferences for AI behavior

Do not confuse roadmap with implementation.

---

## 14. Existing Patterns To Follow

## 14.1 Architecture patterns

- modular monolith
- layered separation
- repo/service boundaries
- queue-based async orchestration for long-running work
- explicit API schemas
- typed config

## 14.2 Coding patterns

- domain/application/infrastructure split in major backend modules
- repository protocols for important boundaries
- Pydantic at trust boundaries
- dataclasses for internal domain entities/value objects
- async-first service code
- minimal router logic

## 14.3 Product/UX patterns

- chatbot is the primary action surface
- mini app is management-oriented
- polling and partial delivery are canonical for transcript state
- expensive AI should be user-triggered, not on the raw path by default

## 14.4 Documentation patterns

- specs in `docs/`
- module ownership in `MODULE.md`
- repo AI rules in `AGENT.md` and `.agents/agents.md`

---

## 15. Patterns To Add Next

These patterns are still missing or incomplete and should be established deliberately.

1. `docs/architecture.md`
2. `docs/testing.md` with repo-specific testing philosophy summary
3. `docs/decisions/` ADR directory
4. feature-spec directory convention such as:
   - `docs/features/`
   - `docs/api/`
   - `docs/testing/`
5. `MODULE.md` for:
   - `audio_chunking`
   - `auth`
   - `clients/base`
   - future `ai` or `intelligence`

---

## 16. Known Gaps And Risks

Given the assumption that this was heavily vibe-coded, these are likely risk zones.

## 16.1 Documentation drift

- some docs reflect planned state,
- some reflect implemented state,
- some are implementation-history notes.

Action:

- verify before trusting.

## 16.2 Mini app role mismatch

- intended as management surface,
- currently mostly billing/account.

Action:

- do not assume transcript/product views exist.

## 16.3 AI layer not fully materialized

- billing and product docs reference AI outputs,
- code does not yet appear to contain the actual end-user AI feature module.

Action:

- design before implementing.

## 16.4 Possible over-scaffolding

- some abstractions may have been introduced ahead of product need.

Action:

- prefer simpler changes,
- avoid adding new abstractions until necessary.

## 16.5 Quality uncertainty

- even with tests, assume parts of the code may have weak edge-case coverage.

Action:

- inspect behavior contracts before trusting internals.

---

## 17. Development Workflow Expectations

For all new work:

1. write or update a spec first,
2. define contract and DTOs,
3. define boundaries and side effects,
4. define tests and failure cases,
5. update the relevant `MODULE.md` if responsibilities change,
6. implement,
7. verify with tests,
8. document intentional decisions.

This repo should move toward spec-driven development, not prompt-driven coding.

---

## 18. Local Setup And Execution Map

Primary developer entry docs:

- `README.md`
- `QUICK_START.md`
- `docs/testing.md`
- `docs/testing-miniapp-in-bale.md`

Important runtime/config sources:

- `.env.example`
- `common/config.py`
- `docker-compose.yml`
- `docker-compose.dev.yml`

Primary commands to know:

- local stack via Docker Compose
- tests via `pytest` / `uv run pytest -q`
- frontend dev via mini app frontend scripts

Use the repo docs for exact command details rather than relying on memory.

---

## 19. File-Category Inventory

This section is meant to reduce "what am I missing?" anxiety.

## 19.1 Core project files

- `README.md`
- `pyproject.toml`
- `Dockerfile`
- `docker-compose.yml`
- `docker-compose.dev.yml`
- `docker-compose.deploy.yml`
- `alembic.ini`
- `main.py`

## 19.2 Developer-process docs

- `AGENT.md`
- `.agents/agents.md`
- `docs/spec-driven-development-crash-course-v1.md`
- `docs/ai-engineering-playbook-v1.md`

## 19.3 Product / roadmap docs

- `docs/ai-product-direction-v1.md`
- `docs/ai-build-roadmap-v1.md`
- `docs/chatbot-miniapp-prd-v1.md`

## 19.4 System-spec docs

- `docs/final-spec.md`
- `docs/project-initial-specs.md`
- `docs/api-contracts-v1.md`
- `docs/internal-schemas-v1.md`
- `docs/data-model-v1.md`
- `docs/db-schema-v1.md`

## 19.5 Runtime/infra docs

- `docs/deployment.md`
- `docs/s3-integration-v1.md`
- `docs/asr-rate-limiting-v1.md`
- `VPS_DEPLOYMENT.md`
- `UPDATE_SERVER.md`

## 19.6 Adapter/Bale docs

- `docs/bale-miniapp-requirements.md`
- `docs/testing-miniapp-in-bale.md`
- `docs/upload-client-adapter-strategy-v1.md`
- `docs/adaptors/*`

## 19.7 Implementation-history docs

- `docs/implementation-phases.md`
- `docs/implementation-docs/*`

## 19.8 Module docs currently present

- `src/sootak/modules/transcription/MODULE.md`
- `src/sootak/modules/billing/MODULE.md`
- `src/sootak/modules/clients/bale/MODULE.md`
- `src/sootak/modules/miniapp/MODULE.md`

---

## 20. Recommended First Week For A New Developer

## Day 1

1. read this doc
2. read `README.md`
3. read `.agents/agents.md`
4. read `docs/final-spec.md`
5. read `docs/api-contracts-v1.md`
6. scan repo tree

## Day 2

1. read `transcription/MODULE.md`
2. read `billing/MODULE.md`
3. read `clients/bale/MODULE.md`
4. read `miniapp/MODULE.md`
5. read the main routers and main services

## Day 3

1. run tests
2. read module-specific tests
3. note gaps and questionable assumptions

## Day 4

1. read roadmap/product docs
2. compare current code to desired product direction
3. write down drift areas

## Day 5

1. pick one small bug or cleanup task
2. write a spec for it
3. implement carefully
4. update docs if needed

---

## 21. Rules For Safe Evolution

When changing this repo:

1. do not assume an abstraction is correct because it exists,
2. do not remove boundaries casually,
3. do not add new layers without a second real use case,
4. do not implement AI features directly in transcription raw path,
5. do not change contracts without updating docs and tests,
6. do not trust chat/mini app/product assumptions without checking code,
7. do not add product UI without explicit API contracts.

---

## 22. What Should Exist Soon But Does Not Yet

To make future onboarding easier, the repo should eventually add:

1. `docs/architecture.md`
2. `docs/domain.md`
3. `docs/testing.md` refresh or structured rewrite if current doc is insufficient
4. `docs/decisions/` ADRs
5. missing `MODULE.md` files for remaining modules
6. explicit feature-spec docs for the first AI features

---

## 23. Final Takeover Summary

If you remember only one thing, remember this:

Sootak is currently a **real transcription platform with a real Bale chat loop and a partial mini app**, surrounded by a **larger planned AI product direction that is not fully implemented yet**.

So a safe new developer mindset is:

- trust the raw transcription path more than the planned AI layer,
- trust explicit contracts more than implied intentions,
- trust module ownership more than scattered comments,
- add structure before adding cleverness,
- treat every future feature as spec-first work.

This repo can be stabilized and grown well, but only if future work becomes more deliberate than the code generation style that likely produced parts of the current state.
