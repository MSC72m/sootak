from datetime import UTC, datetime, timedelta
from math import ceil

from sootak.common.async_runtime import gather_with_fanout_limit
from sootak.common.errors import InternalError
from sootak.common.errors import NotFoundError
from sootak.common.errors import ValidationError
from sootak.common.ids import new_id
from sootak.common.config import get_settings
from sootak.modules.transcription.application.upload_contracts import (
    CompleteUploadInput,
    CompleteUploadOutput,
    InitiateUploadInput,
    InitiateUploadOutput,
    SignUploadPartsOutput,
    SignedPartUrl,
    UploadProgressOutput,
    UploadStoragePort,
)
from sootak.modules.transcription.application.contracts import TranscriptionRepository
from sootak.modules.transcription.domain.enums import SourceChannel, UploadStatus
from sootak.modules.transcription.domain.progress import transcription_progress_for_status


ALLOWED_SOURCE_CHANNELS = {channel.value for channel in SourceChannel}


class UploadService:
    def __init__(
        self,
        *,
        repository: TranscriptionRepository,
        storage: UploadStoragePort,
    ) -> None:
        self._repository = repository
        self._storage = storage
        self._settings = get_settings()

    async def _load_upload_session_or_404(self, *, upload_id: str) -> "UploadSessionModel":
        session = await self._repository.get_upload_session(upload_id=upload_id)
        if session is None:
            raise NotFoundError("upload session not found")
        return session

    async def _assert_signable(self, *, session: "UploadSessionModel") -> None:
        upload_status = session.status
        match upload_status:
            case UploadStatus.FAILED | UploadStatus.ABORTED | UploadStatus.EXPIRED | UploadStatus.UPLOADED:
                raise ValidationError(f"cannot sign parts for upload in status {upload_status}")
            case _:
                pass

    async def _assert_completable(self, *, session: "UploadSessionModel") -> None:
        upload_status = session.status
        match upload_status:
            case UploadStatus.UPLOADED:
                return  # ok, return early
            case UploadStatus.FAILED | UploadStatus.ABORTED | UploadStatus.EXPIRED:
                raise ValidationError(f"cannot complete upload in status {upload_status}")
            case _:
                pass

    async def initiate(self, *, data: InitiateUploadInput) -> InitiateUploadOutput:
        if data.source_channel.value not in ALLOWED_SOURCE_CHANNELS:
            allowed = "|".join(channel.value for channel in SourceChannel)
            raise ValidationError(f"source_channel must be one of {allowed}")
        if data.size_bytes <= 0:
            raise ValidationError("size_bytes must be greater than zero")
        if not data.filename:
            raise ValidationError("filename is required")

        upload_id = new_id("upl")
        user_id = data.user_id or new_id("usr")
        if not user_id.strip():
            user_id = new_id("usr")

        if data.idempotency_key:
            existing_upload_id = await self._repository.find_upload_session_by_idempotency_key(
                idempotency_key=data.idempotency_key
            )
            if existing_upload_id is not None:
                session = await self._repository.get_upload_session(upload_id=existing_upload_id)
                if session is None:
                    raise NotFoundError("upload session not found")
                return InitiateUploadOutput(
                    upload_id=existing_upload_id,
                    status=UploadStatus.UPLOADING,
                    progress_percentage=session.progress_percentage,
                    object_key=session.object_key,
                    multipart_upload_id=session.multipart_upload_id,
                    total_parts=session.total_parts,
                    expires_at=datetime.now(tz=UTC)
                    + timedelta(seconds=self._settings.s3_presign_expire_sec),
                    complete_url=f"/v1/uploads/{existing_upload_id}/complete",
                )

        object_key = self._storage.build_raw_audio_key(
            upload_id=upload_id,
            filename=data.filename,
        )
        part_size_bytes = self._settings.s3_upload_multipart_chunksize_mb * 1024 * 1024
        total_parts = ceil(data.size_bytes / part_size_bytes)
        if total_parts <= 0:
            raise ValidationError("could not determine multipart part count")
        if total_parts > self._settings.s3_max_upload_parts:
            raise ValidationError("file too large for configured multipart limits")

        metadata = {
            "job-id": upload_id,
            "user-id": user_id,
            "artifact-type": "raw",
            "created-at": datetime.now(tz=UTC).isoformat(),
        }

        multipart_upload_id = await self._create_multipart_upload(
            key=object_key,
            content_type=data.content_type,
            metadata=metadata,
        )

        try:
            idempotent_upload_id = await self._repository.create_upload_session(
                upload_id=upload_id,
                user_id=user_id,
                source_channel=data.source_channel,
                object_key=object_key,
                bucket_name=self._settings.s3_bucket_name,
                content_type=data.content_type,
                expected_size_bytes=data.size_bytes,
                multipart_upload_id=multipart_upload_id,
                total_parts=total_parts,
                idempotency_key=data.idempotency_key,
            )
        except RuntimeError as exc:
            await self._safe_abort_multipart_upload(
                key=object_key,
                multipart_upload_id=multipart_upload_id,
            )
            raise ValidationError("failed to persist upload session") from exc

        if idempotent_upload_id is not None:
            await self._safe_abort_multipart_upload(
                key=object_key,
                multipart_upload_id=multipart_upload_id,
            )

            current = await self._repository.get_upload_session(upload_id=idempotent_upload_id)
            if current is None:
                raise NotFoundError("upload session not found")
            return InitiateUploadOutput(
                upload_id=idempotent_upload_id,
                status=UploadStatus.UPLOADING,
                progress_percentage=current.progress_percentage,
                object_key=current.object_key,
                multipart_upload_id=current.multipart_upload_id,
                total_parts=current.total_parts,
                expires_at=datetime.now(tz=UTC)
                + timedelta(seconds=self._settings.s3_presign_expire_sec),
                complete_url=f"/v1/uploads/{idempotent_upload_id}/complete",
            )

        expires_at = datetime.now(tz=UTC) + timedelta(seconds=self._settings.s3_presign_expire_sec)
        return InitiateUploadOutput(
            upload_id=upload_id,
            status=UploadStatus.UPLOADING,
            progress_percentage=transcription_progress_for_status(UploadStatus.UPLOADING),
            object_key=object_key,
            multipart_upload_id=multipart_upload_id,
            total_parts=total_parts,
            expires_at=expires_at,
            complete_url=f"/v1/uploads/{upload_id}/complete",
        )

    async def sign_parts(self, *, upload_id: str, part_numbers: list[int]) -> SignUploadPartsOutput:
        session = await self._load_upload_session_or_404(upload_id=upload_id)
        await self._assert_signable(session=session)

        key = session.object_key
        multipart_upload_id = session.multipart_upload_id
        total_parts = session.total_parts

        unique_part_numbers = sorted(set(part_numbers))
        for part_number in unique_part_numbers:
            if part_number <= 0 or part_number > total_parts:
                raise ValidationError("part_numbers contain out-of-range values")

        signed_urls = await gather_with_fanout_limit(
            [
                self._storage.sign_upload_part(
                    key=key,
                    multipart_upload_id=multipart_upload_id,
                    part_number=part_number,
                    expires_in_sec=self._settings.s3_presign_expire_sec,
                )
                for part_number in unique_part_numbers
            ],
            max_concurrency=self._settings.s3_upload_max_concurrency,
        )
        signed = [
            SignedPartUrl(part_number=part_number, url=url)
            for part_number, url in zip(unique_part_numbers, signed_urls, strict=True)
        ]

        upload_status = session.status
        if upload_status == UploadStatus.INITIATED:
            await self._repository.set_upload_progress(
                upload_id=upload_id,
                uploaded_parts=0,
                uploaded_bytes=0,
                progress_percentage=transcription_progress_for_status(UploadStatus.UPLOADING),
                status=UploadStatus.UPLOADING,
            )

        return SignUploadPartsOutput(upload_id=upload_id, parts=signed)

    async def complete(self, *, data: CompleteUploadInput) -> CompleteUploadOutput:
        session = await self._load_upload_session_or_404(upload_id=data.upload_id)
        await self._assert_completable(session=session)

        upload_status = session.status
        if upload_status == UploadStatus.UPLOADED:
            return CompleteUploadOutput(
                upload_id=data.upload_id,
                status=UploadStatus.UPLOADED,
                progress_percentage=100,
            )

        if not data.parts:
            raise ValidationError("parts are required")

        total_parts = session.total_parts
        expected_size = session.expected_size_bytes
        if len(data.parts) > total_parts:
            raise ValidationError("too many parts")
        unique_parts = {part.part_number for part in data.parts}
        if len(unique_parts) != len(data.parts):
            raise ValidationError("duplicate part_number in parts")
        if any(part.part_number <= 0 or part.part_number > total_parts for part in data.parts):
            raise ValidationError("parts contain out-of-range part_number")

        if total_parts > 1:
            uploaded_parts = len(data.parts)
            if uploaded_parts < total_parts:
                await self._repository.set_upload_progress_from_parts(
                    upload_id=data.upload_id,
                    uploaded_parts=uploaded_parts,
                    status=UploadStatus.UPLOADING,
                )

        if len(data.parts) != total_parts:
            raise ValidationError("all parts must be provided to complete upload")

        try:
            await self._storage.complete_multipart_upload(
                key=session.object_key,
                multipart_upload_id=session.multipart_upload_id,
                parts=data.parts,
            )
        except ValidationError as exc:
            await self._repository.fail_upload_session(
                upload_id=data.upload_id,
                message=str(exc),
            )
            raise ValidationError("upload completion failed; verify uploaded parts and etags") from exc
        except InternalError as exc:
            await self._repository.fail_upload_session(
                upload_id=data.upload_id,
                message=str(exc),
            )
            raise

        await self._repository.set_upload_progress_from_parts(
            upload_id=data.upload_id,
            uploaded_parts=total_parts,
            status=UploadStatus.UPLOADING,
        )

        uploaded_parts = total_parts
        uploaded_bytes = expected_size
        await self._repository.set_upload_progress(
            upload_id=data.upload_id,
            uploaded_parts=uploaded_parts,
            uploaded_bytes=uploaded_bytes,
            progress_percentage=100,
            status=UploadStatus.UPLOADED,
        )

        return CompleteUploadOutput(
            upload_id=data.upload_id,
            status=UploadStatus.UPLOADED,
            progress_percentage=100,
        )

    async def report_progress(self, *, upload_id: str, uploaded_parts: int) -> UploadProgressOutput:
        session = await self._load_upload_session_or_404(upload_id=upload_id)

        status = session.status
        if status in {
            UploadStatus.UPLOADED,
            UploadStatus.FAILED,
            UploadStatus.ABORTED,
            UploadStatus.EXPIRED,
        }:
            return UploadProgressOutput(
                upload_id=upload_id,
                status=UploadStatus(status),
                progress_percentage=session.progress_percentage,
            )

        total_parts = session.total_parts
        bounded_parts = max(0, min(total_parts, uploaded_parts))
        await self._repository.set_upload_progress_from_parts(
            upload_id=upload_id,
            uploaded_parts=bounded_parts,
            status=UploadStatus.UPLOADING,
        )
        updated = await self._repository.get_upload_session(upload_id=upload_id)
        if updated is None:
            raise NotFoundError("upload session not found")

        return UploadProgressOutput(
            upload_id=upload_id,
            status=updated.status,
            progress_percentage=updated.progress_percentage,
        )

    async def _create_multipart_upload(
        self,
        *,
        key: str,
        content_type: str,
        metadata: dict[str, str],
    ) -> str:
        return await self._storage.create_multipart_upload(
            key=key,
            content_type=content_type,
            metadata=metadata,
        )

    async def _safe_abort_multipart_upload(
        self,
        *,
        key: str,
        multipart_upload_id: str,
    ) -> None:
        try:
            await self._storage.abort_multipart_upload(
                key=key,
                multipart_upload_id=multipart_upload_id,
            )
        except InternalError:
            return
