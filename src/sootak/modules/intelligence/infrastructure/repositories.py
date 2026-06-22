from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.contracts import utcnow
from sootak.common.ids import new_id
from sootak.modules.intelligence.domain.entities import (
    IntelligenceOutput,
    IntelligenceRun,
    PlatformChat,
)
from sootak.modules.intelligence.domain.enums import (
    IntelligenceOutputType,
    IntelligenceRunSource,
    IntelligenceRunStatus,
)
from sootak.modules.intelligence.infrastructure.models import (
    IntelligenceOutputModel,
    IntelligenceRunModel,
    PlatformChatModel,
)


class SqlAlchemyIntelligenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_or_create_platform_chat(
        self,
        *,
        platform: str,
        platform_chat_id: str,
        user_id: str,
    ) -> PlatformChat:
        stmt = select(PlatformChatModel).where(
            PlatformChatModel.platform == platform,
            PlatformChatModel.platform_chat_id == platform_chat_id,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        now = utcnow()
        if existing is not None:
            existing.user_id = user_id
            existing.last_seen_at = now
            await self._session.commit()
            await self._session.refresh(existing)
            return _chat_to_entity(existing)

        row = PlatformChatModel(
            id=new_id("cht"),
            platform=platform,
            platform_chat_id=platform_chat_id,
            user_id=user_id,
            last_seen_at=now,
        )
        self._session.add(row)
        try:
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            existing = (await self._session.execute(stmt)).scalar_one()
            return _chat_to_entity(existing)
        await self._session.refresh(row)
        return _chat_to_entity(row)

    async def create_or_get_run(
        self,
        *,
        run_id: str,
        user_id: str,
        transcription_id: str,
        output_type: IntelligenceOutputType,
        mode: str,
        source: IntelligenceRunSource,
        chat_id: str | None,
        idempotency_key: str | None,
        credits_estimated: int,
    ) -> IntelligenceRun:
        existing = await self.get_run_for_output(
            user_id=user_id,
            transcription_id=transcription_id,
            output_type=output_type,
            mode=mode,
        )
        if existing is not None:
            return existing

        row = IntelligenceRunModel(
            id=run_id,
            user_id=user_id,
            chat_id=chat_id,
            transcription_id=transcription_id,
            output_type=output_type.value,
            mode=mode,
            status=IntelligenceRunStatus.QUEUED.value,
            source=source.value,
            idempotency_key=idempotency_key,
            credits_estimated=credits_estimated,
        )
        self._session.add(row)
        try:
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            existing = await self.get_run_for_output(
                user_id=user_id,
                transcription_id=transcription_id,
                output_type=output_type,
                mode=mode,
            )
            if existing is None:
                raise
            return existing
        await self._session.refresh(row)
        return _run_to_entity(row)

    async def get_run(self, run_id: str) -> IntelligenceRun | None:
        row = await self._session.get(IntelligenceRunModel, run_id)
        return _run_to_entity(row) if row is not None else None

    async def get_run_for_output(
        self,
        *,
        user_id: str,
        transcription_id: str,
        output_type: IntelligenceOutputType,
        mode: str,
    ) -> IntelligenceRun | None:
        stmt = select(IntelligenceRunModel).where(
            IntelligenceRunModel.user_id == user_id,
            IntelligenceRunModel.transcription_id == transcription_id,
            IntelligenceRunModel.output_type == output_type.value,
            IntelligenceRunModel.mode == mode,
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _run_to_entity(row) if row is not None else None

    async def get_output_for_run(self, run_id: str) -> IntelligenceOutput | None:
        stmt = select(IntelligenceOutputModel).where(IntelligenceOutputModel.run_id == run_id)
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _output_to_entity(row) if row is not None else None

    async def mark_processing(self, *, run_id: str) -> IntelligenceRun | None:
        row = await self._session.get(IntelligenceRunModel, run_id)
        if row is None:
            return None
        if row.status == IntelligenceRunStatus.COMPLETED.value:
            return _run_to_entity(row)
        row.status = IntelligenceRunStatus.PROCESSING.value
        row.error_code = None
        row.error_message = None
        if row.started_at is None:
            row.started_at = utcnow()
        await self._session.commit()
        await self._session.refresh(row)
        return _run_to_entity(row)

    async def complete_run(
        self,
        *,
        run_id: str,
        text: str,
        payload: dict[str, object],
    ) -> tuple[IntelligenceRun, IntelligenceOutput]:
        row = await self._session.get(IntelligenceRunModel, run_id)
        if row is None:
            raise ValueError(f"intelligence run not found: {run_id}")
        existing = await self.get_output_for_run(run_id)
        if existing is not None:
            return _run_to_entity(row), existing

        output = IntelligenceOutputModel(
            id=new_id("aio"),
            run_id=row.id,
            user_id=row.user_id,
            chat_id=row.chat_id,
            transcription_id=row.transcription_id,
            output_type=row.output_type,
            mode=row.mode,
            text=text,
            payload=payload,
        )
        row.status = IntelligenceRunStatus.COMPLETED.value
        row.completed_at = utcnow()
        row.error_code = None
        row.error_message = None
        self._session.add(output)
        try:
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            row = await self._session.get(IntelligenceRunModel, run_id)
            existing = await self.get_output_for_run(run_id)
            if row is None or existing is None:
                raise
            return _run_to_entity(row), existing
        await self._session.refresh(row)
        await self._session.refresh(output)
        return _run_to_entity(row), _output_to_entity(output)

    async def mark_failed(self, *, run_id: str, error_code: str, error_message: str) -> None:
        row = await self._session.get(IntelligenceRunModel, run_id)
        if row is None or row.status == IntelligenceRunStatus.COMPLETED.value:
            return
        row.status = IntelligenceRunStatus.FAILED.value
        row.error_code = error_code[:64]
        row.error_message = error_message[:1000]
        row.completed_at = utcnow()
        await self._session.commit()

    async def mark_billed(self, *, run_id: str, event_id: str, credits_charged: int) -> None:
        row = await self._session.get(IntelligenceRunModel, run_id)
        if row is None:
            return
        row.billing_event_id = event_id
        row.credits_charged = credits_charged
        row.billed_at = utcnow()
        await self._session.commit()


def _chat_to_entity(row: PlatformChatModel) -> PlatformChat:
    return PlatformChat(
        id=row.id,
        platform=row.platform,
        platform_chat_id=row.platform_chat_id,
        user_id=row.user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_seen_at=row.last_seen_at,
    )


def _run_to_entity(row: IntelligenceRunModel) -> IntelligenceRun:
    return IntelligenceRun(
        id=row.id,
        user_id=row.user_id,
        chat_id=row.chat_id,
        transcription_id=row.transcription_id,
        output_type=IntelligenceOutputType(row.output_type),
        mode=row.mode,
        status=IntelligenceRunStatus(row.status),
        source=IntelligenceRunSource(row.source),
        idempotency_key=row.idempotency_key,
        error_code=row.error_code,
        error_message=row.error_message,
        credits_estimated=row.credits_estimated,
        credits_charged=row.credits_charged,
        billing_event_id=row.billing_event_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        started_at=row.started_at,
        completed_at=row.completed_at,
        billed_at=row.billed_at,
    )


def _output_to_entity(row: IntelligenceOutputModel) -> IntelligenceOutput:
    return IntelligenceOutput(
        id=row.id,
        run_id=row.run_id,
        user_id=row.user_id,
        chat_id=row.chat_id,
        transcription_id=row.transcription_id,
        output_type=IntelligenceOutputType(row.output_type),
        mode=row.mode,
        text=row.text,
        payload=dict(row.payload or {}),
        created_at=row.created_at,
    )
