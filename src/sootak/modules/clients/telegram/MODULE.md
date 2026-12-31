# Telegram Client Module

Telegram Bot API adapter implementing the shared adapter contracts in
`sootak.modules.clients.base`. It mirrors the Bale adapter (aiogram over
`TelegramAPIServer`) pointed at `https://api.telegram.org`.

## Components

- `ingress.py` — long-polling Dispatcher: `/start /new /status /cancel
  /history /balance /plans /app /settings /privacy /help`, reply-keyboard
  rows, media (`voice|audio|document|video_note`), status/result/nav
  callbacks. Run: `python -m sootak.modules.clients.telegram.ingress`
  (Compose: `--profile telegram`, service `telegram-ingress`).
- `delivery.py` — Bot-API delivery port (send/edit, retry classification).
- `formatter.py` — status-card + nav-page rendering, reply keyboard.
- `backend_api.py` — HTTP client for the backend API; authenticates as
  `telegram:{chat_id}` via `POST /v1/internal/auth/telegram-token`
  (`X-Internal-Telegram-Token` header).
- `worker_services.py` — command service (commands, media ingest enqueue,
  nav/status/result handling), orchestrate + delivery + media-ingest
  queue workers. Queues: `q.adapter.telegram.*`.
- `service.py` — `TelegramAdapterService` composition (platform=`telegram`).

## Platform specifics vs Bale

- **File size:** Bot API `getFile` caps downloads at ~20 MiB. Media larger
  than `TELEGRAM_MAX_UPLOAD_BYTES` (default 20971520) is rejected at ingress
  with a Persian message deep-linking to the MiniApp upload flow.
- **Payments:** none in-bot. `/plans` deep-links to the MiniApp where
  Zarinpal checkout happens (no Stars, no pre-checkout queries).
- **Auth:** WebApp initData uses the same HMAC-SHA256 `WebAppData` scheme
  as Bale; see `TelegramAuthAdapter` in the auth module. MiniApp exchange
  selects the adapter via the `platform` field.

## Config

`TELEGRAM_BOT_TOKEN`, `TELEGRAM_API_BASE_URL`, `TELEGRAM_API_FILE_BASE_URL`,
`TELEGRAM_BACKEND_API_BASE_URL`, `TELEGRAM_MINIAPP_URL`,
`TELEGRAM_MAX_UPLOAD_BYTES`, `TELEGRAM_INTERNAL_SECRET`, poll/edit-interval
knobs — see `Settings` in `common/config.py` and `.env.example`.
