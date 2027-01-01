from typing import cast

import pytest

from sootak.modules.transcription.application.contracts import TranscriptionRepository
from sootak.modules.transcription.application.upload_contracts import InitiateUploadInput
from sootak.modules.transcription.application.upload_service import UploadService
from sootak.modules.transcription.domain.enums import SourceChannel, UploadStatus
from sootak.modules.transcription.domain.value_objects import UploadSession


class _FakeRepository:
    def __init__(self) -> None:
        self.existing_by_key: dict[str, str] = {}
        self.sessions_by_upload_id: dict[str, UploadSession] = {}
        self.return_existing_on_create: str | None = None
        self.create_calls = 0

    async def find_upload_session_by_idempotency_key(self, *, idempotency_key: str) -> str | None:
        return self.existing_by_key.get(idempotency_key)

    async def get_upload_session(self, *, upload_id: str) -> UploadSession | None:
        return self.sessions_by_upload_id.get(upload_id)

    async def create_upload_session(
        self,
        *,
        upload_id: str,
        user_id: str,
        source_channel: str,
        object_key: str,
        bucket_name: str,
        content_type: str,
        expected_size_bytes: int,
        multipart_upload_id: str,
        total_parts: int,
        idempotency_key: str | None,
    ) -> str | None:
        del (
            upload_id,
            user_id,
            source_channel,
            object_key,
            bucket_name,
            content_type,
            expected_size_bytes,
            multipart_upload_id,
            total_parts,
            idempotency_key,
        )
        self.create_calls += 1
        return self.return_existing_on_create

    async def claim_internal_message(self, *, idempotency_key: str) -> bool:
        del idempotency_key
        return True

    async def find_internal_message_result(self, *, idempotency_key: str) -> str | None:
        del idempotency_key
        return None

    async def complete_internal_message(self, *, idempotency_key: str, result_ref: str) -> None:
        del idempotency_key, result_ref

    async def release_internal_message(self, *, idempotency_key: str) -> None:
        del idempotency_key

    async def create_chunks(self, *, transcription_id: str, chunks: list[object]) -> None:
        del transcription_id, chunks

    async def mark_processing(self, **kwargs: object) -> object:
        del kwargs
        return None

    async def mark_chunk_done(self, **kwargs: object) -> None:
        del kwargs

    async def mark_chunk_failed(self, **kwargs: object) -> None:
        del kwargs

    async def append_event(self, **kwargs: object) -> None:
        del kwargs

    async def is_canceled(self, *, transcription_id: str) -> bool:
        del transcription_id
        return False

    async def get_by_id(self, transcription_id: str):
        del transcription_id
        return None

    async def cancel_transcription(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        source: str,
        reason: str,
    ):
        del transcription_id, trace_id, source, reason
        return None

    async def create(self, **kwargs: object):
        del kwargs
        return None

    async def attach_upload_session_to_transcription(
        self,
        *,
        upload_id: str,
        transcription_id: str,
    ) -> str | None:
        del upload_id, transcription_id
        return None

    async def set_upload_progress(
        self,
        *,
        upload_id: str,
        uploaded_parts: int,
        uploaded_bytes: int,
        progress_percentage: int,
        status: str,
    ) -> None:
        del upload_id, uploaded_parts, uploaded_bytes, progress_percentage, status

    async def set_upload_progress_from_parts(
        self,
        *,
        upload_id: str,
        uploaded_parts: int,
        status: str,
    ) -> None:
        del upload_id, uploaded_parts, status

    async def fail_upload_session(self, *, upload_id: str, message: str, **kwargs: object) -> None:
        del upload_id, message, kwargs


class _FakeStorage:
    def __init__(self) -> None:
        self.create_calls = 0
        self.abort_calls = 0

    def build_raw_audio_key(self, *, upload_id: str, filename: str | None) -> str:
        return f"raw/{upload_id}/{filename or 'input.bin'}"

    async def create_multipart_upload(
        self,
        *,
        key: str,
        content_type: str,
        metadata: dict[str, str],
    ) -> str:
        del key, content_type, metadata
        self.create_calls += 1
        return "multipart-1"

    async def sign_upload_part(
        self,
        *,
        key: str,
        multipart_upload_id: str,
        part_number: int,
        expires_in_sec: int,
    ) -> str:
        del key, multipart_upload_id, part_number, expires_in_sec
        raise NotImplementedError

    async def complete_multipart_upload(self, *, key: str, multipart_upload_id: str, parts: list) -> None:
        del key, multipart_upload_id, parts
        raise NotImplementedError

    async def abort_multipart_upload(self, *, key: str, multipart_upload_id: str) -> None:
        del key, multipart_upload_id
        self.abort_calls += 1


@pytest.mark.asyncio
async def test_initiate_reuses_existing_session_without_new_side_effects() -> None:
    repo = _FakeRepository()
    storage = _FakeStorage()
    service = UploadService(repository=cast(TranscriptionRepository, repo), storage=storage)

    repo.existing_by_key["idem-1"] = "upl-existing"
    repo.sessions_by_upload_id["upl-existing"] = UploadSession(
        id="upl-existing",
        transcription_id=None,
        user_id="usr-existing",
        source_channel=SourceChannel.WEB,
        object_key="raw/upl-existing/input.wav",
        bucket_name="voice-messages",
        content_type="audio/wav",
        expected_size_bytes=1024,
        multipart_upload_id="multipart-existing",
        total_parts=3,
        uploaded_parts=1,
        uploaded_bytes=256,
        progress_percentage=14,
        status=UploadStatus.UPLOADING,
    )

    result = await service.initiate(
        data=InitiateUploadInput(
            source_channel=SourceChannel.WEB,
            filename="input.wav",
            content_type="audio/wav",
            size_bytes=1024,
            language_hint=None,
            single_speaker_mode=False,
            idempotency_key="idem-1",
            user_id=None,
        )
    )

    assert result.upload_id == "upl-existing"
    assert result.status == "uploading"
    assert repo.create_calls == 0
    assert storage.create_calls == 0


@pytest.mark.asyncio
async def test_initiate_aborts_new_multipart_when_create_reports_existing_session() -> None:
    repo = _FakeRepository()
    storage = _FakeStorage()
    service = UploadService(repository=cast(TranscriptionRepository, repo), storage=storage)

    repo.return_existing_on_create = "upl-existing"
    repo.sessions_by_upload_id["upl-existing"] = UploadSession(
        id="upl-existing",
        transcription_id=None,
        user_id="usr-existing",
        source_channel=SourceChannel.WEB,
        object_key="raw/upl-existing/input.wav",
        bucket_name="voice-messages",
        content_type="audio/wav",
        expected_size_bytes=1024,
        multipart_upload_id="multipart-existing",
        total_parts=4,
        uploaded_parts=1,
        uploaded_bytes=256,
        progress_percentage=18,
        status=UploadStatus.UPLOADING,
    )

    result = await service.initiate(
        data=InitiateUploadInput(
            source_channel=SourceChannel.WEB,
            filename="input.wav",
            content_type="audio/wav",
            size_bytes=1024,
            language_hint=None,
            single_speaker_mode=False,
            idempotency_key="idem-race",
            user_id=None,
        )
    )

    assert result.upload_id == "upl-existing"
    assert result.status == "uploading"
    assert repo.create_calls == 1
    assert storage.create_calls == 1
    assert storage.abort_calls == 1
