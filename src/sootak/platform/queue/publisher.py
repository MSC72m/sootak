from taskiq.kicker import AsyncKicker

from sootak.common.config import get_settings
from sootak.platform.queue.broker import broker
from sootak.platform.queue.contracts import build_chunk_message, build_prepare_message


class QueuePublisher:
    def __init__(self) -> None:
        self._settings = get_settings()

    async def publish_prepare(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: str,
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
            chunk_config={
                "min_sec": self._settings.chunk_min_sec,
                "target_sec": self._settings.chunk_target_sec,
                "max_sec": self._settings.chunk_max_sec,
                "search_radius_sec": self._settings.chunk_search_radius_sec,
                "silence_noise_db": self._settings.chunk_silence_noise_db,
                "silence_min_duration_sec": self._settings.chunk_silence_min_duration_sec,
            },
        )
        kicker = AsyncKicker(
            task_name="transcription.prepare.v1",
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
        start_sec: float,
        end_sec: float,
        language_hint: str | None,
        trace_id: str,
    ) -> None:
        message = build_chunk_message(
            transcription_id=transcription_id,
            chunk_id=chunk_id,
            chunk_index=chunk_index,
            chunk_object_key=chunk_object_key,
            start_sec=start_sec,
            end_sec=end_sec,
            language_hint=language_hint,
            trace_id=trace_id,
        )
        kicker = AsyncKicker(
            task_name="transcription.chunk.v1",
            broker=broker,
            labels={"queue_name": self._settings.queue_name_chunk},
        )
        await kicker.kiq(message.model_dump(mode="json"))
