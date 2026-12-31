from enum import StrEnum


class FailureCause(StrEnum):
    ASR_TIMEOUT = "asr_timeout"
    ASR_TRANSIENT = "asr_transient"
    ASR_LOW_QUALITY = "asr_low_quality"
    ASR_FAILED = "asr_failed"
    NO_AUDIO = "no_audio"
    INSUFFICIENT_SPEECH = "insufficient_speech"
    CLEANUP_FAILED = "cleanup_failed"
    CHUNK_PROCESSING_FAILED = "chunk_processing_failed"
    INTERNAL_MESSAGE_RECLAIMED = "internal_message_reclaimed"
    ORPHAN_RECOVERED = "orphan_recovered"
    UPLOAD_FAILED = "upload_failed"
    MEDIA_DOWNLOAD_FAILED = "media_download_failed"
    BALE_PERMANENT_REJECTION = "bale_permanent_rejection"
    BALE_MEDIA_INGEST_FAILED = "bale_media_ingest_failed"
    TELEGRAM_PERMANENT_REJECTION = "telegram_permanent_rejection"
    TELEGRAM_MEDIA_INGEST_FAILED = "telegram_media_ingest_failed"
