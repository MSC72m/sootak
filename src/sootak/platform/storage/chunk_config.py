from sootak.common.config import get_settings


def default_chunk_config() -> dict[str, float]:
    settings = get_settings()
    return {
        "min_sec": settings.chunk_min_sec,
        "target_sec": settings.chunk_target_sec,
        "max_sec": settings.chunk_max_sec,
        "search_radius_sec": settings.chunk_search_radius_sec,
        "silence_noise_db": settings.chunk_silence_noise_db,
        "silence_min_duration_sec": settings.chunk_silence_min_duration_sec,
    }
