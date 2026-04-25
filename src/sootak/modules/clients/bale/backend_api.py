import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
import random
import time
from typing import cast

import httpx
from pydantic import BaseModel, ConfigDict

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import RequestStage, RequestStatusView
from sootak.platform.metrics.store import get_metrics_store


logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()


@dataclass(slots=True, frozen=True)
class BaleApiRetryPolicy:
    max_attempts: int
    base_delay_sec: float
    max_delay_sec: float


class StartTranscriptionResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    transcription_id: str


class InitiateUploadResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    upload_id: str
    total_parts: int


class SignedPart(BaseModel):
    model_config = ConfigDict(extra="ignore")

    part_number: int
    url: str


class SignPartsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    parts: list[SignedPart]


class TranscriptionProgressPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    progress_percentage: int = 0
    chunk_total: int = 0
    chunk_done: int = 0
    chunk_failed: int = 0


class TranscriptionStatusPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str = "processing"
    progress: TranscriptionProgressPayload = TranscriptionProgressPayload()
    updated_at: str | None = None


class TranscriptionResultPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str | None = None


class TranscriptionPartialPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    revision: int = 0
    text: str | None = None


class TranscriptionPartialDeltaPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    revision: int = 0
    assembled_until_chunk: int = -1
    delta_text: str | None = None
    full_text: str | None = None


_STATUS_TO_STAGE: dict[str, RequestStage] = {
    "uploading": RequestStage.UPLOADING,
    "queued": RequestStage.QUEUED,
    "processing": RequestStage.PROCESSING,
    "partial_available": RequestStage.PARTIAL_AVAILABLE,
    "completed": RequestStage.COMPLETED,
    "failed": RequestStage.FAILED,
    "canceled": RequestStage.CANCELED,
}
_PARTIAL_TEXT_MAX_CHARS = 12000


def _display_progress(
    *,
    stage: RequestStage,
    raw_progress: int,
    chunk_total: int,
    chunk_done: int,
    chunk_failed: int,
) -> int:
    if stage == RequestStage.UPLOADING:
        return 0
    if stage in {RequestStage.QUEUED, RequestStage.PROCESSING, RequestStage.PARTIAL_AVAILABLE}:
        if chunk_total > 0:
            processed = min(chunk_total, max(0, chunk_done + chunk_failed))
            return min(99, 50 + int((processed / chunk_total) * 50))
        return 50
    if stage in {RequestStage.COMPLETED, RequestStage.FAILED, RequestStage.CANCELED}:
        return 100
    return max(0, min(100, raw_progress))


