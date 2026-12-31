from typing import Any

from taskiq.kicker import AsyncKicker

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import RequestStage
from sootak.modules.intelligence.domain.enums import IntelligenceOutputType
from sootak.modules.transcription.domain.enums import SourceChannel
from sootak.platform.queue.broker import broker
from sootak.platform.queue.contracts import (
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
from sootak.platform.storage.chunk_config import default_chunk_config


class QueuePublisher:
    def __init__(self) -> None:
        self._settings = get_settings()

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
            chunk_config=default_chunk_config(),
        )
        kicker: Any = AsyncKicker(
            task_name=MessageType.TRANSCRIPTION_PREPARE_V1,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_prepare},
        )
        await kicker.kiq(message.model_dump(mode="json"))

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
        kicker: Any = AsyncKicker(
            task_name=MessageType.TRANSCRIPTION_CHUNK_V2,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_chunk},
        )
        await kicker.kiq(message.model_dump(mode="json"))

    async def publish_adapter_bale_orchestrate(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        trace_id: str,
        force: bool = False,
    ) -> None:
        message = build_adapter_bale_orchestrate_message(
            transcription_id=transcription_id,
            chat_id=chat_id,
            trace_id=trace_id,
            force=force,
        )
        kicker: Any = AsyncKicker(
            task_name=MessageType.ADAPTER_BALE_ORCHESTRATE_V1,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_adapter_bale_orchestrate},
        )
        await kicker.kiq(message.model_dump(mode="json"))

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
        message = build_adapter_bale_delivery_message(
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
        kicker: Any = AsyncKicker(
            task_name=MessageType.ADAPTER_BALE_DELIVERY_V1,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_adapter_bale_delivery},
        )
        await kicker.kiq(message.model_dump(mode="json"))

    async def publish_adapter_bale_media_ingest(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
        trace_id: str,
    ) -> None:
        message = build_adapter_bale_media_ingest_message(
            chat_id=chat_id,
            file_id=file_id,
            filename=filename,
            file_size_bytes=file_size_bytes,
            trace_id=trace_id,
        )
        kicker: Any = AsyncKicker(
            task_name=MessageType.ADAPTER_BALE_MEDIA_INGEST_V1,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_adapter_bale_media_ingest},
        )
        await kicker.kiq(message.model_dump(mode="json"))

    async def publish_adapter_telegram_orchestrate(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        trace_id: str,
        force: bool = False,
    ) -> None:
        message = build_adapter_telegram_orchestrate_message(
            transcription_id=transcription_id,
            chat_id=chat_id,
            trace_id=trace_id,
            force=force,
        )
        kicker: Any = AsyncKicker(
            task_name=MessageType.ADAPTER_TELEGRAM_ORCHESTRATE_V1,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_adapter_telegram_orchestrate},
        )
        await kicker.kiq(message.model_dump(mode="json"))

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
        message = build_adapter_telegram_delivery_message(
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
        kicker: Any = AsyncKicker(
            task_name=MessageType.ADAPTER_TELEGRAM_DELIVERY_V1,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_adapter_telegram_delivery},
        )
        await kicker.kiq(message.model_dump(mode="json"))

    async def publish_adapter_telegram_media_ingest(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
        trace_id: str,
    ) -> None:
        message = build_adapter_telegram_media_ingest_message(
            chat_id=chat_id,
            file_id=file_id,
            filename=filename,
            file_size_bytes=file_size_bytes,
            trace_id=trace_id,
        )
        kicker: Any = AsyncKicker(
            task_name=MessageType.ADAPTER_TELEGRAM_MEDIA_INGEST_V1,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_adapter_telegram_media_ingest},
        )
        await kicker.kiq(message.model_dump(mode="json"))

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
        kicker: Any = AsyncKicker(
            task_name=MessageType.INTELLIGENCE_RUN_V1,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_intelligence_run},
        )
        await kicker.kiq(message.model_dump(mode="json"))

    async def publish_billing_notification(self, notification: dict[str, Any]) -> None:
        """Enqueue a billing notification for the notification worker to deliver.

        ``notification`` must carry a ``type`` (e.g. ``"low_balance"`` /
        ``"expiration_warning"``) plus the fields the corresponding handler
        expects (``user_id``, ``current_balance``, ``minutes_remaining``, ...).
        """
        kicker: Any = AsyncKicker(
            task_name="billing.notification.v1",
            broker=broker,
            labels={"queue_name": self._settings.queue_name_billing_notifications},
        )
        await kicker.kiq(notification)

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
        kicker: Any = AsyncKicker(
            task_name=MessageType.TRANSCRIPTION_CLEANUP_V1,
            broker=broker,
            labels={"queue_name": self._settings.queue_name_cleanup},
        )
        await kicker.kiq(message.model_dump(mode="json"))
