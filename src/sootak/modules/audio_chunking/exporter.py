from concurrent.futures import ThreadPoolExecutor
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
    max_workers: int = 1,
) -> list[str]:
    os.makedirs(output_dir, exist_ok=True)
    chunks = list(plan)
    if not chunks:
        return []

    def _write_chunk(chunk: ChunkRecord) -> str:
        out_path = os.path.join(output_dir, f"{chunk.index:06d}.{config.output_ext}")
        start_idx = int(chunk.start_sec * sample_rate)
        end_idx = int(chunk.end_sec * sample_rate)
        segment = pcm[start_idx:end_idx]
        with wave.open(out_path, "wb") as wf:
            wf.setnchannels(config.analysis_channels)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(segment.astype(np.int16).tobytes())
        return out_path

    worker_count = max(1, min(int(max_workers), len(chunks)))
    if worker_count == 1:
        return [_write_chunk(chunk) for chunk in chunks]

    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="chunk-export") as executor:
        return list(executor.map(_write_chunk, chunks))
