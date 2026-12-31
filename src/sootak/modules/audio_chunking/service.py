import asyncio
from dataclasses import asdict
import os
import tempfile
from time import monotonic

from sootak.common.config import get_settings
from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.exporter import export_chunks_from_wav
from sootak.modules.audio_chunking.manifest import build_manifest, write_manifest
from sootak.modules.audio_chunking.media import NormalizedWav, normalize_media_to_wav
from sootak.modules.audio_chunking.planner import ChunkRecord, build_chunk_plan
from sootak.modules.audio_chunking.silero import SileroVadSegmenter
from sootak.modules.audio_chunking.speech_gate import SpeechGateDecision, evaluate_speech_gate


class AudioChunkingService:
    def __init__(self) -> None:
        self._settings = get_settings()

    async def plan_and_export(
        self,
        *,
        input_path: str,
        config: ChunkConfig,
    ) -> tuple[list[ChunkRecord], list[str], str, str, dict[str, float]]:
        config.validate()
        # Justified thread offload: this pipeline is CPU-bound (ffmpeg decode, NumPy DSP, WAV export)
        # and relies on synchronous libraries; keeping it off the event loop preserves API/worker responsiveness.
        return await asyncio.to_thread(self._plan_and_export_sync, input_path, config)

    def _plan_and_export_sync(
        self,
        input_path: str,
        config: ChunkConfig,
    ) -> tuple[list[ChunkRecord], list[str], str, str, dict[str, float]]:
        timings_ms: dict[str, float] = {}
        window_bytes = self._settings.asr_wav_scan_window_bytes

        # 1. Normalize to a deterministic, seekable 16k/mono/pcm_s16le WAV on disk
        #    (Mechanism 3 + root-cause OOM fix: never load the whole recording).
        started = monotonic()
        norm_path = normalize_media_to_wav(
            input_path,
            ffmpeg_binary=self._settings.asr_ffmpeg_binary,
            sample_rate=config.analysis_sample_rate,
            channels=config.analysis_channels,
            timeout_sec=self._settings.asr_ffmpeg_timeout_sec,
        )
        timings_ms["normalize_ms"] = max(0.0, (monotonic() - started) * 1000.0)

        try:
            reader = NormalizedWav(norm_path)
            total_duration_sec = reader.duration_sec

            started = monotonic()
            segmenter = SileroVadSegmenter(
                model_path=self._settings.asr_silero_vad_model_path,
                threshold=self._settings.asr_silero_vad_threshold,
                exit_threshold=self._settings.asr_silero_vad_exit_threshold,
                min_speech_sec=self._settings.asr_silero_vad_min_speech_sec,
                min_silence_sec=self._settings.asr_silero_vad_min_silence_sec,
                speech_pad_sec=self._settings.asr_silero_vad_speech_pad_sec,
                merge_gap_sec=self._settings.asr_silero_vad_merge_gap_sec,
            )
            speech_segments = segmenter.find_speech(reader=reader, window_bytes=window_bytes)
            plan = build_chunk_plan(speech_segments=speech_segments, config=config)
            timings_ms["plan_ms"] = max(0.0, (monotonic() - started) * 1000.0)
            timings_ms["decode_ms"] = 0.0  # decode folded into normalize + streaming scan

            out_dir = tempfile.mkdtemp(prefix="sootak-chunks-")
            started = monotonic()
            chunk_paths = export_chunks_from_wav(
                reader=reader,
                output_dir=out_dir,
                plan=plan,
                config=config,
                max_workers=self._settings.worker_prepare_export_workers,
            )
            timings_ms["export_ms"] = max(0.0, (monotonic() - started) * 1000.0)

            manifest_path = os.path.join(out_dir, "manifest.json")
            started = monotonic()
            manifest = build_manifest(source_duration_sec=total_duration_sec, config=config, chunks=plan)
            write_manifest(manifest_path, manifest)

            analysis_path = os.path.join(out_dir, "analysis.log")
            with open(analysis_path, "w", encoding="utf-8") as f:
                f.write(f"source_duration_sec={total_duration_sec}\n")
                f.write("vad_backend=silero\n")
                f.write(f"speech_segment_count={len(speech_segments)}\n")
                f.write(f"chunk_count={len(plan)}\n")
                f.write(
                    f"forced_cut_count={sum(1 for c in plan if c.boundary_after == 'forced')}\n"
                )
                f.write(f"config={asdict(config)}\n")
            timings_ms["manifest_ms"] = max(0.0, (monotonic() - started) * 1000.0)
        finally:
            # The normalized WAV is a scratch artifact; chunk files are already written.
            try:
                os.remove(norm_path)
            except OSError:
                pass

        return plan, chunk_paths, manifest_path, analysis_path, timings_ms

    def evaluate_speech_gate(self, file_path: str) -> SpeechGateDecision | None:
        """Run the RMS speech gate on a chunk WAV (sync; called via to_thread)."""
        try:
            reader = NormalizedWav(file_path)
            samples = reader.read_range(start_sec=0.0, end_sec=reader.duration_sec)
            return evaluate_speech_gate(
                samples,
                sample_rate=reader.sample_rate,
                window_ms=self._settings.asr_speech_gate_window_ms,
                silence_rms=self._settings.asr_speech_gate_silence_rms,
                window_rms=self._settings.asr_speech_gate_window_rms,
                window_peak=self._settings.asr_speech_gate_window_peak,
                strong_rms=self._settings.asr_speech_gate_strong_rms,
            )
        except (OSError, ValueError, EOFError):
            # A gate failure must never block transcription; fall through to ASR.
            return None
