from sootak.common.config import get_settings
from sootak.platform.queue.contracts import build_prepare_message
from sootak.platform.queue.worker import transcription_prepare_task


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
        await transcription_prepare_task.kiq(message.model_dump(mode="json"))
