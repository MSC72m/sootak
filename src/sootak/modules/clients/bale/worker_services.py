import asyncio
from datetime import UTC, datetime
import hashlib
import io
import logging
from typing import cast

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.clients.bale.delivery import BaleDelivery
from sootak.modules.clients.bale.formatter import BaleStatusFormatter
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.base.contracts import (
    AdapterStateStorePort,
    DeliveryMarkup,
    DeliveryMarkupButton,
    RequestStage,
    RequestStatusView,
)
from sootak.modules.clients.base.ingest import BaseAdapterIngestService
from sootak.modules.clients.base.state_store import RedisAdapterStateStore
from sootak.modules.transcription.application.contracts import (
    QueuePublisherPort,
    TranscriptionRepository,
)
from sootak.modules.transcription.domain.enums import TranscriptionStatus
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.platform.metrics.store import get_metrics_store
from sootak.platform.container.providers import get_publisher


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
logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()


def _is_pending_transcription_id(value: str | None) -> bool:
    return bool(value and value.startswith(_PENDING_TRANSCRIPTION_PREFIX))


class BaleOrchestrateWorkerService:
    def __init__(
        self,
        *,
        repository: TranscriptionRepository,
        publisher: QueuePublisherPort,
    ) -> None:
        self._repository = repository
        self._publisher = publisher

    async def handle(self, *, transcription_id: str, chat_id: str, force: bool = False) -> None:
        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            return

        stage = _TRANSCRIPTION_STAGE_MAP[entity.status]
        await self._publisher.publish_adapter_bale_delivery(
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
            force=force or stage in {RequestStage.COMPLETED, RequestStage.FAILED, RequestStage.CANCELED},
        )


