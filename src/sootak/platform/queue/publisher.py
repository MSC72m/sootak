from collections.abc import Callable
from typing import Any, ParamSpec

from taskiq.kicker import AsyncKicker

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import RequestStage
from sootak.modules.intelligence.domain.enums import IntelligenceOutputType
from sootak.modules.transcription.domain.enums import SourceChannel
from sootak.platform.queue.broker import broker
from sootak.platform.queue.contracts import (
    MessageEnvelope,
    MessageType,
    build_adapter_bale_delivery_message,
    build_adapter_bale_media_ingest_message,
    build_adapter_bale_orchestrate_message,
    build_adapter_telegram_delivery_message,
    build_adapter_telegram_media_ingest_message,
    build_adapter_telegram_orchestrate_message,
    build_chunk_message,
    build_cleanup_message,
    build_intelligence_run_message,
    build_prepare_message,
)


_P = ParamSpec("_P")


class QueuePublisher:
    def __init__(self) -> None:
        self._settings = get_settings()

    def _default_chunk_config(self) -> dict[str, float]:
        settings = self._settings
        return {
            "min_sec": settings.chunk_min_sec,
            "target_sec": settings.chunk_target_sec,
            "max_sec": settings.chunk_max_sec,
            "search_radius_sec": settings.chunk_search_radius_sec,
        }

    async def _publish(self, task_name: str, queue_name: str, message: Any) -> None:
        """Enqueue one message (model_dump for envelopes, raw dict otherwise)."""
        payload = message.model_dump(mode="json") if hasattr(message, "model_dump") else message
        kicker: Any = AsyncKicker(
            task_name=task_name,
            broker=broker,
            labels={"queue_name": queue_name},
        )
        await kicker.kiq(payload)

    async def _publish_message(
        self,
        builder: Callable[_P, MessageEnvelope],
        task_name: MessageType,
        queue_name: str,
        *args: _P.args,
        **kwargs: _P.kwargs,
    ) -> None:
        await self._publish(task_name, queue_name, builder(*args, **kwargs))

    async def publish_prepare(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: SourceChannel,
        audio_object_key: str,
        language_hint: str | None,
        trace_id: str,
    ) -> None:
        message = build_prepare_message(
            transcription_id=transcription_id,
            user_id=user_id,
            source_channel=source_channel,
            audio_object_key=audio_object_key,
            language_hint=language_hint,
            trace_id=trace_id,
            chunk_config=self._default_chunk_config(),
        )
        await self._publish(
            MessageType.TRANSCRIPTION_PREPARE_V1,
            self._settings.queue_name_prepare,
            message,
        )

    async def publish_chunk(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        chunk_index: int,
        chunk_object_key: str,
        core_start_sec: float,
        core_end_sec: float,
        decode_start_sec: float,
        decode_end_sec: float,
        boundary_after: str,
        language_hint: str | None,
        trace_id: str,
    ) -> None:
        message = build_chunk_message(
            transcription_id=transcription_id,
            chunk_id=chunk_id,
            chunk_index=chunk_index,
            chunk_object_key=chunk_object_key,
            core_start_sec=core_start_sec,
            core_end_sec=core_end_sec,
            decode_start_sec=decode_start_sec,
            decode_end_sec=decode_end_sec,
            boundary_after=boundary_after,
            language_hint=language_hint,
            trace_id=trace_id,
        )
        await self._publish(
            MessageType.TRANSCRIPTION_CHUNK_V2,
            self._settings.queue_name_chunk,
            message,
        )

    async def publish_adapter_bale_orchestrate(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        trace_id: str,
        force: bool = False,
    ) -> None:
        await self._publish_message(
            build_adapter_bale_orchestrate_message,
            MessageType.ADAPTER_BALE_ORCHESTRATE_V1,
            self._settings.queue_name_adapter_bale_orchestrate,
            transcription_id=transcription_id,
            chat_id=chat_id,
            trace_id=trace_id,
            force=force,
        )

    async def publish_adapter_bale_delivery(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        stage: RequestStage,
        progress_percentage: int,
        chunk_total: int,
        chunk_done: int,
        chunk_failed: int,
        partial_preview: str | None,
        updated_at_iso: str,
        trace_id: str,
        force: bool = False,
    ) -> None:
        await self._publish_message(
            build_adapter_bale_delivery_message,
            MessageType.ADAPTER_BALE_DELIVERY_V1,
            self._settings.queue_name_adapter_bale_delivery,
            transcription_id=transcription_id,
            chat_id=chat_id,
            stage=stage,
            progress_percentage=progress_percentage,
            chunk_total=chunk_total,
            chunk_done=chunk_done,
            chunk_failed=chunk_failed,
            partial_preview=partial_preview,
            updated_at_iso=updated_at_iso,
            trace_id=trace_id,
            force=force,
        )

    async def publish_adapter_bale_media_ingest(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
        trace_id: str,
    ) -> None:
        await self._publish_message(
            build_adapter_bale_media_ingest_message,
            MessageType.ADAPTER_BALE_MEDIA_INGEST_V1,
            self._settings.queue_name_adapter_bale_media_ingest,
            chat_id=chat_id,
            file_id=file_id,
            filename=filename,
            file_size_bytes=file_size_bytes,
            trace_id=trace_id,
        )

    async def publish_adapter_telegram_orchestrate(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        trace_id: str,
        force: bool = False,
    ) -> None:
        await self._publish_message(
            build_adapter_telegram_orchestrate_message,
            MessageType.ADAPTER_TELEGRAM_ORCHESTRATE_V1,
            self._settings.queue_name_adapter_telegram_orchestrate,
            transcription_id=transcription_id,
            chat_id=chat_id,
            trace_id=trace_id,
            force=force,
        )

    async def publish_adapter_telegram_delivery(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        stage: RequestStage,
        progress_percentage: int,
        chunk_total: int,
        chunk_done: int,
        chunk_failed: int,
        partial_preview: str | None,
        updated_at_iso: str,
        trace_id: str,
        force: bool = False,
    ) -> None:
        await self._publish_message(
            build_adapter_telegram_delivery_message,
            MessageType.ADAPTER_TELEGRAM_DELIVERY_V1,
            self._settings.queue_name_adapter_telegram_delivery,
            transcription_id=transcription_id,
            chat_id=chat_id,
            stage=stage,
            progress_percentage=progress_percentage,
            chunk_total=chunk_total,
            chunk_done=chunk_done,
            chunk_failed=chunk_failed,
            partial_preview=partial_preview,
            updated_at_iso=updated_at_iso,
            trace_id=trace_id,
            force=force,
        )

    async def publish_adapter_telegram_media_ingest(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
        trace_id: str,
    ) -> None:
        await self._publish_message(
            build_adapter_telegram_media_ingest_message,
            MessageType.ADAPTER_TELEGRAM_MEDIA_INGEST_V1,
            self._settings.queue_name_adapter_telegram_media_ingest,
            chat_id=chat_id,
            file_id=file_id,
            filename=filename,
            file_size_bytes=file_size_bytes,
            trace_id=trace_id,
        )

    async def publish_intelligence_run(
        self,
        *,
        ai_run_id: str,
        transcription_id: str,
        user_id: str,
        output_type: IntelligenceOutputType,
        mode: str,
        trace_id: str,
    ) -> None:
        message = build_intelligence_run_message(
            ai_run_id=ai_run_id,
            transcription_id=transcription_id,
            user_id=user_id,
            output_type=output_type,
            mode=mode,
            trace_id=trace_id,
        )
        await self._publish(
            MessageType.INTELLIGENCE_RUN_V1,
            self._settings.queue_name_intelligence_run,
            message,
        )

    async def publish_billing_notification(self, notification: dict[str, Any]) -> None:
        """Enqueue a billing notification for the notification worker to deliver.

        ``notification`` must carry a ``type`` (e.g. ``"low_balance"`` /
        ``"expiration_warning"``) plus the fields the corresponding handler
        expects (``user_id``, ``current_balance``, ``minutes_remaining``, ...).
        """
        await self._publish(
            "billing.notification.v1",
            self._settings.queue_name_billing_notifications,
            notification,
        )

    async def publish_cleanup(
        self,
        *,
        transcription_id: str,
        language_hint: str | None,
        trace_id: str,
    ) -> None:
        message = build_cleanup_message(
            transcription_id=transcription_id,
            language_hint=language_hint,
            trace_id=trace_id,
        )
        await self._publish(
            MessageType.TRANSCRIPTION_CLEANUP_V1,
            self._settings.queue_name_cleanup,
            message,
        )
