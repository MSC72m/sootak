"""Platform worker services (orchestrate / delivery / media ingest).

Extracted from ``command_service.py``; that module re-exports these classes
for existing importers (bale/telegram worker services subclass them).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import hashlib
import logging
from typing import TYPE_CHECKING, Any, cast

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.clients.base.command_helpers import (
    SUPPORT_CONTACT,
    _RUNNING_STAGES,
    _STREAM_PLACEHOLDERS,
    _STREAM_SEGMENT_MAX_CHARS,
    _TERMINAL_STAGES,
    _TRANSCRIPTION_STAGE_MAP,
    IngestUserNotifiedError,
    _is_pending_transcription_id,
    metrics_store,
    send_chunked_text,
)
from sootak.modules.clients.base.contracts import (
    RequestStage,
    RequestStatusView,
    display_progress,
)
from sootak.modules.clients.base.publisher import PlatformQueuePublisher


if TYPE_CHECKING:
    from sootak.modules.clients.base.adapter import BasePlatformAdapterService
    from sootak.modules.clients.base.command_helpers import PlatformCommandConfig
    from sootak.modules.clients.base.command_service import PlatformCommandService
    from sootak.modules.clients.base.contracts import StreamStatePort
    from sootak.modules.transcription.application.contracts import TranscriptionRepository


logger = logging.getLogger(__name__)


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
        state_store: StreamStatePort,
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
        state_store: StreamStatePort,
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
        state_store: StreamStatePort,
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
