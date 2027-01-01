# Sootak

[![CI](https://github.com/MSC72m/sootak/actions/workflows/ci.yml/badge.svg)](https://github.com/MSC72m/sootak/actions/workflows/ci.yml)
[![Docker](https://github.com/MSC72m/sootak/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/MSC72m/sootak/actions/workflows/docker-publish.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/python-3.13-blue.svg)](pyproject.toml)

**Voice → text, inside Bale and Telegram.** Sootak is a production-grade,
credit-billed audio transcription service: users send voice notes or audio
files to a bot (or upload them in the MiniApp), and get back a transcript —
with optional AI summary, tasks, translation, and chapters — while a
pre-paid credit ledger reserves, settles, and releases charges atomically.

It is built to be used two ways: **deploy it as the product**, or **borrow
its parts** to build your own ASR application (pipeline, billing engine,
bot-adapter framework). This README explains both.

## Features

| | Bale | Telegram | MiniApp (WebApp) |
| --- | --- | --- | --- |
| Send voice/audio, get transcript | ✅ | ✅ ≤20 MiB via bot, larger via MiniApp upload | ✅ direct-to-S3 multipart |
| Live status cards, result navigation | ✅ | ✅ | ✅ live polling |
| AI summary / tasks / translation / chapters | ✅ in-bot | ✅ in-bot | ✅ trigger + poll |
| Copy / download transcript & AI outputs | ✅ export page | ✅ | ✅ |
| Balance, history, usage | ✅ | ✅ | ✅ |
| Plans & top-ups | ✅ Bale Wallet in-bot + Zarinpal | ✅ deep-link → Zarinpal | ✅ Zarinpal (+ reads-only elsewhere) |
| Cost confirmation before spending | ✅ | — (settled by reservation) | ✅ estimate at create |

Pipeline highlights: ffmpeg normalization to 16 kHz mono WAV, Silero VAD
segmentation, RMS speech gating (silence never reaches ASR), forced-split
ownership for long recordings, provider fallback chain
(`scribe_v2` → `openai_whisper` → self-hosted `whisper.cpp`), dictionary
hints, low-text/blank guards, word-overlap-aware merge, and an LLM cleanup
pass. Safe for multi-hour recordings: bounded-memory streaming everywhere.

## Architecture

```mermaid
flowchart LR
    User([User]) -->|Bale bot| BaleIngress[bale-ingress]
    User -->|Telegram bot| TgIngress[telegram-ingress]
    User -->|MiniApp| App[API · FastAPI]
    BaleIngress --> App
    TgIngress --> App
    App --> PG[(Postgres<br/>jobs · ledger · auth)]
    App --> MQ{{RabbitMQ · Taskiq queues}}
    App --> S3[(S3 / MinIO<br/>audio · chunks · outputs)]
    App --> MiniApp{{MiniApp SPA<br/>served at /miniapp}}
    MQ --> Worker[Workers<br/>prepare · chunk · cleanup · intelligence]
    MQ --> Scheduler[Scheduler<br/>expiry · warnings · reconcile]
    Worker --> ASR[ASR providers<br/>scribe_v2 · whisper-1 · whisper.cpp]
    Worker --> LLM[LLM cleanup / AI features]
    Worker -->|status cards, results, notifications| BaleIngress
    Worker -->|status cards, results, notifications| TgIngress
    App -->|GET /metrics| Prom[Prometheus → Grafana]
```

Transcription flow: **upload** (direct-to-S3 multipart) → **prepare**
(normalize → VAD plan → export chunks) → **chunk fan-out** (per-chunk ASR
with retries, partial revisions merged in order) → **cleanup** (optional
LLM) → **settle** the credit reservation at actual cost. A single
idempotency discipline runs through queue claims, ledger keys, and delivery
so retries and duplicate callbacks never double-charge or double-send.

Code layout (`src/sootak/`):

| Area | What |
| --- | --- |
| `modules/transcription` | Job lifecycle, upload sessions, prepare/chunk/cleanup workers |
| `modules/audio_chunking` | VAD planning, speech gate, chunk export |
| `modules/clients/base` | **Shared bot core**: contracts, command service (incl. AI flows), delivery, backend API client, ingress dispatcher, state store |
| `modules/clients/bale` / `telegram` | Thin platform bindings (config + Bale-only wallet payments) |
| `modules/billing` | Credit ledger, FIFO expiration buckets, reservations, subscriptions, payment gateways — decoupled, reusable standalone (`docs/billing/reuse-guide.md`) |
| `modules/intelligence` | Summary/tasks/translation/chapters generation + billing |
| `modules/auth` | InitData validation per platform (HMAC), JWT sessions |
| `modules/miniapp/frontend` | React/Vite/Persian RTL WebApp (Bale + Telegram) |
| `platform/*` | ASR providers, queue/broker, storage, metrics (DB store + Prometheus), AI client |

Bale and Telegram share everything except transport endpoints and payment
policy: adding a third Telegram-clone platform means implementing the
`clients/base` contracts, not copying two thousand lines.

## Quickstart

Requires Docker + Compose. Core stack (API, workers, MiniApp, infra) runs
with **no bot tokens and no external API keys**:

```bash
cp .env.example .env   # defaults work for local dev
docker compose up -d --build
curl http://localhost:8000/health/ready   # all dependencies healthy
open http://localhost:8000/miniapp        # MiniApp (in a plain browser it shows a sign-in screen; demo data: VITE_DEMO_MODE=true on the frontend dev server)
```

Bot ingresses are opt-in Compose profiles:

```bash
BALE_BOT_TOKEN=...     docker compose --profile bale up -d
TELEGRAM_BOT_TOKEN=... docker compose --profile telegram up -d
docker compose --profile monitoring up -d   # Prometheus :9090 + Grafana :3001 (127.0.0.1-bound)
```

Transcription needs an ASR provider key: set `ASR_PROVIDER`
(`openai_whisper` default) and `ASR_API_KEY`, or self-host whisper.cpp
(`ASR_WHISPER_CPP_ENABLED=true`). AI features/cleanup additionally use
`AI_API_KEY`/`AI_MODEL`. Payments need `ZARINPAL_MERCHANT_ID`
(see sandbox note below) and/or `BALE_PAYMENT_PROVIDER_TOKEN`.

Startup fails fast in production (`APP_ENV=prod`) if secrets are missing or
still at insecure defaults — `JWT_SECRET`, `INTERNAL_ADMIN_SECRET`,
merchant/bot tokens, and non-default infra passwords are all validated.

## Build your own ASR app from Sootak

- **Deploy as-is** — bots + MiniApp + billing, configured by `.env`
  (`cp .env.example .env` is the complete reference).
- **Reuse the pipeline in-process** — `scripts/video_transcribe.py` is a
  standalone CLI (video/audio → txt/srt/vtt/json, chunk checkpoints,
  `--resume`, `--no-cleanup`, `--no-translate`) that runs the production
  chunking/ASR/cleanup stack without DB/queue/S3.
- **Reuse the billing engine** — `modules/billing` depends only on injected
  ports; see `docs/billing/reuse-guide.md` for the embedding contract.
- **Add a bot platform** — implement the ports in
  `modules/clients/base/contracts.py` (delivery, formatter, backend API,
  state store); the command service, ingress dispatcher, workers, and
  MiniApp auth dispatch are shared. Start from `clients/telegram` (smallest
  binding) and `docs/adaptors/`.
- **Swap ASR providers** — implement `platform/asr/contracts.py`
  (`AsrAdapter.transcribe_file`); fallback chaining and chunk workers pick
  it up via `ASR_PROVIDER`/`ASR_SECONDARY_PROVIDER`.

## Configuration essentials

Full reference: [`.env.example`](.env.example) (every setting, with
defaults). The ones you cannot skip in production:

| Variable | Purpose |
| --- | --- |
| `APP_ENV=prod` | Enables fail-fast secret validation |
| `JWT_SECRET`, `INTERNAL_ADMIN_SECRET` | Session signing; gates `/v1/internal/admin/*` (`X-Internal-Admin-Token`) |
| `POSTGRES_DSN`, `RABBITMQ_URL`, `S3_*` | Infra endpoints (Compose provides sane local defaults) |
| `ASR_PROVIDER`, `ASR_API_KEY`, `ASR_MODEL` | Speech recognition |
| `AI_API_KEY`, `AI_MODEL` | Cleanup + AI features |
| `BALE_BOT_TOKEN` / `TELEGRAM_BOT_TOKEN` | Bot ingress (per enabled profile) |
| `ZARINPAL_MERCHANT_ID`, `ZARINPAL_CALLBACK_URL` | Zarinpal checkout |
| `BALE_PAYMENT_PROVIDER_TOKEN` | Bale Wallet invoices (Bale only) |
| `PROMETHEUS_TOKEN` | Optional `X-Prometheus-Token` for `/metrics` scrapes |

**No Zarinpal merchant account?** Set `ZARINPAL_SANDBOX=true` and any random
UUID as `ZARINPAL_MERCHANT_ID` — Zarinpal's official sandbox accepts it
without KYC, and the full request → payer → verify flow works (covered live
in `tests/integration/payment/test_zarinpal_adapter_live.py`).

## Bot commands

`/start` `/new` `/status` `/cancel` `/history` `/balance` `/plans` `/app`
`/settings` `/privacy` `/help` — plus voice/audio/document messages,
result navigation cards, and AI tools (summary, tasks, translation with
language picker, chapters) behind a cost-confirmation step. Telegram bots
additionally reject files over the Bot API's 20 MiB `getFile` ceiling with
a MiniApp upload deep-link.

## Monitoring

`GET /metrics` emits Prometheus text metrics: HTTP rate/latency by route,
process CPU/memory/uptime, queue-lag gauges, transcription job counts by
status, and curated DB-backed operational gauges (queue task outcomes by
event, worker durations, ASR latency/limiter waits, delivery error ratio,
time-to-first-text) — worker signals surface without worker HTTP
listeners. The `monitoring` Compose profile
(`docker compose --profile monitoring up -d`) runs Prometheus (:9090)
and Grafana (:3001, bound to localhost) with a provisioned "Sootak
Overview" dashboard (HTTP edge → queues/workers → ASR/delivery → host)
and alert rules (`monitoring/alerts.yml`: instance down, 5xx burn, p95
latency, queue lag, dead-lettered tasks). Set `GRAFANA_ADMIN_PASSWORD`
in `.env` before first boot; if `PROMETHEUS_TOKEN` is set on the app,
add the matching `X-Prometheus-Token` http_header to
`monitoring/prometheus.yml` or scrapes will 401. Alert responses,
backups, secret rotation, edge TLS, and log format are documented
in [`docs/operations.md`](docs/operations.md).

## How we compare

Sootak isn't a Whisper engine or a desktop dictation app — it's the
server-side product around one: bot-native (Bale + Telegram), billed
(reserve-on-create, settle-on-actual), resumable over a real queue, and
bounded-memory on long-form audio (peak RSS flat ~520 MB from 4→12 min
vs single-pass doubling to 1.28 GB in our benchmark). Full feature
matrix, measured methodology, and admitted gaps (no diarization, no
forced alignment): [`docs/competitive-analysis.md`](docs/competitive-analysis.md).

## Benchmarks

Measured on an Apple M4 (CPU, faster-whisper `tiny` int8 for every method;
reproduce with `scripts/benchmark.py`, details in
[`docs/benchmarks.md`](docs/benchmarks.md)):

| Audio | Single-pass RTF / peak RSS | Sootak chunked RTF / peak RSS |
|---|---|---|
| 18s clip | 0.032 / 411 MB | 0.041 / 392 MB |
| 4 min | 0.022 / 642 MB | 0.042 / 517 MB |
| 12 min | 0.028 / 1,282 MB | 0.040 / 520 MB (flat) |

Chunking trades ~1.4–1.9× wall time for bounded memory (peak RSS stays
~520 MB from 4→12 minutes while single-pass doubles), partial results,
and resumable per-chunk retries — at 0.2–2.3% word disagreement vs the
single-pass transcript of the same model.

Technique ablation (same engine throughout): VAD planning beats naive slicing
(WER 0.111 vs 0.125 long-form), merge dedup pays under noise (0.195 vs 0.218),
normalization is neutral on clean audio, and dictionary prompting *hurt* the
tiny model (0.192) — full tables in [`docs/benchmarks.md`](docs/benchmarks.md).

## Testing

```bash
uv sync --extra dev
uv run pytest -q            # full suite (Docker required: testcontainers)
./scripts/smoke.sh          # full-stack smoke: Compose + fake ASR + real pipeline
npm --prefix src/sootak/modules/miniapp/frontend test
```

Layers: unit (fakes only at un-owned boundaries) → bot contract tests
against a fake Bot-API server, parametrized over Bale/Telegram
(`tests/clients/test_platform_parity.py`) → Docker-backed integration
(real Postgres/MinIO/RabbitMQ/Redis) → a real-queue e2e with a live taskiq
worker subprocess → journey e2e → frontend Vitest. Live-network tests are
opt-in (`-m live`, `SOOTAK_LIVE_AI_TESTS=1`); see `docs/testing.md` and the
journey × platform inventory in `docs/test-matrix.md`. Coverage gates in
CI: auth ≥80%, billing ≥80%, api ≥70%, overall ≥60%.

## Documentation map

Start at [`docs/README.md`](docs/README.md). Highlights:
`docs/architecture.md` (system design), `docs/api-contracts-v1.md`,
`docs/asr-quality-pipeline-v1.md`, `docs/asr-rate-limiting-v1.md`,
`docs/audio_chunking_spec.md`, `docs/adaptors/` (bot contracts),
`docs/payments/` (Zarinpal/Bale contracts), `docs/billing/reuse-guide.md`,
`docs/deployment.md`, `docs/testing.md`, `docs/test-matrix.md`,
`docs/live-smoke-checklist.md`, `docs/operations.md` (runbook),
`docs/slo.md`, `docs/benchmarks.md`, `docs/competitive-analysis.md`.
Historical audits/specs live in
`docs/archive/` and are not current guidance.

## Security

Report vulnerabilities privately per [SECURITY.md](SECURITY.md) — never in
public issues. Highlights: fail-fast secret validation in prod, constant-time
shared-secret comparisons, fail-closed internal endpoints, owner-guarded
resources everywhere, test tokens are fakes (live-bot checks run only via
the opt-in smoke tooling).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) (dev setup, quality gates:
ruff + mypy + full test suite must pass). By contributing you agree your
work is released under the project license.

## License

[AGPL-3.0](LICENSE). The bundled Silero VAD model is MIT-licensed
(`models/SILERO-VAD-LICENSE`).
