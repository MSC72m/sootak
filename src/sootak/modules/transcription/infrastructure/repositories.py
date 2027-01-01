from datetime import UTC, datetime, timedelta
import json
import logging
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.contracts import parse_json_object, utcnow
from sootak.common.ids import new_id
from sootak.modules.transcription.application.contracts import CachePort
from sootak.modules.transcription.application.transcript_merge import (
    ChunkTranscript,
    MergeResult,
    merge_chunk_transcripts,
)
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import (
    ChunkStatus,
    SourceChannel,
    TranscriptionStatus,
    UploadStatus,
)
from sootak.modules.transcription.domain.events import TranscriptionEvent, TranscriptionEventType
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.modules.transcription.domain.progress import (
    transcription_progress_for_processing,
    transcription_progress_for_status,
)
from sootak.modules.transcription.domain.value_objects import (
    ChunkCreateInput,
    RecoverableChunk,
    UploadSession,
)
from sootak.modules.transcription.infrastructure.event_store import SqlAlchemyEventStore
from sootak.modules.transcription.infrastructure.models import (
    IdempotencyRecordModel,
    TranscriptionChunkModel,
    TranscriptionEventModel,
    TranscriptionModel,
    TranscriptionPartialRevisionModel,
    UploadSessionModel,
    UserModel,
)
from sootak.platform.metrics.store import get_metrics_store


if TYPE_CHECKING:
    from sqlalchemy import Select

logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()

_TERMINAL_TRANSCRIPTION_STATUSES = frozenset(
    {
        TranscriptionStatus.CANCELED,
        TranscriptionStatus.COMPLETED,
        TranscriptionStatus.FAILED,
    }
)