class BaleDeliveryWorkerService:
    def __init__(self, *, adapter: BaleAdapterService | None = None) -> None:
        self._adapter = adapter or BaleAdapterService()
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
                platform="bale",
                update_key=f"flush-window:{chat_id}:{transcription_id}",
                ttl_sec=max(1, self._settings.bale_delivery_flush_claim_ttl_sec),
            )
            if not claimed:
                existing = await state_store.get_status_message_id(
                    platform="bale",
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                )
                return cast("str", existing or "")
            await asyncio.sleep(max(0.05, self._settings.bale_delivery_flush_interval_sec))
            latest = await self._adapter.backend_api.get_transcription_status(
                transcription_id=transcription_id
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
                platform="bale",
                update_key=delivery_key,
                ttl_sec=3600,
            )
            if not claimed:
                existing = await state_store.get_status_message_id(
                    platform="bale",
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                )
                return cast("str", existing or "")
        if state_store is not None:
            await state_store.set_transcription_chat_id(
                platform="bale",
                transcription_id=transcription_id,
                chat_id=chat_id,
            )
            if stage in _RUNNING_STAGES:
                await state_store.set_active_transcription_id(
                    platform="bale",
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                )
            elif stage in _TERMINAL_STAGES:
                await state_store.set_recent_last_transcription_id(
                    platform="bale",
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                )
                active_id = await state_store.get_active_transcription_id(
                    platform="bale",
                    chat_id=chat_id,
                )
                if active_id == transcription_id:
                    await state_store.clear_active_transcription_id(
                        platform="bale",
                        chat_id=chat_id,
                    )
        view = RequestStatusView(
            transcription_id=transcription_id,
            stage=stage,
            progress_percentage=self._display_progress(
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

    @staticmethod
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

    async def _upsert_stream_message(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        stage: RequestStage,
        state_store: AdapterStateStorePort,
    ) -> None:
        last_revision = await state_store.get_last_stream_revision(
            platform="bale",
            chat_id=chat_id,
            transcription_id=transcription_id,
        )
        since_revision = int(last_revision or 0)
        revision, _assembled_until_chunk, delta_text, full_text = await self._adapter.backend_api.get_transcription_partial_delta(
            transcription_id=transcription_id,
            since_revision=since_revision,
        )
        if delta_text is None:
            if stage == RequestStage.UPLOADING:
                stream_text = "متن در حال آماده‌سازی است..."
            elif stage in _RUNNING_STAGES:
                stream_text = "هنوز متنی برای نمایش ثبت نشده است."
            elif stage == RequestStage.FAILED:
                stream_text = "پردازش این فایل ناموفق شد."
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
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                revision=max(since_revision, revision),
            )
            return

        previous_hash = await state_store.get_last_stream_hash(
            platform="bale",
            chat_id=chat_id,
            transcription_id=transcription_id,
        )
        full_stream_hash = hashlib.sha256((full_text or normalized_delta).encode("utf-8")).hexdigest()
        if previous_hash == full_stream_hash:
            await state_store.set_last_stream_revision(
                platform="bale",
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
            platform="bale",
            chat_id=chat_id,
            transcription_id=transcription_id,
            revision=max(since_revision, revision),
        )
        await state_store.set_last_stream_hash(
            platform="bale",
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
            platform="bale",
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
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                message_id=new_stream_id,
            )
            await state_store.set_stream_segment_message_id(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                message_id=new_stream_id,
            )
            await state_store.set_stream_segment_chars(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                char_count=len(stream_text),
            )
            await state_store.set_stream_segment_text(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                text=stream_text,
            )
            await state_store.set_stream_segment_count(
                platform="bale",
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
            platform="bale",
            chat_id=chat_id,
            transcription_id=transcription_id,
            segment_index=0,
            char_count=len(stream_text),
        )
        await state_store.set_stream_segment_text(
            platform="bale",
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
                platform="bale",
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
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                message_id=first_message_id,
            )
            await state_store.set_stream_segment_message_id(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                message_id=first_message_id,
            )
            await state_store.set_stream_segment_chars(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                char_count=len(first_body),
            )
            await state_store.set_stream_segment_text(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=0,
                text=first_body,
            )
            await state_store.set_stream_segment_count(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                count=1,
            )
            remaining = remaining[len(first_body) :].strip()
            segment_count = 1

        while remaining:
            current_index = max(0, segment_count - 1)
            current_message_id = await state_store.get_stream_segment_message_id(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=current_index,
            )
            current_text = (
                await state_store.get_stream_segment_text(
                    platform="bale",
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
                        platform="bale",
                        chat_id=chat_id,
                        transcription_id=transcription_id,
                        segment_index=current_index,
                        text=replacement_text,
                    )
                    await state_store.set_stream_segment_chars(
                        platform="bale",
                        chat_id=chat_id,
                        transcription_id=transcription_id,
                        segment_index=current_index,
                        char_count=len(replacement_text),
                    )
                    remaining = remaining[len(replacement_text) :].strip()
                    if not remaining:
                        return
                    continue
                separator = " " if not current_text.endswith((" ", "\n")) and not remaining.startswith((" ", "\n")) else ""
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
                        platform="bale",
                        chat_id=chat_id,
                        transcription_id=transcription_id,
                        segment_index=current_index,
                        text=new_text,
                    )
                    await state_store.set_stream_segment_chars(
                        platform="bale",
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
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=segment_count,
                message_id=new_message_id,
            )
            await state_store.set_stream_segment_chars(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=segment_count,
                char_count=len(chunk_body),
            )
            await state_store.set_stream_segment_text(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                segment_index=segment_count,
                text=chunk_body,
            )
            segment_count += 1
            await state_store.set_stream_segment_count(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                count=segment_count,
            )
            remaining = remaining[len(chunk_body) :].strip()

    async def _send_full_result_text(self, *, chat_id: str, result_text: str) -> None:
        max_chunk = 3500
        chunks = [result_text[i : i + max_chunk] for i in range(0, len(result_text), max_chunk)]
        if not chunks:
            return
        if len(chunks) == 1:
            await self._adapter.delivery.send_message(chat_id=chat_id, text=chunks[0], markup=None)
            return
        for idx, part in enumerate(chunks, start=1):
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=f"بخش {idx}/{len(chunks)}\n\n{part}",
                markup=None,
            )


