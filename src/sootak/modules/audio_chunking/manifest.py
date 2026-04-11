import json
from dataclasses import asdict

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
                "start_sec": c.start_sec,
                "end_sec": c.end_sec,
                "duration_sec": c.duration_sec,
                "cut_reason": c.cut_reason,
                "selected_candidate_source": c.selected_candidate_source,
                "selected_candidate_confidence": c.selected_candidate_confidence,
            }
            for c in chunks
        ],
        "metrics": {
            "total_chunks": len(chunks),
            "forced_cut_count": sum(1 for c in chunks if c.cut_reason == "forced_max"),
        },
    }


def write_manifest(path: str, manifest: dict[str, object]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=True, indent=2)