class SqlAlchemyTranscriptionRepository:
    def __init__(self, session: AsyncSession, cache: CachePort | None = None):
        self._session = session
        self._event_store = SqlAlchemyEventStore(session)
        self._cache = cache

    async def _ensure_user(self, user_id: str) -> None:
        user = await self._session.get(UserModel, user_id)
        if user is None:
            self._session.add(UserModel(id=user_id))
            await self._session.flush()

    async def _get_idempotency_record(
        self, *, scope: str, scope_key: str
    ) -> IdempotencyRecordModel | None:
        stmt: Select[tuple[IdempotencyRecordModel]] = select(IdempotencyRecordModel).where(
            IdempotencyRecordModel.scope == scope,
            IdempotencyRecordModel.scope_key == scope_key,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def create(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: SourceChannel,
        audio_object_key: str,
        status: TranscriptionStatus,
        title: str | None = None,
        idempotency_key: str | None = None,
    ) -> Transcription:
        if idempotency_key:
            existing = await self._get_idempotency_record(
                scope="external_request", scope_key=idempotency_key
            )
            if existing and existing.result_ref:
                prev = await self.get_by_id(existing.result_ref)
                if prev is not None:
                    return prev

        await self._ensure_user(user_id)

        row = TranscriptionModel(
            id=transcription_id,
            user_id=user_id,
            source_channel=SourceChannel(source_channel),
            status=status,
            audio_object_key=audio_object_key,
            title=title,
        )
        self._session.add(row)

        if idempotency_key:
            self._session.add(
                IdempotencyRecordModel(
                    id=new_id("idem"),
                    scope="external_request",
                    scope_key=idempotency_key,
                    result_ref=transcription_id,
                )
            )

        await self._session.commit()
        await self._session.refresh(row)
        return _to_entity(row)

    async def get_by_id(self, transcription_id: str) -> Transcription | None:
        row = await self._session.get(TranscriptionModel, transcription_id)
        if row is None:
            return None
        return _to_entity(row)

    async def list_chunk_metadata(self, transcription_id: str) -> list[tuple[int, str | None]]:
        """(chunk_index, quality_metadata JSON) rows ordered by chunk index."""
        stmt = (
            select(TranscriptionChunkModel.chunk_index, TranscriptionChunkModel.quality_metadata)
            .where(TranscriptionChunkModel.transcription_id == transcription_id)
            .order_by(TranscriptionChunkModel.chunk_index)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(int(index), metadata) for index, metadata in rows]

    async def list_by_user_id(
        self,
        *,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Transcription]:
        stmt = (
            select(TranscriptionModel)
            .where(TranscriptionModel.user_id == user_id)
            .order_by(TranscriptionModel.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_entity(r) for r in rows]

    async def list_by_user_id_count(
        self,
        *,
        user_id: str,
    ) -> int:
        stmt = select(func.count(TranscriptionModel.id)).where(
            TranscriptionModel.user_id == user_id
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def update_title(
        self,
        *,
        transcription_id: str,
        title: str,
    ) -> Transcription | None:
        row = await self._session.get(TranscriptionModel, transcription_id)
        if row is None:
            return None
        row.title = title
        await self._session.commit()
        await self._session.refresh(row)
        return _to_entity(row)

    async def record_failure_info(
        self,
        *,
        transcription_id: str,
        failure_cause: FailureCause,
        failure_message: str,
    ) -> None:
        row = await self._session.get(TranscriptionModel, transcription_id)
        if row is None:
            return
        row.failure_cause = failure_cause
        row.failure_message = failure_message[:1000]
        await self._session.commit()

    async def claim_cleanup_pending(self, *, transcription_id: str) -> bool:
        row = await self._lock_transcription(transcription_id=transcription_id)
        if row is None or row.status != TranscriptionStatus.COMPLETED:
            if row is not None:
                await self._session.rollback()
            return False
        if row.cleanup_status is not None:
            await self._session.rollback()
            return False
        row.cleanup_status = "pending"
        await self._session.commit()
        return True

    async def update_cleanup(
        self,
        *,
        transcription_id: str,
        cleaned_text: str | None,
        status: str,  # "pending", "ok", "failed"
        metadata: str | None = None,
    ) -> None:
        row = await self._session.get(TranscriptionModel, transcription_id)
        if row is None:
            return
        row.cleaned_complete_text = cleaned_text
        row.cleanup_status = status
        row.cleanup_metadata = metadata
        await self._session.commit()

    async def mark_processing(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: TranscriptionEventType,
        payload: dict[str, object],
    ) -> Transcription | None:
        row = await self._session.get(TranscriptionModel, transcription_id)
        if row is None:
            return None
        if row.status == TranscriptionStatus.CANCELED:
            return _to_entity(row)

        row.status = TranscriptionStatus.PROCESSING
        row.progress_percentage = transcription_progress_for_status(TranscriptionStatus.PROCESSING)
        row.failure_cause = None
        row.failure_message = None
        if row.started_at is None:
            row.started_at = utcnow()

        self._event_store.add_event(
            transcription_id=transcription_id,
            trace_id=trace_id,
            event_type=event_type,
            payload=payload,
        )

        await self._session.commit()
        await self._session.refresh(row)
        return _to_entity(row)

    async def append_event(self, *, event: TranscriptionEvent) -> None:
        self._event_store.add_domain_event(event=event)
        await self._session.commit()

    async def create_upload_session(
        self,
        *,
        upload_id: str,
        user_id: str,
        source_channel: SourceChannel,
        object_key: str,
        bucket_name: str,
        content_type: str,
        expected_size_bytes: int,
        multipart_upload_id: str,
        total_parts: int,
        idempotency_key: str | None,
    ) -> str | None:
        if idempotency_key:
            existing = await self.find_upload_session_by_idempotency_key(
                idempotency_key=idempotency_key
            )
            if existing is not None:
                return existing

        await self._ensure_user(user_id)

        upload_session = UploadSessionModel(
            id=upload_id,
            transcription_id=None,
            user_id=user_id,
            source_channel=SourceChannel(source_channel),
            object_key=object_key,
            bucket_name=bucket_name,
            content_type=content_type,
            expected_size_bytes=expected_size_bytes,
            multipart_upload_id=multipart_upload_id,
            total_parts=total_parts,
            uploaded_parts=0,
            uploaded_bytes=0,
            progress_percentage=transcription_progress_for_status(TranscriptionStatus.UPLOADING),
            status=UploadStatus.INITIATED,
        )
        self._session.add(upload_session)

        if idempotency_key:
            self._session.add(
                IdempotencyRecordModel(
                    id=new_id("idem"),
                    scope="upload_initiate",
                    scope_key=idempotency_key,
                    result_ref=upload_id,
                )
            )
        try:
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            if not idempotency_key:
                raise
            existing = await self.find_upload_session_by_idempotency_key(
                idempotency_key=idempotency_key
            )
            if existing is None:
                raise
            return existing
        return None

    async def find_upload_session_by_idempotency_key(
        self,
        *,
        idempotency_key: str,
    ) -> str | None:
        existing = await self._get_idempotency_record(
            scope="upload_initiate", scope_key=idempotency_key
        )
        if existing is None or not existing.result_ref:
            return None
        session = await self._session.get(UploadSessionModel, existing.result_ref)
        if session is None:
            return None
        return session.id

    async def attach_upload_session_to_transcription(
        self,
        *,
        upload_id: str,
        transcription_id: str,
    ) -> str | None:
        session = await self._session.get(UploadSessionModel, upload_id)
        if session is None:
            return None
        if session.transcription_id and session.transcription_id != transcription_id:
            return session.transcription_id
        session.transcription_id = transcription_id
        await self._session.commit()
        return session.transcription_id

    async def get_upload_session(self, *, upload_id: str) -> UploadSession | None:
        session = await self._session.get(UploadSessionModel, upload_id)
        if session is None:
            return None
        return UploadSession(
            id=session.id,
            transcription_id=session.transcription_id,
            user_id=session.user_id,
            source_channel=session.source_channel,
            object_key=session.object_key,
            bucket_name=session.bucket_name,
            content_type=session.content_type,
            expected_size_bytes=session.expected_size_bytes,
            multipart_upload_id=session.multipart_upload_id,
            total_parts=session.total_parts,
            uploaded_parts=session.uploaded_parts,
            uploaded_bytes=session.uploaded_bytes,
            progress_percentage=session.progress_percentage,
            status=session.status,
        )

    async def set_upload_progress(
        self,
        *,
        upload_id: str,
        uploaded_parts: int,
        uploaded_bytes: int,
        progress_percentage: int,
        status: UploadStatus,
    ) -> None:
        session = await self._session.get(UploadSessionModel, upload_id)
        if session is None:
            return
        session.uploaded_parts = uploaded_parts
        session.uploaded_bytes = uploaded_bytes
        session.progress_percentage = max(0, min(100, progress_percentage))
        session.status = status

        if session.transcription_id:
            transcription = await self._session.get(TranscriptionModel, session.transcription_id)
            if transcription is not None and status in {
                UploadStatus.INITIATED,
                UploadStatus.UPLOADING,
            }:
                transcription.status = TranscriptionStatus.UPLOADING
                base = transcription_progress_for_status(TranscriptionStatus.UPLOADING)
                queued = transcription_progress_for_status(TranscriptionStatus.QUEUED)
                transcription.progress_percentage = min(
                    queued,
                    max(base, session.progress_percentage),
                )

        await self._session.commit()

    async def set_upload_progress_from_parts(
        self,
        *,
        upload_id: str,
        uploaded_parts: int,
        status: UploadStatus,
    ) -> None:
        session = await self._session.get(UploadSessionModel, upload_id)
        if session is None:
            return

        part_size = max(1, int(session.expected_size_bytes / max(1, session.total_parts)))
        uploaded_bytes = min(session.expected_size_bytes, uploaded_parts * part_size)
        queued_progress = transcription_progress_for_status(TranscriptionStatus.QUEUED)
        upload_progress = int((uploaded_parts / max(1, session.total_parts)) * queued_progress)

        session.uploaded_parts = uploaded_parts
        session.uploaded_bytes = uploaded_bytes
        session.progress_percentage = max(0, min(queued_progress, upload_progress))
        session.status = status

        if session.transcription_id:
            transcription = await self._session.get(TranscriptionModel, session.transcription_id)
            if transcription is not None:
                transcription.status = (
                    TranscriptionStatus.UPLOADING
                    if status in {UploadStatus.INITIATED, UploadStatus.UPLOADING}
                    else transcription.status
                )
                transcription.progress_percentage = max(
                    0, min(queued_progress, session.progress_percentage)
                )

        await self._session.commit()

    async def fail_upload_session(
        self,
        *,
        upload_id: str,
        message: str,
        failure_cause: FailureCause = FailureCause.UPLOAD_FAILED,
    ) -> None:
        session = await self._session.get(UploadSessionModel, upload_id)
        if session is None:
            return
        session.status = UploadStatus.FAILED
        session.error_message = message[:1000]

        if session.transcription_id:
            transcription = await self._session.get(TranscriptionModel, session.transcription_id)
            if transcription is not None:
                transcription.status = TranscriptionStatus.FAILED
                transcription.progress_percentage = transcription_progress_for_status(
                    TranscriptionStatus.FAILED
                )
                transcription.completed_at = utcnow()
                transcription.failure_cause = failure_cause
                transcription.failure_message = message[:1000]

        await self._session.commit()

    async def claim_internal_message(self, *, idempotency_key: str) -> bool:
        record = IdempotencyRecordModel(
            id=new_id("idem"),
            scope="internal_message",
            scope_key=idempotency_key,
            result_ref=None,
        )
        self._session.add(record)
        try:
            await self._session.commit()
            return True
        except IntegrityError:
            await self._session.rollback()
            return False

    async def reclaim_stale_internal_message(
        self,
        *,
        idempotency_key: str,
        older_than_seconds: float,
    ) -> bool:
        cutoff = datetime.now(tz=UTC) - timedelta(seconds=max(1.0, older_than_seconds))
        stmt: Select[tuple[IdempotencyRecordModel]] = select(IdempotencyRecordModel).where(
            IdempotencyRecordModel.scope == "internal_message",
            IdempotencyRecordModel.scope_key == idempotency_key,
            IdempotencyRecordModel.result_ref.is_(None),
            IdempotencyRecordModel.created_at <= cutoff,
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return False
        await self._session.delete(row)
        await self._session.commit()
        return True

    async def complete_internal_message(self, *, idempotency_key: str, result_ref: str) -> None:
        row = await self._get_idempotency_record(
            scope="internal_message", scope_key=idempotency_key
        )
        if row is None:
            return
        row.result_ref = result_ref
        await self._session.commit()

    async def release_internal_message(self, *, idempotency_key: str) -> None:
        stmt = delete(IdempotencyRecordModel).where(
            IdempotencyRecordModel.scope == "internal_message",
            IdempotencyRecordModel.scope_key == idempotency_key,
            IdempotencyRecordModel.result_ref.is_(None),
        )
        await self._session.execute(stmt)
        await self._session.commit()

    async def find_internal_message_result(self, *, idempotency_key: str) -> str | None:
        row = await self._get_idempotency_record(
            scope="internal_message", scope_key=idempotency_key
        )
        if row is None:
            return None
        return row.result_ref

    async def create_chunks(
        self,
        *,
        transcription_id: str,
        chunks: list[ChunkCreateInput],
    ) -> None:
        rows = [
            TranscriptionChunkModel(
                id=chunk.chunk_id,
                transcription_id=transcription_id,
                chunk_index=chunk.chunk_index,
                status=ChunkStatus.PENDING,
                core_start_sec=chunk.core_start_sec,
                core_end_sec=chunk.core_end_sec,
                decode_start_sec=chunk.decode_start_sec,
                decode_end_sec=chunk.decode_end_sec,
                boundary_after=chunk.boundary_after,
                chunk_object_key=chunk.chunk_object_key,
            )
            for chunk in chunks
        ]

        self._session.add_all(rows)

        transcription = await self._session.get(TranscriptionModel, transcription_id)
        if transcription is not None:
            transcription.chunk_total = len(chunks)

        await self._session.commit()

    async def mark_no_audio(
        self,
        *,
        transcription_id: str,
        failure_cause: FailureCause,
        failure_message: str,
    ) -> None:
        transcription = await self._lock_transcription(transcription_id=transcription_id)
        if transcription is None:
            return
        if transcription.status in _TERMINAL_TRANSCRIPTION_STATUSES:
            await self._session.rollback()
            return
        transcription.status = TranscriptionStatus.FAILED
        transcription.progress_percentage = transcription_progress_for_status(
            TranscriptionStatus.FAILED
        )
        transcription.failure_cause = failure_cause
        transcription.failure_message = failure_message[:1000]
        transcription.raw_complete_text = None
        transcription.completed_at = utcnow()
        await self._session.commit()

    async def mark_chunk_done(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        transcript_raw: str,
        quality_metadata: str | None = None,
    ) -> None:
        chunk = await self._session.get(TranscriptionChunkModel, chunk_id)
        if chunk is None:
            return

        if chunk.status == ChunkStatus.DONE:
            return

        chunk.status = ChunkStatus.DONE
        chunk.processing_started_at = None
        chunk.transcript_raw = transcript_raw
        chunk.quality_metadata = quality_metadata

        transcription = await self._lock_transcription(transcription_id=transcription_id)
        if transcription is None:
            await self._session.commit()
            return
        if transcription.status == TranscriptionStatus.CANCELED:
            await self._session.rollback()
            return

        await self._recompute_transcription_aggregate(transcription=transcription)

        await self._session.commit()

    async def mark_chunk_failed(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        error_message: str,
        failure_cause: FailureCause,
    ) -> None:
        chunk = await self._session.get(TranscriptionChunkModel, chunk_id)
        if chunk is None:
            return

        if chunk.status == ChunkStatus.DONE:
            return

        is_new_failure = chunk.status != ChunkStatus.FAILED
        if is_new_failure:
            chunk.status = ChunkStatus.FAILED
            chunk.processing_started_at = None
            chunk.transcript_raw = error_message

        transcription = await self._lock_transcription(transcription_id=transcription_id)
        if transcription is not None:
            if transcription.status == TranscriptionStatus.CANCELED:
                await self._session.rollback()
                return
            transcription.failure_cause = failure_cause
            transcription.failure_message = error_message[:1000]
            await self._recompute_transcription_aggregate(transcription=transcription)

        await self._session.commit()

    async def _lock_transcription(self, *, transcription_id: str) -> TranscriptionModel | None:
        stmt: Select[tuple[TranscriptionModel]] = (
            select(TranscriptionModel)
            .where(TranscriptionModel.id == transcription_id)
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    @staticmethod
    def _contiguous_done_prefix(
        chunks: list[TranscriptionChunkModel],
    ) -> tuple[list[TranscriptionChunkModel], int]:
        next_index = 0
        contiguous_chunks: list[TranscriptionChunkModel] = []
        while next_index < len(chunks):
            chunk = chunks[next_index]
            if chunk.chunk_index != next_index or chunk.status != ChunkStatus.DONE:
                break
            contiguous_chunks.append(chunk)
            next_index += 1
        return contiguous_chunks, next_index

    @staticmethod
    def _apply_merge_decisions(
        contiguous_chunks: list[TranscriptionChunkModel],
        merge_result: MergeResult,
    ) -> None:
        decisions_by_index = {decision.chunk_index: decision for decision in merge_result.decisions}
        for chunk in contiguous_chunks:
            decision = decisions_by_index.get(chunk.chunk_index)
            if decision is None:
                continue
            metadata = parse_json_object(chunk.quality_metadata)
            metadata["merge"] = {
                "strategy": decision.strategy,
                "removed_tokens": decision.removed_tokens,
            }
            chunk.quality_metadata = json.dumps(metadata, ensure_ascii=False, sort_keys=True)

    def _append_partial_revision_if_changed(
        self,
        *,
        transcription: TranscriptionModel,
        assembled_text: str,
        next_index: int,
    ) -> None:
        transcription.assembled_until_chunk = next_index - 1
        previous_text = transcription.partial_text or ""
        if assembled_text != previous_text:
            delta_text = (
                assembled_text[len(previous_text) :].strip()
                if assembled_text.startswith(previous_text)
                else assembled_text
            )
            transcription.partial_text = assembled_text
            transcription.partial_revision = max(0, transcription.partial_revision or 0) + 1
            self._session.add(
                TranscriptionPartialRevisionModel(
                    id=new_id("tpr"),
                    transcription_id=transcription.id,
                    revision=transcription.partial_revision,
                    assembled_until_chunk=transcription.assembled_until_chunk,
                    delta_text=delta_text,
                    full_text=assembled_text,
                )
            )

    async def _recompute_transcription_aggregate(
        self,
        *,
        transcription: TranscriptionModel,
    ) -> None:
        stmt: Select[tuple[TranscriptionChunkModel]] = (
            select(TranscriptionChunkModel)
            .where(TranscriptionChunkModel.transcription_id == transcription.id)
            .order_by(TranscriptionChunkModel.chunk_index.asc())
        )
        chunks = list((await self._session.execute(stmt)).scalars().all())

        transcription.chunk_done = sum(1 for chunk in chunks if chunk.status == ChunkStatus.DONE)
        transcription.chunk_failed = sum(
            1 for chunk in chunks if chunk.status == ChunkStatus.FAILED
        )

        contiguous_chunks, next_index = self._contiguous_done_prefix(chunks)

        merge_result = merge_chunk_transcripts(
            [
                ChunkTranscript(
                    index=chunk.chunk_index,
                    text=chunk.transcript_raw or "",
                    core_start_sec=chunk.core_start_sec,
                    core_end_sec=chunk.core_end_sec,
                    decode_start_sec=chunk.decode_start_sec,
                    boundary_after=chunk.boundary_after,
                    quality_metadata=chunk.quality_metadata,
                )
                for chunk in contiguous_chunks
            ]
        )
        self._apply_merge_decisions(contiguous_chunks, merge_result)

        assembled_text = merge_result.text
        self._append_partial_revision_if_changed(
            transcription=transcription,
            assembled_text=assembled_text,
            next_index=next_index,
        )

        total_finalized = transcription.chunk_done + transcription.chunk_failed
        transcription.progress_percentage = transcription_progress_for_processing(
            chunk_done=transcription.chunk_done,
            chunk_failed=transcription.chunk_failed,
            chunk_total=transcription.chunk_total,
        )

        if transcription.chunk_total > 0 and transcription.chunk_done >= transcription.chunk_total:
            if not assembled_text:
                transcription.status = TranscriptionStatus.FAILED
                transcription.progress_percentage = transcription_progress_for_status(
                    TranscriptionStatus.FAILED
                )
                failure_cause = _empty_transcript_failure_cause(chunks)
                transcription.failure_cause = failure_cause
                transcription.failure_message = _empty_transcript_failure_message(failure_cause)
                transcription.raw_complete_text = None
                transcription.completed_at = utcnow()
                return
            transcription.status = TranscriptionStatus.COMPLETED
            transcription.progress_percentage = transcription_progress_for_status(
                TranscriptionStatus.COMPLETED
            )
            transcription.raw_complete_text = assembled_text
            transcription.completed_at = utcnow()
            return

        if transcription.chunk_total > 0 and total_finalized >= transcription.chunk_total:
            transcription.status = TranscriptionStatus.FAILED
            transcription.progress_percentage = transcription_progress_for_status(
                TranscriptionStatus.FAILED
            )
            transcription.completed_at = utcnow()
            return

        if transcription.assembled_until_chunk >= 0:
            transcription.status = TranscriptionStatus.PARTIAL_AVAILABLE
            transcription.completed_at = None
            return

        transcription.status = TranscriptionStatus.PROCESSING
        transcription.completed_at = None

    async def get_partial_revision_after(
        self,
        *,
        transcription_id: str,
        since_revision: int,
    ) -> TranscriptionPartialRevisionModel | None:
        stmt: Select[tuple[TranscriptionPartialRevisionModel]] = (
            select(TranscriptionPartialRevisionModel)
            .where(
                TranscriptionPartialRevisionModel.transcription_id == transcription_id,
                TranscriptionPartialRevisionModel.revision > max(0, since_revision),
            )
            .order_by(TranscriptionPartialRevisionModel.revision.asc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def mark_chunk_processing(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
    ) -> bool:
        chunk = await self._session.get(TranscriptionChunkModel, chunk_id)
        if chunk is None:
            return False

        transcription = await self._session.get(TranscriptionModel, transcription_id)
        if transcription is None:
            await self._session.rollback()
            return False
        if transcription.status in _TERMINAL_TRANSCRIPTION_STATUSES:
            await self._session.rollback()
            return False
        if chunk.status in {ChunkStatus.DONE, ChunkStatus.FAILED, ChunkStatus.CANCELED}:
            await self._session.rollback()
            return False

        chunk.status = ChunkStatus.PROCESSING
        chunk.processing_started_at = utcnow()
        await self._session.commit()
        return True

    async def is_canceled(self, *, transcription_id: str) -> bool:
        transcription = await self._session.get(TranscriptionModel, transcription_id)
        if transcription is None:
            return False
        return transcription.status == TranscriptionStatus.CANCELED

    async def get_transcription_duration_sec(self, *, transcription_id: str) -> float:
        """Sum actual ASR decode duration, including forced-boundary context."""
        stmt = select(
            func.coalesce(
                func.sum(
                    TranscriptionChunkModel.decode_end_sec
                    - TranscriptionChunkModel.decode_start_sec
                ),
                0.0,
            )
        ).where(TranscriptionChunkModel.transcription_id == transcription_id)
        total = (await self._session.execute(stmt)).scalar_one()
        return max(0.0, float(total or 0.0))

    async def are_prior_chunks_finalized(
        self,
        *,
        transcription_id: str,
        chunk_index: int,
    ) -> bool:
        if chunk_index <= 0:
            return True
        stmt: Select[tuple[TranscriptionChunkModel]] = select(TranscriptionChunkModel).where(
            TranscriptionChunkModel.transcription_id == transcription_id,
            TranscriptionChunkModel.chunk_index < chunk_index,
            TranscriptionChunkModel.status.in_([ChunkStatus.PENDING, ChunkStatus.PROCESSING]),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return row is None

    async def recover_orphaned_chunks(
        self,
        *,
        transcription_id: str,
        older_than_seconds: float,
        error_message: str,
    ) -> int:
        transcription = await self._session.get(TranscriptionModel, transcription_id)
        if transcription is None:
            return 0
        if transcription.status in _TERMINAL_TRANSCRIPTION_STATUSES:
            return 0

        cutoff = datetime.now(tz=UTC) - timedelta(seconds=max(1.0, older_than_seconds))
        stmt: Select[tuple[TranscriptionChunkModel]] = (
            select(TranscriptionChunkModel)
            .join(
                IdempotencyRecordModel,
                IdempotencyRecordModel.scope_key
                == ("transcription.chunk:" + TranscriptionChunkModel.id),
            )
            .where(
                TranscriptionChunkModel.transcription_id == transcription_id,
                TranscriptionChunkModel.status.in_([ChunkStatus.PENDING, ChunkStatus.PROCESSING]),
                IdempotencyRecordModel.scope == "internal_message",
                IdempotencyRecordModel.result_ref.is_(None),
                IdempotencyRecordModel.created_at <= cutoff,
                or_(
                    TranscriptionChunkModel.processing_started_at.is_(None),
                    TranscriptionChunkModel.processing_started_at <= cutoff,
                ),
            )
        )
        chunks = list((await self._session.execute(stmt)).scalars().all())
        if not chunks:
            return 0

        now = datetime.now(tz=UTC)
        for chunk in chunks:
            age_sec = max(
                0.0,
                (
                    now
                    - (
                        chunk.processing_started_at or chunk.updated_at or chunk.created_at
                    ).astimezone(UTC)
                ).total_seconds(),
            )
            await self.mark_chunk_failed(
                transcription_id=transcription_id,
                chunk_id=chunk.id,
                error_message=error_message,
                failure_cause=FailureCause.ORPHAN_RECOVERED,
            )
            await self.release_internal_message(idempotency_key=f"transcription.chunk:{chunk.id}")
            logger.warning(
                "recovered orphaned chunk",
                extra={
                    "trace_id": "n/a",
                    "chat_id": "n/a",
                    "transcription_id": transcription_id,
                    "message_id": "n/a",
                    "chunk_id": chunk.id,
                    "chunk_index": chunk.chunk_index,
                    "age_sec": round(age_sec, 3),
                },
            )
            await metrics_store.record(
                metric_name="worker_chunk_orphan_recovered",
                value=1.0,
                tags={"source": "repository_sweep"},
            )
            await metrics_store.record(
                metric_name="operational_alert_total",
                value=1.0,
                tags={
                    "alert_type": "transcription_stuck_detected",
                    "transcription_id": transcription_id,
                },
            )
        return len(chunks)

    async def requeue_stale_chunks(
        self,
        *,
        transcription_id: str,
        older_than_seconds: float,
    ) -> list[RecoverableChunk]:
        transcription = await self._session.get(TranscriptionModel, transcription_id)
        if transcription is None:
            return []
        if transcription.status in _TERMINAL_TRANSCRIPTION_STATUSES:
            return []

        cutoff = datetime.now(tz=UTC) - timedelta(seconds=max(1.0, older_than_seconds))
        stmt: Select[tuple[TranscriptionChunkModel]] = (
            select(TranscriptionChunkModel)
            .where(
                TranscriptionChunkModel.transcription_id == transcription_id,
                TranscriptionChunkModel.status.in_([ChunkStatus.PENDING, ChunkStatus.PROCESSING]),
                or_(
                    TranscriptionChunkModel.processing_started_at <= cutoff,
                    (
                        (TranscriptionChunkModel.status == ChunkStatus.PENDING)
                        & TranscriptionChunkModel.processing_started_at.is_(None)
                        & (TranscriptionChunkModel.updated_at <= cutoff)
                    ),
                ),
            )
            .order_by(TranscriptionChunkModel.chunk_index.asc())
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        if not rows:
            return []

        requeued_at = utcnow()
        recovered: list[RecoverableChunk] = []
        for chunk in rows:
            chunk.status = ChunkStatus.PENDING
            chunk.processing_started_at = requeued_at
            recovered.append(
                RecoverableChunk(
                    chunk_id=chunk.id,
                    chunk_index=chunk.chunk_index,
                    core_start_sec=chunk.core_start_sec,
                    core_end_sec=chunk.core_end_sec,
                    decode_start_sec=chunk.decode_start_sec,
                    decode_end_sec=chunk.decode_end_sec,
                    boundary_after=chunk.boundary_after,
                    chunk_object_key=chunk.chunk_object_key,
                )
            )
        transcription.failure_cause = FailureCause.ORPHAN_RECOVERED
        transcription.failure_message = (
            f"requeued {len(recovered)} stale chunks after queue drift was detected"
        )

        await self._session.commit()
        await metrics_store.record(
            metric_name="operational_alert_total",
            value=1.0,
            tags={
                "alert_type": "chunk_queue_empty_stale_rows_detected",
                "transcription_id": transcription_id,
            },
        )
        return recovered

    async def cancel_transcription(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        source: str,
        reason: str,
    ) -> Transcription | None:
        row = await self._session.get(TranscriptionModel, transcription_id)
        if row is None:
            return None

        if row.status in _TERMINAL_TRANSCRIPTION_STATUSES:
            return _to_entity(row)

        chunk_stmt: Select[tuple[TranscriptionChunkModel]] = select(TranscriptionChunkModel).where(
            TranscriptionChunkModel.transcription_id == transcription_id,
            TranscriptionChunkModel.status.in_([ChunkStatus.PENDING, ChunkStatus.PROCESSING]),
        )
        chunk_rows = (await self._session.execute(chunk_stmt)).scalars().all()
        for chunk in chunk_rows:
            chunk.status = ChunkStatus.CANCELED
            chunk.processing_started_at = None

        row.status = TranscriptionStatus.CANCELED
        row.progress_percentage = 100
        row.canceled_at = utcnow()
        row.completed_at = None

        self._event_store.add_domain_event(
            event=TranscriptionEvent.job_canceled(
                transcription_id=transcription_id,
                trace_id=trace_id,
                source=source,
                reason=reason,
            )
        )

        await self._session.commit()
        await self._session.refresh(row)
        return _to_entity(row)

    async def delete_transcription(self, *, transcription_id: str) -> bool:
        """Permanently delete a transcription and all dependent rows.

        Children (chunks, events, partial revisions, upload sessions,
        intelligence runs/outputs) carry plain FKs without DB cascade, so
        they are removed explicitly in dependency order. Returns False when
        the transcription does not exist.
        """
        from sootak.modules.intelligence.infrastructure.models import (
            IntelligenceOutputModel,
            IntelligenceRunModel,
        )

        row = await self._session.get(TranscriptionModel, transcription_id)
        if row is None:
            return False
        await self._session.execute(
            delete(IntelligenceOutputModel).where(
                IntelligenceOutputModel.transcription_id == transcription_id
            )
        )
        await self._session.execute(
            delete(IntelligenceRunModel).where(
                IntelligenceRunModel.transcription_id == transcription_id
            )
        )
        await self._session.execute(
            delete(TranscriptionChunkModel).where(
                TranscriptionChunkModel.transcription_id == transcription_id
            )
        )
        await self._session.execute(
            delete(TranscriptionPartialRevisionModel).where(
                TranscriptionPartialRevisionModel.transcription_id == transcription_id
            )
        )
        await self._session.execute(
            delete(TranscriptionEventModel).where(
                TranscriptionEventModel.transcription_id == transcription_id
            )
        )
        await self._session.execute(
            delete(UploadSessionModel).where(
                UploadSessionModel.transcription_id == transcription_id
            )
        )
        await self._session.delete(row)
        await self._session.commit()
        return True


def _empty_transcript_failure_cause(
    chunks: list[TranscriptionChunkModel],
) -> FailureCause:
    decisions: list[str] = []
    for chunk in chunks:
        if not chunk.quality_metadata:
            continue
        metadata = parse_json_object(chunk.quality_metadata)
        speech_gate = metadata.get("speech_gate")
        decision = speech_gate.get("decision") if isinstance(speech_gate, dict) else None
        if isinstance(decision, str):
            decisions.append(decision)
    if decisions and all(decision == "insufficient_speech" for decision in decisions):
        return FailureCause.INSUFFICIENT_SPEECH
    return FailureCause.NO_AUDIO


def _empty_transcript_failure_message(cause: FailureCause) -> str:
    if cause == FailureCause.INSUFFICIENT_SPEECH:
        return "Insufficient usable speech detected in audio"
    return "No usable speech detected in audio"


def _to_entity(row: TranscriptionModel) -> Transcription:
    return Transcription(
        id=row.id,
        user_id=row.user_id,
        source_channel=row.source_channel,
        status=row.status,
        audio_object_key=row.audio_object_key,
        title=row.title,
        progress_percentage=row.progress_percentage,
        chunk_total=row.chunk_total,
        chunk_done=row.chunk_done,
        chunk_failed=row.chunk_failed,
        assembled_until_chunk=row.assembled_until_chunk,
        partial_revision=row.partial_revision,
        partial_text=row.partial_text,
        raw_complete_text=row.raw_complete_text,
        cleaned_complete_text=row.cleaned_complete_text,
        cleanup_status=row.cleanup_status,
        cleanup_metadata=row.cleanup_metadata,
        created_at=row.created_at,
        updated_at=row.updated_at,
        canceled_at=row.canceled_at,
        completed_at=row.completed_at,
        failure_cause=row.failure_cause,
        failure_message=row.failure_message,
    )
