import os
import wave

import numpy as np

from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.planner import ChunkRecord


def export_chunks(
    *,
    pcm: np.ndarray,
    sample_rate: int,
    output_dir: str,
    plan: list[ChunkRecord],
    config: ChunkConfig,
) -> list[str]:
    os.makedirs(output_dir, exist_ok=True)
    paths: list[str] = []
    for chunk in plan:
        out_path = os.path.join(output_dir, f"{chunk.index:06d}.{config.output_ext}")
        start_idx = int(chunk.start_sec * sample_rate)
        end_idx = int(chunk.end_sec * sample_rate)
        segment = pcm[start_idx:end_idx]
        with wave.open(out_path, "wb") as wf:
            wf.setnchannels(config.analysis_channels)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(segment.astype(np.int16).tobytes())
        paths.append(out_path)
    return paths
