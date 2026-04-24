from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import RequestStage, RequestStatusView


@dataclass(slots=True, frozen=True)
class StartTranscriptionResult:
    transcription_id: str


@dataclass(slots=True, frozen=True)
class InitiateUploadResult:
    upload_id: str
    total_parts: int


_STATUS_TO_STAGE: dict[str, RequestStage] = {
    "uploading": RequestStage.UPLOADING,
    "queued": RequestStage.QUEUED,
    "processing": RequestStage.PROCESSING,
    "partial_available": RequestStage.PARTIAL_AVAILABLE,
    "completed": RequestStage.COMPLETED,
    "failed": RequestStage.FAILED,
    "canceled": RequestStage.CANCELED,
}
_PARTIAL_TEXT_TAIL_CHARS = 3200


class BaleBackendApiClient:
    def __init__(self, *, http_client: httpx.AsyncClient | None = None) -> None:
        settings = get_settings()
        self._base_url = settings.bale_backend_api_base_url.rstrip("/")
        self._timeout = settings.bale_backend_api_timeout_sec
        self._client = http_client or httpx.AsyncClient(timeout=self._timeout)
        self._owns_client = http_client is None

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def initiate_upload(self, *, filename: str, size_bytes: int, user_id: str) -> InitiateUploadResult:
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
        response.raise_for_status()
        body = response.json()
        return InitiateUploadResult(
            upload_id=str(body["upload_id"]),
            total_parts=int(body["total_parts"]),
        )

    async def sign_upload_parts(self, *, upload_id: str, total_parts: int) -> list[dict[str, object]]:
        response = await self._request(
            "POST",
            f"/v1/uploads/{upload_id}/parts/sign",
            json={"part_numbers": list(range(1, total_parts + 1))},
        )
        response.raise_for_status()
        parts = response.json().get("parts", [])
        if not isinstance(parts, list):
            raise RuntimeError("invalid parts/sign response shape")
        return [dict(item) for item in parts]

    async def report_upload_progress(self, *, upload_id: str, uploaded_parts: int) -> None:
        response = await self._request(
            "POST",
            f"/v1/uploads/{upload_id}/progress",
            json={"uploaded_parts": uploaded_parts},
        )
        response.raise_for_status()

    async def complete_upload(
        self,
        *,
        upload_id: str,
        completed_parts: list[dict[str, object]],
    ) -> None:
        response = await self._request(
            "POST",
            f"/v1/uploads/{upload_id}/complete",
            json={"parts": completed_parts},
        )
        response.raise_for_status()

    async def create_transcription(self, *, upload_id: str) -> StartTranscriptionResult:
        response = await self._request(
            "POST",
            "/v1/transcriptions",
            json={
                "upload_id": upload_id,
                "language_hint": "fa",
                "single_speaker_mode": False,
            },
        )
        response.raise_for_status()
        return StartTranscriptionResult(transcription_id=str(response.json()["transcription_id"]))

    async def get_transcription_status(self, *, transcription_id: str) -> RequestStatusView:
        response = await self._request("GET", f"/v1/transcriptions/{transcription_id}")
        response.raise_for_status()
        payload = response.json()

        status_raw = str(payload.get("status", "processing"))
        stage = _STATUS_TO_STAGE.get(status_raw, RequestStage.PROCESSING)
        progress = payload.get("progress") or {}
        updated_at = payload.get("updated_at")
        if isinstance(updated_at, str):
            updated_at_iso = updated_at
        else:
            updated_at_iso = datetime.now(tz=UTC).isoformat()

        partial_preview: str | None = None
        if stage in {
            RequestStage.PROCESSING,
            RequestStage.PARTIAL_AVAILABLE,
            RequestStage.COMPLETED,
            RequestStage.CANCELED,
        }:
            partial_preview = await self._try_get_partial_preview(transcription_id=transcription_id)

        return RequestStatusView(
            transcription_id=transcription_id,
            stage=stage,
            progress_percentage=int(progress.get("progress_percentage", 0)),
            chunk_total=int(progress.get("chunk_total", 0)),
            chunk_done=int(progress.get("chunk_done", 0)),
            chunk_failed=int(progress.get("chunk_failed", 0)),
            partial_preview=partial_preview,
            updated_at_iso=updated_at_iso,
        )

    async def cancel_transcription(self, *, transcription_id: str) -> None:
        response = await self._request("POST", f"/v1/transcriptions/{transcription_id}/cancel")
        response.raise_for_status()

    async def get_transcription_result_text(self, *, transcription_id: str) -> str | None:
        response = await self._request("GET", f"/v1/transcriptions/{transcription_id}/result")
        if response.status_code == 409:
            return None
        response.raise_for_status()
        text = response.json().get("text")
        if isinstance(text, str) and text.strip():
            return text
        return None

    async def _try_get_partial_preview(self, *, transcription_id: str) -> str | None:
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/partial",
            params={"since_revision": 0},
        )
        if response.status_code == 204:
            return None
        response.raise_for_status()
        text = response.json().get("text")
        if not isinstance(text, str) or not text.strip():
            return None
        return text[-_PARTIAL_TEXT_TAIL_CHARS:]

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, object] | None = None,
        params: dict[str, object] | None = None,
    ) -> httpx.Response:
        try:
            return await self._client.request(
                method,
                f"{self._base_url}{path}",
                json=json,
                params=params,
                timeout=self._timeout,
            )
        except httpx.RequestError as exc:
            raise RuntimeError(f"bale backend request failed: {method} {path}") from exc
