from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Literal

from sootak.common.config import get_settings
from sootak.common.contracts import parse_json_object, utcnow
from sootak.common.errors import ConflictError, NotFoundError, ValidationError
from sootak.common.ids import new_id
from sootak.modules.billing.domain.entities import (
    InsufficientCreditsError as BillingInsufficientCreditsError,
    SubscriptionRequiredError as BillingSubscriptionRequiredError,
)
from sootak.modules.transcription.application.contracts import (
    CachePort,
    QueuePublisherPort,
    TranscriptionBillingPort,
    TranscriptionRepository,
)
from sootak.modules.transcription.application.errors import (
    InsufficientCreditsError,
    SubscriptionRequiredError,
)
from sootak.modules.transcription.application.schemas import (
    CancelTranscriptionResponse,
    CreateTranscriptionRequest,
    CreateTranscriptionResponse,
    GetTranscriptionResponse,
    PartialDeltaResponse,
    PartialResponse,
    PollUrls,
    ResultResponse,
    Segment,
    TranscriptionProgress,
)
from sootak.modules.transcription.application.subtitles import (
    assemble_segments,
    detected_language,
    format_subtitles,
)
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import (
    SourceChannel,
    TranscriptionStatus,
    UploadStatus,
)
from sootak.modules.transcription.domain.events import TranscriptionEvent
from sootak.modules.transcription.infrastructure.billing_adapter import (
    NoopTranscriptionBilling,
)


logger = logging.getLogger(__name__)


@dataclass(slots=True)
class UploadedSessionContext:
    user_id: str
    source_channel: SourceChannel
    object_key: str
    transcription_id: str | None
    expected_size_bytes: int = 0
    content_type: str = ""


