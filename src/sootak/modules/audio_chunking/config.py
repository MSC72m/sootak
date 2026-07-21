from dataclasses import dataclass


ALLOWED_SAMPLE_RATES = {8000, 16000, 32000, 48000}


@dataclass(frozen=True, slots=True)
class ChunkConfig:
    min_sec: float
    target_sec: float
    max_sec: float
    search_radius_sec: float
    analysis_sample_rate: int = 16000
    analysis_channels: int = 1
    forced_split_overlap_sec: float = 0.75
    output_codec: str = "pcm_s16le"
    output_ext: str = "wav"

    def validate(self) -> None:
        if not (0 < self.min_sec <= self.target_sec <= self.max_sec):
            raise ValueError("invalid duration limits: expected 0 < min <= target <= max")
        if self.search_radius_sec < 0:
            raise ValueError("search_radius_sec must be >= 0")
        if self.analysis_sample_rate not in ALLOWED_SAMPLE_RATES:
            raise ValueError("analysis_sample_rate must be one of 8000, 16000, 32000, 48000")
        if self.forced_split_overlap_sec < 0:
            raise ValueError("forced_split_overlap_sec must be >= 0")
        if self.forced_split_overlap_sec >= self.min_sec:
            raise ValueError("forced_split_overlap_sec must be less than min_sec")
