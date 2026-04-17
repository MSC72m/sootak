def transcription_progress_for_status(status: str) -> int:
    match status:
        case "uploading":
            return 0
        case "queued":
            return 30
        case "processing":
            return 50
        case "partial_available":
            return 95
        case "completed" | "failed" | "canceled":
            return 100
        case _:
            return 0


def transcription_progress_for_processing(*, chunk_done: int, chunk_failed: int, chunk_total: int) -> int:
    base = transcription_progress_for_status("queued")
    cap = transcription_progress_for_status("partial_available")
    if chunk_total <= 0:
        return base

    ratio = min(1.0, max(0.0, (chunk_done + chunk_failed) / chunk_total))
    return int(base + (cap - base) * ratio)
