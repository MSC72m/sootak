# Documentation index

## Current

| Area | Document |
| --- | --- |
| Architecture & system design | `docs/architecture.md` |
| API contracts | `docs/api-contracts-v1.md`, `docs/internal-schemas-v1.md` |
| Data model / DB schema | `docs/data-model-v1.md`, `docs/db-schema-v1.md` |
| ASR quality pipeline & rate limiting | `docs/asr-quality-pipeline-v1.md`, `docs/asr-rate-limiting-v1.md` |
| Audio chunking | `docs/audio_chunking_spec.md` |
| Object storage | `docs/s3-integration-v1.md` |
| Bot adapters (Bale/Telegram/Rubika contracts) | `docs/adaptors/` |
| Payments (Zarinpal sandbox/live, Bale Wallet) | `docs/payments/` |
| Billing design & reuse | `docs/billing/` |
| Features | `docs/features/` |
| Deployment | `docs/deployment.md`, `VPS_DEPLOYMENT.md`, `QUICK_START.md` |
| Testing | `docs/testing.md`, `docs/test-matrix.md` |
| Live bot smoke | `docs/live-smoke-checklist.md` |
| MiniApp in Bale | `docs/testing-miniapp-in-bale.md`, `docs/bale-miniapp-requirements.md` |
| Upload client strategy | `docs/upload-client-adapter-strategy-v1.md` |

Monitoring: `GET /metrics` (Prometheus text format; optional
`X-Prometheus-Token` header via `PROMETHEUS_TOKEN`). Local stack:
`docker compose --profile monitoring up` (Prometheus :9090, Grafana :3001,
dashboard `monitoring/grafana-dashboard.json`).

Zarinpal without a merchant account: run with `ZARINPAL_SANDBOX=true` and
any random UUID as `ZARINPAL_MERCHANT_ID` — Zarinpal's official sandbox
accepts it (no KYC). Live coverage: `tests/integration/payment/test_zarinpal_sandbox_live.py`
and `test_zarinpal_adapter_live.py` (marked `live`; they skip when the
sandbox is unreachable).

## Archive (`docs/archive/`)

Historical specs, audits, roadmaps, and onboarding notes that no longer
describe the current system. Kept for provenance; do not treat as current
guidance.
