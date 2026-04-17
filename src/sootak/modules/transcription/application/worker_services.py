import logging
import time

from sootak.common.async_runtime import gather_with_fanout_limit
from sootak.common.async_runtime import BaseLimiter
from sootak.common.config import get_settings
from sootak.common.errors import ValidationError
from sootak.common.ids import new_id
from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.transcription.application.contracts import (
    AudioChunkingPort,
    QueuePublisherPort,
    WorkerStoragePort,
    WorkerTranscriptionRepository,
)
from sootak.modules.transcription.domain.events import TranscriptionEvent
from sootak.modules.transcription.domain.value_objects import ChunkCreateInput
from sootak.platform.asr.contracts import AsrAdapter
from sootak.platform.metrics.store import get_metrics_store
from sootak.platform.queue.contracts import ChunkPayload, MessageEnvelope, PreparePayload


logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()


class PrepareTranscriptionWorkerService:
    def __init__(
        self,
        *,
        repository: WorkerTranscriptionRepository,
        storage: WorkerStoragePort,
        chunking: AudioChunkingPort,
        publisher: QueuePublisherPort,
    ) -> None:
        self._repository = repository
        self._storage = storage
        self._chunking = chunking
        self._publisher = publisher
        self._settings = get_settings()

    async def handle(self, envelope: MessageEnvelope, payload: PreparePayload) -> None:
        started = time.monotonic()
        claimed = await self._repository.claim_internal_message(idempotency_key=envelope.idempotency_key)
        if not claimed:
            result_ref = await self._repository.find_internal_message_result(
                idempotency_key=envelope.idempotency_key
            )
            if result_ref:
                return
            raise RuntimeError("prepare message is already being processed")

        try:
            raw_path = await self._storage.download_to_tempfile(key=payload.audio_object_key)
            chunk_config = ChunkConfig(
                min_sec=payload.chunk_config["min_sec"],
                target_sec=payload.chunk_config["target_sec"],
                max_sec=payload.chunk_config["max_sec"],
                search_radius_sec=payload.chunk_config["search_radius_sec"],
                analysis_sample_rate=16000,
                analysis_channels=1,
                silence_noise_db=payload.chunk_config["silence_noise_db"],
                silence_min_duration_sec=payload.chunk_config["silence_min_duration_sec"],
                vad_enabled=True,
                frame_ms=30,
            )
            plan, chunk_paths, manifest_path, analysis_path = await self._chunking.plan_and_export(
                input_path=raw_path,
                config=chunk_config,
            )

            chunks = [
                ChunkCreateInput(
                    chunk_id=new_id("chk"),
                    chunk_index=idx,
                    start_sec=record.start_sec,
                    end_sec=record.end_sec,
                    chunk_object_key=f"chunks/{payload.transcription_id}/{idx:06d}.wav",
                )
                for idx, record in enumerate(plan)
            ]

            await gather_with_fanout_limit(
                [
                    self._storage.upload_file(
                        key=chunk.chunk_object_key,
                        path=chunk_path,
                        metadata={
                            "job-id": payload.transcription_id,
                            "user-id": payload.user_id,
                            "artifact-type": "chunk",
                        },
                    )
                    for chunk, chunk_path in zip(chunks, chunk_paths, strict=True)
                ],
                max_concurrency=self._settings.worker_prepare_io_fanout,
            )

            manifest_key = f"manifests/{payload.transcription_id}/manifest.json"
            analysis_key = f"analysis/{payload.transcription_id}/analysis.log"
            await gather_with_fanout_limit(
                [
                    self._storage.upload_file(
                        key=manifest_key,
                        path=manifest_path,
                        metadata={
                            "job-id": payload.transcription_id,
                            "user-id": payload.user_id,
                            "artifact-type": "manifest",
                        },
                    ),
                    self._storage.upload_file(
                        key=analysis_key,
                        path=analysis_path,
                        metadata={
                            "job-id": payload.transcription_id,
                            "user-id": payload.user_id,
                            "artifact-type": "analysis",
                        },
                    ),
                ],
                max_concurrency=self._settings.worker_prepare_io_fanout,
            )

            await self._repository.create_chunks(transcription_id=payload.transcription_id, chunks=chunks)

            processing_event = TranscriptionEvent.job_processing_started(
                transcription_id=payload.transcription_id,
                trace_id=envelope.trace_id,
                message_id=envelope.message_id,
                message_type=str(envelope.type),
                idempotency_key=envelope.idempotency_key,
                source_channel=payload.source_channel,
                manifest_object_key=manifest_key,
                analysis_object_key=analysis_key,
                chunk_total=len(chunks),
            )
            await self._repository.mark_processing(
                transcription_id=payload.transcription_id,
                trace_id=envelope.trace_id,
                event_type=processing_event.event_type,
                payload=processing_event.payload,
            )

            await gather_with_fanout_limit(
                [
                    self._publisher.publish_chunk(
                        transcription_id=payload.transcription_id,
                        chunk_id=chunk.chunk_id,
                        chunk_index=chunk.chunk_index,
                        chunk_object_key=chunk.chunk_object_key,
                        start_sec=chunk.start_sec,
                        end_sec=chunk.end_sec,
                        language_hint=payload.language_hint,
                        trace_id=envelope.trace_id,
                    )
                    for chunk in chunks
                ],
                max_concurrency=self._settings.worker_prepare_io_fanout,
            )

            await self._repository.complete_internal_message(
                idempotency_key=envelope.idempotency_key,
                result_ref=payload.transcription_id,
            )
            duration_ms = max(0.0, (time.monotonic() - started) * 1000.0)
            await metrics_store.record(
                metric_name="worker_prepare_duration_ms",
                value=duration_ms,
                tags={"result": "ok"},
            )
            await metrics_store.record(
                metric_name="worker_prepare_chunk_count",
                value=float(len(chunks)),
                tags={"result": "ok"},
            )
        except (RuntimeError, ValueError, ValidationError):
            duration_ms = max(0.0, (time.monotonic() - started) * 1000.0)
            await metrics_store.record(
                metric_name="worker_prepare_duration_ms",
                value=duration_ms,
                tags={"result": "error"},
            )
            logger.exception(
                "prepare worker failed",
                extra={
                    "trace_id": envelope.trace_id,
                    "job_id": payload.transcription_id,
                    "message_id": envelope.message_id,
                },
            )
            await self._repository.release_internal_message(idempotency_key=envelope.idempotency_key)
            raise


