# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- **Production-hardening refactor (behavior-preserving):** deep-module
  cleanup across platform and modules (queue contracts/publisher/worker
  deduplication, ASR platform consolidation, command-service mixin split,
  ingress registrar decomposition), honest quality gates (F401/C901/ARG
  enforced on `src/`, both type checkers at zero errors repo-wide).
- **Observability:** `/metrics` now surfaces curated DB-backed worker/ASR/
  queue gauges; Grafana dashboard rebuilt with fixed datasource UID,
  units, thresholds and 16 panels; Prometheus alert rules added
  (`monitoring/alerts.yml`); Compose monitoring profile documented.
- **Ops:** Dockerfile healthcheck, `restart: unless-stopped` on all
  services, Alertmanager routing, JSON structured logging for the API
  (opt-in via `LOG_FORMAT=json`), Caddy edge profile for TLS, backup/
  restore scripts, and a load-test script (`scripts/load_test.py`).


### Added

- **Telegram bot support** (full parity with Bale): ingress/delivery/
  formatter/nav via the shared platform implementation in
  `modules/clients/base`, `TelegramAuthAdapter`, platform-dispatched
  MiniApp auth exchange, `telegram-ingress` Compose service
  (`--profile telegram`), 20 MiB bot-ingest ceiling with MiniApp upload
  guidance for larger files. Payments stay in the MiniApp (Zarinpal).
- **MiniApp completion**: direct-to-S3 multipart audio upload, live
  status/AI polling, cancel/delete/copy/download transcript actions,
  receipt view, purchase polling by transaction id, deep-link routing
  fixes, dual Bale/Telegram WebApp platform support.
- Full-stack smoke tooling (`scripts/smoke.sh`, `scripts/smoke_client.py`,
  `scripts/fake_asr_server.py`, `scripts/smoke_live_bots.py`) and the
  journey×platform test matrix (`docs/test-matrix.md`).
- Parametrized Bale/Telegram parity tests (commands + AI flows),
  long-audio (6 min, real chunking) e2e, scheduled-job and worker
  entrypoint tests, admin endpoint tests, frontend Vitest suite.
- MiniApp welcome-credit grant on auth exchange (WebApp-only users).

- Authentication for `/v1/internal/admin/*` via the `X-Internal-Admin-Token`
  header (`INTERNAL_ADMIN_SECRET`); the routes fail closed (401) when the
  secret is unset.
- Production startup validation now also requires a strong
  `INTERNAL_ADMIN_SECRET`.
- gitleaks secret scanning in CI (full history) with `.gitleaks.toml`
  allowlisting `.env.example` and clearly-fake test tokens.
- Project documentation: `LICENSE` (AGPL-3.0), `SECURITY.md`,
  `CONTRIBUTING.md`, and `CODE_OF_CONDUCT.md`.

### Changed

- Deduplicated the Bale/Telegram adapters into single platform-parameterized
  implementations (`base/backend_api`, `base/delivery`, `base/formatter`,
  `base/nav_service`, `base/command_service`, `base/ingress`,
  `base/publisher`); per-platform modules are thin bindings.
- CI now runs the integration test suite (removed the `--ignore=tests/integration`
  exclusion from the pytest step) and computes coverage gates from the JSON
  report; frontend tests run in CI.
- Live AI tests are opt-in (`-m live` + `SOOTAK_LIVE_AI_TESTS=1`) instead of
  running against a real provider by default.
- Docker runtime now executes as a non-root user; MiniApp assets are served
  by the API under `/miniapp` with a Vite base path to match.

### Fixed

- MiniApp was not served by the API at all (`/miniapp` returned 404 in the
  Docker image) — static SPA serving with traversal guard added.
- WebApp upload contract: `initiate` now sends `source_channel` +
  `content_type`, `parts/sign` sends `part_numbers`, `complete` sends
  `parts` (all previously mismatched the API → 422).
- CSP now allows Telegram (`*.telegram.org`) framing and SDK scripts.
- Removed dead code: entitlement middleware (unused), `schemas_billing`
  (unimported), `platform/streams` stub repository, unused
  `python-telegram-bot` dependency.
- `mypy src` is clean (was 64 errors), including a missing
  `AdapterStateStorePort` pending-confirmation contract and a latent
  admin-router `id_generator` type bug.
- The e2e journey suite now uses a clearly-fake test bot token instead of a
  realistic-looking credential.

### Fixed

- Unauthenticated access to internal admin endpoints.
