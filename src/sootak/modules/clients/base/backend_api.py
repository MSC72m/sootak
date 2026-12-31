import asyncio
from collections.abc import Iterator
import contextlib
import contextvars
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
import random
import time

import httpx
from pydantic import BaseModel, ConfigDict

from sootak.modules.clients.base.contracts import (
    AdapterSignedPartPort,
    RequestStage,
    RequestStatusView,
    display_progress,
)
from sootak.platform.metrics.store import get_metrics_store


logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()


# Per-flow platform user/chat identity used to authenticate backend calls that do
# not receive an explicit ``chat_id`` (e.g. the upload chain driven by the
# shared ``BaseAdapterIngestService``, which we do not own). It is set by the
# adapter worker around a bot-origin flow via :meth:`PlatformBackendApiClient.auth_scope`
# and read as an auth fallback. A ``ContextVar`` isolates concurrent flows that
# share the single (injected) HTTP client / API client instance.
_current_user_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "platform_backend_current_user_id",
    default=None,
)


@dataclass(slots=True, frozen=True)
class PlatformApiRetryPolicy:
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


class CreateSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ai_run_id: str
    status: str


class SummaryResultPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str
    text: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class CreateTasksResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ai_run_id: str
    status: str


class TasksResultPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str
    tasks: list[str] | None = None
    text: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class CreateTranslationResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ai_run_id: str
    status: str


class TranslationResultPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str
    text: str | None = None
    error_code: str | None = None
    error_message: str | None = None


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


@dataclass(frozen=True)
class PlatformBackendConfig:
    """Per-platform wiring for :class:`PlatformBackendApiClient`."""

    platform: str
    base_url: str
    timeout_sec: float
    internal_secret: str
    token_endpoint: str
    token_header: str
    token_user_id_field: str
    retry_max_attempts: int = 3
    retry_base_delay_sec: float = 0.2
    retry_max_delay_sec: float = 2.0


