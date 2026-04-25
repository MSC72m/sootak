from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from sootak.modules.transcription.domain.enums import SourceChannel, UploadStatus


class InitiateUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_channel: SourceChannel
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=3, max_length=128)
    size_bytes: int = Field(gt=0)
    language_hint: str | None = Field(default=None, max_length=16)
    single_speaker_mode: bool = False
    user_id: str | None = Field(default=None, min_length=3, max_length=64)


class InitiateUploadResponse(BaseModel):
    upload_id: str
    status: UploadStatus
    progress_percentage: int
    object_key: str
    multipart_upload_id: str
    total_parts: int
    expires_at: datetime
    complete_url: str


class SignUploadPartsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    part_numbers: list[int] = Field(min_length=1, max_length=1000)


class UploadProgressRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uploaded_parts: int


class UploadProgressResponse(BaseModel):
    upload_id: str
    status: UploadStatus
    progress_percentage: int


class SignedPartUrl(BaseModel):
    part_number: int
    url: str


class SignUploadPartsResponse(BaseModel):
    upload_id: str
    parts: list[SignedPartUrl]


class CompleteUploadPart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    part_number: int
    etag: str = Field(min_length=1, max_length=512)


class CompleteUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parts: list[CompleteUploadPart] = Field(min_length=1, max_length=10000)


class CompleteUploadResponse(BaseModel):
    upload_id: str
    status: UploadStatus
    progress_percentage: int
