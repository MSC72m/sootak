from datetime import UTC, datetime

import pytest

from sootak.app.api.schemas import CreateTranscriptionRequest
from sootak.modules.transcription.application.services import TranscriptionService
from sootak.modules.transcription.domain.entities import Transcription


class _FakeRepository:
    def __init__(self) -> None:
        now = datetime.now(tz=UTC)
        self.sessions = {
            "upl-uploaded": {
                "id": "upl-uploaded",
                "transcription_id": None,
                "user_id": "usr-1",
                "source_channel": "web",
                "object_key": "raw/upl-uploaded/input.wav",
                "bucket_name": "voice-messages",
                "content_type": "audio/wav",
                "expected_size_bytes": 1000,
                "multipart_upload_id": "multi-1",
                "total_parts": 1,
                "uploaded_parts": 1,
                "uploaded_bytes": 1000,
                "progress_percentage": 100,
                "status": "uploaded",
                "created_at": now,
                "updated_at": now,
            }
        }
        self.transcriptions: dict[str, Transcription] = {}
        self.events = 0

    async def get_upload_session(self, *, upload_id: str) -> dict[str, object] | None:
        return self.sessions.get(upload_id)

    async def create(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: str,
        audio_object_key: str,
        status: str,
        idempotency_key: str | None,
    ) -> Transcription:
        del idempotency_key
        now = datetime.now(tz=UTC)
        existing = self.transcriptions.get(transcription_id)
        if existing is not None:
            return existing
        entity = Transcription(
            id=transcription_id,
            user_id=user_id,
            source_channel=source_channel,
            status=status,
            audio_object_key=audio_object_key,
            progress_percentage=30,
            chunk_total=0,
            chunk_done=0,
            chunk_failed=0,
            assembled_until_chunk=-1,
            partial_revision=0,
            partial_text="",
            raw_complete_text=None,
            created_at=now,
            updated_at=now,
            completed_at=None,
        )
        self.transcriptions[transcription_id] = entity
        return entity

    async def attach_upload_session_to_transcription(
        self,
        *,
        upload_id: str,
        transcription_id: str,
    ) -> str | None:
        session = self.sessions[upload_id]
        if session["transcription_id"] and session["transcription_id"] != transcription_id:
            return str(session["transcription_id"])
        session["transcription_id"] = transcription_id
        return str(session["transcription_id"])

    async def get_by_id(self, transcription_id: str) -> Transcription | None:
        return self.transcriptions.get(transcription_id)

    async def append_event(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, object],
    ) -> None:
        del transcription_id, trace_id, event_type, payload
        self.events += 1


class _FakePublisher:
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
        del transcription_id, user_id, source_channel, audio_object_key, language_hint, trace_id


@pytest.mark.asyncio
async def test_create_transcription_from_upload_id_only() -> None:
    repository = _FakeRepository()
    service = TranscriptionService(repository=repository, queue_publisher=_FakePublisher())

    response = await service.create_transcription(
        data=CreateTranscriptionRequest(
            upload_id="upl-uploaded",
            language_hint=None,
            single_speaker_mode=False,
        ),
        idempotency_key=None,
    )

    assert response.transcription_id
    assert response.status == "queued"
    assert response.poll.status_url.endswith(response.transcription_id)
    assert repository.events == 1
