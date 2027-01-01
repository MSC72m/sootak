import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import json
import logging
import random
import time
from typing import Any

from sootak.common.async_runtime import BaseLimiter, gather_with_fanout_limit
from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.common.tracing import get_tracer
from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.service import AudioChunkingService
from sootak.modules.transcription.application.contracts import (
    AudioChunkingPort,
    QueuePublisherPort,
    TranscriptionBillingPort,
    WorkerStoragePort,
    WorkerTranscriptionRepository,
)
from sootak.modules.transcription.application.errors import (
    RetryableWorkerError,
    TerminalWorkerError,
)
from sootak.modules.transcription.application.postprocessing import parse_snippets
from sootak.modules.transcription.application.transcript_text import (
    is_blank_audio_marker,
    normalize_transcript,
)
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus
from sootak.modules.transcription.domain.events import TranscriptionEvent
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.modules.transcription.domain.value_objects import ChunkCreateInput
from sootak.modules.transcription.infrastructure.billing_adapter import (
    NoopTranscriptionBilling,
)
from sootak.platform.asr.contracts import AsrAdapter, AsrTranscriptionResult
from sootak.platform.asr.dictionary import is_dictionary_echo
from sootak.platform.metrics.store import get_metrics_store
from sootak.platform.queue.contracts import (
    ChunkPayload,
    CleanupPayload,
    MessageEnvelope,
    PreparePayload,
)


logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()
_PREPARE_METRIC_PREFIX = "worker_prepare"


@dataclass(slots=True, frozen=True)
class ChunkCancelAuditRecord:
    transcription_id: str
    chunk_id: str
    chunk_index: int
    started_at_unix_ms: int
    finished_at_unix_ms: int
    cancel_detected_phase: str
    bill_decision: str
    credit_reason: str
    transcript_chars: int
    trace_id: str
    message_id: str


class ChunkCancelAuditPort:
    async def record(self, *, entry: ChunkCancelAuditRecord) -> None: ...


class NoopChunkCancelAudit(ChunkCancelAuditPort):
    async def record(self, *, entry: ChunkCancelAuditRecord) -> None:
        del entry


@dataclass(slots=True, frozen=True)
class ChunkTranscriptionOutcome:
    transcript_raw: str
    quality_metadata: dict[str, object]


async def _claim_worker_message(
    *,
    repository: WorkerTranscriptionRepository,
    envelope: MessageEnvelope,
    payload: PreparePayload | ChunkPayload | CleanupPayload,
) -> bool:
    """Claim the internal message, reclaiming a stale claim when possible.

    Returns True when the caller should run ``core_work`` and False when a
    completed result already exists (idempotent no-op).
    """
    settings = get_settings()
    if await repository.claim_internal_message(idempotency_key=envelope.idempotency_key):
        return True
    if await repository.find_internal_message_result(idempotency_key=envelope.idempotency_key):
        return False
    reclaimed = await repository.reclaim_stale_internal_message(
        idempotency_key=envelope.idempotency_key,
        older_than_seconds=settings.worker_internal_message_recovery_age_sec,
    )
    if not reclaimed:
        raise RuntimeError("message is already being processed")
    logger.warning(
        "reclaimed stale internal message claim",
        extra={
            "trace_id": envelope.trace_id,
            "transcription_id": getattr(payload, "transcription_id", "n/a"),
            "message_id": envelope.message_id,
            "idempotency_key": envelope.idempotency_key,
        },
    )
    await metrics_store.record(
        metric_name="operational_alert_total",
        value=1.0,
        tags={
            "alert_type": "worker_internal_message_reclaimed",
            "transcription_id": getattr(payload, "transcription_id", "n/a"),
        },
    )
    if await repository.claim_internal_message(idempotency_key=envelope.idempotency_key):
        return True
    if await repository.find_internal_message_result(idempotency_key=envelope.idempotency_key):
        return False
    raise RuntimeError("message is already being processed")


