from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Header, status

from sootak.app.api.dependencies import (
    get_current_user_id,
    get_upload_service,
    require_upload_owner,
)
from sootak.app.api.schemas_uploads import (
    CompleteUploadRequest,
    CompleteUploadResponse,
    InitiateUploadRequest,
    InitiateUploadResponse,
    SignUploadPartsRequest,
    SignUploadPartsResponse,
    SignedPartUrl,
    UploadProgressRequest,
    UploadProgressResponse,
)
from sootak.modules.transcription.application.upload_contracts import (
    CompleteUploadInput,
    InitiateUploadInput,
    UploadPartETag,
)
from sootak.modules.transcription.application.upload_service import UploadService
from sootak.modules.transcription.domain.enums import SourceChannel


router = APIRouter(prefix="/uploads", tags=["uploads"])


@router.post("/initiate", response_model=InitiateUploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def initiate_upload(
    body: InitiateUploadRequest,
    service: Annotated[UploadService, Depends(get_upload_service)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> InitiateUploadResponse:
    # Identity is derived from the authenticated bearer token, never from the
    # request body. Any ``user_id`` supplied by the client is ignored so a
    # caller cannot create an upload session on behalf of another user.
    result = await service.initiate(
        data=InitiateUploadInput(
            source_channel=SourceChannel(body.source_channel),
            filename=body.filename,
            content_type=body.content_type,
            size_bytes=body.size_bytes,
            language_hint=body.language_hint,
            single_speaker_mode=body.single_speaker_mode,
            idempotency_key=idempotency_key,
            user_id=user_id,
        )
    )
    return InitiateUploadResponse(**asdict(result))


@router.post("/{upload_id}/parts/sign", response_model=SignUploadPartsResponse)
async def sign_upload_parts(
    upload_id: str,
    body: SignUploadPartsRequest,
    service: Annotated[UploadService, Depends(get_upload_service)],
    _owner: Annotated[str, Depends(require_upload_owner)],
) -> SignUploadPartsResponse:
    result = await service.sign_parts(upload_id=upload_id, part_numbers=body.part_numbers)
    return SignUploadPartsResponse(
        upload_id=result.upload_id,
        parts=[SignedPartUrl(part_number=p.part_number, url=p.url) for p in result.parts],
    )


@router.post("/{upload_id}/complete", response_model=CompleteUploadResponse)
async def complete_upload(
    upload_id: str,
    body: CompleteUploadRequest,
    service: Annotated[UploadService, Depends(get_upload_service)],
    _owner: Annotated[str, Depends(require_upload_owner)],
) -> CompleteUploadResponse:
    result = await service.complete(
        data=CompleteUploadInput(
            upload_id=upload_id,
            parts=[UploadPartETag(part_number=p.part_number, etag=p.etag) for p in body.parts],
        )
    )
    return CompleteUploadResponse(**asdict(result))


@router.post("/{upload_id}/progress", response_model=UploadProgressResponse)
async def report_upload_progress(
    upload_id: str,
    body: UploadProgressRequest,
    service: Annotated[UploadService, Depends(get_upload_service)],
    _owner: Annotated[str, Depends(require_upload_owner)],
) -> UploadProgressResponse:
    result = await service.report_progress(upload_id=upload_id, uploaded_parts=body.uploaded_parts)
    return UploadProgressResponse(**asdict(result))
