"""Shared helpers/constants for the platform command service.

Extracted from ``command_service.py`` so the worker services in
``base.worker_services`` and the command service share one definition
instead of reaching into each other's module namespace.
``command_service`` re-exports these names for existing importers
(bale/telegram worker services).
"""

from __future__ import annotations

from dataclasses import dataclass
import inspect
import logging
from typing import TYPE_CHECKING, Any, Protocol

from sootak.app.bootstrap.billing_adapters import build_billing_service
from sootak.modules.clients.base.contracts import RequestStage
from sootak.modules.transcription.domain.enums import TranscriptionStatus
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.platform.db.session import get_async_session
from sootak.platform.metrics.store import get_metrics_store


if TYPE_CHECKING:
    from sootak.common.config import Settings
    from sootak.modules.clients.base.adapter import BasePlatformAdapterService
    from sootak.modules.clients.base.contracts import AdapterDeliveryPort
    from sootak.modules.clients.base.ingest import BaseAdapterIngestService
    from sootak.modules.clients.base.nav_service import PlatformNavService
    from sootak.modules.clients.base.publisher import PlatformQueuePublisher


logger = logging.getLogger(__name__)


class CommandServiceHost(Protocol):
    """State and cross-cluster methods the PlatformCommandService core provides.

    Mixin clusters (history/account/ai/status/media/nav) are combined into
    PlatformCommandService at runtime; for type checking each mixin inherits
    this host (under TYPE_CHECKING only) so ``self._adapter`` etc. resolve.
    """

    _adapter: BasePlatformAdapterService
    _config: PlatformCommandConfig
    _platform: str
    _publisher: PlatformQueuePublisher
    _settings: Settings
    _nav_service: PlatformNavService
    _ingest_service: BaseAdapterIngestService

    def _platform_user_id(self, chat_id: str) -> str: ...

    async def _check_balance_impl(self, **kwargs: Any) -> Any: ...

    async def _claim_update(self, *, update_key: str | None) -> bool: ...

    async def _send_full_result_text(self, *, chat_id: str, result_text: str) -> None: ...

    async def _resolve_transcription_id(
        self, *, chat_id: str, transcription_id: str | None, update_key: str | None
    ) -> str | None: ...

    def _miniapp_url(
        self, *, chat_id: str, view: str | None = None, transcription_id: str | None = None
    ) -> str: ...

    async def _publish_current_status(
        self, *, chat_id: str, transcription_id: str, force: bool
    ) -> None: ...

    async def _resolve_active_transcription_id(self, *, chat_id: str) -> str | None: ...

    async def _recent_task_summaries(
        self, *, chat_id: str, limit: int
    ) -> list[dict[str, str]]: ...

    async def _running_task_summaries(
        self, *, chat_id: str, limit: int = 5
    ) -> list[dict[str, str]]: ...


if TYPE_CHECKING:
    HostBase = CommandServiceHost
else:
    HostBase = object  # type: ignore[valid-type, assignment]

# One shared metrics store for the whole clients/base cluster (DbMetricsStore
# auto-starts its flusher on first record; separate instances would each
# spawn their own queue/flusher task).
metrics_store = get_metrics_store()


@dataclass(frozen=True)
class PlatformCommandConfig:
    """Per-platform behavior switches for the shared command service."""

    platform: str
    miniapp_url: str
    require_confirmation: bool = True
    ai_in_bot: bool = True
    in_bot_purchase: bool = False
    confirmation_timeout_sec: int = 300
    delivery_flush_interval_sec: float = 0.9
    delivery_flush_claim_ttl_sec: int = 2
    ai_result_poll_interval_sec: float = 2.0
    ai_result_poll_timeout_sec: float = 45.0
    media_download_timeout_sec: float = 600.0
    media_download_retries: int = 4
    media_ingest_failure_cause: FailureCause = FailureCause.BALE_MEDIA_INGEST_FAILED


_TRANSCRIPTION_STAGE_MAP: dict[TranscriptionStatus, RequestStage] = {
    TranscriptionStatus.UPLOADING: RequestStage.UPLOADING,
    TranscriptionStatus.QUEUED: RequestStage.QUEUED,
    TranscriptionStatus.PROCESSING: RequestStage.PROCESSING,
    TranscriptionStatus.PARTIAL_AVAILABLE: RequestStage.PARTIAL_AVAILABLE,
    TranscriptionStatus.COMPLETED: RequestStage.COMPLETED,
    TranscriptionStatus.FAILED: RequestStage.FAILED,
    TranscriptionStatus.CANCELED: RequestStage.CANCELED,
}

_PENDING_TRANSCRIPTION_PREFIX = "pending:"
_RUNNING_STAGES = {
    RequestStage.UPLOADING,
    RequestStage.QUEUED,
    RequestStage.PROCESSING,
    RequestStage.PARTIAL_AVAILABLE,
}
_TERMINAL_STAGES = {
    RequestStage.COMPLETED,
    RequestStage.FAILED,
    RequestStage.CANCELED,
}
_STREAM_SEGMENT_MAX_CHARS = 3500
_STREAM_PLACEHOLDERS = {
    "متن در حال آماده‌سازی است...",
    "هنوز متنی برای نمایش ثبت نشده است.",
}

# Single support contact surfaced by every money-critical / error message.
SUPPORT_CONTACT = "@sootak_support"
_CHUNK_SIZE = 3500


class IngestUserNotifiedError(RuntimeError):
    """Ingest aborted after the user was already shown an actionable message.

    Prevents the generic media-ingest failure path from piling contradictory
    «بارگذاری فایل ناموفق شد» messages on top of a billing/policy rejection
    that has nothing to do with the upload itself.
    """


def _is_pending_transcription_id(value: str | None) -> bool:
    return bool(value and value.startswith(_PENDING_TRANSCRIPTION_PREFIX))



async def send_chunked_text(
    delivery: AdapterDeliveryPort,
    *,
    chat_id: str,
    result_text: str,
    max_chunk: int = _CHUNK_SIZE,
) -> None:
    chunks = [result_text[i : i + max_chunk] for i in range(0, len(result_text), max_chunk)]
    if not chunks:
        return
    if len(chunks) == 1:
        await delivery.send_message(chat_id=chat_id, text=chunks[0], markup=None)
        return
    for idx, part in enumerate(chunks, start=1):
        await delivery.send_message(
            chat_id=chat_id,
            text=f"بخش {idx}/{len(chunks)}\n\n{part}",
            markup=None,
        )



async def _check_balance(
    *,
    platform: str,
    delivery: AdapterDeliveryPort,
    chat_id: str,
    cost_calculator: Any,
    on_error: str = "return",
) -> tuple[int, int, int] | None:
    """Returns (estimated_cost, current_balance, remaining_balance) or None on error."""
    user_id = f"{platform}:{chat_id}"
    async for session in get_async_session():
        try:
            billing_service = build_billing_service(session)
            cost_result = cost_calculator(billing_service)
            estimated_cost = await cost_result if inspect.isawaitable(cost_result) else cost_result
            balance = await billing_service.get_credit_balance(user_id)
            current_balance = int(balance["available_credits"])
            estimated_cost = int(estimated_cost)
            return estimated_cost, current_balance, current_balance - estimated_cost
        except Exception as exc:
            logger.error(f"Error checking feature cost: {exc}")
            await delivery.send_message(
                chat_id=chat_id,
                text="خطا در بررسی اعتبار. لطفاً دوباره تلاش کنید.",
                markup=None,
            )
            if on_error == "raise":
                raise RuntimeError(f"Billing check failed: {exc}")
            return None
    return None
