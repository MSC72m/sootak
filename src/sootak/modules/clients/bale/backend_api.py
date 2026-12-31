"""Bale backend API client — thin platform binding of the shared client."""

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
    "BaleApiRetryPolicy",
    "BaleBackendApiClient",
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
    "TranscriptionPartialDeltaPayload",
    "TranscriptionPartialPayload",
    "TranscriptionProgressPayload",
    "TranscriptionResultPayload",
    "TranscriptionStatusPayload",
    "TranslationResultPayload",
]

BaleApiRetryPolicy = PlatformApiRetryPolicy


def _bale_config() -> PlatformBackendConfig:
    settings = get_settings()
    return PlatformBackendConfig(
        platform="bale",
        base_url=settings.bale_backend_api_base_url,
        timeout_sec=settings.bale_backend_api_timeout_sec,
        internal_secret=settings.bale_bot_token,
        token_endpoint="/v1/internal/auth/bale-token",
        token_header="X-Internal-Bale-Token",
        token_user_id_field="bale_user_id",
        retry_max_attempts=max(1, settings.bale_backend_retry_max_attempts),
        retry_base_delay_sec=settings.bale_backend_retry_base_delay_sec,
        retry_max_delay_sec=settings.bale_backend_retry_max_delay_sec,
    )


class BaleBackendApiClient(PlatformBackendApiClient):
    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient,
        retry_policy: PlatformApiRetryPolicy | None = None,
    ) -> None:
        super().__init__(config=_bale_config(), http_client=http_client, retry_policy=retry_policy)
