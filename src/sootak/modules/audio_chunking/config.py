from dataclasses import dataclass


ALLOWED_SAMPLE_RATES = {8000, 16000, 32000, 48000}
ALLOWED_FRAME_MS = {10, 20, 30}


@dataclass(frozen=True, slots=True)
class ChunkConfig:
    min_sec: float
    target_sec: float
    max_sec: float
    search_radius_sec: float
    analysis_sample_rate: int = 16000
    analysis_channels: int = 1
    silence_noise_db: float = -38.0
    silence_min_duration_sec: float = 0.25
    vad_enabled: bool = False
    vad_mode: int = 2
    frame_ms: int = 30
    output_codec: str = "pcm_s16le"
    output_ext: str = "wav"

    def validate(self) -> None:
        if not (0 < self.min_sec <= self.target_sec <= self.max_sec):
            raise ValueError("invalid duration limits: expected 0 < min <= target <= max")
        if self.search_radius_sec < 0:
            raise ValueError("search_radius_sec must be >= 0")
        if self.analysis_sample_rate not in ALLOWED_SAMPLE_RATES:
            raise ValueError("analysis_sample_rate must be one of 8000, 16000, 32000, 48000")
        if self.silence_min_duration_sec <= 0:
            raise ValueError("silence_min_duration_sec must be > 0")
        if self.vad_enabled and self.frame_ms not in ALLOWED_FRAME_MS:
            raise ValueError("frame_ms must be one of 10, 20, 30 when vad_enabled=true")
