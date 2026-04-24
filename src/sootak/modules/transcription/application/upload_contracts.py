from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sootak.modules.transcription.domain.enums import SourceChannel, UploadStatus


@dataclass(slots=True)
class InitiateUploadInput:
    source_channel: SourceChannel
    filename: str
    content_type: str
    size_bytes: int
    language_hint: str | None
    single_speaker_mode: bool
    idempotency_key: str | None
    user_id: str | None


@dataclass(slots=True)
class UploadPartETag:
    part_number: int
    etag: str


@dataclass(slots=True)
class CompleteUploadInput:
    upload_id: str
    parts: list[UploadPartETag]


@dataclass(slots=True)
class InitiateUploadOutput:
    upload_id: str
    status: UploadStatus
    progress_percentage: int
    object_key: str
    multipart_upload_id: str
    total_parts: int
    expires_at: datetime
    complete_url: str


@dataclass(slots=True)
class SignedPartUrl:
    part_number: int
    url: str


@dataclass(slots=True)
class SignUploadPartsOutput:
    upload_id: str
    parts: list[SignedPartUrl]


@dataclass(slots=True)
class CompleteUploadOutput:
    upload_id: str
    status: UploadStatus
    progress_percentage: int


@dataclass(slots=True)
class UploadProgressOutput:
    upload_id: str
    status: UploadStatus
    progress_percentage: int


class UploadStoragePort(Protocol):
    def build_raw_audio_key(self, *, upload_id: str, filename: str | None) -> str: ...

    async def create_multipart_upload(
        self,
        *,
        key: str,
        content_type: str,
        metadata: dict[str, str],
    ) -> str: ...

    async def sign_upload_part(
        self,
        *,
        key: str,
        multipart_upload_id: str,
        part_number: int,
        expires_in_sec: int,
    ) -> str: ...

    async def complete_multipart_upload(
        self,
        *,
        key: str,
        multipart_upload_id: str,
        parts: list[UploadPartETag],
    ) -> None: ...

    async def abort_multipart_upload(
        self,
        *,
        key: str,
        multipart_upload_id: str,
    ) -> None: ...