async def _run_idempotent_worker_job(
    *,
    repository: WorkerTranscriptionRepository,
    envelope: MessageEnvelope,
    payload: PreparePayload | ChunkPayload | CleanupPayload,
    core_work: Callable[[], Awaitable[tuple[str, dict[str, Any]]]],
    error_handler: Callable[[Exception], Awaitable[bool]],
    metric_name_prefix: str,
) -> None:
    """
    Common worker job template for idempotent async processing.

    Returns (result_ref, metrics_tags)
    """
    started = time.monotonic()
    if not await _claim_worker_message(repository=repository, envelope=envelope, payload=payload):
        return

    async def _spanned_core() -> tuple[str, dict[str, Any]]:
        with get_tracer("sootak.worker").start_as_current_span(
            f"worker.{metric_name_prefix}"
        ) as span:
            span.set_attribute(
                "transcription_id", str(getattr(payload, "transcription_id", ""))
            )
            span.set_attribute("message_id", envelope.message_id)
            span.set_attribute("trace_id", envelope.trace_id)
            return await core_work()

    try:
        result_ref, extra_tags = await _spanned_core()
        await repository.complete_internal_message(
            idempotency_key=envelope.idempotency_key,
            result_ref=result_ref,
        )
        duration_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        tags = {"result": "ok", **extra_tags}
        await metrics_store.record(
            metric_name=f"{metric_name_prefix}_duration_ms",
            value=duration_ms,
            tags=tags,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        duration_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        await metrics_store.record(
            metric_name=f"{metric_name_prefix}_duration_ms",
            value=duration_ms,
            tags={"result": "error"},
        )
        should_reraise = await error_handler(exc)
        if should_reraise:
            raise


class PrepareTranscriptionWorkerService:
    def __init__(
        self,
        *,
        repository: WorkerTranscriptionRepository,
        storage: WorkerStoragePort,
        chunking: AudioChunkingPort,
        publisher: QueuePublisherPort,
        billing: TranscriptionBillingPort | None = None,
    ) -> None:
        self._repository = repository
        self._storage = storage
        self._chunking = chunking
        self._publisher = publisher
        self._billing = billing or NoopTranscriptionBilling()
        self._settings = get_settings()

    def _chunk_config_for(self, payload: PreparePayload) -> ChunkConfig:
        return ChunkConfig(
            min_sec=payload.chunk_config["min_sec"],
            target_sec=payload.chunk_config["target_sec"],
            max_sec=payload.chunk_config["max_sec"],
            search_radius_sec=payload.chunk_config["search_radius_sec"],
            analysis_sample_rate=16000,
            analysis_channels=1,
            forced_split_overlap_sec=self._settings.asr_forced_split_overlap_sec,
        )

    async def _download_and_plan(self, payload: PreparePayload) -> tuple[Any, list[str], str, str, dict[str, float], float, float]:
        started = time.monotonic()
        raw_path = await self._storage.download_to_tempfile(key=payload.audio_object_key)
        raw_download_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        started = time.monotonic()
        plan, chunk_paths, manifest_path, analysis_path, chunking_timings = await self._chunking.plan_and_export(
            input_path=raw_path,
            config=self._chunk_config_for(payload),
        )
        chunking_total_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        return plan, chunk_paths, manifest_path, analysis_path, chunking_timings, raw_download_ms, chunking_total_ms

    @staticmethod
    def _build_chunk_inputs(payload: PreparePayload, plan: Any) -> list[ChunkCreateInput]:
        return [
            ChunkCreateInput(
                chunk_id=new_id("chk"),
                chunk_index=idx,
                core_start_sec=record.core_start_sec,
                core_end_sec=record.core_end_sec,
                decode_start_sec=record.decode_start_sec,
                decode_end_sec=record.decode_end_sec,
                boundary_after=record.boundary_after,
                chunk_object_key=f"chunks/{payload.transcription_id}/{idx:06d}.wav",
            )
            for idx, record in enumerate(plan)
        ]

    async def _upload_chunks(self, payload: PreparePayload, chunks: list[ChunkCreateInput], chunk_paths: list[str]) -> float:
        chunk_upload_items = [
            (
                chunk.chunk_object_key,
                chunk_path,
                {"job-id": payload.transcription_id, "user-id": payload.user_id, "artifact-type": "chunk"},
            )
            for chunk, chunk_path in zip(chunks, chunk_paths, strict=True)
        ]
        started = time.monotonic()
        await self._storage.upload_files(
            items=chunk_upload_items,
            max_concurrency=self._settings.worker_prepare_upload_fanout,
        )
        return max(0.0, (time.monotonic() - started) * 1000.0)

    async def _upload_artifacts(
        self, payload: PreparePayload, manifest_path: str, analysis_path: str
    ) -> tuple[str, str, float]:
        manifest_key = f"manifests/{payload.transcription_id}/manifest.json"
        analysis_key = f"analysis/{payload.transcription_id}/analysis.log"
        started = time.monotonic()
        await self._storage.upload_files(
            items=[
                (manifest_key, manifest_path, {"job-id": payload.transcription_id, "user-id": payload.user_id, "artifact-type": "manifest"}),
                (analysis_key, analysis_path, {"job-id": payload.transcription_id, "user-id": payload.user_id, "artifact-type": "analysis"}),
            ],
            max_concurrency=min(2, self._settings.worker_prepare_upload_fanout),
        )
        return manifest_key, analysis_key, max(0.0, (time.monotonic() - started) * 1000.0)

    async def _mark_processing_started(
        self, payload: PreparePayload, envelope: MessageEnvelope, chunks: list[ChunkCreateInput], manifest_key: str, analysis_key: str
    ) -> None:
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
        if payload.source_channel == SourceChannel.BALE:
            await self._publisher.publish_adapter_bale_orchestrate(
                transcription_id=payload.transcription_id,
                chat_id=payload.user_id.removeprefix("bale:"),
                trace_id=envelope.trace_id,
                force=False,
            )
        elif payload.source_channel == SourceChannel.TELEGRAM:
            await self._publisher.publish_adapter_telegram_orchestrate(
                transcription_id=payload.transcription_id,
                chat_id=payload.user_id.removeprefix("telegram:"),
                trace_id=envelope.trace_id,
                force=False,
            )

    async def _publish_chunks(self, payload: PreparePayload, envelope: MessageEnvelope, chunks: list[ChunkCreateInput]) -> None:
        await gather_with_fanout_limit(
            [
                self._publisher.publish_chunk(
                    transcription_id=payload.transcription_id,
                    chunk_id=chunk.chunk_id,
                    chunk_index=chunk.chunk_index,
                    chunk_object_key=chunk.chunk_object_key,
                    core_start_sec=chunk.core_start_sec,
                    core_end_sec=chunk.core_end_sec,
                    decode_start_sec=chunk.decode_start_sec,
                    decode_end_sec=chunk.decode_end_sec,
                    boundary_after=chunk.boundary_after,
                    language_hint=payload.language_hint,
                    trace_id=envelope.trace_id,
                )
                for chunk in chunks
            ],
            max_concurrency=self._settings.worker_prepare_io_fanout,
        )

    async def _record_prepare_metrics(
        self, payload: PreparePayload, envelope: MessageEnvelope, stage_ms: dict[str, float], chunking_timings: dict[str, float], chunk_total: int
    ) -> None:
        metric_tags = {"source_channel": payload.source_channel.value}
        prepare_metrics = {f"{_PREPARE_METRIC_PREFIX}_{key}_ms": value for key, value in stage_ms.items()}
        prepare_metrics[f"{_PREPARE_METRIC_PREFIX}_total_ms"] = sum(stage_ms.values())
        for metric_name, value in prepare_metrics.items():
            await metrics_store.record(metric_name=metric_name, value=value, tags=metric_tags)
        for key, value in chunking_timings.items():
            await metrics_store.record(
                metric_name=f"{_PREPARE_METRIC_PREFIX}_{key}", value=value, tags=metric_tags
            )
        logger.info(
            "prepare worker completed",
            extra={
                "trace_id": envelope.trace_id,
                "chat_id": payload.user_id,
                "transcription_id": payload.transcription_id,
                "message_id": envelope.message_id,
                "chunk_total": chunk_total,
                **{f"{key}_ms": round(value, 3) for key, value in stage_ms.items()},
                "decode_ms": round(chunking_timings.get("decode_ms", 0.0), 3),
                "plan_ms": round(chunking_timings.get("plan_ms", 0.0), 3),
                "export_ms": round(chunking_timings.get("export_ms", 0.0), 3),
                "manifest_ms": round(chunking_timings.get("manifest_ms", 0.0), 3),
            },
        )

    async def _prepare_core(self, envelope: MessageEnvelope, payload: PreparePayload) -> tuple[str, dict[str, Any]]:
        if await self._repository.is_canceled(transcription_id=payload.transcription_id):
            return payload.transcription_id, {"chunk_count": 0.0, "canceled": 1.0}
        plan, chunk_paths, manifest_path, analysis_path, chunking_timings, raw_download_ms, chunking_total_ms = (
            await self._download_and_plan(payload)
        )
        chunks = self._build_chunk_inputs(payload, plan)
        chunk_upload_ms = await self._upload_chunks(payload, chunks, chunk_paths)
        manifest_key, analysis_key, artifact_upload_ms = await self._upload_artifacts(
            payload, manifest_path, analysis_path
        )
        started = time.monotonic()
        await self._repository.create_chunks(transcription_id=payload.transcription_id, chunks=chunks)
        create_chunks_ms = max(0.0, (time.monotonic() - started) * 1000.0)

        if not chunks:
            await self._repository.mark_no_audio(
                transcription_id=payload.transcription_id,
                failure_cause=FailureCause.NO_AUDIO,
                failure_message="No usable speech detected in audio",
            )
            await self._billing.release(transcription_id=payload.transcription_id)
            return payload.transcription_id, {"chunk_count": 0.0, "no_audio": 1.0}
        if await self._repository.is_canceled(transcription_id=payload.transcription_id):
            return payload.transcription_id, {"chunk_count": float(len(chunks)), "canceled": 1.0}

        await self._mark_processing_started(payload, envelope, chunks, manifest_key, analysis_key)
        await self._publish_chunks(payload, envelope, chunks)
        await self._record_prepare_metrics(
            payload,
            envelope,
            {
                "raw_download": raw_download_ms,
                "chunking_total": chunking_total_ms,
                "chunk_upload": chunk_upload_ms,
                "artifact_upload": artifact_upload_ms,
                "create_chunks": create_chunks_ms,
            },
            chunking_timings,
            len(chunks),
        )
        return payload.transcription_id, {"chunk_count": float(len(chunks))}

    async def _prepare_error(self, envelope: MessageEnvelope, payload: PreparePayload, _exc: Exception) -> bool:
        logger.exception(
            "prepare worker failed",
            extra={
                "trace_id": envelope.trace_id,
                "chat_id": payload.user_id,
                "transcription_id": payload.transcription_id,
                "message_id": envelope.message_id,
            },
        )
        await self._repository.release_internal_message(idempotency_key=envelope.idempotency_key)
        return True

    async def handle(self, envelope: MessageEnvelope, payload: PreparePayload) -> None:
        await _run_idempotent_worker_job(
            repository=self._repository,
            envelope=envelope,
            payload=payload,
            core_work=lambda: self._prepare_core(envelope, payload),
            error_handler=lambda exc: self._prepare_error(envelope, payload, exc),
            metric_name_prefix="worker_prepare",
        )

class TranscribeChunkWorkerService:
    _ORPHANED_CHUNK_ERROR = (
        "chunk worker stalled after claim and was recovered by orphan sweep"
    )

    def __init__(
        self,
        *,
        repository: WorkerTranscriptionRepository,
        storage: WorkerStoragePort,
        asr_adapter: AsrAdapter,
        publisher: QueuePublisherPort | None = None,
        asr_call_limiter: BaseLimiter | None = None,
        cancel_audit: ChunkCancelAuditPort | None = None,
        billing: TranscriptionBillingPort | None = None,
        chunking: AudioChunkingPort | None = None,
    ) -> None:
        self._repository = repository
        self._storage = storage
        self._chunking: AudioChunkingPort = chunking or AudioChunkingService()
        self._asr_adapter = asr_adapter
        self._publisher = publisher
        self._asr_call_limiter = asr_call_limiter
        self._cancel_audit = cancel_audit or NoopChunkCancelAudit()
        self._billing = billing or NoopTranscriptionBilling()
        self._settings = get_settings()

    async def _record_cancel_audit(
        self,
        *,
        envelope: MessageEnvelope,
        payload: ChunkPayload,
        phase: str,
        credit_reason: str,
        started_at_unix_ms: int,
        finished_at_unix_ms: int,
        transcript_chars: int,
    ) -> None:
        await self._cancel_audit.record(
            entry=ChunkCancelAuditRecord(
                transcription_id=payload.transcription_id,
                chunk_id=payload.chunk_id,
                chunk_index=payload.chunk_index,
                started_at_unix_ms=started_at_unix_ms,
                finished_at_unix_ms=finished_at_unix_ms,
                cancel_detected_phase=phase,
                bill_decision="credit",
                credit_reason=credit_reason,
                transcript_chars=transcript_chars,
                trace_id=envelope.trace_id,
                message_id=envelope.message_id,
            )
        )
        await metrics_store.record(
            metric_name="worker_chunk_cancel_audit",
            value=1.0,
            tags={"phase": phase, "bill_decision": "credit"},
        )

    async def _publish_adapter_orchestrate(self, *, entity: Transcription, payload: ChunkPayload, envelope: MessageEnvelope) -> None:
        assert self._publisher is not None
        if entity.source_channel == SourceChannel.TELEGRAM:
            await self._publisher.publish_adapter_telegram_orchestrate(
                transcription_id=payload.transcription_id,
                chat_id=entity.user_id.removeprefix("telegram:"),
                trace_id=envelope.trace_id,
                force=False,
            )
        else:
            await self._publisher.publish_adapter_bale_orchestrate(
                transcription_id=payload.transcription_id,
                chat_id=entity.user_id.removeprefix("bale:"),
                trace_id=envelope.trace_id,
                force=False,
            )

    async def _maybe_publish_cleanup(self, *, entity: Transcription | None, payload: ChunkPayload, envelope: MessageEnvelope) -> None:
        # Claim the cleanup stage in the database before publishing so duplicate
        # final-chunk deliveries cannot enqueue duplicate cleanup work.
        if not (
            self._settings.asr_cleanup_enabled
            and entity is not None
            and entity.status == TranscriptionStatus.COMPLETED
            and self._publisher is not None
            and await self._repository.claim_cleanup_pending(transcription_id=payload.transcription_id)
        ):
            return
        try:
            await self._publisher.publish_cleanup(
                transcription_id=payload.transcription_id,
                language_hint=payload.language_hint,
                trace_id=envelope.trace_id,
            )
        except Exception as exc:
            await self._repository.update_cleanup(
                transcription_id=payload.transcription_id,
                cleaned_text=None,
                status="failed",
                metadata=json.dumps({"error": f"queue publish failed: {exc}"[:500]}),
            )
            raise

    async def _record_first_text_metric(self, entity: Transcription | None) -> None:
        if entity is None or entity.partial_revision != 1:
            return
        started_at = entity.created_at
        ttft_ms = max(
            0.0,
            (entity.updated_at - started_at).total_seconds() * 1000.0,
        )
        await metrics_store.record(
            metric_name="time_to_first_text_ms",
            value=ttft_ms,
            tags={"source_channel": entity.source_channel.value},
        )

    async def _chunk_core(self, envelope: MessageEnvelope, payload: ChunkPayload) -> tuple[str, dict[str, Any]]:
        await self._recover_orphaned_chunks(transcription_id=payload.transcription_id)
        if await self._repository.is_canceled(transcription_id=payload.transcription_id):
            return payload.chunk_id, {"transcript_chars": 0.0, "canceled": 1.0}
        claimed_for_processing = await self._repository.mark_chunk_processing(
            transcription_id=payload.transcription_id,
            chunk_id=payload.chunk_id,
        )
        if not claimed_for_processing:
            return payload.chunk_id, {"transcript_chars": 0.0, "skipped": 1.0}
        await self._wait_for_chunk_turn(
            transcription_id=payload.transcription_id,
            chunk_index=payload.chunk_index,
        )
        if await self._repository.is_canceled(transcription_id=payload.transcription_id):
            return payload.chunk_id, {"transcript_chars": 0.0, "canceled": 1.0}

        chunk_started_ms = int(time.time() * 1000)
        chunk_local_path = await self._storage.download_to_tempfile(key=payload.chunk_object_key)
        outcome = await self._transcribe_with_quality_guard(
            file_path=chunk_local_path,
            language_hint=payload.language_hint,
            chunk_duration_sec=max(0.0, payload.decode_end_sec - payload.decode_start_sec),
        )
        transcript_raw = outcome.transcript_raw
        outcome.quality_metadata["ownership"] = {
            "core_start_sec": payload.core_start_sec,
            "core_end_sec": payload.core_end_sec,
            "decode_start_sec": payload.decode_start_sec,
            "decode_end_sec": payload.decode_end_sec,
            "boundary_after": payload.boundary_after,
        }
        chunk_finished_ms = int(time.time() * 1000)
        if await self._repository.is_canceled(transcription_id=payload.transcription_id):
            await self._record_cancel_audit(
                envelope=envelope, payload=payload,
                phase="post_asr_pre_persist", credit_reason="processed_after_cancel",
                started_at_unix_ms=chunk_started_ms, finished_at_unix_ms=chunk_finished_ms,
                transcript_chars=len(transcript_raw),
            )
            return payload.chunk_id, {"transcript_chars": 0.0, "canceled": 1.0}
        await self._repository.mark_chunk_done(
            transcription_id=payload.transcription_id,
            chunk_id=payload.chunk_id,
            transcript_raw=transcript_raw,
            quality_metadata=json.dumps(outcome.quality_metadata, ensure_ascii=False),
        )
        if await self._repository.is_canceled(transcription_id=payload.transcription_id):
            await self._record_cancel_audit(
                envelope=envelope, payload=payload,
                phase="post_persist", credit_reason="persisted_after_cancel",
                started_at_unix_ms=chunk_started_ms, finished_at_unix_ms=chunk_finished_ms,
                transcript_chars=len(transcript_raw),
            )
            return payload.chunk_id, {"transcript_chars": 0.0, "canceled": 1.0}
        await self._repository.append_event(
            event=TranscriptionEvent.chunk_transcription_received(
                transcription_id=payload.transcription_id,
                trace_id=envelope.trace_id,
                chunk_id=payload.chunk_id,
                chunk_index=payload.chunk_index,
                chunk_object_key=payload.chunk_object_key,
                core_start_sec=payload.core_start_sec,
                core_end_sec=payload.core_end_sec,
                decode_start_sec=payload.decode_start_sec,
                decode_end_sec=payload.decode_end_sec,
                boundary_after=payload.boundary_after,
                transcript_raw=transcript_raw,
            ),
        )
        entity = await self._repository.get_by_id(payload.transcription_id)

        if entity is not None:
            await self._finalize_billing(entity=entity)
        if (
            entity is not None
            and entity.source_channel in {SourceChannel.BALE, SourceChannel.TELEGRAM}
            and self._publisher is not None
            and (
                entity.status in {TranscriptionStatus.COMPLETED, TranscriptionStatus.FAILED, TranscriptionStatus.CANCELED}
                or payload.chunk_index <= entity.assembled_until_chunk
            )
        ):
            await self._publish_adapter_orchestrate(entity=entity, payload=payload, envelope=envelope)

        await self._maybe_publish_cleanup(entity=entity, payload=payload, envelope=envelope)
        await self._record_first_text_metric(entity)
        return payload.chunk_id, {"transcript_chars": float(len(transcript_raw))}

    async def _chunk_error(self, envelope: MessageEnvelope, payload: ChunkPayload, exc: Exception) -> bool:
        if isinstance(exc, RetryableWorkerError):
            await self._repository.release_internal_message(idempotency_key=envelope.idempotency_key)
            logger.warning(
                "chunk worker hit retryable error",
                extra={
                    "trace_id": envelope.trace_id,
                    "chat_id": "n/a",
                    "transcription_id": payload.transcription_id,
                    "chunk_id": payload.chunk_id,
                    "message_id": envelope.message_id,
                    "failure_cause": exc.cause.value,
                },
            )
            return True

        cause = exc.cause if isinstance(exc, TerminalWorkerError) else FailureCause.CHUNK_PROCESSING_FAILED
        message = str(exc).strip()
        await self._repository.mark_chunk_failed(
            transcription_id=payload.transcription_id,
            chunk_id=payload.chunk_id,
            error_message=(message[:1000] or "chunk transcription failed"),
            failure_cause=cause,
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
                "chat_id": "n/a",
                "transcription_id": payload.transcription_id,
                "chunk_id": payload.chunk_id,
                "message_id": envelope.message_id,
            },
        )
        entity = await self._repository.get_by_id(payload.transcription_id)
        if entity is not None:
            await self._finalize_billing(entity=entity)
        if (
            entity is not None
            and entity.source_channel in {SourceChannel.BALE, SourceChannel.TELEGRAM}
            and self._publisher is not None
        ):
            await self._publish_adapter_orchestrate(entity=entity, payload=payload, envelope=envelope)
        await self._repository.release_internal_message(idempotency_key=envelope.idempotency_key)
        return False

    async def handle(self, envelope: MessageEnvelope, payload: ChunkPayload) -> None:
        await _run_idempotent_worker_job(
            repository=self._repository,
            envelope=envelope,
            payload=payload,
            core_work=lambda: self._chunk_core(envelope, payload),
            error_handler=lambda exc: self._chunk_error(envelope, payload, exc),
            metric_name_prefix="worker_chunk",
        )

    async def _wait_for_chunk_turn(
        self,
        *,
        transcription_id: str,
        chunk_index: int,
    ) -> None:
        if not self._settings.worker_chunk_order_enforced or chunk_index <= 0:
            return
        timeout_sec = max(1.0, self._settings.worker_chunk_turn_wait_timeout_sec)
        poll_sec = max(0.05, self._settings.worker_chunk_turn_poll_interval_sec)
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            if await self._repository.is_canceled(transcription_id=transcription_id):
                return
            ready = await self._repository.are_prior_chunks_finalized(
                transcription_id=transcription_id,
                chunk_index=chunk_index,
            )
            if ready:
                return
            await asyncio.sleep(poll_sec)
        raise RetryableWorkerError(
            cause=FailureCause.ASR_TRANSIENT,
            detail=(
                "timed out waiting for prior chunks to finalize "
                f"(transcription_id={transcription_id} chunk_index={chunk_index})"
            ),
        )

    def _dictionary_terms(self) -> tuple[str, ...]:
        """Combine configured custom terms and snippet triggers for ASR hints."""
        configured = self._settings.asr_dictionary_terms.split(",")
        triggers = [trigger for trigger, _replacement in parse_snippets(self._settings.asr_snippets_json)]
        return (*configured, *triggers)

    async def _call_asr_with_transport_backoff(
        self,
        *,
        file_path: str,
        language_hint: str | None,
        dictionary_terms: tuple[str, ...],
    ):
        """Single ASR call with bounded, jittered exponential backoff.

        Transient transport failures (gateway 503/timeout/connection) retry
        HERE instead of relying on taskiq's immediate republish, which was
        observed live to multiply requests 8x onto an already-struggling
        gateway and turn an outage into a dead-letter storm.
        """
        transport_retry_max = max(1, self._settings.asr_transport_retry_attempts)
        transport_attempt = 0
        while True:
            try:
                if self._asr_call_limiter is None:
                    return await self._asr_adapter.transcribe_file(
                        file_path=file_path,
                        language_hint=language_hint,
                        dictionary_terms=dictionary_terms,
                    )
                async with self._asr_call_limiter.permit(file_path=file_path):
                    return await self._asr_adapter.transcribe_file(
                        file_path=file_path,
                        language_hint=language_hint,
                        dictionary_terms=dictionary_terms,
                    )
            except (TimeoutError, OSError) as exc:
                transport_attempt += 1
                if transport_attempt >= transport_retry_max:
                    if isinstance(exc, TimeoutError):
                        raise RetryableWorkerError(
                            cause=FailureCause.ASR_TIMEOUT,
                            detail=str(exc) or "asr request timed out",
                        ) from exc
                    raise RetryableWorkerError(
                        cause=FailureCause.ASR_TRANSIENT,
                        detail=str(exc) or "asr transport error",
                    ) from exc
                backoff_sec = min(45.0, (2 ** (transport_attempt - 1)) * 3.0)
                backoff_sec += random.uniform(0.0, backoff_sec * 0.5)
                logger.warning(
                    "asr transport error; backing off before retry",
                    extra={
                        "file_path": file_path,
                        "transport_attempt": transport_attempt,
                        "backoff_sec": round(backoff_sec, 2),
                        "error_type": type(exc).__name__,
                    },
                )
                await metrics_store.record(
                    metric_name="asr_transport_retry",
                    value=1.0,
                    tags={"attempt": str(transport_attempt)},
                )
                await asyncio.sleep(backoff_sec)

    @staticmethod
    def _asr_metadata(
        result: AsrTranscriptionResult,
        normalized: str,
        language_hint: str | None,
    ) -> dict[str, object]:
        asr_metadata: dict[str, object] = {
            "provider": result.provider,
            "model": result.model,
            "language": result.language or language_hint or "auto",
            "prompt_used": result.prompt_used,
            "latency_ms": result.latency_ms,
            "char_count": len(normalized),
        }
        if result.segments:
            asr_metadata["segments"] = [
                {
                    "text": segment.text,
                    "start_sec": segment.start_sec,
                    "end_sec": segment.end_sec,
                    "words": [
                        {
                            "text": word.text,
                            "start_sec": word.start_sec,
                            "end_sec": word.end_sec,
                        }
                        for word in segment.words
                    ],
                }
                for segment in result.segments
            ]
        return asr_metadata

    @staticmethod
    async def _record_asr_success_metrics(
        result: AsrTranscriptionResult,
        normalized: str,
    ) -> None:
        # Record quality metadata for the provider/model that actually won
        # the fallback chain (Mechanism 22).
        await metrics_store.record(
            metric_name="asr_transcribe_success",
            value=1.0,
            tags={
                "provider": result.provider,
                "model": result.model,
                "char_count": str(len(normalized)),
            },
        )
        await metrics_store.record(
            metric_name="asr_transcribe_latency_ms",
            value=result.latency_ms,
            tags={"provider": result.provider, "model": result.model},
        )

    @staticmethod
    def _outcome(
        text: str,
        gate_metadata: dict[str, object],
        asr_metadata: dict[str, object],
        **postprocessing: object,
    ) -> ChunkTranscriptionOutcome:
        return ChunkTranscriptionOutcome(
            text,
            {
                "speech_gate": gate_metadata,
                "asr": asr_metadata,
                "postprocessing": postprocessing,
            },
        )

    async def _transcribe_with_quality_guard(
        self,
        *,
        file_path: str,
        language_hint: str | None,
        chunk_duration_sec: float,
    ) -> ChunkTranscriptionOutcome:
        # RMS speech gate (Mechanism 4): skip silence/insufficient-speech chunks
        # before spending an ASR call and risking a hallucinated transcript.
        gate_metadata: dict[str, object] = {"decision": "disabled"}
        if self._settings.asr_speech_gate_enabled:
            decision = await asyncio.to_thread(self._chunking.evaluate_speech_gate, file_path)
            if decision is not None:
                gate_metadata = {
                    "decision": decision.reason,
                    "peak_rms": decision.peak_rms,
                    "peak_amp": decision.peak_amp,
                    "speech_windows": decision.speech_windows,
                    "max_consecutive_speech_windows": decision.max_consecutive_speech_windows,
                }
                if not decision.should_transcribe:
                    await metrics_store.record(
                        metric_name="asr_speech_gate_skip",
                        value=1.0,
                        tags={"reason": decision.reason},
                    )
                    return ChunkTranscriptionOutcome("", {"speech_gate": gate_metadata})
            else:
                gate_metadata = {"decision": "unavailable"}

        attempts = max(1, self._settings.asr_low_text_retry_attempts + 1)
        dictionary_terms = self._dictionary_terms()
        for attempt in range(1, attempts + 1):
            asr_result = await self._call_asr_with_transport_backoff(
                file_path=file_path,
                language_hint=language_hint,
                dictionary_terms=dictionary_terms,
            )
            normalized = normalize_transcript(asr_result.text)
            asr_metadata = self._asr_metadata(asr_result, normalized, language_hint)
            await self._record_asr_success_metrics(asr_result, normalized)

            # Prompt-only hallucinations are possible when dictionary prompting
            # is enabled, particularly in quiet/noisy chunks (Mechanism 8).
            if asr_result.prompt_used and is_dictionary_echo(
                normalized, asr_result.dictionary_prompt
            ):
                await metrics_store.record(
                    metric_name="asr_dictionary_echo_rejected",
                    value=1.0,
                    tags={"provider": asr_result.provider},
                )
                return self._outcome("", gate_metadata, asr_metadata, dictionary_echo=True)

            # Blank-audio markers are legitimate "no speech", not a failure:
            # return empty directly and skip the low-quality retry/fail path.
            if is_blank_audio_marker(asr_result.text) or is_blank_audio_marker(normalized):
                return self._outcome("", gate_metadata, asr_metadata, blank_audio_marker=True)
            is_low_quality = (
                self._settings.asr_low_text_retry_enabled
                and chunk_duration_sec >= self._settings.asr_low_text_min_chunk_sec
                and len(normalized) <= self._settings.asr_low_text_min_chars
            )
            if not is_low_quality:
                return self._outcome(normalized, gate_metadata, asr_metadata, dictionary_echo=False)
            # A NON-empty short result gets a single extra attempt — each retry
            # costs a full gateway round-trip (tens of seconds), and burning the
            # full budget on marginal text amplifies load for near-zero gain.
            # Fully empty results still use every attempt (likely real silence/
            # noise misread).
            effective_attempt = attempt if normalized else 0
            max_useful = attempts if not normalized else 2
            if effective_attempt + 1 < max_useful:
                await asyncio.sleep(0.35 * attempt)
                continue
            raise TerminalWorkerError(
                cause=FailureCause.ASR_LOW_QUALITY,
                detail=(
                    "asr low-quality transcript for long chunk "
                    f"(duration={chunk_duration_sec:.2f}s chars={len(normalized)})"
                ),
            )
        raise TerminalWorkerError(
            cause=FailureCause.CHUNK_PROCESSING_FAILED,
            detail="failed to produce transcript",
        )

    async def _recover_orphaned_chunks(self, *, transcription_id: str) -> None:
        if not self._settings.worker_chunk_orphan_recovery_enabled:
            return
        await self._repository.recover_orphaned_chunks(
            transcription_id=transcription_id,
            older_than_seconds=self._settings.worker_chunk_orphan_recovery_age_sec,
            error_message=self._ORPHANED_CHUNK_ERROR,
        )

    async def _finalize_billing(self, *, entity: Transcription) -> None:
        """Settle actual cost on completion, release reservation on failure.

        Replaces the old post-paid emit-usage-event flow. On COMPLETED, the
        actual audio duration (summed from real chunk time-spans -- BUG-20 fix)
        drives the settlement; the reservation's unused remainder is released.
        On FAILED or CANCELED, the full reservation is released. Both operations
        are idempotent by reservation id, so retries and duplicate terminal
        transitions are safe no-ops.
        """
        if entity.status == TranscriptionStatus.COMPLETED:
            actual_duration_sec = await self._repository.get_transcription_duration_sec(
                transcription_id=entity.id
            )
            await self._billing.settle(
                transcription_id=entity.id,
                actual_duration_sec=actual_duration_sec,
            )
        elif entity.status in {TranscriptionStatus.FAILED, TranscriptionStatus.CANCELED}:
            await self._billing.release(transcription_id=entity.id)
