"""In-stack smoke client: exchange -> upload -> transcribe -> assert result.

Run inside the app container (where MinIO/Postgres hostnames resolve):
    docker compose exec -T app python /app/scripts/smoke_client.py

Env: SMOKE_BASE_URL (default http://localhost:8000),
     SMOKE_BOT_TOKEN (default: the token smoke.sh sets),
     SMOKE_AUDIO (default /app/tests/fixtures/harvard.wav).
Exits non-zero on any failure; prints PASS lines per stage.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
from urllib.parse import urlencode

import httpx


BASE = os.environ.get("SMOKE_BASE_URL", "http://localhost:8000").rstrip("/")
BOT_TOKEN = os.environ.get("SMOKE_BOT_TOKEN", "1234567890:SMOKE_TOKEN")
AUDIO_PATH = os.environ.get("SMOKE_AUDIO", "/app/tests/fixtures/harvard.wav")
EXPECTED_TEXT = os.environ.get("SMOKE_EXPECTED_TEXT", "smoke transcript")


def _init_data(user_id: int) -> str:
    user = json.dumps(
        {"id": user_id, "first_name": "Smoke", "username": "smoke"}, separators=(",", ":")
    )
    data = {"auth_date": str(int(time.time())), "user": user}
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


def main() -> int:
    user_int = 900000 + (int(time.time()) % 100000)
    with httpx.Client(base_url=BASE, timeout=60.0) as client:
        # 1. Auth exchange (also grants welcome credits)
        r = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": _init_data(user_int), "platform": "bale"},
        )
        r.raise_for_status()
        token = r.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        print("PASS auth exchange")

        # 2. Direct multipart upload of the speech fixture
        with open(AUDIO_PATH, "rb") as fh:
            audio = fh.read()
        r = client.post(
            "/v1/uploads/initiate",
            json={
                "source_channel": "web",
                "filename": os.path.basename(AUDIO_PATH),
                "content_type": "audio/wav",
                "size_bytes": len(audio),
            },
            headers=headers,
        )
        r.raise_for_status()
        upload_id, total_parts = r.json()["upload_id"], r.json()["total_parts"]
        r = client.post(
            f"/v1/uploads/{upload_id}/parts/sign",
            json={"part_numbers": list(range(1, total_parts + 1))},
            headers=headers,
        )
        r.raise_for_status()
        chunk_size = (len(audio) + total_parts - 1) // total_parts
        completed = []
        for part in r.json()["parts"]:
            blob = audio[(part["part_number"] - 1) * chunk_size : part["part_number"] * chunk_size]
            put = httpx.put(part["url"], content=blob, timeout=120.0)
            put.raise_for_status()
            completed.append(
                {"part_number": part["part_number"], "etag": put.headers.get("ETag", "")}
            )
        r = client.post(
            f"/v1/uploads/{upload_id}/complete", json={"parts": completed}, headers=headers
        )
        r.raise_for_status()
        print("PASS multipart upload")

        # 3. Create transcription (worker + fake ASR do the rest)
        r = client.post("/v1/transcriptions", json={"upload_id": upload_id}, headers=headers)
        r.raise_for_status()
        transcription_id = r.json()["transcription_id"]
        print(f"PASS transcription created: {transcription_id}")

        # 4. Poll until terminal
        deadline = time.time() + 300
        status = ""
        while time.time() < deadline:
            r = client.get(f"/v1/transcriptions/{transcription_id}", headers=headers)
            r.raise_for_status()
            status = r.json().get("status", "")
            if status in ("completed", "failed", "canceled"):
                break
            time.sleep(3)
        if status != "completed":
            print(f"FAIL terminal status={status!r}")
            return 1
        print("PASS transcription completed")

        # 5. Result text comes from the fake ASR
        r = client.get(f"/v1/transcriptions/{transcription_id}/result", headers=headers)
        r.raise_for_status()
        text = r.json().get("text") or ""
        if EXPECTED_TEXT not in text:
            print(f"FAIL result text mismatch: {text[:200]!r}")
            return 1
        print(f"PASS result text ({EXPECTED_TEXT!r} found)")
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
