from dataclasses import dataclass

from sootak.modules.transcription.domain.enums import SourceChannel, UploadStatus


@dataclass(slots=True, frozen=True)
class UploadSession:
    id: str
    transcription_id: str | None
    user_id: str
    source_channel: SourceChannel
    object_key: str
    bucket_name: str
    content_type: str
    expected_size_bytes: int
    multipart_upload_id: str
    total_parts: int
    uploaded_parts: int
    uploaded_bytes: int
    progress_percentage: int
    status: UploadStatus


@dataclass(slots=True, frozen=True)
class ChunkCreateInput:
    chunk_id: str
    chunk_index: int
    core_start_sec: float
    core_end_sec: float
    decode_start_sec: float
    decode_end_sec: float
    boundary_after: str
    chunk_object_key: str


@dataclass(slots=True, frozen=True)
class RecoverableChunk:
    chunk_id: str
    chunk_index: int
    core_start_sec: float
    core_end_sec: float
    decode_start_sec: float
    decode_end_sec: float
    boundary_after: str
    chunk_object_key: str
