from sqlalchemy import Select, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.contracts import utcnow
from sootak.common.ids import new_id
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.infrastructure.models import (
    IdempotencyRecordModel,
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

    async def set_status(
        self,
        *,
        transcription_id: str,
        status: str,
    ) -> None:
        row = await self._session.get(TranscriptionModel, transcription_id)
        if row is None:
            return
        row.status = status
        if status == "uploading":
            row.started_at = None
            row.completed_at = None
        if status in {"failed", "completed", "canceled"} and row.completed_at is None:
            row.completed_at = utcnow()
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

        if transcription.chunk_total > 0 and transcription.chunk_done >= transcription.chunk_total:
            transcription.status = "completed"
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
                transcription.completed_at = utcnow()

        await self._session.commit()


def _to_entity(row: TranscriptionModel) -> Transcription:
    return Transcription(
        id=row.id,
        user_id=row.user_id,
        source_channel=row.source_channel,
        status=row.status,
        audio_object_key=row.audio_object_key,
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
