from sootak.modules.transcription.domain.enums import TranscriptionStatus


def transcription_progress_for_status(status: str | TranscriptionStatus) -> int:
    status_value = str(status)
    match status_value:
        case TranscriptionStatus.UPLOADING:
            return 0
        case TranscriptionStatus.QUEUED:
            return 30
        case TranscriptionStatus.PROCESSING:
            return 50
        case TranscriptionStatus.PARTIAL_AVAILABLE:
            return 95
        case TranscriptionStatus.COMPLETED | TranscriptionStatus.FAILED | TranscriptionStatus.CANCELED:
            return 100
        case _:
            return 0


def transcription_progress_for_processing(*, chunk_done: int, chunk_failed: int, chunk_total: int) -> int:
    base = transcription_progress_for_status(TranscriptionStatus.QUEUED)
    cap = transcription_progress_for_status(TranscriptionStatus.PARTIAL_AVAILABLE)
    if chunk_total <= 0:
        return base

    ratio = min(1.0, max(0.0, (chunk_done + chunk_failed) / chunk_total))
    return int(base + (cap - base) * ratio)
