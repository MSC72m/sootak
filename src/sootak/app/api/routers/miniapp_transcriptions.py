from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import (
    get_chapters_service,
    get_current_user_id,
    get_db_session,
    get_summary_service,
    get_tasks_service,
    get_transcription_service,
    get_translation_service,
)
from sootak.modules.intelligence.application.services import (
    ChaptersService,
    SummaryService,
    TasksService,
    TranslationService,
)
from sootak.modules.intelligence.domain.enums import (
    IntelligenceOutputType,
    IntelligenceRunSource,
    SummaryMode,
)
from sootak.modules.intelligence.infrastructure.repositories import SqlAlchemyIntelligenceRepository
from sootak.modules.transcription.application.transcription_service import TranscriptionService
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)


router = APIRouter(prefix="/miniapp/transcriptions", tags=["miniapp-transcriptions"])


def _tt(tr: Transcription) -> str:
    if tr.title:
        return tr.title
    return tr.created_at.strftime("%Y/%m/%d %H:%M") if tr.created_at else "بدون عنوان"


def _dto(tr: Transcription, include_text: bool = False, ai: dict | None = None) -> dict:
    d: dict[str, object] = {
        "id": tr.id,
        "title": _tt(tr),
        "status": tr.status.value if tr.status else "",
        "source_channel": tr.source_channel.value if tr.source_channel else "",
        "duration_sec": 0,
        "progress_percentage": tr.progress_percentage,
        "created_at": tr.created_at.isoformat() if tr.created_at else "",
        "updated_at": tr.updated_at.isoformat() if tr.updated_at else "",
        "completed_at": tr.completed_at.isoformat() if tr.completed_at else None,
        "canceled_at": tr.canceled_at.isoformat() if tr.canceled_at else None,
        "failure_cause": tr.failure_cause.value if tr.failure_cause else None,
        "failure_message": tr.failure_message,
    }
    if include_text:
        d["transcript_text"] = tr.raw_complete_text or tr.partial_text or ""
    if ai is not None:
        d["ai_outputs"] = ai
    return d


def _source() -> IntelligenceRunSource:
    return IntelligenceRunSource.MINIAPP