class TranscribeChunkWorkerService:
    def __init__(
        self,
        *,
        repository: WorkerTranscriptionRepository,
        storage: WorkerStoragePort,
        asr_adapter: AsrAdapter,
        asr_call_limiter: BaseLimiter | None = None,
    ) -> None:
        self._repository = repository
        self._storage = storage
        self._asr_adapter = asr_adapter
        self._asr_call_limiter = asr_call_limiter

    async def handle(self, envelope: MessageEnvelope, payload: ChunkPayload) -> None:
        started = time.monotonic()
        claimed = await self._repository.claim_internal_message(idempotency_key=envelope.idempotency_key)
        if not claimed:
            result_ref = await self._repository.find_internal_message_result(
                idempotency_key=envelope.idempotency_key
            )
            if result_ref:
                return
            raise RuntimeError("chunk message is already being processed")

        try:
            chunk_local_path = await self._storage.download_to_tempfile(key=payload.chunk_object_key)
            if self._asr_call_limiter is None:
                transcript_raw = await self._asr_adapter.transcribe_file(
                    file_path=chunk_local_path,
                    language_hint=payload.language_hint,
                )
            else:
                async with self._asr_call_limiter.permit(file_path=chunk_local_path):
                    transcript_raw = await self._asr_adapter.transcribe_file(
                        file_path=chunk_local_path,
                        language_hint=payload.language_hint,
                    )
            await self._repository.mark_chunk_done(
                transcription_id=payload.transcription_id,
                chunk_id=payload.chunk_id,
                transcript_raw=transcript_raw,
            )
            await self._repository.append_event(
                event=TranscriptionEvent.chunk_transcription_received(
                    transcription_id=payload.transcription_id,
                    trace_id=envelope.trace_id,
                    chunk_id=payload.chunk_id,
                    chunk_index=payload.chunk_index,
                    chunk_object_key=payload.chunk_object_key,
                    start_sec=payload.start_sec,
                    end_sec=payload.end_sec,
                    transcript_raw=transcript_raw,
                ),
            )
            await self._repository.complete_internal_message(
                idempotency_key=envelope.idempotency_key,
                result_ref=payload.chunk_id,
            )
            duration_ms = max(0.0, (time.monotonic() - started) * 1000.0)
            await metrics_store.record(
                metric_name="worker_chunk_duration_ms",
                value=duration_ms,
                tags={"result": "ok"},
            )
            await metrics_store.record(
                metric_name="worker_chunk_transcript_chars",
                value=float(len(transcript_raw)),
                tags={"result": "ok"},
            )
        except (RuntimeError, ValueError, ValidationError) as exc:
            duration_ms = max(0.0, (time.monotonic() - started) * 1000.0)
            await metrics_store.record(
                metric_name="worker_chunk_duration_ms",
                value=duration_ms,
                tags={"result": "error"},
            )
            message = str(exc).strip()
            await self._repository.mark_chunk_failed(
                transcription_id=payload.transcription_id,
                chunk_id=payload.chunk_id,
                error_message=(message[:1000] or "chunk transcription failed"),
            )
            await self._repository.append_event(
                event=TranscriptionEvent.chunk_transcription_failed(
                    transcription_id=payload.transcription_id,
                    trace_id=envelope.trace_id,
                    chunk_id=payload.chunk_id,
                    chunk_index=payload.chunk_index,
                    chunk_object_key=payload.chunk_object_key,
                    error=message[:1000],
                ),
            )
            logger.exception(
                "chunk worker failed",
                extra={
                    "trace_id": envelope.trace_id,
                    "job_id": payload.transcription_id,
                    "chunk_id": payload.chunk_id,
                    "message_id": envelope.message_id,
                },
            )
            await self._repository.release_internal_message(idempotency_key=envelope.idempotency_key)
            raise
