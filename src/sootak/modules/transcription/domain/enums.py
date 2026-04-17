from enum import StrEnum


class TranscriptionStatus(StrEnum):
    UPLOADING = "uploading"
    QUEUED = "queued"
    PROCESSING = "processing"
    PARTIAL_AVAILABLE = "partial_available"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


class UploadStatus(StrEnum):
    INITIATED = "initiated"
    UPLOADING = "uploading"
    UPLOADED = "uploaded"
    FAILED = "failed"
    ABORTED = "aborted"
    EXPIRED = "expired"


class ChunkStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"
    CANCELED = "canceled"


class SourceChannel(StrEnum):
    WEB = "web"
    BALE = "bale"
    TELEGRAM = "telegram"
    RUBIKA = "rubika"
