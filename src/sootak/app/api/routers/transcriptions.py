from typing import Annotated

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Header,
    Query,
    Response,
    status,
)
from fastapi.responses import PlainTextResponse

from sootak.app.api.dependencies import (
    get_current_user_id,
    get_summary_service,
    get_tasks_service,
    get_transcription_repository,
    get_transcription_service,
    get_translation_service,
    require_transcription_owner,
)
from sootak.modules.intelligence.application.schemas import (
    CreateSummaryRequest,
    CreateSummaryResponse,
    CreateTasksRequest,
    CreateTasksResponse,
    CreateTranslationRequest,
    CreateTranslationResponse,
    SummaryResultResponse,
    TasksResultResponse,
    TranslationResultResponse,
)
from sootak.modules.intelligence.application.services import (
    SummaryService,
    TasksService,
    TranslationService,
)
from sootak.modules.intelligence.domain.enums import SummaryMode
from sootak.modules.transcription.application.schemas import (
    CancelTranscriptionResponse,
    CreateTranscriptionRequest,
    CreateTranscriptionResponse,
    GetTranscriptionResponse,
    PartialDeltaResponse,
    PartialResponse,
    ResultResponse,
)
from sootak.modules.transcription.application.transcription_service import TranscriptionService
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)


router = APIRouter(prefix="/transcriptions", tags=["transcriptions"])


@router.post("", response_model=CreateTranscriptionResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_transcription(
    body: Annotated[CreateTranscriptionRequest, Body(...)],
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    repository: Annotated[
        SqlAlchemyTranscriptionRepository, Depends(get_transcription_repository)
    ],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CreateTranscriptionResponse:
    # Ownership: a transcription may only be created from an upload session the
    # authenticated caller owns. The service derives the transcription owner
    # from the upload session, so an unauthorized upload_id would otherwise let
    # a caller act against another user's data (IDOR). 404 hides existence.
    upload_session = await repository.get_upload_session(upload_id=body.upload_id)
    if upload_session is None or upload_session.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="upload session not found",
        )
    return await service.create_transcription(
        data=body,
        idempotency_key=idempotency_key,
    )


@router.get("/{transcription_id}", response_model=GetTranscriptionResponse)
async def get_transcription_status(
    transcription_id: str,
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
    _owner: Annotated[str, Depends(require_transcription_owner)],
) -> GetTranscriptionResponse:
    return await service.get_status(transcription_id)


@router.get("/{transcription_id}/partial", response_model=PartialResponse)
async def get_transcription_partial(
    transcription_id: str,
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
    _owner: Annotated[str, Depends(require_transcription_owner)],
    since_revision: int = 0,
) -> PartialResponse | Response:
    partial = await service.get_partial(
        transcription_id=transcription_id, since_revision=since_revision
    )
    if partial is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return partial


@router.get("/{transcription_id}/partial-delta", response_model=PartialDeltaResponse)
async def get_transcription_partial_delta(
    transcription_id: str,
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
    _owner: Annotated[str, Depends(require_transcription_owner)],
    since_revision: int = 0,
) -> PartialDeltaResponse | Response:
    partial = await service.get_partial_delta(
        transcription_id=transcription_id, since_revision=since_revision
    )
    if partial is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return partial


@router.get("/{transcription_id}/result", response_model=ResultResponse)
async def get_transcription_result(
    transcription_id: str,
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
    _owner: Annotated[str, Depends(require_transcription_owner)],
    format: Annotated[str, Query()] = "json",
) -> ResultResponse | PlainTextResponse:
    if format in {"srt", "vtt"}:
        content = await service.get_subtitles(transcription_id, format)
        media_type = "text/vtt" if format == "vtt" else "text/plain; charset=utf-8"
        return PlainTextResponse(content=content, media_type=media_type)
    return await service.get_result(transcription_id)


@router.post(
    "/{transcription_id}/summary",
    response_model=CreateSummaryResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_transcription_summary(
    transcription_id: str,
    body: Annotated[CreateSummaryRequest, Body(...)],
    service: Annotated[SummaryService, Depends(get_summary_service)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CreateSummaryResponse:
    return await service.create_summary(
        user_id=user_id,
        transcription_id=transcription_id,
        style=SummaryMode(body.style),
        source=body.source,
        idempotency_key=idempotency_key,
    )


@router.get("/{transcription_id}/summary", response_model=SummaryResultResponse)
async def get_transcription_summary(
    transcription_id: str,
    service: Annotated[SummaryService, Depends(get_summary_service)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    style: SummaryMode = SummaryMode.SHORT,
) -> SummaryResultResponse:
    return await service.get_summary(
        user_id=user_id,
        transcription_id=transcription_id,
        style=style,
    )


@router.post(
    "/{transcription_id}/tasks",
    response_model=CreateTasksResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_transcription_tasks(
    transcription_id: str,
    body: Annotated[CreateTasksRequest, Body(...)],
    service: Annotated[TasksService, Depends(get_tasks_service)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CreateTasksResponse:
    return await service.create_tasks(
        user_id=user_id,
        transcription_id=transcription_id,
        source=body.source,
        idempotency_key=idempotency_key,
    )


@router.get("/{transcription_id}/tasks", response_model=TasksResultResponse)
async def get_transcription_tasks(
    transcription_id: str,
    service: Annotated[TasksService, Depends(get_tasks_service)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> TasksResultResponse:
    return await service.get_tasks(
        user_id=user_id,
        transcription_id=transcription_id,
    )


@router.post(
    "/{transcription_id}/translation",
    response_model=CreateTranslationResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_transcription_translation(
    transcription_id: str,
    body: Annotated[CreateTranslationRequest, Body(...)],
    service: Annotated[TranslationService, Depends(get_translation_service)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CreateTranslationResponse:
    return await service.create_translation(
        user_id=user_id,
        transcription_id=transcription_id,
        target_language=body.target_language,
        source=body.source,
        idempotency_key=idempotency_key,
    )


@router.get("/{transcription_id}/translation", response_model=TranslationResultResponse)
async def get_transcription_translation(
    transcription_id: str,
    service: Annotated[TranslationService, Depends(get_translation_service)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    target_language: str = "en",
) -> TranslationResultResponse:
    return await service.get_translation(
        user_id=user_id,
        transcription_id=transcription_id,
        target_language=target_language,
    )


@router.post("/{transcription_id}/cancel", response_model=CancelTranscriptionResponse, status_code=status.HTTP_202_ACCEPTED)
async def cancel_transcription(
    transcription_id: str,
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
    _owner: Annotated[str, Depends(require_transcription_owner)],
) -> CancelTranscriptionResponse:
    return await service.cancel_transcription(transcription_id=transcription_id)
