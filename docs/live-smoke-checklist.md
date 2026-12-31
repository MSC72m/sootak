# Live smoke checklist (real Bale + Telegram bots)

Automated pre-check (verifies tokens via `getMe`):

```bash
BALE_BOT_TOKEN=... TELEGRAM_BOT_TOKEN=... python3 scripts/smoke_live_bots.py
```

Then run the stack with both profiles and verify manually on a phone:

```bash
docker compose --profile bale --profile telegram up -d --build
```

## Per platform (Bale app / Telegram app)

- [ ] Send `/start` — welcome text + reply keyboard arrives; welcome credits granted once.
- [ ] Send a short voice note — status card appears, edits progress, completion card with result text arrives.
- [ ] Send a >20 MiB audio file (Telegram) — bot replies with MiniApp upload guidance instead of failing silently.
- [ ] `/status`, `/cancel` on a processing job — status text correct; cancel stops processing and releases credits.
- [ ] `/history` — lists the completed transcription; open it.
- [ ] `/balance` and `/plans` — balance matches MiniApp; plans deeplink opens purchase.
- [ ] MiniApp: opens without demo/mock data, shows the same history/balance.
- [ ] MiniApp upload: pick the >20 MiB file, upload completes, transcript appears live.
- [ ] MiniApp purchase (sandbox Zarinpal): completes, credits appear, receipt opens.
- [ ] Bale only: Bale Wallet invoice arrives in chat, payment completes, credits appear.

Record date, platform build (Android/iOS/Desktop), and any failures (with
chat screenshots) against the release tag in the CHANGELOG.