class TranscriptionService:
    _ORPHANED_CHUNK_ERROR = (
        "chunk worker stalled after claim and was recovered by orphan sweep"
    )

    def __init__(
        self,
        *,
        repository: TranscriptionRepository,
        queue_publisher: QueuePublisherPort,
        cache: CachePort | None = None,
        billing: TranscriptionBillingPort | None = None,
    ):
        self._repository = repository
        self._queue_publisher = queue_publisher
        self._cache = cache
        self._billing = billing or NoopTranscriptionBilling()
        self._settings = get_settings()

    def _estimate_duration_sec(self, *, expected_size_bytes: int, content_type: str = "") -> float:
        """Estimate audio duration (seconds) from the uploaded file size.

        Used to size the pre-paid reservation at creation time, before the audio
        is decoded/chunked (Req 8.1). The real cost is settled from actual chunk
        durations on completion (Req 8.2).

        Byte-rate is content-aware: assuming the compressed-audio default for a
        PCM WAV over-reserved 8x (16kHz mono WAV is 32 KB/s), wrongly pushing
        trial users past their welcome-credit budget.
        """
        settings_bytes_per_sec = self._settings.billing_estimated_audio_bytes_per_sec
        normalized_type = (content_type or "").split(";")[0].strip().lower()
        bytes_per_sec_by_type: dict[str, int] = {
            # Uncompressed PCM variants.
            "audio/wav": 32_000,
            "audio/x-wav": 32_000,
            "audio/wave": 32_000,
            "audio/vnd.wave": 32_000,
            "audio/flac": 16_000,
            "audio/x-flac": 16_000,
            # Common lossy formats (bitrate varies; rough medians).
            "audio/mpeg": 16_000,
            "audio/mp3": 16_000,
            "audio/aac": 12_800,
            "audio/mp4": 12_800,
            "audio/m4a": 12_800,
            "audio/ogg": 4_000,
            "application/ogg": 4_000,
            "audio/opus": 4_000,
            "audio/webm": 4_000,
            "audio/webm;codecs=opus": 4_000,
        }
        bytes_per_sec = bytes_per_sec_by_type.get(
            normalized_type, max(1, int(settings_bytes_per_sec))
        )
        return max(1.0, float(max(0, int(expected_size_bytes))) / bytes_per_sec)

    async def _linked_replay_response(self, linked_transcription_id: str | None) -> CreateTranscriptionResponse | None:
        """Return the already-created transcription for a linked upload session."""
        if linked_transcription_id is None:
            return None
        entity = await self._repository.get_by_id(linked_transcription_id)
        if entity is not None and entity.status in {
            TranscriptionStatus.QUEUED,
            TranscriptionStatus.PROCESSING,
            TranscriptionStatus.PARTIAL_AVAILABLE,
            TranscriptionStatus.COMPLETED,
            TranscriptionStatus.FAILED,
        }:
            return self._create_response(entity_id=entity.id, status=entity.status, created_at=entity.created_at)
        return None

    async def _post_create_replay_response(
        self,
        *,
        entity: Transcription,
        upload_id: str,
        requested_transcription_id: str,
        linked_transcription_id: str | None,
    ) -> CreateTranscriptionResponse | None:
        """Resolve the attach race / replay cases after row creation."""
        attached_transcription_id = await self._repository.attach_upload_session_to_transcription(
            upload_id=upload_id,
            transcription_id=entity.id,
        )
        if attached_transcription_id is not None and attached_transcription_id != entity.id:
            attached = await self._repository.get_by_id(attached_transcription_id)
            if attached is not None:
                return self._create_response(
                    entity_id=attached.id, status=attached.status, created_at=attached.created_at
                )
        if linked_transcription_id is not None or entity.id != requested_transcription_id:
            return self._create_response(entity_id=entity.id, status=entity.status, created_at=entity.created_at)
        if entity.status in {
            TranscriptionStatus.PROCESSING,
            TranscriptionStatus.PARTIAL_AVAILABLE,
            TranscriptionStatus.COMPLETED,
            TranscriptionStatus.FAILED,
        }:
            return self._create_response(entity_id=entity.id, status=entity.status, created_at=entity.created_at)
        return None

    async def _reserve_billing(self, *, entity: Transcription, upload_context: UploadedSessionContext, trace_id: str) -> None:
        # Pre-paid reservation (Req 8.1): reserve estimated credits before the
        # job is queued. If the balance is insufficient the job is rejected and
        # the just-created row is canceled so no unpaid work is ever dispatched.
        estimated_duration_sec = self._estimate_duration_sec(
            expected_size_bytes=upload_context.expected_size_bytes,
            content_type=getattr(upload_context, "content_type", "") or "",
        )
        try:
            # Subscription/welcome-trial policy gate (previously defined but
            # never enforced on this path — expired subscribers could spend
            # frozen credits).
            await self._billing.check_entitlement(
                user_id=upload_context.user_id,
                estimated_duration_sec=estimated_duration_sec,
            )
            await self._billing.reserve(
                user_id=upload_context.user_id,
                transcription_id=entity.id,
                estimated_duration_sec=estimated_duration_sec,
            )
        except BillingInsufficientCreditsError as exc:
            await self._repository.cancel_transcription(
                transcription_id=entity.id,
                trace_id=trace_id,
                source="billing",
                reason="insufficient_credits",
            )
            raise InsufficientCreditsError(str(exc.args[0]) if exc.args else str(exc)) from exc
        except BillingSubscriptionRequiredError as exc:
            await self._repository.cancel_transcription(
                transcription_id=entity.id,
                trace_id=trace_id,
                source="billing",
                reason="subscription_required",
            )
            raise SubscriptionRequiredError(
                str(exc.args[0]) if exc.args else "An active or grace subscription is required"
            ) from exc

    async def _publish_created(
        self,
        *,
        entity: Transcription,
        upload_context: UploadedSessionContext,
        session_source_channel: SourceChannel,
        language_hint: str | None,
        trace_id: str,
        upload_id: str,
    ) -> None:
        await self._repository.append_event(
            event=TranscriptionEvent.job_created(
                transcription_id=entity.id,
                trace_id=trace_id,
                source_channel=session_source_channel,
                has_language_hint=language_hint is not None,
                audio_object_key=upload_context.object_key,
                upload_id=upload_id,
            )
        )
        await self._queue_publisher.publish_prepare(
            transcription_id=entity.id,
            user_id=upload_context.user_id,
            source_channel=session_source_channel,
            audio_object_key=upload_context.object_key,
            language_hint=language_hint,
            trace_id=trace_id,
        )
        if session_source_channel == SourceChannel.BALE:
            await self._queue_publisher.publish_adapter_bale_orchestrate(
                transcription_id=entity.id,
                chat_id=upload_context.user_id.removeprefix("bale:"),
                trace_id=trace_id,
                force=True,
            )
        elif session_source_channel == SourceChannel.TELEGRAM:
            await self._queue_publisher.publish_adapter_telegram_orchestrate(
                transcription_id=entity.id,
                chat_id=upload_context.user_id.removeprefix("telegram:"),
                trace_id=trace_id,
                force=True,
            )

    async def create_transcription(
        self,
        *,
        data: CreateTranscriptionRequest,
        idempotency_key: str | None,
    ) -> CreateTranscriptionResponse:
        upload_id = data.upload_id
        language_hint = data.language_hint
        upload_context = await self._get_uploaded_session(upload_id=upload_id)
        session_source_channel = upload_context.source_channel
        linked_transcription_id = upload_context.transcription_id
        if (replay := await self._linked_replay_response(linked_transcription_id)) is not None:
            return replay

        requested_transcription_id = linked_transcription_id or new_id("trn")
        effective_idempotency_key = idempotency_key or f"upload_session:{upload_id}"
        entity = await self._repository.create(
            transcription_id=requested_transcription_id,
            user_id=upload_context.user_id,
            source_channel=session_source_channel,
            audio_object_key=upload_context.object_key,
            status=TranscriptionStatus.QUEUED,
            idempotency_key=effective_idempotency_key,
        )
        if (
            replay := await self._post_create_replay_response(
                entity=entity,
                upload_id=upload_id,
                requested_transcription_id=requested_transcription_id,
                linked_transcription_id=linked_transcription_id,
            )
        ) is not None:
            return replay

        trace_id = new_id("trc")
        await self._reserve_billing(entity=entity, upload_context=upload_context, trace_id=trace_id)
        try:
            await self._publish_created(
                entity=entity,
                upload_context=upload_context,
                session_source_channel=session_source_channel,
                language_hint=language_hint,
                trace_id=trace_id,
                upload_id=upload_id,
            )
        except Exception:
            # Publish failed after reserving: compensate so the user is not
            # charged for a job that will never run (no outbox exists yet).
            try:
                await self._repository.cancel_transcription(
                    transcription_id=entity.id,
                    trace_id=trace_id,
                    source="api",
                    reason="publish_failed",
                )
                await self._billing.release(transcription_id=entity.id)
            except Exception:
                logger.exception(
                    "publish-failure compensation failed",
                    extra={"transcription_id": entity.id, "trace_id": trace_id},
                )
            raise
        return self._create_response(entity_id=entity.id, status=entity.status, created_at=entity.created_at)

    async def get_status(self, transcription_id: str) -> GetTranscriptionResponse:
        cache_key = f"transcription:status:{transcription_id}"
        if self._cache:
            cached = await self._cache.get(key=cache_key)
            if cached:
                cached_response = GetTranscriptionResponse.model_validate(cached)
                if cached_response.status not in {
                    TranscriptionStatus.PROCESSING,
                    TranscriptionStatus.PARTIAL_AVAILABLE,
                }:
                    return cached_response

        recovered_chunks = await self._recover_and_requeue_stale_chunks(
            transcription_id=transcription_id
        )

        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            raise NotFoundError("transcription not found")
        total = entity.chunk_total
        done = entity.chunk_done + entity.chunk_failed
        percent = int((done / total) * 100) if total else 0
        response = GetTranscriptionResponse(
            transcription_id=entity.id,
            status=entity.status,
            progress=TranscriptionProgress(
                progress_percentage=entity.progress_percentage,
                chunk_total=entity.chunk_total,
                chunk_done=entity.chunk_done,
                chunk_failed=entity.chunk_failed,
                percent=percent,
            ),
            updated_at=entity.updated_at,
            failure_cause=entity.failure_cause,
            failure_message=entity.failure_message,
        )

        if recovered_chunks:
            logger.warning(
                "requeued stale transcription chunks during status poll",
                extra={
                    "trace_id": "n/a",
                    "chat_id": entity.user_id,
                    "transcription_id": transcription_id,
                    "message_id": "n/a",
                    "chunk_count": recovered_chunks,
                },
            )

        if self._cache:
            await self._cache.set(key=cache_key, value=response.model_dump(), ttl_sec=30)

        return response

    async def get_partial(
        self, *, transcription_id: str, since_revision: int
    ) -> PartialResponse | None:
        cache_key = f"transcription:partial:{transcription_id}:{since_revision}"
        if self._cache:
            cached = await self._cache.get(key=cache_key)
            if cached:
                return PartialResponse.model_validate(cached) if cached else None

        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            raise NotFoundError("transcription not found")
        if entity.partial_revision <= since_revision:
            result = None
        else:
            result = PartialResponse(
                transcription_id=entity.id,
                status=entity.status,
                revision=entity.partial_revision,
                assembled_until_chunk=entity.assembled_until_chunk,
                text=entity.partial_text,
                updated_at=entity.updated_at,
            )

        if self._cache:
            await self._cache.set(key=cache_key, value=result.model_dump() if result else None, ttl_sec=60)

        return result

    async def get_partial_delta(
        self, *, transcription_id: str, since_revision: int
    ) -> PartialDeltaResponse | None:
        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            raise NotFoundError("transcription not found")
        revision = await self._repository.get_partial_revision_after(
            transcription_id=transcription_id,
            since_revision=since_revision,
        )
        if revision is None:
            if since_revision < entity.partial_revision and entity.partial_text.strip():
                return PartialDeltaResponse(
                    transcription_id=transcription_id,
                    status=entity.status,
                    revision=entity.partial_revision,
                    assembled_until_chunk=entity.assembled_until_chunk,
                    delta_text=entity.partial_text,
                    full_text=entity.partial_text,
                    updated_at=entity.updated_at,
                )
            return None
        return PartialDeltaResponse(
            transcription_id=transcription_id,
            status=entity.status,
            revision=revision.revision,
            assembled_until_chunk=revision.assembled_until_chunk,
            delta_text=revision.delta_text,
            full_text=revision.full_text,
            updated_at=entity.updated_at,
        )

    async def get_result(self, transcription_id: str) -> ResultResponse:
        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            raise NotFoundError("transcription not found")
        if entity.status != TranscriptionStatus.COMPLETED or not entity.raw_complete_text:
            raise ConflictError("final transcription is not ready")
        completed_at = entity.completed_at or utcnow()
        # Prefer cleaned text if cleanup was successful; fall back to raw.
        output_type: Literal["raw_complete", "cleaned_complete"] = "raw_complete"
        text = entity.raw_complete_text
        if entity.cleaned_complete_text and entity.cleanup_status == "ok":
            output_type = "cleaned_complete"
            text = entity.cleaned_complete_text
        segments: list[Segment] | None = None
        language: str | None = None
        if output_type == "raw_complete":
            metadata_rows = await self._chunk_metadata_rows(entity.id)
            parsed = [(index, parse_json_object(raw)) for index, raw in metadata_rows]
            assembled = assemble_segments(parsed)
            if assembled:
                segments = [Segment.model_validate(segment) for segment in assembled]
            language = detected_language(parsed)
        return ResultResponse(
            transcription_id=entity.id,
            status=entity.status,
            output_type=output_type,
            text=text,
            completed_at=completed_at,
            segments=segments,
            language=language,
        )

    async def _chunk_metadata_rows(self, transcription_id: str) -> list[tuple[int, str | None]]:
        """Quality metadata per chunk (empty for repositories without the method)."""
        list_fn = getattr(self._repository, "list_chunk_metadata", None)
        if list_fn is None:
            return []
        result: list[tuple[int, str | None]] = await list_fn(transcription_id)
        return result

    async def get_subtitles(self, transcription_id: str, fmt: str) -> str:
        """Render SRT/WebVTT subtitles from raw ASR segment timings."""
        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            raise NotFoundError("transcription not found")
        if entity.status != TranscriptionStatus.COMPLETED or not entity.raw_complete_text:
            raise ConflictError("final transcription is not ready")
        rows = await self._chunk_metadata_rows(transcription_id)
        parsed = [(index, parse_json_object(raw)) for index, raw in rows]
        segments = assemble_segments(parsed)
        if not segments:
            raise ConflictError("segment timings are unavailable for this transcription")
        return format_subtitles(segments, "vtt" if fmt == "vtt" else "srt")

    async def cancel_transcription(
        self,
        *,
        transcription_id: str,
        source: str = "api",
        reason: str = "user_requested",
    ) -> CancelTranscriptionResponse:
        trace_id = new_id("trc")
        entity = await self._repository.cancel_transcription(
            transcription_id=transcription_id,
            trace_id=trace_id,
            source=source,
            reason=reason,
        )
        if entity is None:
            raise NotFoundError("transcription not found")
        if entity.status in {TranscriptionStatus.COMPLETED, TranscriptionStatus.FAILED}:
            raise ConflictError("transcription cannot be canceled in current state")
        if entity.status != TranscriptionStatus.CANCELED:
            raise ConflictError("transcription cannot be canceled in current state")
        canceled_at = entity.canceled_at or entity.updated_at
        # Release the pre-paid reservation on cancel (Req 8.3). Idempotent, and a
        # no-op when the job had no reservation.
        await self._billing.release(transcription_id=entity.id)
        if entity.source_channel == SourceChannel.BALE:
            await self._queue_publisher.publish_adapter_bale_orchestrate(
                transcription_id=entity.id,
                chat_id=entity.user_id.removeprefix("bale:"),
                trace_id=trace_id,
                force=True,
            )
        elif entity.source_channel == SourceChannel.TELEGRAM:
            await self._queue_publisher.publish_adapter_telegram_orchestrate(
                transcription_id=entity.id,
                chat_id=entity.user_id.removeprefix("telegram:"),
                trace_id=trace_id,
                force=True,
            )
        return CancelTranscriptionResponse(
            transcription_id=entity.id,
            status=TranscriptionStatus.CANCELED,
            canceled_at=canceled_at,
        )

    async def _get_uploaded_session(self, *, upload_id: str) -> "UploadedSessionContext":
        session = await self._repository.get_upload_session(upload_id=upload_id)
        if session is None:
            raise NotFoundError("upload session not found")
        if session.status != UploadStatus.UPLOADED:
            raise ValidationError("upload session is not uploaded yet")
        transcription_id = str(session.transcription_id).strip() if session.transcription_id else None
        return UploadedSessionContext(
            user_id=session.user_id,
            source_channel=session.source_channel,
            object_key=session.object_key,
            transcription_id=transcription_id,
            expected_size_bytes=session.expected_size_bytes,
            content_type=getattr(session, "content_type", "") or "",
        )

    def _create_response(
        self,
        *,
        entity_id: str,
        status: TranscriptionStatus,
        created_at: datetime,
    ) -> CreateTranscriptionResponse:
        return CreateTranscriptionResponse(
            transcription_id=entity_id,
            status=status,
            created_at=created_at,
            poll=PollUrls(
                status_url=f"/v1/transcriptions/{entity_id}",
                partial_url=f"/v1/transcriptions/{entity_id}/partial",
                result_url=f"/v1/transcriptions/{entity_id}/result",
            ),
        )

    async def _recover_orphaned_chunks(self, *, transcription_id: str) -> int:
        settings = get_settings()
        if not settings.worker_chunk_orphan_recovery_enabled:
            return 0
        recovered = await self._repository.recover_orphaned_chunks(
            transcription_id=transcription_id,
            older_than_seconds=settings.worker_chunk_orphan_recovery_age_sec,
            error_message=self._ORPHANED_CHUNK_ERROR,
        )
        return int(recovered)

    async def _recover_and_requeue_stale_chunks(self, *, transcription_id: str) -> int:
        settings = get_settings()
        if not settings.worker_chunk_orphan_recovery_enabled:
            return 0

        chunks = await self._repository.requeue_stale_chunks(
            transcription_id=transcription_id,
            older_than_seconds=settings.worker_chunk_orphan_recovery_age_sec,
        )
        if not chunks:
            return 0

        trace_id = new_id("trc")
        for chunk in chunks:
            await self._queue_publisher.publish_chunk(
                transcription_id=transcription_id,
                chunk_id=chunk.chunk_id,
                chunk_index=chunk.chunk_index,
                chunk_object_key=chunk.chunk_object_key,
                core_start_sec=chunk.core_start_sec,
                core_end_sec=chunk.core_end_sec,
                decode_start_sec=chunk.decode_start_sec,
                decode_end_sec=chunk.decode_end_sec,
                boundary_after=chunk.boundary_after,
                language_hint=None,
                trace_id=trace_id,
            )
        return len(chunks)
