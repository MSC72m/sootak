# Test matrix — journeys × platforms × layers

Executable form: `tests/clients/test_platform_parity.py` (parametrized over
Bale/Telegram), `tests/clients/test_bale_*` / `test_telegram_*` (platform
suites), `tests/integration/test_long_transcription_e2e.py`,
`tests/e2e/test_user_journey.py`, frontend Vitest suites.

## Bot commands (both platforms unless noted)

| Journey | Bale | Telegram | WebApp | Layer |
| --- | --- | --- | --- | --- |
| /start (+welcome credits once) | ✅ | ✅ | exchange grant | parity + platform suites |
| /new, /help, /privacy, /settings | ✅ | ✅ | n/a | parity |
| Voice/audio/document ingest (≤ limit) | ✅ (+cost confirmation) | ✅ direct | upload view | fake-Bot-API + fake backend |
| Media over limit | ✅ plain rejection | ✅ MiniApp guidance | n/a | ingress hardening + telegram suite |
| /status (live card, refresh) | ✅ | ✅ | polling detail | parity |
| /cancel | ✅ | ✅ | ✅ detail button | parity + integration |
| /history + nav history item | ✅ | ✅ | ✅ history view | parity |
| Result text / completed card buttons | ✅ | ✅ | copy/download | parity + completed-card suite |
| Nav pages (text/AI/export/details/home/billing) | ✅ in-bot AI buttons | ✅ AI via MiniApp deeplink | n/a | formatter/nav suites |
| AI summary/tasks/translation/chapters (confirm → create → poll → deliver; failure; insufficient balance) | ✅ callbacks | ✅ callbacks (shared service) | ✅ trigger + poll | parity AI flows |
| Translation language picker | ✅ | ✅ | n/a | bale suite + parity check |
| /balance | ✅ | ✅ | ✅ balance view | billing suites (DB) |
| /plans + purchase | ✅ in-bot Zarinpal/Bale Wallet | deeplink → MiniApp Zarinpal | ✅ purchase + receipt | billing/payment suites |
| Pre-checkout / successful payment | ✅ Bale Wallet only | n/a | n/a | wallet suite |
| Low-balance / expiry notifications | ✅ | ✅ (shared worker) | n/a | billing suites |

## Transcription core

| Scenario | Coverage |
| --- | --- |
| Short voice note end-to-end (prepare→chunk→merge→result) | integration real-API + long e2e |
| Long audio (~6 min, ≥8 chunks, real ffmpeg+Silero chunking) | `test_long_transcription_e2e` (Docker PG) |
| Out-of-order chunk completion → ordered merge | long e2e (reverse order) |
| Transient ASR failure → retryable, redelivery succeeds | long e2e + reliability suite |
| Duplicate chunk delivery → exactly-once settle | long e2e |
| No-audio / insufficient speech → terminal + release | prepare-no-audio + asr suites |
| Provider fallback (primary fails → secondary) | asr fallback suite |
| Partial revisions while processing | long e2e + transcription suites |
| Cancel processing job → reservation released | parity + cancel suites |

## Billing/money

Delta/double-credit, FIFO expiry, reservation lifecycle, Zarinpal
verify/callback idempotency + concurrency, Bale invoice pinning, welcome
idempotency, rate limits: `tests/billing/**`, `tests/integration/payment/**`,
`tests/e2e/test_user_journey.py` (all Docker-backed, run in CI).

## Live (opt-in, never in default CI)

Real provider/bot calls require credentials and are gated:
`SOOTAK_LIVE_AI_TESTS=1 pytest -m live`, `scripts/smoke_live_bots.py`,
manual checklist in `docs/live-smoke-checklist.md`.
