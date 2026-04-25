from typing import Annotated

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Header,
    Response,
    status,
)

from sootak.app.api.dependencies import get_transcription_service
from sootak.app.api.schemas import (
    CancelTranscriptionResponse,
    CreateTranscriptionRequest,
    CreateTranscriptionResponse,
    GetTranscriptionResponse,
    PartialDeltaResponse,
    PartialResponse,
    ResultResponse,
)
from sootak.modules.transcription.application.services import TranscriptionService


router = APIRouter(prefix="/transcriptions", tags=["transcriptions"])


@router.post("", response_model=CreateTranscriptionResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_transcription(
    body: Annotated[CreateTranscriptionRequest, Body(...)],
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CreateTranscriptionResponse:
    response = await service.create_transcription(
        data=body,
        idempotency_key=idempotency_key,
    )
    return response


@router.get("/{transcription_id}", response_model=GetTranscriptionResponse)
async def get_transcription_status(
    transcription_id: str,
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
) -> GetTranscriptionResponse:
    return await service.get_status(transcription_id)


@router.get("/{transcription_id}/partial", response_model=PartialResponse)
async def get_transcription_partial(
    transcription_id: str,
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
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
) -> ResultResponse:
    return await service.get_result(transcription_id)


@router.post("/{transcription_id}/cancel", response_model=CancelTranscriptionResponse, status_code=status.HTTP_202_ACCEPTED)
async def cancel_transcription(
    transcription_id: str,
    service: Annotated[TranscriptionService, Depends(get_transcription_service)],
) -> CancelTranscriptionResponse:
    return await service.cancel_transcription(transcription_id=transcription_id)
