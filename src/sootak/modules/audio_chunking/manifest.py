from dataclasses import asdict
import json

from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.planner import ChunkRecord


def build_manifest(
    *,
    source_duration_sec: float,
    config: ChunkConfig,
    chunks: list[ChunkRecord],
) -> dict[str, object]:
    return {
        "source_duration_sec": source_duration_sec,
        "config": asdict(config),
        "chunks": [
            {
                "index": c.index,
                "core_start_sec": c.core_start_sec,
                "core_end_sec": c.core_end_sec,
                "decode_start_sec": c.decode_start_sec,
                "decode_end_sec": c.decode_end_sec,
                "core_duration_sec": c.core_duration_sec,
                "decode_duration_sec": c.decode_duration_sec,
                "boundary_after": c.boundary_after,
                "selected_gap_confidence": c.selected_gap_confidence,
            }
            for c in chunks
        ],
        "metrics": {
            "total_chunks": len(chunks),
            "forced_cut_count": sum(1 for c in chunks if c.boundary_after == "forced"),
        },
    }


def write_manifest(path: str, manifest: dict[str, object]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=True, indent=2)
