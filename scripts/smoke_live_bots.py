"""Live bot smoke check (opt-in): verify real Bale/Telegram bot tokens.

For every platform whose token env var is set, calls the real Bot API
``getMe`` and prints the bot identity. Exits 2 when no token is configured
(nothing to check) so CI never runs this accidentally. Full interactive
checklist: docs/live-smoke-checklist.md.

Usage:
    BALE_BOT_TOKEN=... TELEGRAM_BOT_TOKEN=... python3 scripts/smoke_live_bots.py
"""

from __future__ import annotations

import os
import sys

import httpx


PLATFORMS = [
    ("Bale", "BALE_BOT_TOKEN", "https://tapi.bale.ai"),
    ("Telegram", "TELEGRAM_BOT_TOKEN", "https://api.telegram.org"),
]


def main() -> int:
    checked = 0
    failures = 0
    for name, env_var, base in PLATFORMS:
        token = os.environ.get(env_var, "").strip()
        if not token:
            print(f"SKIP {name}: {env_var} not set")
            continue
        checked += 1
        try:
            r = httpx.post(f"{base}/bot{token}/getMe", timeout=15.0)
            data = r.json()
            if r.status_code == 200 and data.get("ok"):
                result = data.get("result") or {}
                print(f"PASS {name}: @{result.get('username')} (id={result.get('id')})")
            else:
                failures += 1
                print(f"FAIL {name}: HTTP {r.status_code} {str(data)[:200]}")
        except Exception as exc:
            failures += 1
            print(f"FAIL {name}: {exc}")
    if checked == 0:
        print("No bot tokens configured; set BALE_BOT_TOKEN and/or TELEGRAM_BOT_TOKEN.")
        return 2
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