class PlatformBackendApiClient:
    def __init__(
        self,
        *,
        config: PlatformBackendConfig,
        http_client: httpx.AsyncClient,
        retry_policy: PlatformApiRetryPolicy | None = None,
    ) -> None:
        self._config = config
        self._base_url = config.base_url.rstrip("/")
        self._timeout = config.timeout_sec
        self._client = http_client
        self._retry_policy = retry_policy or PlatformApiRetryPolicy(
            max_attempts=max(1, config.retry_max_attempts),
            base_delay_sec=config.retry_base_delay_sec,
            max_delay_sec=config.retry_max_delay_sec,
        )
        self._auth_cache: dict[str, str] = {}

    async def aclose(self) -> None:
        # Shared lifecycle container owns the injected HTTP client.
        return

    @contextlib.contextmanager
    def auth_scope(self, chat_id: str) -> Iterator[None]:
        """Bind ``chat_id`` as the current identity for the enclosed flow.

        Backend calls made inside this scope that do not receive an explicit
        ``chat_id`` (notably the upload chain driven by the shared, un-owned
        ``BaseAdapterIngestService``) authenticate as ``{platform}:{chat_id}`` (platform-prefixed). The
        binding is stored in a ``ContextVar`` so it propagates across ``await``
        within the same task while isolating concurrent flows.
        """
        token = _current_user_id.set(chat_id)
        try:
            yield
        finally:
            _current_user_id.reset(token)

    @staticmethod
    def _chat_id_from_user_id(user_id: str | None) -> str | None:
        """Extract the raw platform chat id from a ``{platform}:{chat_id}`` (platform-prefixed) user id."""
        if not user_id:
            return None
        _, _, suffix = user_id.partition(":")
        return suffix or user_id

    def _resolve_auth_chat_id(
        self,
        chat_id: str | None,
        *,
        user_id: str | None = None,
    ) -> str:
        """Resolve the identity used to mint the backend JWT.

        Resolution order: explicit ``chat_id`` argument, then the active
        :meth:`auth_scope` binding, then a ``chat_id`` derived from a
        ``{platform}:{chat_id}`` (platform-prefixed) ``user_id``. Fails closed if none is available so a
        call can never be issued without an owner identity.
        """
        resolved = chat_id or _current_user_id.get() or self._chat_id_from_user_id(user_id)
        if not resolved:
            raise RuntimeError(
                "platform backend call requires an authenticated chat_id; "
                "pass chat_id=... or wrap the flow in auth_scope(chat_id)"
            )
        return resolved

    async def initiate_upload(
        self,
        *,
        filename: str,
        size_bytes: int,
        user_id: str,
        chat_id: str | None = None,
    ) -> InitiateUploadResponse:
        payload: dict[str, object] = {
            "source_channel": self._config.platform,
            "filename": filename,
            "content_type": "audio/ogg",
            "size_bytes": size_bytes,
            "language_hint": "fa",
            "single_speaker_mode": False,
            "user_id": user_id,
        }
        response = await self._request(
            "POST",
            "/v1/uploads/initiate",
            json=payload,
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id, user_id=user_id)),
        )
        return InitiateUploadResponse.model_validate(response.json())

    async def sign_upload_parts(
        self, *, upload_id: str, total_parts: int, chat_id: str | None = None
    ) -> list[AdapterSignedPartPort]:
        response = await self._request(
            "POST",
            f"/v1/uploads/{upload_id}/parts/sign",
            json={"part_numbers": list(range(1, total_parts + 1))},
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )
        body = SignPartsResponse.model_validate(response.json())
        return list(body.parts)

    async def report_upload_progress(
        self, *, upload_id: str, uploaded_parts: int, chat_id: str | None = None
    ) -> None:
        await self._request(
            "POST",
            f"/v1/uploads/{upload_id}/progress",
            json={"uploaded_parts": uploaded_parts},
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )

    async def complete_upload(
        self,
        *,
        upload_id: str,
        completed_parts: list[dict[str, object]],
        chat_id: str | None = None,
    ) -> None:
        await self._request(
            "POST",
            f"/v1/uploads/{upload_id}/complete",
            json={"parts": completed_parts},
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )

    async def create_transcription(
        self, *, upload_id: str, chat_id: str | None = None
    ) -> StartTranscriptionResponse:
        response = await self._request(
            "POST",
            "/v1/transcriptions",
            json={
                "upload_id": upload_id,
                "language_hint": "fa",
                "single_speaker_mode": False,
            },
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )
        return StartTranscriptionResponse.model_validate(response.json())

    async def get_transcription_status(
        self, *, transcription_id: str, chat_id: str | None = None
    ) -> RequestStatusView:
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}",
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )
        payload = TranscriptionStatusPayload.model_validate(response.json())

        stage = _STATUS_TO_STAGE.get(payload.status, RequestStage.PROCESSING)
        updated_at_iso = payload.updated_at or datetime.now(tz=UTC).isoformat()

        return RequestStatusView(
            transcription_id=transcription_id,
            stage=stage,
            progress_percentage=display_progress(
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

    async def cancel_transcription(
        self, *, transcription_id: str, chat_id: str | None = None
    ) -> None:
        started = time.monotonic()
        await self._request(
            "POST",
            f"/v1/transcriptions/{transcription_id}/cancel",
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )
        await metrics_store.record(
            metric_name="adapter_cancel_latency_ms",
            value=max(0.0, (time.monotonic() - started) * 1000.0),
            tags={"platform": self._config.platform, "result": "ok"},
        )

    async def get_transcription_result_text(
        self, *, transcription_id: str, chat_id: str | None = None
    ) -> str | None:
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/result",
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )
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
        chat_id: str | None = None,
    ) -> tuple[int, str | None]:
        started = time.monotonic()
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/partial",
            params={"since_revision": max(0, since_revision)},
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )
        await metrics_store.record(
            metric_name="adapter_partial_fetch_latency_ms",
            value=max(0.0, (time.monotonic() - started) * 1000.0),
            tags={"platform": self._config.platform, "status": str(response.status_code)},
        )
        if response.status_code == 204:
            return since_revision, None
        body = TranscriptionPartialPayload.model_validate(response.json())
        text = body.text
        if not isinstance(text, str) or not text.strip():
            return body.revision, None
        return body.revision, text[:_PARTIAL_TEXT_MAX_CHARS]

    async def create_summary(
        self, *, transcription_id: str, chat_id: str, style: str = "short"
    ) -> str:
        response = await self._request(
            "POST",
            f"/v1/transcriptions/{transcription_id}/summary",
            json={"style": style, "source": "chatbot"},
            headers=await self._auth_headers(chat_id),
        )
        body = CreateSummaryResponse.model_validate(response.json())
        return body.status

    async def get_summary_text(
        self, *, transcription_id: str, chat_id: str, style: str = "short"
    ) -> tuple[str, str | None, str | None, str | None]:
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/summary",
            params={"style": style},
            headers=await self._auth_headers(chat_id),
        )
        body = SummaryResultPayload.model_validate(response.json())
        return body.status, body.text, body.error_code, body.error_message

    async def create_tasks(self, *, transcription_id: str, chat_id: str) -> str:
        response = await self._request(
            "POST",
            f"/v1/transcriptions/{transcription_id}/tasks",
            json={"source": "chatbot"},
            headers=await self._auth_headers(chat_id),
        )
        body = CreateTasksResponse.model_validate(response.json())
        return body.status

    async def get_tasks(
        self, *, transcription_id: str, chat_id: str
    ) -> tuple[str, list[str] | None, str | None, str | None, str | None]:
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/tasks",
            headers=await self._auth_headers(chat_id),
        )
        body = TasksResultPayload.model_validate(response.json())
        return body.status, body.tasks, body.text, body.error_code, body.error_message

    async def create_translation(
        self, *, transcription_id: str, chat_id: str, target_language: str = "en"
    ) -> str:
        response = await self._request(
            "POST",
            f"/v1/transcriptions/{transcription_id}/translation",
            json={"target_language": target_language, "source": "chatbot"},
            headers=await self._auth_headers(chat_id),
        )
        body = CreateTranslationResponse.model_validate(response.json())
        return body.status

    async def get_translation_text(
        self, *, transcription_id: str, chat_id: str, target_language: str = "en"
    ) -> tuple[str, str | None, str | None, str | None]:
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/translation",
            params={"target_language": target_language},
            headers=await self._auth_headers(chat_id),
        )
        body = TranslationResultPayload.model_validate(response.json())
        return body.status, body.text, body.error_code, body.error_message

    async def get_transcription_partial_delta(
        self,
        *,
        transcription_id: str,
        since_revision: int = 0,
        chat_id: str | None = None,
    ) -> tuple[int, int, str | None, str | None]:
        started = time.monotonic()
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/partial-delta",
            params={"since_revision": max(0, since_revision)},
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )
        await metrics_store.record(
            metric_name="adapter_partial_fetch_latency_ms",
            value=max(0.0, (time.monotonic() - started) * 1000.0),
            tags={
                "platform": self._config.platform,
                "status": str(response.status_code),
                "mode": "delta",
            },
        )
        if response.status_code == 204:
            return since_revision, -1, None, None
        body = TranscriptionPartialDeltaPayload.model_validate(response.json())
        delta_text = (
            body.delta_text
            if isinstance(body.delta_text, str) and body.delta_text.strip()
            else None
        )
        full_text = (
            body.full_text if isinstance(body.full_text, str) and body.full_text.strip() else None
        )
        return body.revision, body.assembled_until_chunk, delta_text, full_text

    async def _try_get_partial_preview(
        self, *, transcription_id: str, chat_id: str | None = None
    ) -> str | None:
        started = time.monotonic()
        response = await self._request(
            "GET",
            f"/v1/transcriptions/{transcription_id}/partial",
            params={"since_revision": 0},
            headers=await self._auth_headers(self._resolve_auth_chat_id(chat_id)),
        )
        await metrics_store.record(
            metric_name="adapter_partial_fetch_latency_ms",
            value=max(0.0, (time.monotonic() - started) * 1000.0),
            tags={"platform": self._config.platform, "status": str(response.status_code)},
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
        headers: dict[str, str] | None = None,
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
                    headers=headers,
                    timeout=self._timeout,
                )
            except httpx.RequestError as exc:
                last_error = exc
                if attempt < self._retry_policy.max_attempts:
                    await asyncio.sleep(
                        min(self._retry_policy.max_delay_sec, delay_sec) + random.random() * 0.05
                    )
                    delay_sec = min(self._retry_policy.max_delay_sec, delay_sec * 2)
                    continue
                raise RuntimeError(
                    f"{self._config.platform} backend request failed: {method} {path}"
                ) from exc

            if response.status_code < 400:
                return response

            if (
                response.status_code in {429, 500, 502, 503, 504}
                and attempt < self._retry_policy.max_attempts
            ):
                await asyncio.sleep(
                    min(self._retry_policy.max_delay_sec, delay_sec) + random.random() * 0.05
                )
                delay_sec = min(self._retry_policy.max_delay_sec, delay_sec * 2)
                continue

            logger.warning(
                "platform backend request failed",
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
            raise RuntimeError(
                f"{self._config.platform} backend request failed: {method} {path}"
            ) from last_error
        raise RuntimeError(
            f"{self._config.platform} backend request failed without context: {method} {path}"
        )

    async def _auth_headers(self, chat_id: str) -> dict[str, str]:
        token = self._auth_cache.get(chat_id)
        if token is None:
            response = await self._request(
                "POST",
                self._config.token_endpoint,
                json={self._config.token_user_id_field: chat_id},
                headers={self._config.token_header: self._config.internal_secret},
            )
            token = str(response.json()["token"])
            self._auth_cache[chat_id] = token
        return {"Authorization": f"Bearer {token}"}
