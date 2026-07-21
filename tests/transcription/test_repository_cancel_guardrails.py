from datetime import UTC, datetime

import pytest

from sootak.modules.transcription.domain.enums import (
    ChunkStatus,
    SourceChannel,
    TranscriptionStatus,
)
from sootak.modules.transcription.domain.events import TranscriptionEventType
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.modules.transcription.infrastructure.models import (
    TranscriptionChunkModel,
    TranscriptionModel,
    UserModel,
)
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
    _empty_transcript_failure_cause,
)


class _FakeSession:
    def __init__(self, *, transcription_status: TranscriptionStatus) -> None:
        now = datetime.now(tz=UTC)
        self.transcription = TranscriptionModel(
            id="trn_1",
            user_id="usr_1",
            source_channel=SourceChannel.WEB,
            status=transcription_status,
            audio_object_key="raw/key.wav",
            progress_percentage=10,
            chunk_total=2,
            chunk_done=0,
            chunk_failed=0,
            assembled_until_chunk=-1,
            partial_revision=0,
            partial_text="",
            raw_complete_text=None,
            created_at=now,
            updated_at=now,
            started_at=None,
            canceled_at=(now if transcription_status == TranscriptionStatus.CANCELED else None),
            completed_at=None,
        )
        self.chunk = TranscriptionChunkModel(
            id="chk_1",
            transcription_id="trn_1",
            chunk_index=0,
            status=ChunkStatus.PENDING,
            core_start_sec=0.0,
            core_end_sec=1.0,
            chunk_object_key="chunks/key.wav",
            transcript_raw=None,
            created_at=now,
            updated_at=now,
        )
        self.commits = 0
        self.rollbacks = 0

    async def get(self, model: type, key: str) -> object | None:
        if model.__name__ == UserModel.__name__:
            return UserModel(id="usr_1")
        if model.__name__ == TranscriptionModel.__name__:
            return self.transcription if key == "trn_1" else None
        if model.__name__ == TranscriptionChunkModel.__name__:
            return self.chunk if key == "chk_1" else None
        return None

    async def execute(self, stmt: object) -> object:
        del stmt
        transcription = self.transcription

        class _R:
            def scalar_one_or_none(self) -> TranscriptionModel:
                del self
                return transcription

        return _R()

    def add(self, _: object) -> None:
        return

    def add_all(self, _: list[object]) -> None:
        return

    async def flush(self) -> None:
        return

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def refresh(self, _: object) -> None:
        return


@pytest.mark.asyncio
async def test_mark_chunk_done_is_noop_when_canceled() -> None:
    fake_session = _FakeSession(transcription_status=TranscriptionStatus.CANCELED)
    repository = SqlAlchemyTranscriptionRepository(fake_session)  # type: ignore[arg-type]
    await repository.mark_chunk_done(
        transcription_id="trn_1",
        chunk_id="chk_1",
        transcript_raw="hello",
    )
    assert fake_session.rollbacks == 1


@pytest.mark.asyncio
async def test_mark_chunk_failed_is_noop_when_canceled() -> None:
    fake_session = _FakeSession(transcription_status=TranscriptionStatus.CANCELED)
    repository = SqlAlchemyTranscriptionRepository(fake_session)  # type: ignore[arg-type]
    await repository.mark_chunk_failed(
        transcription_id="trn_1",
        chunk_id="chk_1",
        error_message="boom",
        failure_cause=FailureCause.CHUNK_PROCESSING_FAILED,
    )
    assert fake_session.rollbacks == 1


@pytest.mark.asyncio
async def test_mark_processing_is_noop_when_canceled() -> None:
    fake_session = _FakeSession(transcription_status=TranscriptionStatus.CANCELED)
    repository = SqlAlchemyTranscriptionRepository(fake_session)  # type: ignore[arg-type]
    entity = await repository.mark_processing(
        transcription_id="trn_1",
        trace_id="trc_1",
        event_type=TranscriptionEventType.JOB_PROCESSING_STARTED_V1,
        payload={"chunk_total": 1},
    )
    assert entity is not None
    assert entity.status == TranscriptionStatus.CANCELED
    assert fake_session.commits == 0


@pytest.mark.asyncio
async def test_mark_no_audio_terminally_fails_non_canceled_job() -> None:
    fake_session = _FakeSession(transcription_status=TranscriptionStatus.PROCESSING)
    repository = SqlAlchemyTranscriptionRepository(fake_session)  # type: ignore[arg-type]

    await repository.mark_no_audio(
        transcription_id="trn_1",
        failure_cause=FailureCause.NO_AUDIO,
        failure_message="No usable speech detected in audio",
    )

    assert fake_session.transcription.status == TranscriptionStatus.FAILED
    assert fake_session.transcription.failure_cause == FailureCause.NO_AUDIO
    assert fake_session.transcription.progress_percentage == 100
    assert fake_session.transcription.completed_at is not None
    assert fake_session.commits == 1


def test_empty_transcript_quality_metadata_distinguishes_insufficient_speech() -> None:
    now = datetime.now(tz=UTC)
    insufficient = TranscriptionChunkModel(
        id="chk_insufficient",
        transcription_id="trn_1",
        chunk_index=0,
        status=ChunkStatus.DONE,
        core_start_sec=0.0,
        core_end_sec=1.0,
        chunk_object_key="chunks/insufficient.wav",
        transcript_raw="",
        quality_metadata='{"speech_gate": {"decision": "insufficient_speech"}}',
        created_at=now,
        updated_at=now,
    )
    silence = TranscriptionChunkModel(
        id="chk_silence",
        transcription_id="trn_1",
        chunk_index=1,
        status=ChunkStatus.DONE,
        core_start_sec=1.0,
        core_end_sec=2.0,
        chunk_object_key="chunks/silence.wav",
        transcript_raw="",
        quality_metadata='{"speech_gate": {"decision": "silence"}}',
        created_at=now,
        updated_at=now,
    )

    assert _empty_transcript_failure_cause([insufficient]) == FailureCause.INSUFFICIENT_SPEECH
    assert _empty_transcript_failure_cause([silence]) == FailureCause.NO_AUDIO


@pytest.mark.asyncio
async def test_claim_cleanup_pending_is_atomic_for_completed_job() -> None:
    fake_session = _FakeSession(transcription_status=TranscriptionStatus.COMPLETED)
    repository = SqlAlchemyTranscriptionRepository(fake_session)  # type: ignore[arg-type]

    assert await repository.claim_cleanup_pending(transcription_id="trn_1") is True
    assert fake_session.transcription.cleanup_status == "pending"
    assert await repository.claim_cleanup_pending(transcription_id="trn_1") is False
