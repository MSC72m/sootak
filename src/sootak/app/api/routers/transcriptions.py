from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Response,
    UploadFile,
    status,
)

from sootak.app.api.dependencies import get_transcription_service
from sootak.app.api.schemas import (
    CreateTranscriptionResponse,
    GetTranscriptionResponse,
    PartialResponse,
    ResultResponse,
)
from sootak.common.errors import ConflictError, NotFoundError, ValidationError
from sootak.modules.transcription.application.services import TranscriptionService


router = APIRouter(prefix="/transcriptions", tags=["transcriptions"])


@router.post("", response_model=CreateTranscriptionResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_transcription(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    source_channel: str = Form(...),
    language_hint: str | None = Form(default=None),
    single_speaker_mode: bool = Form(default=False),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    service: TranscriptionService = Depends(get_transcription_service),
) -> CreateTranscriptionResponse:
    try:
        response, plan = await service.create_transcription(
            file=file,
            source_channel=source_channel,
            language_hint=language_hint,
            single_speaker_mode=single_speaker_mode,
            idempotency_key=idempotency_key,
        )
        background_tasks.add_task(service.finalize_upload_and_enqueue, plan=plan)
        return response
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc


@router.get("/{transcription_id}", response_model=GetTranscriptionResponse)
async def get_transcription_status(
    transcription_id: str,
    service: TranscriptionService = Depends(get_transcription_service),
) -> GetTranscriptionResponse:
    try:
        return await service.get_status(transcription_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc


@router.get("/{transcription_id}/partial", response_model=PartialResponse)
async def get_transcription_partial(
    transcription_id: str,
    since_revision: int = 0,
    service: TranscriptionService = Depends(get_transcription_service),
) -> PartialResponse | Response:
    try:
        partial = await service.get_partial(
            transcription_id=transcription_id, since_revision=since_revision
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    if partial is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return partial


@router.get("/{transcription_id}/result", response_model=ResultResponse)
async def get_transcription_result(
    transcription_id: str,
    service: TranscriptionService = Depends(get_transcription_service),
) -> ResultResponse:
    try:
        return await service.get_result(transcription_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=exc.message) from exc