class BaleBackendApiClient:
    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient,
        retry_policy: BaleApiRetryPolicy | None = None,
    ) -> None:
        settings = get_settings()
        self._base_url = settings.bale_backend_api_base_url.rstrip("/")
        self._timeout = settings.bale_backend_api_timeout_sec
        self._client = http_client
        self._retry_policy = retry_policy or BaleApiRetryPolicy(
            max_attempts=max(1, settings.bale_backend_retry_max_attempts),
            base_delay_sec=max(0.05, settings.bale_backend_retry_base_delay_sec),
            max_delay_sec=max(0.05, settings.bale_backend_retry_max_delay_sec),
        )

    async def aclose(self) -> None:
        # Shared lifecycle container owns the injected HTTP client.
        return

    async def initiate_upload(self, *, filename: str, size_bytes: int, user_id: str) -> InitiateUploadResponse:
        payload = {
            "source_channel": "bale",
            "filename": filename,
            "content_type": "audio/ogg",
            "size_bytes": size_bytes,
            "language_hint": "fa",
            "single_speaker_mode": False,
            "user_id": user_id,
        }
        response = await self._request("POST", "/v1/uploads/initiate", json=payload)
        return cast("InitiateUploadResponse", InitiateUploadResponse.model_validate(response.json()))

    async def sign_upload_parts(self, *, upload_id: str, total_parts: int) -> list[SignedPart]:
        response = await self._request(
            "POST",
            f"/v1/uploads/{upload_id}/parts/sign",
            json={"part_numbers": list(range(1, total_parts + 1))},
        )
        body = SignPartsResponse.model_validate(response.json())
        return cast("list[SignedPart]", body.parts)

    async def report_upload_progress(self, *, upload_id: str, uploaded_parts: int) -> None:
        await self._request(
            "POST",
            f"/v1/uploads/{upload_id}/progress",
            json={"uploaded_parts": uploaded_parts},
        )

    async def complete_upload(
        self,
        *,
        upload_id: str,
        completed_parts: list[dict[str, object]],
    ) -> None:
        await self._request(
            "POST",
            f"/v1/uploads/{upload_id}/complete",
            json={"parts": completed_parts},
        )

    async def create_transcription(self, *, upload_id: str) -> StartTranscriptionResponse:
        response = await self._request(
            "POST",
            "/v1/transcriptions",
            json={
                "upload_id": upload_id,
                "language_hint": "fa",
                "single_speaker_mode": False,
            },
        )
        return cast(
            "StartTranscriptionResponse",
            StartTranscriptionResponse.model_validate(response.json()),
        )

    async def get_transcription_status(self, *, transcription_id: str) -> RequestStatusView:
        response = await self._request("GET", f"/v1/transcriptions/{transcription_id}")
        payload = TranscriptionStatusPayload.model_validate(response.json())

        stage = _STATUS_TO_STAGE.get(payload.status, RequestStage.PROCESSING)
        updated_at_iso = payload.updated_at or datetime.now(tz=UTC).isoformat()

        return RequestStatusView(
            transcription_id=transcription_id,
            stage=stage,
            progress_percentage=_display_progress(
                stage=stage,
                raw_progress=int(payload.progress.progress_percentage),
                chunk_total=int(payload.progress.chunk_total),
                chunk_done=int(payload.progress.chunk_done),
                chunk_failed=int(payload.progress.chunk_failed),
            ),
            chunk_total=int(payload.progress.chunk_total),
            chunk_done=int(payload.progress.chunk_done),
            chunk_failed=int(payload.progress.chunk_failed),
            partial_preview=None,
            updated_at_iso=updated_at_iso,
        )

    async def cancel_transcription(self, *, transcription_id: str) -> None:
        started = time.monotonic()
        await self._request("POST", f"/v1/transcriptions/{transcription_id}/cancel")
        await metrics_store.record(
            metric_name="adapter_cancel_latency_ms",
            value=max(0.0, (time.monotonic() - started) * 1000.0),
            tags={"platform": "bale", "result": "ok"},
        )

    async def get_transcription_result_text(self, *, transcription_id: str) -> str | None:
        response = await self._request("GET", f"/v1/transcriptions/{transcription_id}/result")
        if response.status_code == 409:
            return None
        body = TranscriptionResultPayload.model_validate(response.json())
        text = body.text
        if isinstance(text, str) and text.strip():
            return text
        return None

    async def get_transcription_partial_text(
        self,
        *,
        transcription_id: str,
        since_revision: int = 0,
    ) -> tuple[int, str | None]:
        started = time.monotonic()
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/partial",
            params={"since_revision": max(0, since_revision)},
        )
        await metrics_store.record(
            metric_name="adapter_partial_fetch_latency_ms",
            value=max(0.0, (time.monotonic() - started) * 1000.0),
            tags={"platform": "bale", "status": str(response.status_code)},
        )
        if response.status_code == 204:
            return since_revision, None
        body = TranscriptionPartialPayload.model_validate(response.json())
        text = body.text
        if not isinstance(text, str) or not text.strip():
            return body.revision, None
        return body.revision, text[:_PARTIAL_TEXT_MAX_CHARS]

    async def get_transcription_partial_delta(
        self,
        *,
        transcription_id: str,
        since_revision: int = 0,
    ) -> tuple[int, int, str | None, str | None]:
        started = time.monotonic()
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/partial-delta",
            params={"since_revision": max(0, since_revision)},
        )
        await metrics_store.record(
            metric_name="adapter_partial_fetch_latency_ms",
            value=max(0.0, (time.monotonic() - started) * 1000.0),
            tags={"platform": "bale", "status": str(response.status_code), "mode": "delta"},
        )
        if response.status_code == 204:
            return since_revision, -1, None, None
        body = TranscriptionPartialDeltaPayload.model_validate(response.json())
        delta_text = body.delta_text if isinstance(body.delta_text, str) and body.delta_text.strip() else None
        full_text = body.full_text if isinstance(body.full_text, str) and body.full_text.strip() else None
        return body.revision, body.assembled_until_chunk, delta_text, full_text

    async def _try_get_partial_preview(self, *, transcription_id: str) -> str | None:
        started = time.monotonic()
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/partial",
            params={"since_revision": 0},
        )
        await metrics_store.record(
            metric_name="adapter_partial_fetch_latency_ms",
            value=max(0.0, (time.monotonic() - started) * 1000.0),
            tags={"platform": "bale", "status": str(response.status_code)},
        )
        if response.status_code == 204:
            return None
        body = TranscriptionPartialPayload.model_validate(response.json())
        text = body.text
        if not isinstance(text, str) or not text.strip():
            return None
        return text[:_PARTIAL_TEXT_MAX_CHARS]

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, object] | None = None,
        params: dict[str, str | int | float | bool | None] | None = None,
    ) -> httpx.Response:
        delay_sec = self._retry_policy.base_delay_sec
        last_error: Exception | None = None
        url = f"{self._base_url}{path}"

        for attempt in range(1, self._retry_policy.max_attempts + 1):
            try:
                response = await self._client.request(
                    method,
                    url,
                    json=json,
                    params=params,
                    timeout=self._timeout,
                )
            except httpx.RequestError as exc:
                last_error = exc
                if attempt < self._retry_policy.max_attempts:
                    await asyncio.sleep(min(self._retry_policy.max_delay_sec, delay_sec) + random.random() * 0.05)
                    delay_sec = min(self._retry_policy.max_delay_sec, delay_sec * 2)
                    continue
                raise RuntimeError(f"bale backend request failed: {method} {path}") from exc

            if response.status_code < 400:
                return response

            if response.status_code in {429, 500, 502, 503, 504} and attempt < self._retry_policy.max_attempts:
                await asyncio.sleep(min(self._retry_policy.max_delay_sec, delay_sec) + random.random() * 0.05)
                delay_sec = min(self._retry_policy.max_delay_sec, delay_sec * 2)
                continue

            logger.warning(
                "bale backend request failed",
                extra={
                    "trace_id": "n/a",
                    "chat_id": "n/a",
                    "transcription_id": "n/a",
                    "message_id": "n/a",
                    "method": method,
                    "path": path,
                    "status_code": response.status_code,
                },
            )
            response.raise_for_status()

        if last_error is not None:
            raise RuntimeError(f"bale backend request failed: {method} {path}") from last_error
        raise RuntimeError(f"bale backend request failed without context: {method} {path}")
