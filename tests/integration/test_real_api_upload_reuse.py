from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import time
from urllib import request
from urllib.error import HTTPError, URLError

import pytest


API_BASE_URL = os.getenv("SOOTAK_API_BASE", "http://127.0.0.1:8000")
FIXTURE_PATH = Path(os.getenv("SOOTAK_TEST_FIXTURE", "tests/fixtures/harvard.wav"))
CACHE_DIR = Path("tests/.cache")
CACHE_FILE = CACHE_DIR / "uploaded_fixture.json"
NETWORK_RETRY_ATTEMPTS = int(os.getenv("SOOTAK_NETWORK_RETRY_ATTEMPTS", "5"))
NETWORK_RETRY_BACKOFF_SEC = float(os.getenv("SOOTAK_NETWORK_RETRY_BACKOFF_SEC", "1.5"))


def _fixture_hash(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _load_cache() -> dict[str, str] | None:
    if not CACHE_FILE.exists():
        return None
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_cache(cache: dict[str, str]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=True, indent=2), encoding="utf-8")


def _http_json(method: str, url: str, *, payload: dict | None = None, timeout: int = 30) -> tuple[int, dict]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = request.Request(url, data=data, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            return resp.status, json.loads(body) if body else {}
    except HTTPError as exc:
        body = exc.read().decode("utf-8") if exc.fp else ""
        raise AssertionError(f"{method} {url} failed: {exc.code} {body}") from exc


def _http_put_bytes(url: str, body: bytes, timeout: int = 120) -> tuple[int, dict[str, str]]:
    last_error: Exception | None = None
    for attempt in range(1, NETWORK_RETRY_ATTEMPTS + 1):
        req = request.Request(url, data=body, method="PUT")
        try:
            with request.urlopen(req, timeout=timeout) as resp:
                return resp.status, dict(resp.headers.items())
        except URLError as exc:
            last_error = exc
            if attempt == NETWORK_RETRY_ATTEMPTS:
                break
            time.sleep(NETWORK_RETRY_BACKOFF_SEC * attempt)
    raise AssertionError(f"PUT failed after retries: {last_error}")


def _json_ok(status: int, payload: dict, expected_status: int) -> dict:
    assert status == expected_status, payload
    return payload


def _validate_cache(upload_id: str) -> bool:
    """Return True if the upload session still exists on the server."""
    try:
        _http_json(
            "POST", f"{API_BASE_URL}/v1/uploads/{upload_id}/progress",
            payload={"uploaded_parts": 0},
            timeout=15,
        )
        return True
    except AssertionError:
        return False


def _upload_and_cache(
    fixture_hash: str, fixture_name: str, fixture_size: int
) -> str:
    status, payload = _http_json(
        "POST",
        f"{API_BASE_URL}/v1/uploads/initiate",
        payload={
            "source_channel": "web",
            "filename": fixture_name,
            "content_type": "audio/wav",
            "size_bytes": fixture_size,
        },
        timeout=30,
    )
    initiate = _json_ok(status, payload, 202)
    upload_id = str(initiate["upload_id"])

    total_parts = int(initiate["total_parts"])
    multipart_upload_id = str(initiate["multipart_upload_id"])
    assert total_parts >= 1

    status, payload = _http_json(
        "POST",
        f"{API_BASE_URL}/v1/uploads/{upload_id}/parts/sign",
        payload={"part_numbers": list(range(1, total_parts + 1))},
        timeout=30,
    )
    sign = _json_ok(status, payload, 200)
    part_map = {int(p["part_number"]): str(p["url"]) for p in sign["parts"]}

    part_size = 8 * 1024 * 1024
    completed_parts: list[dict[str, str | int]] = []
    with FIXTURE_PATH.open("rb") as f:
        for part_number in range(1, total_parts + 1):
            body = f.read(part_size)
            assert body, f"empty part body for part {part_number}"
            put_status, put_headers = _http_put_bytes(part_map[part_number], body, timeout=120)
            assert put_status in {200, 201}
            etag = put_headers.get("ETag") or put_headers.get("etag")
            assert etag, f"missing ETag for part {part_number}"
            completed_parts.append({"part_number": part_number, "etag": etag})

            status, payload = _http_json(
                "POST",
                f"{API_BASE_URL}/v1/uploads/{upload_id}/progress",
                payload={"uploaded_parts": part_number},
                timeout=30,
            )
            _json_ok(status, payload, 200)

    status, payload = _http_json(
        "POST",
        f"{API_BASE_URL}/v1/uploads/{upload_id}/complete",
        payload={"parts": completed_parts},
        timeout=30,
    )
    complete = _json_ok(status, payload, 200)
    assert complete["status"] == "uploaded"

    _save_cache(
        {
            "upload_id": upload_id,
            "fixture_hash": fixture_hash,
            "filename": fixture_name,
            "size_bytes": str(fixture_size),
            "multipart_upload_id": multipart_upload_id,
        }
    )
    return upload_id


def _ensure_uploaded_fixture() -> str:
    assert FIXTURE_PATH.exists(), f"fixture not found: {FIXTURE_PATH}"
    fixture_hash = _fixture_hash(FIXTURE_PATH)
    fixture_name = FIXTURE_PATH.name
    fixture_size = FIXTURE_PATH.stat().st_size

    cache = _load_cache()
    if cache and cache.get("fixture_hash") == fixture_hash and cache.get("upload_id"):
        cached_id = str(cache["upload_id"])
        if _validate_cache(cached_id):
            return cached_id

    return _upload_and_cache(fixture_hash, fixture_name, fixture_size)


def test_real_api_upload_and_reuse_flow() -> None:
    try:
        status, payload = _http_json("GET", f"{API_BASE_URL}/health", timeout=15)
    except URLError as exc:
        pytest.skip(f"real API is not reachable at {API_BASE_URL}: {exc}")
    assert status == 200, payload

    upload_id = _ensure_uploaded_fixture()

    status, payload = _http_json(
        "POST",
        f"{API_BASE_URL}/v1/transcriptions",
        payload={"upload_id": upload_id, "language_hint": "fa", "single_speaker_mode": False},
        timeout=30,
    )
    create_1 = _json_ok(status, payload, 202)
    transcription_id_1 = str(create_1["transcription_id"])
    assert create_1["poll"]["status_url"].endswith(transcription_id_1)

    status, payload = _http_json(
        "POST",
        f"{API_BASE_URL}/v1/transcriptions",
        payload={"upload_id": upload_id, "language_hint": "fa", "single_speaker_mode": False},
        timeout=30,
    )
    create_2 = _json_ok(status, payload, 202)
    transcription_id_2 = str(create_2["transcription_id"])

    assert transcription_id_1 == transcription_id_2