@router.get("")
async def list_transcriptions(
    user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    repo = SqlAlchemyTranscriptionRepository(session)
    items = await repo.list_by_user_id(user_id=user_id, limit=limit, offset=offset)
    total = await repo.list_by_user_id_count(user_id=user_id)
    return {
        "transcriptions": [_dto(t) for t in items],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{transcription_id}")
async def get_transcription_detail(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    from sootak.common.errors import ForbiddenError, NotFoundError
    repo = SqlAlchemyTranscriptionRepository(session)
    tr = await repo.get_by_id(transcription_id)
    if tr is None:
        raise NotFoundError("transcription not found")
    if tr.user_id != user_id:
        raise ForbiddenError("transcription does not belong to requester")

    irepo = SqlAlchemyIntelligenceRepository(session)
    ai = {}
    for otype in (IntelligenceOutputType.SUMMARY, IntelligenceOutputType.TASKS,
                  IntelligenceOutputType.TRANSLATION, IntelligenceOutputType.CHAPTERS):
        try:
            run = await irepo.get_run_for_output(
                user_id=user_id, transcription_id=transcription_id,
                output_type=otype, mode="",
            )
        except Exception:
            run = None
        if run:
            output = await irepo.get_output_for_run(run.id) if run.id else None
            ai[otype.value] = {
                "status": run.status.value if run.status else None,
                "text": output.text if output else None,
                "payload": dict(output.payload) if output and output.payload else {},
                "error_code": run.error_code,
                "error_message": run.error_message,
                "created_at": run.created_at.isoformat() if run.created_at else None,
                "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            }

    return _dto(tr, include_text=True, ai=ai)


@router.patch("/{transcription_id}")
async def update_transcription(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    body: dict = Body(...),
):
    from sootak.common.errors import ForbiddenError, NotFoundError
    repo = SqlAlchemyTranscriptionRepository(session)
    tr = await repo.get_by_id(transcription_id)
    if tr is None:
        raise NotFoundError("transcription not found")
    if tr.user_id != user_id:
        raise ForbiddenError("transcription does not belong to requester")

    title = body.get("title")
    if title and isinstance(title, str) and title.strip():
        updated = await repo.update_title(transcription_id=transcription_id, title=title.strip())
        if updated is None:
            raise NotFoundError("transcription not found")
        tr = updated

    return _dto(tr)


@router.post("/{transcription_id}/cancel")
async def cancel_miniapp_transcription(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
):
    from sootak.common.errors import ForbiddenError, NotFoundError

    repo = SqlAlchemyTranscriptionRepository(session)
    tr = await repo.get_by_id(transcription_id)
    if tr is None:
        raise NotFoundError("transcription not found")
    if tr.user_id != user_id:
        raise ForbiddenError("transcription does not belong to requester")
    result = await service.cancel_transcription(
        transcription_id=transcription_id, source="miniapp"
    )
    return {"transcription_id": result.transcription_id, "status": result.status.value}


@router.delete("/{transcription_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_miniapp_transcription(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
):
    from sootak.common.errors import ForbiddenError, NotFoundError
    from sootak.modules.transcription.domain.enums import TranscriptionStatus

    repo = SqlAlchemyTranscriptionRepository(session)
    tr = await repo.get_by_id(transcription_id)
    if tr is None:
        raise NotFoundError("transcription not found")
    if tr.user_id != user_id:
        raise ForbiddenError("transcription does not belong to requester")
    # Release any live reservation before deleting (same path as cancel).
    if tr.status not in {
        TranscriptionStatus.COMPLETED,
        TranscriptionStatus.FAILED,
        TranscriptionStatus.CANCELED,
    }:
        try:
            await service.cancel_transcription(
                transcription_id=transcription_id, source="miniapp"
            )
        except Exception:
            pass  # best-effort: deletion below is the authoritative cleanup
    await repo.delete_transcription(transcription_id=transcription_id)
    return None


@router.post("/{transcription_id}/summary", status_code=status.HTTP_202_ACCEPTED)
async def trigger_summary(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[SummaryService, Depends(get_summary_service)],
    style: str = Body("short"),
):
    return await service.create_summary(
        user_id=user_id, transcription_id=transcription_id,
        style=SummaryMode(style), source=_source(), idempotency_key=None,
    )


@router.get("/{transcription_id}/summary")
async def get_summary_result(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[SummaryService, Depends(get_summary_service)],
    style: SummaryMode = SummaryMode.SHORT,
):
    return await service.get_summary(user_id=user_id, transcription_id=transcription_id, style=style)


@router.post("/{transcription_id}/tasks", status_code=status.HTTP_202_ACCEPTED)
async def trigger_tasks(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[TasksService, Depends(get_tasks_service)],
):
    return await service.create_tasks(
        user_id=user_id, transcription_id=transcription_id, source=_source(), idempotency_key=None,
    )


@router.get("/{transcription_id}/tasks")
async def get_tasks_result(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[TasksService, Depends(get_tasks_service)],
):
    return await service.get_tasks(user_id=user_id, transcription_id=transcription_id)


@router.post("/{transcription_id}/translation", status_code=status.HTTP_202_ACCEPTED)
async def trigger_translation(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[TranslationService, Depends(get_translation_service)],
    target_language: str = Body("en"),
):
    return await service.create_translation(
        user_id=user_id, transcription_id=transcription_id,
        target_language=target_language, source=_source(), idempotency_key=None,
    )


@router.get("/{transcription_id}/translation")
async def get_translation_result(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[TranslationService, Depends(get_translation_service)],
    target_language: str = "en",
):
    return await service.get_translation(
        user_id=user_id, transcription_id=transcription_id, target_language=target_language,
    )


@router.post("/{transcription_id}/chapters", status_code=status.HTTP_202_ACCEPTED)
async def trigger_chapters(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[ChaptersService, Depends(get_chapters_service)],
):
    return await service.create_chapters(
        user_id=user_id,
        transcription_id=transcription_id,
        source=IntelligenceRunSource.MINIAPP,
        idempotency_key=None,
    )


@router.get("/{transcription_id}/chapters")
async def get_chapters_result(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[ChaptersService, Depends(get_chapters_service)],
):
    return await service.get_chapters(user_id=user_id, transcription_id=transcription_id)
