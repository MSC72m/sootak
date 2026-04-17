from sqlalchemy import Select, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.contracts import utcnow
from sootak.common.ids import new_id
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.progress import (
    transcription_progress_for_processing,
    transcription_progress_for_status,
)
from sootak.modules.transcription.infrastructure.models import (
    IdempotencyRecordModel,
    UploadSessionModel,
    TranscriptionChunkModel,
    TranscriptionEventModel,
    TranscriptionModel,
    UserModel,
)


class SqlAlchemyTranscriptionRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def create(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: str,
        audio_object_key: str,
        status: str,
        idempotency_key: str | None,
    ) -> Transcription:
        if idempotency_key:
            stmt: Select[tuple[IdempotencyRecordModel]] = select(IdempotencyRecordModel).where(
                IdempotencyRecordModel.scope == "external_request",
                IdempotencyRecordModel.scope_key == idempotency_key,
            )
            existing = (await self._session.execute(stmt)).scalar_one_or_none()
            if existing and existing.result_ref:
                prev = await self.get_by_id(existing.result_ref)
                if prev is not None:
                    return prev

        user = await self._session.get(UserModel, user_id)
        if user is None:
            user = UserModel(id=user_id)
            self._session.add(user)
            await self._session.flush()

        row = TranscriptionModel(
            id=transcription_id,
            user_id=user_id,
            source_channel=source_channel,
            status=status,
            audio_object_key=audio_object_key,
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

    async def mark_processing(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, object],
    ) -> Transcription | None:
        row = await self._session.get(TranscriptionModel, transcription_id)
        if row is None:
            return None

        row.status = "processing"
        row.progress_percentage = transcription_progress_for_status("processing")
        if row.started_at is None:
            row.started_at = utcnow()

        self._session.add(
            TranscriptionEventModel(
                id=new_id("evt"),
                transcription_id=transcription_id,
                event_type=event_type,
                event_version=1,
                payload=payload,
                trace_id=trace_id,
            )
        )

        await self._session.commit()
        await self._session.refresh(row)
        return _to_entity(row)

    async def append_event(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, object],
    ) -> None:
        self._session.add(
            TranscriptionEventModel(
                id=new_id("evt"),
                transcription_id=transcription_id,
                event_type=event_type,
                event_version=1,
                payload=payload,
                trace_id=trace_id,
            )
        )
        await self._session.commit()

    async def create_upload_session(
        self,
        *,
        upload_id: str,
        user_id: str,
        source_channel: str,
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

        user = await self._session.get(UserModel, user_id)
        if user is None:
            user = UserModel(id=user_id)
            self._session.add(user)
            await self._session.flush()

        upload_session = UploadSessionModel(
            id=upload_id,
            transcription_id=None,
            user_id=user_id,
            source_channel=source_channel,
            object_key=object_key,
            bucket_name=bucket_name,
            content_type=content_type,
            expected_size_bytes=expected_size_bytes,
            multipart_upload_id=multipart_upload_id,
            total_parts=total_parts,
            uploaded_parts=0,
            uploaded_bytes=0,
            progress_percentage=transcription_progress_for_status("uploading"),
            status="initiated",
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
        stmt: Select[tuple[IdempotencyRecordModel]] = select(IdempotencyRecordModel).where(
            IdempotencyRecordModel.scope == "upload_initiate",
            IdempotencyRecordModel.scope_key == idempotency_key,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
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

    async def get_upload_session(self, *, upload_id: str) -> dict[str, object] | None:
        session = await self._session.get(UploadSessionModel, upload_id)
        if session is None:
            return None
        return {
            "id": session.id,
            "transcription_id": session.transcription_id,
            "user_id": session.user_id,
            "source_channel": session.source_channel,
            "object_key": session.object_key,
            "bucket_name": session.bucket_name,
            "content_type": session.content_type,
            "expected_size_bytes": session.expected_size_bytes,
            "multipart_upload_id": session.multipart_upload_id,
            "total_parts": session.total_parts,
            "uploaded_parts": session.uploaded_parts,
            "uploaded_bytes": session.uploaded_bytes,
            "progress_percentage": session.progress_percentage,
            "status": session.status,
        }

    async def set_upload_progress(
        self,
        *,
        upload_id: str,
        uploaded_parts: int,
        uploaded_bytes: int,
        progress_percentage: int,
        status: str,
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
            if transcription is not None:
                match status:
                    case "initiated" | "uploading":
                        transcription.status = "uploading"
                        base = transcription_progress_for_status("uploading")
                        queued = transcription_progress_for_status("queued")
                        transcription.progress_percentage = min(
                            queued,
                            max(base, session.progress_percentage),
                        )
                    case _:
                        pass

        await self._session.commit()

    async def set_upload_progress_from_parts(
        self,
        *,
        upload_id: str,
        uploaded_parts: int,
        status: str,
    ) -> None:
        session = await self._session.get(UploadSessionModel, upload_id)
        if session is None:
            return

        part_size = max(1, int(session.expected_size_bytes / max(1, session.total_parts)))
        uploaded_bytes = min(session.expected_size_bytes, uploaded_parts * part_size)
        queued_progress = transcription_progress_for_status("queued")
        upload_progress = int((uploaded_parts / max(1, session.total_parts)) * queued_progress)

        session.uploaded_parts = uploaded_parts
        session.uploaded_bytes = uploaded_bytes
        session.progress_percentage = max(0, min(queued_progress, upload_progress))
        session.status = status

        if session.transcription_id:
            transcription = await self._session.get(TranscriptionModel, session.transcription_id)
            if transcription is not None:
                transcription.status = (
                    "uploading" if status in {"initiated", "uploading"} else transcription.status
                )
                transcription.progress_percentage = max(0, min(queued_progress, session.progress_percentage))

        await self._session.commit()

    async def fail_upload_session(self, *, upload_id: str, message: str) -> None:
        session = await self._session.get(UploadSessionModel, upload_id)
        if session is None:
            return
        session.status = "failed"
        session.error_message = message[:1000]

        if session.transcription_id:
            transcription = await self._session.get(TranscriptionModel, session.transcription_id)
            if transcription is not None:
                transcription.status = "failed"
                transcription.progress_percentage = transcription_progress_for_status("failed")
                transcription.completed_at = utcnow()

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

    async def complete_internal_message(self, *, idempotency_key: str, result_ref: str) -> None:
        stmt: Select[tuple[IdempotencyRecordModel]] = select(IdempotencyRecordModel).where(
            IdempotencyRecordModel.scope == "internal_message",
            IdempotencyRecordModel.scope_key == idempotency_key,
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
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
        stmt: Select[tuple[IdempotencyRecordModel]] = select(IdempotencyRecordModel).where(
            IdempotencyRecordModel.scope == "internal_message",
            IdempotencyRecordModel.scope_key == idempotency_key,
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return None
        return row.result_ref

    async def create_chunks(
        self,
        *,
        transcription_id: str,
        chunks: list[dict[str, object]],
    ) -> None:
        rows: list[TranscriptionChunkModel] = []
        for chunk in chunks:
            rows.append(
                TranscriptionChunkModel(
                    id=str(chunk["chunk_id"]),
                    transcription_id=transcription_id,
                    chunk_index=int(chunk["chunk_index"]),
                    status="pending",
                    start_sec=float(chunk["start_sec"]),
                    end_sec=float(chunk["end_sec"]),
                    chunk_object_key=str(chunk["chunk_object_key"]),
                )
            )

        self._session.add_all(rows)

        transcription = await self._session.get(TranscriptionModel, transcription_id)
        if transcription is not None:
            transcription.chunk_total = len(chunks)

        await self._session.commit()

    async def mark_chunk_done(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        transcript_raw: str,
    ) -> None:
        chunk = await self._session.get(TranscriptionChunkModel, chunk_id)
        if chunk is None:
            return

        if chunk.status == "done":
            return

        chunk.status = "done"
        chunk.transcript_raw = transcript_raw

        transcription = await self._session.get(TranscriptionModel, transcription_id)
        if transcription is None:
            await self._session.commit()
            return

        transcription.chunk_done = (transcription.chunk_done or 0) + 1
        await self._session.flush()

        next_index = (transcription.assembled_until_chunk or -1) + 1
        assembled_parts: list[str] = []
        while True:
            stmt: Select[tuple[TranscriptionChunkModel]] = select(TranscriptionChunkModel).where(
                TranscriptionChunkModel.transcription_id == transcription_id,
                TranscriptionChunkModel.chunk_index == next_index,
                TranscriptionChunkModel.status == "done",
            )
            row = (await self._session.execute(stmt)).scalar_one_or_none()
            if row is None:
                break
            assembled_parts.append(row.transcript_raw or "")
            next_index += 1

        if assembled_parts:
            transcription.assembled_until_chunk = next_index - 1
            transcription.partial_text = (transcription.partial_text + " " + " ".join(assembled_parts)).strip()
            transcription.partial_revision = (transcription.partial_revision or 0) + 1
            transcription.status = "partial_available"

        transcription.progress_percentage = transcription_progress_for_processing(
            chunk_done=transcription.chunk_done,
            chunk_failed=transcription.chunk_failed,
            chunk_total=transcription.chunk_total,
        )

        if transcription.chunk_total > 0 and transcription.chunk_done >= transcription.chunk_total:
            transcription.status = "completed"
            transcription.progress_percentage = transcription_progress_for_status("completed")
            transcription.raw_complete_text = transcription.partial_text
            transcription.completed_at = utcnow()

        await self._session.commit()

    async def mark_chunk_failed(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        error_message: str,
    ) -> None:
        chunk = await self._session.get(TranscriptionChunkModel, chunk_id)
        if chunk is None:
            return

        if chunk.status == "done":
            return

        is_new_failure = chunk.status != "failed"
        if is_new_failure:
            chunk.status = "failed"
            chunk.transcript_raw = error_message

        transcription = await self._session.get(TranscriptionModel, transcription_id)
        if transcription is not None:
            if is_new_failure and (transcription.chunk_failed or 0) >= 0:
                if transcription.chunk_done + transcription.chunk_failed < transcription.chunk_total:
                    transcription.chunk_failed = (transcription.chunk_failed or 0) + 1
            if transcription.chunk_total > 0 and (
                (transcription.chunk_done or 0) + (transcription.chunk_failed or 0)
            ) >= transcription.chunk_total:
                transcription.status = "failed"
                transcription.progress_percentage = transcription_progress_for_status("failed")
                transcription.completed_at = utcnow()

        await self._session.commit()


def _to_entity(row: TranscriptionModel) -> Transcription:
    return Transcription(
        id=row.id,
        user_id=row.user_id,
        source_channel=row.source_channel,
        status=row.status,
        audio_object_key=row.audio_object_key,
        progress_percentage=row.progress_percentage,
        chunk_total=row.chunk_total,
        chunk_done=row.chunk_done,
        chunk_failed=row.chunk_failed,
        assembled_until_chunk=row.assembled_until_chunk,
        partial_revision=row.partial_revision,
        partial_text=row.partial_text,
        raw_complete_text=row.raw_complete_text,
        created_at=row.created_at,
        updated_at=row.updated_at,
        completed_at=row.completed_at,
    )
