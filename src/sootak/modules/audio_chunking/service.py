import asyncio
import os
import tempfile
from dataclasses import asdict

from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.exporter import export_chunks
from sootak.modules.audio_chunking.manifest import build_manifest, write_manifest
from sootak.modules.audio_chunking.planner import ChunkRecord, build_chunk_plan
from sootak.modules.audio_chunking.pyav_analysis import (
    detect_candidates_from_energy,
    load_mono_pcm16,
)


class AudioChunkingService:
    async def plan_and_export(
        self,
        *,
        input_path: str,
        config: ChunkConfig,
    ) -> tuple[list[ChunkRecord], list[str], str, str]:
        config.validate()
        # Justified thread offload: this pipeline is CPU-bound (PyAV decode, NumPy DSP, WAV export)
        # and relies on synchronous libraries; keeping it off the event loop preserves API/worker responsiveness.
        return await asyncio.to_thread(self._plan_and_export_sync, input_path, config)

    def _plan_and_export_sync(
        self,
        input_path: str,
        config: ChunkConfig,
    ) -> tuple[list[ChunkRecord], list[str], str, str]:
        pcm, sample_rate, total_duration_sec = load_mono_pcm16(input_path, config.analysis_sample_rate)
        candidates = detect_candidates_from_energy(pcm, sample_rate, config)
        plan = build_chunk_plan(
            total_duration_sec=total_duration_sec,
            candidates=candidates,
            config=config,
        )

        out_dir = tempfile.mkdtemp(prefix="sootak-chunks-")
        chunk_paths = export_chunks(
            pcm=pcm,
            sample_rate=sample_rate,
            output_dir=out_dir,
            plan=plan,
            config=config,
        )

        manifest_path = os.path.join(out_dir, "manifest.json")
        manifest = build_manifest(source_duration_sec=total_duration_sec, config=config, chunks=plan)
        write_manifest(manifest_path, manifest)

        analysis_path = os.path.join(out_dir, "analysis.log")
        with open(analysis_path, "w", encoding="utf-8") as f:
            f.write(f"source_duration_sec={total_duration_sec}\n")
            f.write(f"candidate_count={len(candidates)}\n")
            f.write(f"chunk_count={len(plan)}\n")
            f.write(
                f"forced_cut_count={sum(1 for c in plan if c.cut_reason == 'forced_max')}\n"
            )
            f.write(f"config={asdict(config)}\n")

        return plan, chunk_paths, manifest_path, analysis_path
