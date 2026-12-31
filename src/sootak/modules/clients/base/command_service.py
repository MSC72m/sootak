"""Shared platform command/worker services for Telegram-clone adapters.

Extracted from the Bale implementation: one parameterized implementation
serves Bale and Telegram. Platform differences live in
:class:`PlatformCommandConfig` (MiniApp URL, confirmation flow, AI/purchase
in bot, download limits) and in thin per-platform subclasses.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import inspect
import io
import logging
import os
import tempfile
from typing import TYPE_CHECKING, Any, cast

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from sqlalchemy import select


if TYPE_CHECKING:
    from sootak.modules.clients.base.adapter import BasePlatformAdapterService
    from sootak.modules.clients.base.contracts import (
        AdapterDeliveryPort,
        AdapterStateStorePort,
    )
    from sootak.modules.transcription.application.contracts import TranscriptionRepository

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.audio_chunking.ffmpeg_analysis import probe_media_duration
from sootak.modules.billing.domain.entities import (
    DowngradeNotAllowedError,
    SubscriptionRequiredError,
)
from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
    HistoryItemSummary,
    NavPageType,
    RequestStage,
    RequestStatusView,
    display_progress,
)
from sootak.modules.clients.base.delivery import PlatformDelivery
from sootak.modules.clients.base.formatter import (
    _WELCOME_TEXT,
    PlatformNavFormatter,
    PlatformStatusFormatter,
    reply_keyboard,
)
from sootak.modules.clients.base.ingest import BaseAdapterIngestService
from sootak.modules.clients.base.nav_service import PlatformNavService
from sootak.modules.clients.base.publisher import PlatformQueuePublisher
from sootak.modules.clients.base.state_store import RedisAdapterStateStore
from sootak.modules.intelligence import TRANSLATION_LANGUAGES
from sootak.modules.transcription.domain.enums import TranscriptionStatus
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.modules.transcription.infrastructure.models import UserModel
from sootak.platform.container.billing_adapters import (
    build_billing_service,
    build_payment_service,
    build_plan_repository,
    build_subscription_repository,
)
from sootak.platform.db.session import get_async_session
from sootak.platform.metrics.store import get_metrics_store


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


class IngestUserNotifiedError(RuntimeError):
    """Ingest aborted after the user was already shown an actionable message.

    Prevents the generic media-ingest failure path from piling contradictory
    «بارگذاری فایل ناموفق شد» messages on top of a billing/policy rejection
    that has nothing to do with the upload itself.
    """


logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()

_CHUNK_SIZE = 3500


def _plan_name_persian(tier: str) -> str:
    """Persian display name for a plan tier."""
    return {"basic": "پایه", "pro": "حرفه‌ای", "enterprise": "سازمانی"}.get(tier, tier)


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


class PlatformOrchestrateWorkerService:
    def __init__(
        self,
        *,
        repository: TranscriptionRepository,
        publisher: Any,
        platform: str = "bale",
    ) -> None:
        self._repository = repository
        detected = platform
        if not isinstance(publisher, PlatformQueuePublisher):
            if hasattr(publisher, "publish_adapter_telegram_delivery"):
                detected = "telegram"
            elif hasattr(publisher, "publish_adapter_bale_delivery"):
                detected = "bale"
            publisher = PlatformQueuePublisher.from_legacy(detected, publisher)
        self._publisher = publisher

    async def handle(self, *, transcription_id: str, chat_id: str, force: bool = False) -> None:
        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            return

        stage = _TRANSCRIPTION_STAGE_MAP[entity.status]
        await self._publisher.publish_delivery(
            transcription_id=entity.id,
            chat_id=chat_id,
            stage=stage,
            progress_percentage=entity.progress_percentage,
            chunk_total=entity.chunk_total,
            chunk_done=entity.chunk_done,
            chunk_failed=entity.chunk_failed,
            partial_preview=(entity.partial_text[-180:] if entity.partial_text else None),
            updated_at_iso=entity.updated_at.astimezone(UTC).isoformat(),
            trace_id=new_id("trc"),
            force=force
            or stage in {RequestStage.COMPLETED, RequestStage.FAILED, RequestStage.CANCELED},
        )


class PlatformDeliveryWorkerService:
    def __init__(
        self,
        *,
        adapter: BasePlatformAdapterService,
        config: PlatformCommandConfig,
    ) -> None:
        self._adapter = adapter
        self._config = config
        self._platform = config.platform
        self._settings = get_settings()

    async def handle(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        stage: RequestStage,
        progress_percentage: int,
        chunk_total: int,
        chunk_done: int,
        chunk_failed: int,
        partial_preview: str | None,
        updated_at_iso: str,
        force: bool = False,
    ) -> str:
        state_store = getattr(self._adapter, "state_store", None)
        if state_store is not None and stage in _RUNNING_STAGES and not force:
            claimed = await state_store.mark_processed_update(
                platform=self._platform,
                update_key=f"flush-window:{chat_id}:{transcription_id}",
                ttl_sec=max(1, self._config.delivery_flush_claim_ttl_sec),
            )
            if not claimed:
                existing = await state_store.get_status_message_id(
                    platform=self._platform,
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                )
                return cast("str", existing or "")
            await asyncio.sleep(max(0.05, self._config.delivery_flush_interval_sec))
            latest = await self._adapter.backend_api.get_transcription_status(
                transcription_id=transcription_id,
                chat_id=chat_id,
            )
            stage = latest.stage
            progress_percentage = latest.progress_percentage
            chunk_total = latest.chunk_total
            chunk_done = latest.chunk_done
            chunk_failed = latest.chunk_failed
            updated_at_iso = latest.updated_at_iso
        if state_store is not None:
            delivery_key = (
                f"delivery:{chat_id}:{transcription_id}:{stage.value}:{progress_percentage}:"
                f"{chunk_done}:{chunk_failed}:{updated_at_iso}"
            )
            claimed = await state_store.mark_processed_update(
                platform=self._platform,
                update_key=delivery_key,
                ttl_sec=3600,
            )
            if not claimed:
                existing = await state_store.get_status_message_id(
                    platform=self._platform,
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                )
                return cast("str", existing or "")
        if state_store is not None:
            await state_store.set_transcription_chat_id(
                platform=self._platform,
                transcription_id=transcription_id,
                chat_id=chat_id,
            )
            if stage in _RUNNING_STAGES:
                await state_store.set_active_transcription_id(
                    platform=self._platform,
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                )
            elif stage in _TERMINAL_STAGES:
                await state_store.set_recent_last_transcription_id(
                    platform=self._platform,
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                )
                active_id = await state_store.get_active_transcription_id(
                    platform=self._platform,
                    chat_id=chat_id,
                )
                if active_id == transcription_id:
                    await state_store.clear_active_transcription_id(
                        platform=self._platform,
                        chat_id=chat_id,
                    )
        view = RequestStatusView(
            transcription_id=transcription_id,
            stage=stage,
            progress_percentage=display_progress(
                stage=stage,
                raw_progress=progress_percentage,
                chunk_total=chunk_total,
                chunk_done=chunk_done,
                chunk_failed=chunk_failed,
            ),
            chunk_total=chunk_total,
            chunk_done=chunk_done,
            chunk_failed=chunk_failed,
            partial_preview=partial_preview,
            updated_at_iso=updated_at_iso,
        )
        message_id = await self._adapter.upsert_status_card(
            chat_id=chat_id,
            view=view,
            force=force,
        )
        if state_store is not None:
            await self._upsert_stream_message(
                chat_id=chat_id,
                transcription_id=transcription_id,
                stage=stage,
                state_store=state_store,
            )
        return message_id

    async def _upsert_stream_message(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        stage: RequestStage,
        state_store: AdapterStateStorePort,
    ) -> None:
        last_revision = await state_store.get_last_stream_revision(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
        )
        since_revision = int(last_revision or 0)
        (
            revision,
            _assembled_until_chunk,
            delta_text,
            full_text,
        ) = await self._adapter.backend_api.get_transcription_partial_delta(
            transcription_id=transcription_id,
            since_revision=since_revision,
            chat_id=chat_id,
        )
        if delta_text is None:
            if stage == RequestStage.UPLOADING:
                stream_text = "متن در حال آماده‌سازی است..."
            elif stage in _RUNNING_STAGES:
                stream_text = "هنوز متنی برای نمایش ثبت نشده است."
            elif stage == RequestStage.FAILED:
                stream_text = (
                    "😔 پردازش این فایل ناموفق بود.\n"
                    "نگران نباش؛ اعتبار مصرفی برمی‌گرده. "
                    f"فایل رو دوباره بفرست یا به پشتیبانی پیام بده: {SUPPORT_CONTACT}"
                )
            elif stage == RequestStage.CANCELED:
                stream_text = "این درخواست لغو شد."
            else:
                return
            await self._upsert_placeholder_stream_message(
                chat_id=chat_id,
                transcription_id=transcription_id,
                stream_text=stream_text,
                state_store=state_store,
            )
            return

        normalized_delta = delta_text.strip()
        if not normalized_delta:
            await state_store.set_last_stream_revision(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                revision=max(since_revision, revision),
            )
            return

        previous_hash = await state_store.get_last_stream_hash(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
        )
        full_stream_hash = hashlib.sha256(
            (full_text or normalized_delta).encode("utf-8")
        ).hexdigest()
        if previous_hash == full_stream_hash:
            await state_store.set_last_stream_revision(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                revision=max(since_revision, revision),
            )
            return
        await self._append_stream_delta(
            chat_id=chat_id,
            transcription_id=transcription_id,
            delta_text=normalized_delta,
            state_store=state_store,
        )
        await state_store.set_last_stream_revision(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
            revision=max(since_revision, revision),
        )
        await state_store.set_last_stream_hash(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
            stream_hash=full_stream_hash,
        )

    async def _upsert_placeholder_stream_message(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        stream_text: str,
        state_store: AdapterStateStorePort,
    ) -> None:
        segment_message_id = await state_store.get_stream_segment_message_id(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
            segment_index=0,
        )
        if segment_message_id is None:
            new_stream_id = await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=stream_text,
                markup=None,
            )
            await state_store.set_stream_message_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                message_id=new_stream_id,
            )
            await state_store.set_stream_segment_message_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                message_id=new_stream_id,
            )
            await state_store.set_stream_segment_chars(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                char_count=len(stream_text),
            )
            await state_store.set_stream_segment_text(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                text=stream_text,
            )
            await state_store.set_stream_segment_count(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                count=1,
            )
            return
        await self._adapter.delivery.edit_message(
            chat_id=chat_id,
            message_id=segment_message_id,
            text=stream_text,
            markup=None,
        )
        await state_store.set_stream_segment_chars(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
            segment_index=0,
            char_count=len(stream_text),
        )
        await state_store.set_stream_segment_text(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
            segment_index=0,
            text=stream_text,
        )

    async def _append_stream_delta(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        delta_text: str,
        state_store: AdapterStateStorePort,
    ) -> None:
        remaining = delta_text.strip()
        if not remaining:
            return

        segment_count = int(
            await state_store.get_stream_segment_count(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
            )
            or 0
        )
        if segment_count <= 0:
            first_body = remaining[:_STREAM_SEGMENT_MAX_CHARS]
            first_message_id = await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=first_body,
                markup=None,
            )
            await state_store.set_stream_message_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                message_id=first_message_id,
            )
            await state_store.set_stream_segment_message_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                message_id=first_message_id,
            )
            await state_store.set_stream_segment_chars(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                char_count=len(first_body),
            )
            await state_store.set_stream_segment_text(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                text=first_body,
            )
            await state_store.set_stream_segment_count(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                count=1,
            )
            remaining = remaining[len(first_body) :].strip()
            segment_count = 1

        while remaining:
            current_index = max(0, segment_count - 1)
            current_message_id = await state_store.get_stream_segment_message_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=current_index,
            )
            current_text = (
                await state_store.get_stream_segment_text(
                    platform=self._platform,
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                    segment_index=current_index,
                )
                or ""
            )
            if current_message_id is not None and current_text:
                if current_text in _STREAM_PLACEHOLDERS:
                    replacement_text = remaining[:_STREAM_SEGMENT_MAX_CHARS]
                    await self._adapter.delivery.edit_message(
                        chat_id=chat_id,
                        message_id=current_message_id,
                        text=replacement_text,
                        markup=None,
                    )
                    await state_store.set_stream_segment_text(
                        platform=self._platform,
                        chat_id=chat_id,
                        transcription_id=transcription_id,
                        segment_index=current_index,
                        text=replacement_text,
                    )
                    await state_store.set_stream_segment_chars(
                        platform=self._platform,
                        chat_id=chat_id,
                        transcription_id=transcription_id,
                        segment_index=current_index,
                        char_count=len(replacement_text),
                    )
                    remaining = remaining[len(replacement_text) :].strip()
                    if not remaining:
                        return
                    continue
                separator = (
                    " "
                    if not current_text.endswith((" ", "\n"))
                    and not remaining.startswith((" ", "\n"))
                    else ""
                )
                appendable = separator + remaining
                if len(current_text) + len(appendable) <= _STREAM_SEGMENT_MAX_CHARS:
                    new_text = current_text + appendable
                    await self._adapter.delivery.edit_message(
                        chat_id=chat_id,
                        message_id=current_message_id,
                        text=new_text,
                        markup=None,
                    )
                    await state_store.set_stream_segment_text(
                        platform=self._platform,
                        chat_id=chat_id,
                        transcription_id=transcription_id,
                        segment_index=current_index,
                        text=new_text,
                    )
                    await state_store.set_stream_segment_chars(
                        platform=self._platform,
                        chat_id=chat_id,
                        transcription_id=transcription_id,
                        segment_index=current_index,
                        char_count=len(new_text),
                    )
                    return

            chunk_body = remaining[:_STREAM_SEGMENT_MAX_CHARS]
            new_message_id = await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=chunk_body,
                markup=None,
            )
            await state_store.set_stream_segment_message_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=segment_count,
                message_id=new_message_id,
            )
            await state_store.set_stream_segment_chars(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=segment_count,
                char_count=len(chunk_body),
            )
            await state_store.set_stream_segment_text(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=segment_count,
                text=chunk_body,
            )
            segment_count += 1
            await state_store.set_stream_segment_count(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                count=segment_count,
            )
            remaining = remaining[len(chunk_body) :].strip()

    async def _send_full_result_text(self, *, chat_id: str, result_text: str) -> None:
        await send_chunked_text(self._adapter.delivery, chat_id=chat_id, result_text=result_text)


class PlatformCommandService:
    def __init__(
        self,
        *,
        adapter: BasePlatformAdapterService,
        config: PlatformCommandConfig,
        publisher: PlatformQueuePublisher,
    ) -> None:
        self._adapter = adapter
        self._config = config
        self._platform = config.platform
        self._publisher = publisher
        self._settings = get_settings()
        self._nav_formatter = PlatformNavFormatter(
            ai_in_bot=config.ai_in_bot, in_bot_purchase=config.in_bot_purchase
        )
        self._nav_service = PlatformNavService(
            platform=self._platform,
            delivery=self._adapter.delivery,
            state_store=self._adapter.state_store,
            formatter=self._nav_formatter,
        )
        self._ingest_service = BaseAdapterIngestService(
            platform=self._platform,
            backend_api=self._adapter.backend_api,
            state_store=self._adapter.state_store,
            publish_orchestrate=self._publisher.publish_orchestrate,
        )

    def _platform_user_id(self, chat_id: str) -> str:
        return f"{self._platform}:{chat_id}"

    async def _check_balance_impl(self, **kwargs: Any) -> Any:
        return await _check_balance(platform=self._platform, **kwargs)

    async def _claim_update(self, *, update_key: str | None) -> bool:
        if not update_key:
            return True
        return bool(
            await self._adapter.state_store.mark_processed_update(
                platform=self._platform,
                update_key=update_key,
            )
        )

    async def _send_full_result_text(self, *, chat_id: str, result_text: str) -> None:
        await send_chunked_text(self._adapter.delivery, chat_id=chat_id, result_text=result_text)

    async def _grant_welcome_credits_if_needed(self, *, chat_id: str) -> None:
        """Grant welcome credits to a user, exactly once.

        Exactly-once is guaranteed by the deterministic ledger idempotency key
        (``welcome:{user_id}``) enforced atomically in the billing service — NOT
        by a check-then-set on ``users.welcome_credits_granted`` (which raced
        under concurrent ``/start`` updates; see BUG-08). We always call the
        idempotent grant and use its return value (``None`` when already granted)
        to decide whether to send the one-time welcome message.
        """
        user_id = self._platform_user_id(chat_id)

        async for session in get_async_session():
            try:
                # Ensure the user row exists (FK target for the balance/ledger).
                result = await session.execute(select(UserModel).where(UserModel.id == user_id))
                user = result.scalar_one_or_none()

                if user is None:
                    user = UserModel(
                        id=user_id,
                        preferred_language="fa",
                        is_active=True,
                        welcome_credits_granted=False,
                    )
                    session.add(user)
                    await session.commit()
                    await session.refresh(user)

                # Idempotent grant: relies on the unique ledger idempotency_key,
                # not a prior read. Returns None when already granted for this user.
                billing_service = build_billing_service(session)
                balance = await billing_service.grant_welcome_credits(user_id)
                if balance is None:
                    return

                # Best-effort UX flag (money correctness does not depend on it).
                if not user.welcome_credits_granted:
                    user.welcome_credits_granted = True
                    await session.commit()

                # Send welcome message
                welcome_amount = self._settings.billing_welcome_credits
                cost_per_minute = self._settings.billing_transcription_cost_per_minute
                equivalent_minutes = welcome_amount / cost_per_minute if cost_per_minute > 0 else 0

                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=(
                        f"🎁 اعتبار هدیه!\n\n"
                        f"به شما {welcome_amount:,} واحد اعتبار هدیه داده شد.\n"
                        f"معادل {equivalent_minutes:.0f} دقیقه رونویسی رایگان!\n\n"
                        f"برای مشاهده موجودی: /balance\n"
                        f"برای خرید اعتبار بیشتر: /plans"
                    ),
                    markup=None,
                )

                logger.info(f"Welcome credits granted to user: {user_id}")
            except Exception as exc:
                logger.error(f"Error granting welcome credits: {exc}")
                # Don't fail the start command if welcome credits fail

    async def start(self, *, chat_id: str) -> None:
        # Grant welcome credits on first interaction
        await self._grant_welcome_credits_if_needed(chat_id=chat_id)

        delivery = self._adapter.delivery
        if isinstance(delivery, PlatformDelivery):
            await delivery.send_message_with_reply_keyboard(
                chat_id=chat_id,
                text=_WELCOME_TEXT,
                keyboard_labels=reply_keyboard(),
                markup=None,
            )
        else:
            await delivery.send_message(
                chat_id=chat_id,
                text=_WELCOME_TEXT,
                markup=None,
            )

    async def help(self, *, chat_id: str) -> None:
        miniapp_line = ""
        if self._config.miniapp_url:
            miniapp_line = "/app - باز کردن اپلیکیشن\n"
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "🤖 راهنمای سوتک\n\n"
                "🎙 کافیه یه ویس یا فایل صوتی بفرستی تا متنش رو تحویل بگیری.\n\n"
                "با دکمه‌های پایین صفحه هم می‌تونی از همه امکانات استفاده کنی:\n\n"
                "🎙 شروع رونویسی — یه فایل صوتی بفرست تا برات متن کنم\n"
                "📂 آرشیو من — رونویسی‌های قبلی و وضعیتشون رو ببین\n"
                "🧠 هوش مصنوعی — خلاصه، ترجمه و استخراج وظایف\n"
                "💳 کیف پول — موجودی، شارژ و خرید پلن\n"
                "❓ راهنما — همین راهنما\n\n"
                "💡 دستورهای میان‌بر:\n"
                "/balance - موجودی اعتبار\n"
                "/plans - خرید پلن و شارژ\n"
                "/history - آرشیو رونویسی‌ها\n"
                "/status - وضعیت آخرین درخواست\n"
                "/cancel - لغو درخواست در حال پردازش\n"
                f"{miniapp_line}"
                "\n📞 سوالی داشتی؟ به پشتیبانی پیام بده:"
                f" {SUPPORT_CONTACT}"
            ),
            markup=None,
        )

    async def history(self, *, chat_id: str) -> None:
        # Same interactive experience regardless of entry point (button vs
        # command) — previously the command sent a dead-end plain-text list.
        items = [
            HistoryItemSummary(
                transcription_id=item["transcription_id"],
                stage_label=item["stage_label"],
                progress=item["progress"],
                snippet=item["snippet"],
            )
            for item in await self._recent_task_summaries(chat_id=chat_id, limit=5)
        ]
        page = PlatformNavFormatter(
            ai_in_bot=self._config.ai_in_bot, in_bot_purchase=self._config.in_bot_purchase
        ).render_history_root(items=items)
        await self._nav_service.show_page(chat_id=chat_id, page=page)

    async def _resolve_active_transcription_id(self, *, chat_id: str) -> str | None:
        active_transcription_id = await self._adapter.state_store.get_active_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
        )
        if active_transcription_id:
            return active_transcription_id

        recent_last = await self._adapter.state_store.get_recent_last_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
        )
        if recent_last:
            return recent_last

        state_store = self._adapter.state_store
        if isinstance(state_store, RedisAdapterStateStore):
            recovered = await state_store.find_latest_transcription_id_for_chat(
                platform=self._platform,
                chat_id=chat_id,
            )
            if recovered:
                await state_store.set_active_transcription_id(
                    platform=self._platform,
                    chat_id=chat_id,
                    transcription_id=recovered,
                )
                return recovered

        return None

    async def _recent_transcription_ids(self, *, chat_id: str, limit: int = 5) -> list[str]:
        ids: list[str] = []
        active = await self._adapter.state_store.get_active_transcription_id(
            platform=self._platform, chat_id=chat_id
        )
        if active and not _is_pending_transcription_id(active):
            ids.append(active)

        recent = await self._adapter.state_store.get_recent_last_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
        )
        if recent and recent not in ids:
            ids.append(recent)

        state_store = self._adapter.state_store
        if isinstance(state_store, RedisAdapterStateStore):
            discovered = await state_store.find_recent_transcription_ids_for_chat(
                platform=self._platform,
                chat_id=chat_id,
                limit=max(limit, 5),
            )
            for transcription_id in discovered:
                if transcription_id not in ids:
                    ids.append(transcription_id)
                if len(ids) >= limit:
                    break
        return ids[:limit]

    async def _recent_task_summaries(self, *, chat_id: str, limit: int) -> list[dict[str, str]]:
        summaries: list[dict[str, str]] = []
        for transcription_id in await self._recent_transcription_ids(
            chat_id=chat_id, limit=max(limit, 6)
        ):
            if _is_pending_transcription_id(transcription_id):
                continue
            try:
                view = await self._adapter.backend_api.get_transcription_status(
                    transcription_id=transcription_id,
                    chat_id=chat_id,
                )
            except Exception:
                continue
            summaries.append(
                {
                    "transcription_id": transcription_id,
                    "stage": view.stage.value,
                    "stage_label": PlatformStatusFormatter.stage_label(view.stage),
                    "progress": f"{view.progress_percentage}%",
                    "snippet": PlatformStatusFormatter.latest_transcript_snippet(
                        view.partial_preview, max_chars=72
                    ),
                }
            )
            if len(summaries) >= limit:
                break
        return summaries

    async def _running_task_summaries(
        self, *, chat_id: str, limit: int = 5
    ) -> list[dict[str, str]]:
        running_values = {stage.value for stage in _RUNNING_STAGES}
        summaries = await self._recent_task_summaries(chat_id=chat_id, limit=max(limit, 8))
        return [item for item in summaries if item["stage"] in running_values][:limit]

    async def settings(self, *, chat_id: str) -> None:
        # /settings stays functional for users who type it, but it is no longer
        # advertised on the main keyboard (an advertised dead-end erodes trust).
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "⚙️ تنظیمات\n\n"
                "فعلاً همین امکانات در دسترسه:\n"
                "• زبان پیش‌فرض رونویسی خودکار تشخیص داده می‌شه.\n"
                "• اعلان‌های اعتبار به‌صورت خودکار ارسال می‌شن.\n\n"
                f"پیشنهادی برای نسخه‌های بعدی؟ بهمون بگو: {SUPPORT_CONTACT}"
            ),
            markup=None,
        )

    async def privacy(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "🔒 حریم خصوصی\n\n"
                "• فایل‌های صوتی فقط برای رونویسی پردازش می‌شن و متنشون فقط به خودت تحویل داده می‌شه.\n"
                "• فایل خام بعد از ۷ روز و خروجی‌ها بعد از ۳۰ روز به‌صورت خودکار حذف می‌شن.\n"
                "• محتوای پیام‌هات برای تبلیغات یا فروش به هیچ شخص ثالثی استفاده نمی‌شه.\n\n"
                f"سوالی دارید؟ {SUPPORT_CONTACT}"
            ),
            markup=None,
        )

    async def balance(self, *, chat_id: str) -> None:
        """Handle /balance command (billing read; purchase lives in MiniApp)."""
        user_id = self._platform_user_id(chat_id)
        try:
            async for session in get_async_session():
                billing_service = build_billing_service(session)
                subscription_repo = build_subscription_repository(session)
                plan_repo = build_plan_repository(session)
                balance_info = await billing_service.get_credit_balance(user_id)
                subscription = await subscription_repo.get_user_subscription(user_id)
                plan_name = "رایگان"
                expiration_text = ""
                current_subscription = bool(
                    subscription and (subscription.is_active() or subscription.is_in_grace_period())
                )
                if current_subscription and subscription is not None:
                    plan = await plan_repo.get_plan(subscription.plan_id)
                    if plan:
                        plan_name = _plan_name_persian(plan.tier.value)
                    if subscription.expires_at:
                        expiration_text = (
                            f"\nتاریخ انقضا: {subscription.expires_at.strftime('%Y/%m/%d')}"
                        )
                spendability_text = (
                    "✅ اعتبار شما قابل استفاده است."
                    if current_subscription
                    else "🔒 اعتبار شما محفوظ است اما تا فعال‌سازی/تمدید پلن قابل استفاده نیست"
                )
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=(
                        "💰 موجودی اعتبار شما\n\n"
                        f"🪙 اعتبار: {balance_info['available_credits']:,} واحد\n"
                        f"⏱ معادل: {balance_info['equivalent_minutes']:.1f} دقیقه\n\n"
                        f"📦 پلن فعلی: {plan_name}{expiration_text}\n\n"
                        f"{spendability_text}"
                    ),
                    markup=DeliveryMarkup(
                        rows=[
                            [DeliveryMarkupButton(label="📊 داشبورد", action="open_app:balance")],
                            [
                                DeliveryMarkupButton(
                                    label="📦 مشاهده پلن‌ها", action="open_app:plans"
                                )
                            ],
                        ]
                    ),
                )
                return
        except Exception as exc:
            logger.error(f"Error handling balance command: {exc}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در دریافت موجودی. لطفا بعدا تلاش کنید.",
                markup=None,
            )

    async def app(self, *, chat_id: str) -> None:
        await self.open_app_view(chat_id=chat_id)

    async def open_app_view(
        self,
        *,
        chat_id: str,
        view: str | None = None,
        transcription_id: str | None = None,
    ) -> None:
        miniapp_url = self._miniapp_url(
            chat_id=chat_id, view=view, transcription_id=transcription_id
        )
        if not miniapp_url:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="مینی‌اپ هنوز فعال نشده است.",
                markup=None,
            )
            return
        if view == "balance":
            heading = "💰 برای مشاهده موجودی و تاریخچه، داشبورد را باز کنید:"
        elif view == "plans":
            heading = "📦 برای مشاهده و خرید پلن‌ها، داشبورد را باز کنید:"
        elif view == "transactions":
            heading = "📊 برای مشاهده تراکنش‌ها، داشبورد را باز کنید:"
        else:
            heading = "📱 برای باز کردن داشبورد کامل:"
        # PlatformDelivery renders http actions as URL buttons; the link is
        # also in the text for plain/recording deliveries.
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=f"{heading}\n\n🚀 {miniapp_url}",
            markup=DeliveryMarkup(
                rows=[[DeliveryMarkupButton(label="📱 باز کردن اپلیکیشن", action=miniapp_url)]]
            ),
        )

    def _miniapp_url(
        self, *, chat_id: str, view: str | None = None, transcription_id: str | None = None
    ) -> str:
        base_url = self._config.miniapp_url.strip()
        if not base_url:
            return ""
        params = [f"user_id={chat_id}"]
        if view:
            params.append(f"view={view}")
        resolved_tid = transcription_id
        if resolved_tid and resolved_tid.startswith(_PENDING_TRANSCRIPTION_PREFIX):
            resolved_tid = None
        if resolved_tid:
            params.append(f"transcription_id={resolved_tid}")
        separator = "&" if "?" in base_url else "?"
        return f"{base_url}{separator}{'&'.join(params)}"

    async def plans(self, *, chat_id: str) -> None:
        """Handle /plans — prices only; purchase deep-links to the MiniApp.

        Bale overrides this with its in-bot purchase flow.
        """
        try:
            async for session in get_async_session():
                plan_repo = build_plan_repository(session)
                plans = await plan_repo.get_all_active_plans()
                if not plans:
                    await self._adapter.delivery.send_message(
                        chat_id=chat_id,
                        text="در حال حاضر پلنی موجود نیست. لطفا بعدا تلاش کنید.",
                        markup=None,
                    )
                    return
                parts = ["📦 پلن‌های موجود\n"]
                for plan in sorted(plans, key=lambda p: p.credits):
                    cost_per_minute = self._settings.billing_transcription_cost_per_minute
                    equivalent_minutes = (
                        plan.credits / cost_per_minute if cost_per_minute > 0 else 0
                    )
                    features = plan.features or {}
                    ai_enabled = features.get("ai_features_enabled", False)
                    parts.append(
                        f"\n🏷 پلن {_plan_name_persian(plan.tier.value)}\n"
                        f"💰 قیمت: {plan.price.amount:,} تومان\n"
                        f"🪙 اعتبار: {plan.credits:,} واحد\n"
                        f"⏱ معادل: حدود {equivalent_minutes:.0f} دقیقه رونویسی\n"
                        + (
                            "✨ ویژگی‌های هوش مصنوعی: فعال ✅\n"
                            if ai_enabled
                            else "✨ ویژگی‌های هوش مصنوعی: ندارد\n"
                        )
                    )
                parts.append("\nبرای خرید یا شارژ، مینی‌اپ سوتک را باز کنید:")
                markup = DeliveryMarkup(
                    rows=[
                        [DeliveryMarkupButton(label="📱 خرید در مینی‌اپ", action="open_app:plans")],
                    ]
                )
                miniapp_url = self._config.miniapp_url.strip()
                if miniapp_url:
                    markup.rows[0][0] = DeliveryMarkupButton(
                        label="📱 خرید در مینی‌اپ", action=miniapp_url
                    )
                    parts.append(f"\n🚀 {miniapp_url}")
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="".join(parts),
                    markup=markup,
                )
                return
        except Exception as exc:
            logger.error(f"Error handling plans command: {exc}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در دریافت پلن‌ها. لطفا بعدا تلاش کنید.",
                markup=None,
            )

    async def handle_nav(
        self, *, chat_id: str, nav_type: str, transcription_id: str | None = None
    ) -> None:
        if nav_type == "root" and transcription_id:
            await self._nav_service.show_result_root(
                chat_id=chat_id, transcription_id=transcription_id
            )
        elif nav_type == "text" and transcription_id:
            await self._nav_service.show_text_page(
                chat_id=chat_id, transcription_id=transcription_id
            )
        elif nav_type == "ai" and transcription_id:
            await self._nav_service.show_ai_page(chat_id=chat_id, transcription_id=transcription_id)
        elif nav_type == "export" and transcription_id:
            await self._nav_service.show_export_page(
                chat_id=chat_id, transcription_id=transcription_id
            )
        elif nav_type == "details" and transcription_id:
            await self._nav_service.show_details_page(
                chat_id=chat_id, transcription_id=transcription_id
            )
        elif nav_type == "history_root":
            items = await self._recent_task_summaries(chat_id=chat_id, limit=5)
            await self._nav_service.show_history_root(
                chat_id=chat_id,
                items=[
                    HistoryItemSummary(
                        transcription_id=item["transcription_id"],
                        stage_label=item["stage_label"],
                        progress=item["progress"],
                        snippet=item["snippet"],
                    )
                    for item in items
                ],
            )
        elif nav_type == "billing":
            await self._nav_service.show_billing_page(chat_id=chat_id)
        elif nav_type == "home":
            # Show the real menu only — previously this ALSO re-sent the full
            # welcome greeting, producing a duplicate message and a fake
            # single-button "menu".
            await self._nav_service.show_home_page(chat_id=chat_id)

    async def handle_nav_history_item(self, *, chat_id: str, transcription_id: str) -> None:
        summaries = await self._recent_task_summaries(chat_id=chat_id, limit=5)
        item = next((s for s in summaries if s["transcription_id"] == transcription_id), None)
        if not item:
            await self._adapter.delivery.send_message(
                chat_id=chat_id, text="درخواست یافت نشد.", markup=None
            )
            return
        summary_item = HistoryItemSummary(
            transcription_id=item["transcription_id"],
            stage_label=item["stage_label"],
            progress=item["progress"],
            snippet=item["snippet"],
        )
        await self._nav_service.show_history_item(
            chat_id=chat_id,
            transcription_id=transcription_id,
            item=summary_item,
        )

    async def send_ai_tools_home(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "🧠 ابزارهای هوشمند سوتک\n\n"
                "بعد از رونویسی یه فایل صوتی، می‌تونی از این ابزارها استفاده کنی:\n\n"
                "📝 خلاصه هوشمند — متن رو برات خلاصه می‌کنم\n"
                "🌍 ترجمه — به هر زبونی که بخوای ترجمه می‌کنم\n"
                "🎯 استخراج وظایف — کارها و وظایف رو از متن استخراج می‌کنم\n\n"
                "اول یه ویس یا فایل صوتی بفرست تا رونویسی کنم؛ بعدش روی کارت نتیجه، "
                "دکمه‌ی «🔮 ابزارهای هوشمند» در دسترسه."
            ),
            markup=None,
        )

    async def new(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="🎙 باشه! یه ویس یا فایل صوتی بفرست تا رونویسیش کنم.",
            markup=None,
        )

    async def on_unrecognized_text(self, *, chat_id: str, text: str) -> None:
        """Fallback for plain text / unknown commands — never stay silent."""
        stripped = (text or "").strip()
        if stripped.startswith("/"):
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=(
                    f"🤔 دستور «{stripped.split()[0]}» رو نمی‌شناسم.\n"
                    "برای دیدن همه‌ی امکانات /help رو بزن."
                ),
                markup=None,
            )
            return
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "🤔 متوجه نشدم!\n"
                "من روی فایل‌های صوتی کار می‌کنم 🎙 — یه ویس بفرست تا متنش رو برات بنویسم.\n"
                "برای دیدن امکانات هم /help یا دکمه‌های پایین صفحه در خدمته."
            ),
            markup=None,
        )

    async def status(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        if transcription_id is None:
            running = await self._running_task_summaries(chat_id=chat_id, limit=5)
            if len(running) > 1:
                rows = [
                    [
                        DeliveryMarkupButton(
                            label=f"{item['stage_label']} • {item['progress']}",
                            action=f"status:{item['transcription_id']}",
                        )
                    ]
                    for item in running
                ]
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="برای مشاهده وضعیت، درخواست موردنظر را انتخاب کنید:",
                    markup=DeliveryMarkup(rows=rows),
                )
                return
            if len(running) == 1:
                transcription_id = running[0]["transcription_id"]
            else:
                recent = await self._recent_task_summaries(chat_id=chat_id, limit=1)
                if recent:
                    item = recent[0]
                    await self._adapter.delivery.send_message(
                        chat_id=chat_id,
                        text=(
                            "درخواست فعالی پیدا نشد.\n"
                            f"آخرین وضعیت: {item['stage_label']} • {item['progress']}\n"
                            f"آخرین بخش متن: {item['snippet']}"
                        ),
                        markup=None,
                    )
                    return
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="درخواست فعالی پیدا نشد. یک فایل جدید ارسال کنید.",
                    markup=None,
                )
                return

        assert transcription_id is not None
        if _is_pending_transcription_id(transcription_id):
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="فایل دریافت شده و در صف بارگذاری است. چند ثانیه بعد دوباره /status را بزنید.",
                markup=None,
            )
            return
        await self._publish_current_status(
            chat_id=chat_id, transcription_id=transcription_id, force=True
        )

    async def show_result(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        if transcription_id is None:
            transcription_id = await self._resolve_active_transcription_id(chat_id=chat_id)
        if not transcription_id:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="درخواست فعالی پیدا نشد.",
                markup=None,
            )
            return
        text = await self._adapter.backend_api.get_transcription_result_text(
            transcription_id=transcription_id,
            chat_id=chat_id,
        )
        if not text:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="متن کامل هنوز آماده نیست.",
                markup=None,
            )
            return
        await self._send_full_result_text(chat_id=chat_id, result_text=text)

    async def _resolve_transcription_id(
        self,
        *,
        chat_id: str,
        transcription_id: str | None,
        update_key: str | None,
    ) -> str | None:
        if not await self._claim_update(update_key=update_key):
            return None
        if transcription_id is None:
            transcription_id = await self._resolve_active_transcription_id(chat_id=chat_id)
        if not transcription_id:
            await self._adapter.delivery.send_message(
                chat_id=chat_id, text="درخواستی پیدا نشد.", markup=None
            )
            return None
        return transcription_id

    async def show_summary(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        transcription_id = await self._resolve_transcription_id(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=update_key,
        )
        if not transcription_id:
            return
        await self._show_ai_confirmation(
            chat_id=chat_id,
            transcription_id=transcription_id,
            feature_type="summary",
            feature_label="خلاصه‌سازی",
        )

    async def show_tasks(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        transcription_id = await self._resolve_transcription_id(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=update_key,
        )
        if not transcription_id:
            return
        await self._show_ai_confirmation(
            chat_id=chat_id,
            transcription_id=transcription_id,
            feature_type="tasks",
            feature_label="استخراج وظایف",
        )

    async def show_translation_languages(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        transcription_id = await self._resolve_transcription_id(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=update_key,
        )
        if not transcription_id:
            return
        rows = []
        row = []
        for code, name in TRANSLATION_LANGUAGES.items():
            row.append(
                DeliveryMarkupButton(label=name, action=f"translate_lang:{transcription_id}:{code}")
            )
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append(
            [DeliveryMarkupButton(label="❌ انصراف", action=f"translate_cancel:{transcription_id}")]
        )

        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="زبان مقصد را انتخاب کنید:",
            markup=DeliveryMarkup(rows=rows),
        )

    async def _show_ai_confirmation(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        feature_type: str,
        feature_label: str,
        target_language: str | None = None,
    ) -> None:
        result = await self._check_balance_impl(
            delivery=self._adapter.delivery,
            chat_id=chat_id,
            cost_calculator=lambda bs: bs.calculate_ai_feature_cost(feature_type),
        )
        if result is None:
            return
        estimated_cost, current_balance, remaining_balance = result

        if remaining_balance < 0:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=(
                    f"هزینه {feature_label}: {estimated_cost:,} واحد اعتبار\n"
                    f"موجودی فعلی: {current_balance:,} واحد\n\n"
                    "⚠️ اعتبار کافی ندارید!\n"
                    "لطفاً ابتدا اعتبار خریداری کنید: /balance"
                ),
                markup=None,
            )
            return

        confirmation_id = new_id("aic")

        await self._adapter.state_store.set_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
            data={
                "feature_type": feature_type,
                "transcription_id": transcription_id,
                "target_language": target_language,
                "estimated_cost": estimated_cost,
            },
        )

        markup = DeliveryMarkup(
            rows=[
                [
                    DeliveryMarkupButton(label="✅ تایید", action=f"ai_confirm:{confirmation_id}"),
                    DeliveryMarkupButton(label="❌ لغو", action=f"ai_cancel:{confirmation_id}"),
                ],
            ]
        )

        text = (
            f"گزارش هزینه {feature_label}:\n"
            f"هزینه نهایی پس از تکمیل: {estimated_cost:,} واحد اعتبار\n"
            f"موجودی فعلی: {current_balance:,} واحد\n"
            f"موجودی پس از پردازش: {remaining_balance:,} واحد\n\n"
            "بعد از تایید، نتیجه به صورت خودکار ارسال می‌شود.\n"
            "آیا ادامه می‌دهید؟"
        )
        await self._adapter.delivery.send_message(chat_id=chat_id, text=text, markup=markup)

    def _ai_result_check_action(
        self,
        *,
        transcription_id: str,
        feature_type: str,
        target_language: str | None = None,
    ) -> str:
        action = f"check_ai:{transcription_id}:{feature_type}"
        if target_language:
            action += f":{target_language}"
        return action

    def _ai_feature_result_label(
        self, *, feature_type: str, target_language: str | None = None
    ) -> str:
        if feature_type == "summary":
            return "خلاصه"
        if feature_type == "tasks":
            return "وظایف"
        if feature_type == "translation":
            if target_language:
                lang_name = TRANSLATION_LANGUAGES.get(target_language, target_language)
                return f"ترجمه به {lang_name}"
            return "ترجمه"
        return "درخواست"

    def _result_receipt_markup(self, *, transcription_id: str, feature_type: str) -> DeliveryMarkup:
        redo_action = f"{feature_type}:{transcription_id}"
        return DeliveryMarkup(
            rows=[
                [
                    DeliveryMarkupButton(label="🔄 درخواست دوباره", action=redo_action),
                    # The target really is the status/details card — label it
                    # accordingly (it used to promise the text and show metadata).
                    DeliveryMarkupButton(
                        label="🔙 بازگشت به جزئیات", action=f"status:{transcription_id}"
                    ),
                ],
            ]
        )

    def _render_ai_failure_text(
        self,
        *,
        feature_label: str,
        error_code: str | None,
        error_message: str | None,
    ) -> str:
        if error_code == "invalid_model_output":
            return f"{feature_label} این بار با خطای پردازش مدل روبه‌رو شد. لطفاً دوباره تلاش کنید."
        if error_message:
            return f"{feature_label} ناموفق بود.\n\nجزئیات: {error_message}"
        return f"{feature_label} ناموفق بود. لطفاً دوباره تلاش کنید."

    async def _poll_and_send_ai_result(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        feature_type: str,
        target_language: str | None = None,
    ) -> bool:
        # Adaptive deadline: a long transcript's summary needs many serial LLM
        # section calls; a fixed 45s expired long before the work finished and
        # left the user manually re-polling despite the "خودکار می‌فرستم" promise.
        transcript_chars = 0
        try:
            t = await self._adapter.backend_api.get_transcription_status(
                transcription_id=transcription_id, chat_id=chat_id
            )
            _ = t
            transcript_chars = len(getattr(t, "partial_preview", None) or "")
        except Exception:
            pass
        base_timeout = max(1.0, self._config.ai_result_poll_timeout_sec)
        adaptive_timeout = min(600.0, base_timeout + transcript_chars / 50.0)
        deadline = asyncio.get_running_loop().time() + adaptive_timeout
        interval = max(0.5, self._config.ai_result_poll_interval_sec)
        feature_label = self._ai_feature_result_label(
            feature_type=feature_type, target_language=target_language
        )
        progress_msg_id = await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=f"⏳ {feature_label} در حال پردازش...",
            markup=None,
        )
        dot_count = 0
        while True:
            outcome = await self.check_ai_result(
                chat_id=chat_id,
                transcription_id=transcription_id,
                feature_type=feature_type,
                target_language=target_language,
                send_pending=False,
            )
            if outcome == "delivered":
                try:
                    await self._adapter.delivery.edit_message(
                        chat_id=chat_id,
                        message_id=progress_msg_id,
                        text=f"✅ {feature_label} آماده شد.",
                    )
                except Exception:
                    pass
                return True
            if outcome == "failed":
                # A backend/model failure must not be celebrated as success.
                try:
                    await self._adapter.delivery.edit_message(
                        chat_id=chat_id,
                        message_id=progress_msg_id,
                        text=f"❌ {feature_label} با خطا مواجه شد.",
                        markup=None,
                    )
                except Exception:
                    pass
                return False
            if asyncio.get_running_loop().time() >= deadline:
                check_action = self._ai_result_check_action(
                    transcription_id=transcription_id,
                    feature_type=feature_type,
                    target_language=target_language,
                )
                markup = DeliveryMarkup(
                    rows=[[DeliveryMarkupButton(label="بررسی نتیجه", action=check_action)]]
                )
                try:
                    await self._adapter.delivery.edit_message(
                        chat_id=chat_id,
                        message_id=progress_msg_id,
                        text=(
                            f"{feature_label} هنوز آماده نشده است (برای متن‌های طولانی بیشتر طول می‌کشد).\n"
                            "اگر خواستید، با دکمه زیر دوباره بررسی می‌کنم."
                        ),
                        markup=markup,
                    )
                except Exception:
                    pass
                return False
            dot_count = (dot_count + 1) % 4
            try:
                await self._adapter.delivery.edit_message(
                    chat_id=chat_id,
                    message_id=progress_msg_id,
                    text=f"⏳ {feature_label} در حال پردازش{'.' * dot_count}",
                )
            except Exception:
                pass
            await asyncio.sleep(interval)

    async def handle_ai_confirm(
        self,
        *,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        data = await self._adapter.state_store.get_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        if not data:
            # Expired ✅ tap: explicit feedback instead of a silent dead button.
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="⌛ این درخواست منقضی شده. از کارت نتیجه دوباره اقدام کن.",
                markup=None,
            )
            return

        await self._adapter.state_store.delete_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )

        transcription_id = data["transcription_id"]
        feature_type = data["feature_type"]
        target_language = data.get("target_language")

        try:
            if feature_type == "summary":
                await self._adapter.backend_api.create_summary(
                    transcription_id=transcription_id,
                    chat_id=chat_id,
                    style="short",
                )
            elif feature_type == "tasks":
                await self._adapter.backend_api.create_tasks(
                    transcription_id=transcription_id,
                    chat_id=chat_id,
                )
            elif feature_type == "translation":
                await self._adapter.backend_api.create_translation(
                    transcription_id=transcription_id,
                    chat_id=chat_id,
                    target_language=target_language or "en",
                )
            else:
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="نوع درخواست نامعتبر است.",
                    markup=None,
                )
                return
        except Exception:
            logger.exception(f"Failed to create AI run for chat_id={chat_id}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در ایجاد درخواست. لطفاً دوباره تلاش کنید.",
                markup=None,
            )
            return

        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                f"{self._ai_feature_result_label(feature_type=feature_type, target_language=target_language)} ثبت شد.\n"
                "در حال پردازش هستم و نتیجه را خودکار همینجا می‌فرستم."
            ),
            markup=None,
        )
        await self._poll_and_send_ai_result(
            chat_id=chat_id,
            transcription_id=transcription_id,
            feature_type=feature_type,
            target_language=target_language,
        )

    async def handle_ai_cancel(
        self,
        *,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        existed = await self._adapter.state_store.get_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        await self._adapter.state_store.delete_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        # Acknowledge on the thread so the ✅/❌ buttons don't linger as
        # seemingly-live dead taps.
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "لغو شد ❌"
                if existed
                else "⌛ این درخواست منقضی شده. از کارت نتیجه دوباره اقدام کن."
            ),
            markup=None,
        )

    async def check_ai_result(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        feature_type: str,
        target_language: str | None = None,
        send_pending: bool = True,
    ) -> str:
        """Return "delivered" | "pending" | "failed" (three-state).

        A bool collapsed backend errors and unknown feature types into
        ``True`` (= delivered), so the poll loop celebrated failures with a
        green checkmark.
        """
        handlers = {
            "summary": (
                "get_summary_text",
                {"style": "short"},
                "خلاصه",
                "خلاصه هنوز آماده نشده است.",
            ),
            "tasks": (
                "get_tasks",
                {},
                "وظایف استخراج شده",
                "وظایف هنوز آماده نشده است.",
            ),
            "translation": (
                "get_translation_text",
                {"target_language": target_language or "en"},
                self._ai_feature_result_label(
                    feature_type="translation", target_language=target_language
                ),
                f"{self._ai_feature_result_label(feature_type='translation', target_language=target_language)} هنوز آماده نشده است.",
            ),
        }
        entry = handlers.get(feature_type)
        if not entry:
            await self._adapter.delivery.send_message(
                chat_id=chat_id, text="نوع درخواست نامعتبر است.", markup=None
            )
            return "failed"

        method_name, extra_kwargs, label_done, label_pending = entry
        try:
            api_method = getattr(self._adapter.backend_api, method_name)
            result = await api_method(
                transcription_id=transcription_id, chat_id=chat_id, **extra_kwargs
            )
        except Exception:
            logger.exception(f"Failed to check AI result for chat_id={chat_id}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در بررسی نتیجه. لطفاً دوباره تلاش کنید.",
                markup=None,
            )
            return "failed"

        if feature_type == "tasks":
            tasks_status, tasks, tasks_text, error_code, error_message = result
            if tasks_status == "completed":
                rendered = tasks_text or "\n".join(f"- {task}" for task in (tasks or []))
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=f"{label_done}:\n\n{rendered or 'موردی پیدا نشد.'}",
                    markup=self._result_receipt_markup(
                        transcription_id=transcription_id, feature_type=feature_type
                    ),
                )
                return "delivered"
            if tasks_status == "failed":
                retry_action = self._ai_result_check_action(
                    transcription_id=transcription_id,
                    feature_type=feature_type,
                    target_language=target_language,
                )
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=self._render_ai_failure_text(
                        feature_label=label_done,
                        error_code=error_code,
                        error_message=error_message,
                    ),
                    markup=DeliveryMarkup(
                        rows=[[DeliveryMarkupButton(label="بررسی دوباره", action=retry_action)]]
                    ),
                )
                return "failed"
        else:
            status, text, error_code, error_message = result
            if status == "completed" and not (text or "").strip():
                # A finished run with empty output is a failure the user must
                # hear about — it used to look eternally "not ready yet".
                status, error_code, error_message = "failed", "empty_output", None
            if status == "completed" and text:
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=f"{label_done}:\n\n{text}",
                    markup=self._result_receipt_markup(
                        transcription_id=transcription_id, feature_type=feature_type
                    ),
                )
                return "delivered"
            if status == "failed":
                retry_action = self._ai_result_check_action(
                    transcription_id=transcription_id,
                    feature_type=feature_type,
                    target_language=target_language,
                )
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=self._render_ai_failure_text(
                        feature_label=label_done,
                        error_code=error_code,
                        error_message=error_message,
                    ),
                    markup=DeliveryMarkup(
                        rows=[[DeliveryMarkupButton(label="بررسی دوباره", action=retry_action)]]
                    ),
                )
                return "failed"

        if not send_pending:
            return "pending"

        check_action = self._ai_result_check_action(
            transcription_id=transcription_id,
            feature_type=feature_type,
            target_language=target_language,
        )
        markup = DeliveryMarkup(
            rows=[[DeliveryMarkupButton(label="بررسی دوباره", action=check_action)]]
        )
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=label_pending,
            markup=markup,
        )
        return "pending"

    async def handle_translation_language_selected(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        lang: str,
    ) -> None:
        lang_name = TRANSLATION_LANGUAGES.get(lang, lang)
        await self._show_ai_confirmation(
            chat_id=chat_id,
            transcription_id=transcription_id,
            feature_type="translation",
            feature_label=f"ترجمه به {lang_name}",
            target_language=lang,
        )

    async def send_error_message(self, *, chat_id: str, text: str) -> None:
        await self._adapter.delivery.send_message(chat_id=chat_id, text=text, markup=None)

    async def open_app(self, *, chat_id: str, update_key: str | None = None) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        await self.app(chat_id=chat_id)

    async def send_oversized_media_message(self, *, chat_id: str, max_upload_bytes: int) -> None:
        """Persian rejection for media over the platform ingest ceiling."""
        max_mb = max_upload_bytes / (1024 * 1024)
        miniapp_url = self._config.miniapp_url.strip()
        lines = [
            "حجم فایل ارسالی بیش از حد مجاز ارسال از تلگرام است.",
            f"حداکثر حجم قابل قبول {max_mb:.0f} مگابایت است.",
            "برای فایل‌های بزرگ‌تر، از مینی‌اپ سوتک (/app) استفاده کنید؛ "
            "آنجا می‌توانید فایل را مستقیم بارگذاری کنید.",
        ]
        markup: DeliveryMarkup | None = None
        if miniapp_url:
            full_url = self._miniapp_url(chat_id=chat_id, view="upload")
            lines.append(f"\n🚀 {full_url}")
            markup = DeliveryMarkup(
                rows=[[DeliveryMarkupButton(label="📱 آپلود در مینی‌اپ", action=full_url)]]
            )
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="\n".join(lines),
            markup=markup,
        )

    async def enqueue_media_ingest(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
        update_key: str | None = None,
    ) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        pending_id = f"{_PENDING_TRANSCRIPTION_PREFIX}{new_id('ing')}"
        await self._adapter.state_store.set_active_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=pending_id,
        )
        uploading_view = RequestStatusView(
            transcription_id=pending_id,
            stage=RequestStage.UPLOADING,
            progress_percentage=0,
            chunk_total=0,
            chunk_done=0,
            chunk_failed=0,
            partial_preview=None,
            updated_at_iso=datetime.now(tz=UTC).isoformat(),
        )
        await self._adapter.upsert_status_card(chat_id=chat_id, view=uploading_view, force=True)
        stream_message_id = await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="متن در حال آماده‌سازی است...",
            markup=None,
        )
        await self._adapter.state_store.set_stream_message_id(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=pending_id,
            message_id=stream_message_id,
        )
        await self._publisher.publish_media_ingest(
            chat_id=chat_id,
            file_id=file_id,
            filename=filename,
            file_size_bytes=file_size_bytes,
            trace_id=new_id("trc"),
        )

    async def cancel(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        if transcription_id is None:
            running = await self._running_task_summaries(chat_id=chat_id, limit=5)
            if len(running) > 1:
                rows = [
                    [
                        DeliveryMarkupButton(
                            label=f"{item['stage_label']} • {item['progress']}",
                            action=f"cancel:{item['transcription_id']}",
                        )
                    ]
                    for item in running
                ]
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="برای لغو، درخواست موردنظر را انتخاب کنید:",
                    markup=DeliveryMarkup(rows=rows),
                )
                return
            if len(running) == 1:
                transcription_id = running[0]["transcription_id"]
            else:
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="درخواست فعالی برای لغو وجود ندارد.",
                    markup=None,
                )
                return
        assert transcription_id is not None
        if _is_pending_transcription_id(transcription_id):
            canceled_view = RequestStatusView(
                transcription_id=transcription_id,
                stage=RequestStage.CANCELED,
                progress_percentage=100,
                chunk_total=0,
                chunk_done=0,
                chunk_failed=0,
                partial_preview=None,
                updated_at_iso=datetime.now(tz=UTC).isoformat(),
            )
            await self._adapter.upsert_status_card(
                chat_id=chat_id,
                view=canceled_view,
                force=True,
            )
            await self._adapter.state_store.set_recent_last_transcription_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
            )
            await self._adapter.state_store.clear_active_transcription_id(
                platform=self._platform, chat_id=chat_id
            )
            return
        await self._adapter.backend_api.cancel_transcription(
            transcription_id=transcription_id,
            chat_id=chat_id,
        )
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="درخواست لغو شد، در حال اعمال...",
            markup=None,
        )
        await self._publish_current_status(
            chat_id=chat_id, transcription_id=transcription_id, force=True
        )

    async def ingest_voice(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
    ) -> str:
        delivery = self._adapter.delivery
        bot = getattr(delivery, "bot", None)
        audio_bytes = await self._download_file_bytes(
            bot=bot,
            file_id=file_id,
            file_size_bytes=file_size_bytes,
        )

        # Extract audio duration for cost estimation
        duration_sec = 0.0
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".audio") as tmp_file:
                tmp_file.write(audio_bytes)
                tmp_path = tmp_file.name

            try:
                duration_sec = probe_media_duration(
                    tmp_path,
                    ffprobe_binary=self._settings.asr_ffprobe_binary,
                )
            finally:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
        except Exception as exc:
            logger.warning(f"Failed to extract audio duration: {exc}")
            # Continue without duration - will use default estimation

        if not self._config.require_confirmation:
            return await self._start_transcription_from_bytes(
                chat_id=chat_id, filename=filename, audio_bytes=audio_bytes
            )

        # Calculate estimated cost and get user balance
        _ = UserModel  # Ensure the shared users table is registered in SQLAlchemy metadata.
        result = await self._check_balance_impl(
            delivery=self._adapter.delivery,
            chat_id=chat_id,
            cost_calculator=(
                lambda bs: bs.calculate_transcription_cost(duration_sec) if duration_sec > 0 else 10
            ),
            on_error="raise",
        )
        assert result is not None  # on_error="raise" guarantees non-None
        estimated_cost, current_balance, remaining_balance = result

        if remaining_balance < 0:
            insufficient_minutes = duration_sec / 60.0 if duration_sec > 0 else 1.0
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=(
                    f"😔 اعتبار کافی نداری!\n\n"
                    f"⏱ مدت فایل: حدود {insufficient_minutes:.1f} دقیقه\n"
                    f"💰 هزینه لازم: {estimated_cost:,} واحد (موجودی فعلی: {current_balance:,})\n\n"
                    "برای شارژ، /plans یا دکمه‌ی «💳 کیف پول» رو بزن."
                ),
                markup=None,
            )
            raise IngestUserNotifiedError("Insufficient credits for transcription")

        estimated_minutes = duration_sec / 60.0 if duration_sec > 0 else 1.0

        # Cost confirmation (PRODUCT DECISION): always show the estimate and
        # require an explicit opt-in before spending credits — the user stays
        # in control of every charge.
        confirmation_text = (
            f"📊 برآورد هزینه رونویسی\n\n"
            f"⏱ مدت زمان: حدود {estimated_minutes:.1f} دقیقه\n"
            f"💰 هزینه تخمینی: {estimated_cost:,} واحد اعتبار\n"
            f"💳 موجودی فعلی: {current_balance:,} واحد\n"
            f"📉 موجودی پس از پردازش: {max(0, remaining_balance):,} واحد\n\n"
            "رونویسی شروع شود؟"
        )

        confirmation_id = new_id("cnf")
        await self._adapter.state_store.set_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
            data={
                "file_id": file_id,
                "filename": filename,
                "audio_bytes_size": len(audio_bytes),
                "duration_sec": duration_sec,
                "estimated_cost": estimated_cost,
            },
        )
        await self._adapter.state_store.set_pending_audio_bytes(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
            audio_bytes=audio_bytes,
        )

        markup = DeliveryMarkup(
            rows=[
                [
                    DeliveryMarkupButton(
                        label="✅ ادامه", action=f"confirm_proceed:{confirmation_id}"
                    ),
                    DeliveryMarkupButton(
                        label="❌ لغو", action=f"confirm_cancel:{confirmation_id}"
                    ),
                ],
            ]
        )
        await self._adapter.delivery.send_message(
            chat_id=chat_id, text=confirmation_text, markup=markup
        )

        timeout_sec = self._config.confirmation_timeout_sec
        await self._adapter.state_store.set_confirmation_timeout(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
            timeout_sec=timeout_sec,
        )

        return f"pending:{confirmation_id}"

    async def _start_transcription_from_bytes(
        self, *, chat_id: str, filename: str, audio_bytes: bytes
    ) -> str:
        """Upload ``audio_bytes`` and create the transcription job.

        Shared by the direct voice flow and the legacy cost-confirmation path.
        """
        pending_id = await self._adapter.state_store.get_active_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
        )

        # The upload chain runs through the shared BaseAdapterIngestService,
        # which issues the initiate/sign/progress/complete/create calls without
        # an explicit chat_id. Bind the platform identity for the whole flow so each
        # of those Task-24-protected endpoints receives the owner's JWT.
        with self._adapter.backend_api.auth_scope(chat_id):
            transcription_id = await self._ingest_service.create_transcription_from_audio_bytes(
                chat_id=chat_id,
                filename=filename,
                audio_bytes=audio_bytes,
            )
        assert transcription_id is not None

        if _is_pending_transcription_id(pending_id):
            assert pending_id is not None
            await self._migrate_pending_delivery_state(
                chat_id=chat_id,
                pending_transcription_id=pending_id,
                transcription_id=transcription_id,
            )

        await self._publish_current_status(
            chat_id=chat_id,
            transcription_id=transcription_id,
            force=True,
        )

        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="✅ پردازش شروع شد...",
            markup=None,
        )

        return transcription_id

    async def handle_confirmation_proceed(
        self,
        *,
        chat_id: str,
        confirmation_id: str,
    ) -> str | None:
        """Handle a legacy ✅ ادامه tap on an old cost-confirmation message.

        New voices start automatically (see :meth:`ingest_voice`); this path
        only serves buttons still on screen. An expired/unknown confirmation
        now gets explicit feedback instead of a silent no-op.
        """
        confirmation_data = await self._adapter.state_store.get_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        if not confirmation_data:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="⌛ این درخواست منقضی شده. فایل صوتی رو دوباره بفرست.",
                markup=None,
            )
            return None

        audio_bytes = await self._adapter.state_store.get_pending_audio_bytes(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        if not audio_bytes:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="❌ خطا در بازیابی فایل صوتی. لطفاً دوباره ارسال کنید.",
                markup=None,
            )
            raise RuntimeError("Audio bytes not found")

        await self._adapter.state_store.delete_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        await self._adapter.state_store.delete_pending_audio_bytes(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )

        filename = str(confirmation_data.get("filename") or "audio.ogg")
        return await self._start_transcription_from_bytes(
            chat_id=chat_id, filename=filename, audio_bytes=audio_bytes
        )

    async def handle_confirmation_cancel(
        self,
        *,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        """Handle user canceling transcription after cost confirmation."""
        # Clean up confirmation state
        await self._adapter.state_store.delete_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        await self._adapter.state_store.delete_pending_audio_bytes(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )

        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="❌ درخواست لغو شد.\n\nبرای شروع مجدد، یک فایل صوتی ارسال کنید.",
            markup=None,
        )

    async def _migrate_pending_delivery_state(
        self,
        *,
        chat_id: str,
        pending_transcription_id: str,
        transcription_id: str,
    ) -> None:
        state_store = self._adapter.state_store
        platform = self._platform

        async def _migrate(getter: str, setter: str, param: str, **extra) -> None:
            value = await getattr(state_store, getter)(
                platform=platform,
                chat_id=chat_id,
                transcription_id=pending_transcription_id,
                **extra,
            )
            if value is not None:
                await getattr(state_store, setter)(
                    platform=platform,
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                    **{param: value, **extra},
                )

        await _migrate("get_status_message_id", "set_status_message_id", "message_id")
        await _migrate("get_last_render_hash", "set_last_render_hash", "render_hash")
        await _migrate("get_last_edit_ts", "set_last_edit_ts", "timestamp_sec")
        await _migrate("get_stream_message_id", "set_stream_message_id", "message_id")
        await _migrate("get_last_stream_revision", "set_last_stream_revision", "revision")
        await _migrate("get_last_stream_hash", "set_last_stream_hash", "stream_hash")

        segment_count = int(
            await state_store.get_stream_segment_count(
                platform=platform,
                chat_id=chat_id,
                transcription_id=pending_transcription_id,
            )
            or 0
        )
        if segment_count <= 0:
            return

        await state_store.set_stream_segment_count(
            platform=platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
            count=segment_count,
        )
        for segment_index in range(segment_count):
            await _migrate(
                "get_stream_segment_message_id",
                "set_stream_segment_message_id",
                "message_id",
                segment_index=segment_index,
            )
            await _migrate(
                "get_stream_segment_chars",
                "set_stream_segment_chars",
                "char_count",
                segment_index=segment_index,
            )
            await _migrate(
                "get_stream_segment_text",
                "set_stream_segment_text",
                "text",
                segment_index=segment_index,
            )

    async def _publish_current_status(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        force: bool,
    ) -> None:
        view = await self._adapter.backend_api.get_transcription_status(
            transcription_id=transcription_id,
            chat_id=chat_id,
        )
        await self._adapter.upsert_status_card(chat_id=chat_id, view=view, force=force)

    async def _download_file_bytes(
        self,
        *,
        bot: Bot | None,
        file_id: str,
        file_size_bytes: int,
    ) -> bytes:
        if bot is None:
            raise RuntimeError(
                f"{self._platform} delivery implementation does not expose bot transport"
            )
        attempts = max(1, self._config.media_download_retries)
        delay_sec = 0.6
        timeout_sec = self._download_timeout_sec(file_size_bytes=file_size_bytes)
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            buffer = io.BytesIO()
            try:
                try:
                    await bot.download(
                        file_id,
                        destination=buffer,
                        timeout=int(timeout_sec),
                    )
                except TelegramBadRequest:
                    file = await bot.get_file(file_id)
                    if not file.file_path:
                        raise RuntimeError(
                            f"{self._platform} get_file returned empty file_path"
                        ) from None
                    await bot.download(
                        file.file_path,
                        destination=buffer,
                        timeout=int(timeout_sec),
                    )
                return buffer.getvalue()
            except (TelegramNetworkError, OSError, TimeoutError) as exc:
                last_exc = exc
                logger.warning(
                    f"{self._platform} media download retry",
                    extra={
                        "trace_id": "n/a",
                        "chat_id": "n/a",
                        "transcription_id": "n/a",
                        "message_id": "n/a",
                        "file_id": file_id,
                        "file_size_bytes": file_size_bytes,
                        "attempt": attempt,
                        "attempts": attempts,
                        "timeout_sec": timeout_sec,
                        "error_type": type(exc).__name__,
                    },
                )
                if attempt < attempts:
                    await asyncio.sleep(delay_sec)
                    delay_sec = min(2.0, delay_sec * 2)
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"failed to download file from {self._platform}")

    def _download_timeout_sec(self, *, file_size_bytes: int) -> float:
        configured_timeout = float(self._config.media_download_timeout_sec)
        baseline = max(30.0, configured_timeout)
        if file_size_bytes <= 0:
            return baseline
        # Keep headroom for slower links without waiting forever.
        size_mb = file_size_bytes / (1024 * 1024)
        adaptive = 45.0 + (size_mb * 8.0)
        return min(600.0, max(baseline, adaptive))


class PlatformMediaIngestWorkerService:
    def __init__(
        self,
        *,
        command_service: PlatformCommandService,
        adapter: BasePlatformAdapterService,
    ) -> None:
        self._adapter = adapter
        self._command_service = command_service
        self._platform = command_service._platform
        self._config = command_service._config

    async def handle(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
    ) -> str:
        notified_user = False
        try:
            # Media-first users skip /start entirely; without this their free
            # trial is stolen and the very first voice hits a paywall.
            await self._command_service._grant_welcome_credits_if_needed(chat_id=chat_id)
            return await self._command_service.ingest_voice(
                chat_id=chat_id,
                file_id=file_id,
                filename=filename,
                file_size_bytes=file_size_bytes,
            )
        except IngestUserNotifiedError:
            # The user already received a precise, actionable message (e.g.
            # insufficient credits). Re-raising would only double-log; the
            # generic "upload failed" UI below would be misleading.
            return ""
        except Exception as exc:
            logger.exception(
                f"{self._platform} media ingest failed",
                extra={
                    "trace_id": "n/a",
                    "chat_id": chat_id,
                    "transcription_id": "n/a",
                    "message_id": "n/a",
                    "file_id": file_id,
                    "media_filename": filename,
                    "file_size_bytes": file_size_bytes,
                    "error_type": type(exc).__name__,
                },
            )
            await metrics_store.record(
                metric_name="operational_alert_total",
                value=1.0,
                tags={
                    "alert_type": f"{self._platform}_media_ingest_failure",
                    "chat_id": chat_id,
                    "failure_cause": self._config.media_ingest_failure_cause.value,
                },
            )
            active = await self._adapter.state_store.get_active_transcription_id(
                platform=self._platform,
                chat_id=chat_id,
            )
            notified_via_status_card = False
            if _is_pending_transcription_id(active):
                assert active is not None
                failed_view = RequestStatusView(
                    transcription_id=active,
                    stage=RequestStage.FAILED,
                    progress_percentage=100,
                    chunk_total=0,
                    chunk_done=0,
                    chunk_failed=1,
                    partial_preview=None,
                    updated_at_iso=datetime.now(tz=UTC).isoformat(),
                )
                await self._adapter.upsert_status_card(
                    chat_id=chat_id,
                    view=failed_view,
                    force=True,
                )
                stream_message_id = await self._adapter.state_store.get_stream_message_id(
                    platform=self._platform,
                    chat_id=chat_id,
                    transcription_id=active,
                )
                if stream_message_id:
                    try:
                        await self._adapter.delivery.edit_message(
                            chat_id=chat_id,
                            message_id=stream_message_id,
                            text="بارگذاری فایل ناموفق شد. لطفا دوباره تلاش کنید.",
                            markup=None,
                        )
                    except Exception:
                        logger.exception(
                            "failed to edit pending stream message on ingest failure",
                            extra={
                                "trace_id": "n/a",
                                "chat_id": chat_id,
                                "transcription_id": active,
                                "message_id": stream_message_id,
                            },
                        )
                await self._adapter.state_store.clear_active_transcription_id(
                    platform=self._platform,
                    chat_id=chat_id,
                )
                notified_via_status_card = True
                await self._adapter.state_store.set_recent_last_transcription_id(
                    platform=self._platform,
                    chat_id=chat_id,
                    transcription_id=active,
                )
            if not notified_via_status_card:
                try:
                    await self._adapter.delivery.send_message(
                        chat_id=chat_id,
                        text="پردازش فایل شروع نشد. لطفا دوباره تلاش کنید.",
                        markup=None,
                    )
                except Exception:
                    logger.exception(
                        "failed to notify chat about media ingest failure",
                        extra={
                            "trace_id": "n/a",
                            "chat_id": chat_id,
                            "transcription_id": "n/a",
                            "message_id": "n/a",
                        },
                    )
                else:
                    notified_via_status_card = True
            notified_user = notified_via_status_card
            if notified_user:
                return active or ""
            raise RuntimeError(f"{self._platform} media ingest failed") from exc
