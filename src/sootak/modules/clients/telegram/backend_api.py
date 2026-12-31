"""Telegram backend API client — thin platform binding of the shared client."""

from __future__ import annotations

import httpx

from sootak.common.config import get_settings
from sootak.modules.clients.base.backend_api import (
    CreateSummaryResponse,
    CreateTasksResponse,
    CreateTranslationResponse,
    InitiateUploadResponse,
    PlatformApiRetryPolicy,
    PlatformBackendApiClient,
    PlatformBackendConfig,
    SignPartsResponse,
    SignedPart,
    StartTranscriptionResponse,
    SummaryResultPayload,
    TasksResultPayload,
    TranscriptionPartialDeltaPayload,
    TranscriptionPartialPayload,
    TranscriptionProgressPayload,
    TranscriptionResultPayload,
    TranscriptionStatusPayload,
    TranslationResultPayload,
)


__all__ = [
    "CreateSummaryResponse",
    "CreateTasksResponse",
    "CreateTranslationResponse",
    "InitiateUploadResponse",
    "PlatformApiRetryPolicy",
    "PlatformBackendConfig",
    "SignPartsResponse",
    "SignedPart",
    "StartTranscriptionResponse",
    "SummaryResultPayload",
    "TasksResultPayload",
    "TelegramApiRetryPolicy",
    "TelegramBackendApiClient",
    "TranscriptionPartialDeltaPayload",
    "TranscriptionPartialPayload",
    "TranscriptionProgressPayload",
    "TranscriptionResultPayload",
    "TranscriptionStatusPayload",
    "TranslationResultPayload",
]

TelegramApiRetryPolicy = PlatformApiRetryPolicy


def _telegram_config() -> PlatformBackendConfig:
    settings = get_settings()
    return PlatformBackendConfig(
        platform="telegram",
        base_url=settings.telegram_backend_api_base_url,
        timeout_sec=settings.telegram_backend_api_timeout_sec,
        internal_secret=settings.telegram_internal_secret or settings.telegram_bot_token,
        token_endpoint="/v1/internal/auth/telegram-token",
        token_header="X-Internal-Telegram-Token",
        token_user_id_field="telegram_user_id",
    )


class TelegramBackendApiClient(PlatformBackendApiClient):
    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient,
        retry_policy: PlatformApiRetryPolicy | None = None,
    ) -> None:
        super().__init__(
            config=_telegram_config(), http_client=http_client, retry_policy=retry_policy
        )