class BaleCommandService:
    def __init__(self, *, adapter: BaleAdapterService | None = None) -> None:
        self._adapter = adapter or BaleAdapterService()
        self._settings = get_settings()
        self._ingest_service = BaseAdapterIngestService(
            platform="bale",
            backend_api=self._adapter.backend_api,
            state_store=self._adapter.state_store,
            publish_orchestrate=get_publisher().publish_adapter_bale_orchestrate,
        )

    async def _claim_update(self, *, update_key: str | None) -> bool:
        if not update_key:
            return True
        return bool(await self._adapter.state_store.mark_processed_update(
            platform="bale",
            update_key=update_key,
        ))

    async def _send_full_result_text(self, *, chat_id: str, result_text: str) -> None:
        max_chunk = 3500
        chunks = [result_text[i : i + max_chunk] for i in range(0, len(result_text), max_chunk)]
        if not chunks:
            return
        if len(chunks) == 1:
            await self._adapter.delivery.send_message(chat_id=chat_id, text=chunks[0], markup=None)
            return
        for idx, part in enumerate(chunks, start=1):
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=f"بخش {idx}/{len(chunks)}\n\n{part}",
                markup=None,
            )

    async def start(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "سلام! به سو‌تک خوش آمدید.\n"
                "یک فایل صوتی بفرستید تا پردازش شروع شود.\n\n"
                "راهنمای سریع:\n"
                "/new - شروع درخواست جدید\n"
                "/status - مشاهده آخرین وضعیت\n"
                "/cancel - لغو درخواست فعال\n"
                "/history - نمایش آخرین درخواست ثبت‌شده\n"
                "/settings - تنظیمات (نسخه ساده)\n"
                "/privacy - سیاست حریم خصوصی\n"
                "/help - نمایش راهنما"
            ),
            markup=None,
        )

    async def help(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "دستورات قابل استفاده:\n"
                "/new - وقتی می‌خواهید درخواست جدید ثبت کنید.\n"
                "/status - وضعیت آخرین درخواست فعال را می‌دهد.\n"
                "/cancel - درخواست فعال را لغو می‌کند.\n"
                "/history - آخرین شناسه درخواست را نشان می‌دهد.\n"
                "/settings - تنظیمات پایه.\n"
                "/privacy - متن سیاست نگهداری داده.\n"
                "/help - نمایش همین راهنما."
            ),
            markup=None,
        )

    async def history(self, *, chat_id: str) -> None:
        summaries = await self._recent_task_summaries(chat_id=chat_id, limit=3)
        if not summaries:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=(
                    "هنوز تاریخچه‌ای پیدا نشد.\n"
                    "یک فایل صوتی بفرستید تا درخواست رونویسی ثبت شود."
                ),
                markup=None,
            )
            return

        lines = ["آخرین درخواست‌های رونویسی:"]
        for idx, summary in enumerate(summaries, start=1):
            lines.append(
                f"{idx}) {summary['stage_label']} • {summary['progress']} • {summary['snippet']}"
            )
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="\n".join(lines),
            markup=None,
        )

    async def _resolve_active_transcription_id(self, *, chat_id: str) -> str | None:
        active_transcription_id = await self._adapter.state_store.get_active_transcription_id(
            platform="bale",
            chat_id=chat_id,
        )
        if active_transcription_id:
            return active_transcription_id

        recent_last = await self._adapter.state_store.get_recent_last_transcription_id(
            platform="bale",
            chat_id=chat_id,
        )
        if recent_last:
            return recent_last

        state_store = self._adapter.state_store
        if isinstance(state_store, RedisAdapterStateStore):
            recovered = await state_store.find_latest_transcription_id_for_chat(
                platform="bale",
                chat_id=chat_id,
            )
            if recovered:
                await state_store.set_active_transcription_id(
                    platform="bale",
                    chat_id=chat_id,
                    transcription_id=recovered,
                )
                return recovered

        return None

    async def _recent_transcription_ids(self, *, chat_id: str, limit: int = 5) -> list[str]:
        ids: list[str] = []
        active = await self._adapter.state_store.get_active_transcription_id(
            platform="bale", chat_id=chat_id
        )
        if active and not _is_pending_transcription_id(active):
            ids.append(active)

        recent = await self._adapter.state_store.get_recent_last_transcription_id(
            platform="bale",
            chat_id=chat_id,
        )
        if recent and recent not in ids:
            ids.append(recent)

        state_store = self._adapter.state_store
        if isinstance(state_store, RedisAdapterStateStore):
            discovered = await state_store.find_recent_transcription_ids_for_chat(
                platform="bale",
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
        for transcription_id in await self._recent_transcription_ids(chat_id=chat_id, limit=max(limit, 6)):
            if _is_pending_transcription_id(transcription_id):
                continue
            try:
                view = await self._adapter.backend_api.get_transcription_status(
                    transcription_id=transcription_id
                )
            except Exception:
                continue
            summaries.append(
                {
                    "transcription_id": transcription_id,
                    "stage": view.stage.value,
                    "stage_label": BaleStatusFormatter.stage_label(view.stage),
                    "progress": f"{view.progress_percentage}%",
                    "snippet": BaleStatusFormatter.latest_transcript_snippet(view.partial_preview, max_chars=72),
                }
            )
            if len(summaries) >= limit:
                break
        return summaries

    async def _running_task_summaries(self, *, chat_id: str, limit: int = 5) -> list[dict[str, str]]:
        running_values = {stage.value for stage in _RUNNING_STAGES}
        summaries = await self._recent_task_summaries(chat_id=chat_id, limit=max(limit, 8))
        return [item for item in summaries if item["stage"] in running_values][:limit]

    async def settings(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="تنظیمات پیشرفته در نسخه بعدی فعال می‌شود.",
            markup=None,
        )

    async def privacy(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="داده‌ها طبق سیاست نگهداری سرویس مدیریت می‌شوند.",
            markup=None,
        )

    async def app(self, *, chat_id: str) -> None:
        miniapp_url = self._settings.bale_miniapp_url.strip()
        if not miniapp_url:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="مینی‌اپ هنوز فعال نشده است.",
                markup=None,
            )
            return
        transcription_id = await self._resolve_active_transcription_id(chat_id=chat_id)
        if transcription_id:
            sep = "&" if "?" in miniapp_url else "?"
            miniapp_url = (
                f"{miniapp_url}{sep}user_id={chat_id}&transcription_id={transcription_id}&view=result"
            )
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=f"برای باز کردن داشبورد: {miniapp_url}",
            markup=None,
        )

    async def new(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="فایل صوتی را بفرستید تا درخواست رونویسی جدید ایجاد شود.",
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
        await self._publish_current_status(chat_id=chat_id, transcription_id=transcription_id, force=True)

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
            transcription_id=transcription_id
        )
        if not text:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="متن کامل هنوز آماده نیست.",
                markup=None,
            )
            return
        await self._send_full_result_text(chat_id=chat_id, result_text=text)

    async def open_app(self, *, chat_id: str, update_key: str | None = None) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        await self.app(chat_id=chat_id)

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
            platform="bale",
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
            platform="bale",
            chat_id=chat_id,
            transcription_id=pending_id,
            message_id=stream_message_id,
        )
        await get_publisher().publish_adapter_bale_media_ingest(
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
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
            )
            await self._adapter.state_store.clear_active_transcription_id(platform="bale", chat_id=chat_id)
            return
        await self._adapter.backend_api.cancel_transcription(transcription_id=transcription_id)
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="درخواست لغو شد، در حال اعمال...",
            markup=None,
        )
        await self._publish_current_status(chat_id=chat_id, transcription_id=transcription_id, force=True)

    async def ingest_voice(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
    ) -> str:
        delivery = self._adapter.delivery
        if not isinstance(delivery, BaleDelivery):
            raise RuntimeError("bale delivery implementation does not expose bot transport")
        bot = delivery.bot
        audio_bytes = await self._download_file_bytes(
            bot=bot,
            file_id=file_id,
            file_size_bytes=file_size_bytes,
        )
        pending_id = await self._adapter.state_store.get_active_transcription_id(
            platform="bale",
            chat_id=chat_id,
        )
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
        return transcription_id

    async def _migrate_pending_delivery_state(
        self,
        *,
        chat_id: str,
        pending_transcription_id: str,
        transcription_id: str,
    ) -> None:
        state_store = self._adapter.state_store
        pending_status_message = await state_store.get_status_message_id(
            platform="bale",
            chat_id=chat_id,
            transcription_id=pending_transcription_id,
        )
        if pending_status_message:
            await state_store.set_status_message_id(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                message_id=pending_status_message,
            )

        pending_render_hash = await state_store.get_last_render_hash(
            platform="bale",
            chat_id=chat_id,
            transcription_id=pending_transcription_id,
        )
        if pending_render_hash:
            await state_store.set_last_render_hash(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                render_hash=pending_render_hash,
            )

        pending_last_edit_ts = await state_store.get_last_edit_ts(
            platform="bale",
            chat_id=chat_id,
            transcription_id=pending_transcription_id,
        )
        if pending_last_edit_ts is not None:
            await state_store.set_last_edit_ts(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                timestamp_sec=pending_last_edit_ts,
            )

        pending_stream_message = await state_store.get_stream_message_id(
            platform="bale",
            chat_id=chat_id,
            transcription_id=pending_transcription_id,
        )
        if pending_stream_message:
            await state_store.set_stream_message_id(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                message_id=pending_stream_message,
            )

        pending_last_stream_revision = await state_store.get_last_stream_revision(
            platform="bale",
            chat_id=chat_id,
            transcription_id=pending_transcription_id,
        )
        if pending_last_stream_revision is not None:
            await state_store.set_last_stream_revision(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                revision=pending_last_stream_revision,
            )

        pending_last_stream_hash = await state_store.get_last_stream_hash(
            platform="bale",
            chat_id=chat_id,
            transcription_id=pending_transcription_id,
        )
        if pending_last_stream_hash:
            await state_store.set_last_stream_hash(
                platform="bale",
                chat_id=chat_id,
                transcription_id=transcription_id,
                stream_hash=pending_last_stream_hash,
            )

        segment_count = int(
            await state_store.get_stream_segment_count(
                platform="bale",
                chat_id=chat_id,
                transcription_id=pending_transcription_id,
            )
            or 0
        )
        if segment_count <= 0:
            return

        await state_store.set_stream_segment_count(
            platform="bale",
            chat_id=chat_id,
            transcription_id=transcription_id,
            count=segment_count,
        )
        for segment_index in range(segment_count):
            segment_message_id = await state_store.get_stream_segment_message_id(
                platform="bale",
                chat_id=chat_id,
                transcription_id=pending_transcription_id,
                segment_index=segment_index,
            )
            if segment_message_id:
                await state_store.set_stream_segment_message_id(
                    platform="bale",
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                    segment_index=segment_index,
                    message_id=segment_message_id,
                )
            segment_chars = await state_store.get_stream_segment_chars(
                platform="bale",
                chat_id=chat_id,
                transcription_id=pending_transcription_id,
                segment_index=segment_index,
            )
            if segment_chars is not None:
                await state_store.set_stream_segment_chars(
                    platform="bale",
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                    segment_index=segment_index,
                    char_count=segment_chars,
                )
            segment_text = await state_store.get_stream_segment_text(
                platform="bale",
                chat_id=chat_id,
                transcription_id=pending_transcription_id,
                segment_index=segment_index,
            )
            if segment_text is not None:
                await state_store.set_stream_segment_text(
                    platform="bale",
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                    segment_index=segment_index,
                    text=segment_text,
                )

    async def _publish_current_status(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        force: bool,
    ) -> None:
        view = await self._adapter.backend_api.get_transcription_status(transcription_id=transcription_id)
        await self._adapter.upsert_status_card(chat_id=chat_id, view=view, force=force)

    async def _download_file_bytes(
        self,
        *,
        bot: Bot,
        file_id: str,
        file_size_bytes: int,
    ) -> bytes:
        settings = get_settings()
        attempts = max(1, settings.bale_media_download_retries)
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
                        raise RuntimeError("bale get_file returned empty file_path") from None
                    await bot.download(
                        file.file_path,
                        destination=buffer,
                        timeout=int(timeout_sec),
                    )
                return buffer.getvalue()
            except (TelegramNetworkError, OSError, TimeoutError) as exc:
                last_exc = exc
                logger.warning(
                    "bale media download retry",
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
        raise RuntimeError("failed to download file from bale")

    @staticmethod
    def _download_timeout_sec(*, file_size_bytes: int) -> float:
        settings = get_settings()
        configured_timeout = float(settings.bale_media_download_timeout_sec)
        baseline = max(30.0, configured_timeout)
        if file_size_bytes <= 0:
            return baseline
        # Keep headroom for slower links without waiting forever.
        size_mb = file_size_bytes / (1024 * 1024)
        adaptive = 45.0 + (size_mb * 8.0)
        return min(600.0, max(baseline, adaptive))

class BaleMediaIngestWorkerService:
    def __init__(
        self,
        *,
        command_service: BaleCommandService | None = None,
        adapter: BaleAdapterService | None = None,
    ) -> None:
        self._adapter = adapter or BaleAdapterService()
        self._command_service = command_service or BaleCommandService(adapter=self._adapter)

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
            return await self._command_service.ingest_voice(
                chat_id=chat_id,
                file_id=file_id,
                filename=filename,
                file_size_bytes=file_size_bytes,
            )
        except Exception as exc:
            logger.exception(
                "bale media ingest failed",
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
                    "alert_type": "bale_media_ingest_failure",
                    "chat_id": chat_id,
                    "failure_cause": FailureCause.BALE_MEDIA_INGEST_FAILED.value,
                },
            )
            active = await self._adapter.state_store.get_active_transcription_id(
                platform="bale",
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
                    platform="bale",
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
                    platform="bale",
                    chat_id=chat_id,
                )
                notified_via_status_card = True
                await self._adapter.state_store.set_recent_last_transcription_id(
                    platform="bale",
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
            raise RuntimeError("bale media ingest failed") from exc
