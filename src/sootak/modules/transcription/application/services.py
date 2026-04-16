from pathlib import Path

from fastapi import UploadFile

from sootak.app.api.schemas import (
    CreateTranscriptionResponse,
    GetTranscriptionResponse,
    PartialResponse,
    PollUrls,
    ResultResponse,
    TranscriptionProgress,
)
from sootak.common.contracts import utcnow
from sootak.common.config import get_settings
from sootak.common.errors import ConflictError, NotFoundError, ValidationError
from sootak.common.ids import new_id
from sootak.modules.transcription.application.contracts import (
    DeferredUploadPlan,
    QueuePublisherPort,
    StoragePort,
    TranscriptionRepository,
)


ALLOWED_SOURCE_CHANNELS = {"web", "bale", "telegram", "rubika"}


class TranscriptionService:
    def __init__(
        self,
        *,
        repository: TranscriptionRepository,
        queue_publisher: QueuePublisherPort,
        storage: StoragePort,
    ):
        self._repository = repository
        self._queue_publisher = queue_publisher
        self._storage = storage
        self._settings = get_settings()

    async def create_transcription(
        self,
        *,
        file: UploadFile,
        source_channel: str,
        language_hint: str | None,
        single_speaker_mode: bool,
        idempotency_key: str | None,
    ) -> tuple[CreateTranscriptionResponse, DeferredUploadPlan]:
        del single_speaker_mode
        if source_channel not in ALLOWED_SOURCE_CHANNELS:
            raise ValidationError("source_channel must be one of web|bale|telegram|rubika")
        if not file.filename:
            raise ValidationError("file name is required")

        transcription_id = new_id("trn")
        user_id = new_id("usr")
        trace_id = new_id("trc")

        audio_object_key = self._storage.build_raw_audio_key(
            transcription_id=transcription_id,
            filename=file.filename,
        )
        temp_file_path = await self._storage.persist_upload_to_temp(file=file)

        entity = await self._repository.create(
            transcription_id=transcription_id,
            user_id=user_id,
            source_channel=source_channel,
            audio_object_key=audio_object_key,
            status="uploading",
            idempotency_key=idempotency_key,
        )
        await self._repository.append_event(
            transcription_id=transcription_id,
            trace_id=trace_id,
            event_type="job.upload.started.v1",
            payload={
                "source_channel": source_channel,
                "has_language_hint": language_hint is not None,
                "audio_object_key": audio_object_key,
            },
        )

        response = CreateTranscriptionResponse(
            transcription_id=entity.id,
            status=entity.status,
            created_at=entity.created_at,
            poll=PollUrls(
                status_url=f"/v1/transcriptions/{entity.id}",
                partial_url=f"/v1/transcriptions/{entity.id}/partial",
                result_url=f"/v1/transcriptions/{entity.id}/result",
            ),
        )
        plan = DeferredUploadPlan(
            transcription_id=transcription_id,
            user_id=user_id,
            source_channel=source_channel,
            language_hint=language_hint,
            trace_id=trace_id,
            audio_object_key=audio_object_key,
            temp_file_path=temp_file_path,
        )
        return response, plan

    async def finalize_upload_and_enqueue(self, *, plan: DeferredUploadPlan) -> None:
        metadata = self._storage.build_raw_audio_metadata(
            transcription_id=plan.transcription_id,
            user_id=plan.user_id,
        )
        try:
            await self._storage.upload_path_as_raw_audio(
                key=plan.audio_object_key,
                path=plan.temp_file_path,
                metadata=metadata,
            )
            await self._repository.set_status(
                transcription_id=plan.transcription_id,
                status="queued",
            )
            await self._queue_publisher.publish_prepare(
                transcription_id=plan.transcription_id,
                user_id=plan.user_id,
                source_channel=plan.source_channel,
                audio_object_key=plan.audio_object_key,
                language_hint=plan.language_hint,
                trace_id=plan.trace_id,
            )
            await self._repository.append_event(
                transcription_id=plan.transcription_id,
                trace_id=plan.trace_id,
                event_type="job.upload.completed.v1",
                payload={"audio_object_key": plan.audio_object_key},
            )
            await self._repository.append_event(
                transcription_id=plan.transcription_id,
                trace_id=plan.trace_id,
                event_type="job.created.v1",
                payload={
                    "source_channel": plan.source_channel,
                    "has_language_hint": plan.language_hint is not None,
                    "audio_object_key": plan.audio_object_key,
                    "idempotency_key": f"transcription.prepare:{plan.transcription_id}",
                    "chunk_config": {
                        "min_sec": self._settings.chunk_min_sec,
                        "target_sec": self._settings.chunk_target_sec,
                        "max_sec": self._settings.chunk_max_sec,
                        "search_radius_sec": self._settings.chunk_search_radius_sec,
                        "silence_noise_db": self._settings.chunk_silence_noise_db,
                        "silence_min_duration_sec": self._settings.chunk_silence_min_duration_sec,
                    },
                },
            )
        except Exception as exc:
            await self._repository.set_status(
                transcription_id=plan.transcription_id,
                status="failed",
            )
            await self._repository.append_event(
                transcription_id=plan.transcription_id,
                trace_id=plan.trace_id,
                event_type="job.upload.failed.v1",
                payload={"error": str(exc)[:1000]},
            )
        finally:
            path = Path(plan.temp_file_path)
            if path.exists():
                path.unlink(missing_ok=True)

    async def get_status(self, transcription_id: str) -> GetTranscriptionResponse:
        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            raise NotFoundError("transcription not found")
        total = entity.chunk_total
        done = entity.chunk_done + entity.chunk_failed
        percent = int((done / total) * 100) if total else 0
        return GetTranscriptionResponse(
            transcription_id=entity.id,
            status=entity.status,
            progress=TranscriptionProgress(
                chunk_total=entity.chunk_total,
                chunk_done=entity.chunk_done,
                chunk_failed=entity.chunk_failed,
                percent=percent,
            ),
            updated_at=entity.updated_at,
        )

    async def get_partial(
        self, *, transcription_id: str, since_revision: int
    ) -> PartialResponse | None:
        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            raise NotFoundError("transcription not found")
        if entity.partial_revision <= since_revision:
            return None
        return PartialResponse(
            transcription_id=entity.id,
            status=entity.status,
            revision=entity.partial_revision,
            assembled_until_chunk=entity.assembled_until_chunk,
            text=entity.partial_text,
            updated_at=entity.updated_at,
        )

    async def get_result(self, transcription_id: str) -> ResultResponse:
        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            raise NotFoundError("transcription not found")
        if entity.status != "completed" or not entity.raw_complete_text:
            raise ConflictError("final transcription is not ready")
        completed_at = entity.completed_at or utcnow()
        return ResultResponse(
            transcription_id=entity.id,
            status=entity.status,
            output_type="raw_complete",
            text=entity.raw_complete_text,
            completed_at=completed_at,
        )
