import asyncio
from datetime import UTC, datetime
import json
from typing import Any, cast

import aioboto3
import aiofiles
from aiopathlib import AsyncPath
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from sootak.common.config import get_settings
from sootak.common.errors import InternalError, ValidationError
from sootak.platform.storage.contracts import UploadPartETag


class S3Storage:
    def __init__(self) -> None:
        self._settings = get_settings()
        self._session = aioboto3.Session()
        self._client_config = Config(
            connect_timeout=self._settings.s3_connect_timeout_sec,
            read_timeout=self._settings.s3_read_timeout_sec,
            retries={"max_attempts": self._settings.s3_retries_max_attempts, "mode": "standard"},
            s3={"addressing_style": self._settings.s3_addressing_style},
        )

    def _client_cm(self) -> Any:
        return cast(
            Any,
            self._session.client(
                "s3",
                endpoint_url=self._settings.s3_endpoint_url,
                region_name=self._settings.s3_region,
                aws_access_key_id=self._settings.s3_access_key_id,
                aws_secret_access_key=self._settings.s3_secret_access_key,
                config=self._client_config,
            ),
        )

    async def ensure_bucket_exists(self) -> None:
        """Create the configured bucket when missing (startup bootstrap)."""
        try:
            async with self._client_cm() as client:
                try:
                    await client.head_bucket(Bucket=self._settings.s3_bucket_name)
                except ClientError as exc:
                    code = str(exc.response.get("Error", {}).get("Code", ""))
                    if code not in {"404", "NoSuchBucket", "NotFound"}:
                        raise
                    await client.create_bucket(Bucket=self._settings.s3_bucket_name)
        except ClientError as exc:
            raise InternalError("failed to ensure storage bucket exists") from exc

    def build_raw_audio_key(self, *, upload_id: str, filename: str | None) -> str:
        timestamp = datetime.now(tz=UTC)
        suffix = AsyncPath(filename or "audio.bin").suffix.lstrip(".") or "bin"
        return f"raw/{timestamp:%Y/%m}/{upload_id}/input.{suffix}"

    async def create_multipart_upload(
        self,
        *,
        key: str,
        content_type: str,
        metadata: dict[str, str],
    ) -> str:
        try:
            async with self._client_cm() as client:
                response = await client.create_multipart_upload(
                    Bucket=self._settings.s3_bucket_name,
                    Key=key,
                    ContentType=content_type,
                    Metadata=metadata,
                )
            return str(response["UploadId"])
        except ClientError as exc:
            raise ValidationError("failed to create multipart upload") from exc
        except BotoCoreError as exc:
            raise InternalError("storage transport error") from exc

    async def sign_upload_part(
        self,
        *,
        key: str,
        multipart_upload_id: str,
        part_number: int,
        expires_in_sec: int,
    ) -> str:
        try:
            async with self._client_cm() as client:
                signed_url = await client.generate_presigned_url(
                    ClientMethod="upload_part",
                    Params={
                        "Bucket": self._settings.s3_bucket_name,
                        "Key": key,
                        "UploadId": multipart_upload_id,
                        "PartNumber": part_number,
                    },
                    ExpiresIn=expires_in_sec,
                )
            return str(signed_url)
        except (ClientError, BotoCoreError) as exc:
            raise InternalError("failed to sign upload part") from exc

    async def complete_multipart_upload(
        self,
        *,
        key: str,
        multipart_upload_id: str,
        parts: list[UploadPartETag],
    ) -> None:
        sorted_parts = sorted(parts, key=lambda item: item.part_number)
        multipart = {
            "Parts": [
                {"ETag": part.etag, "PartNumber": part.part_number}
                for part in sorted_parts
            ]
        }
        async with self._client_cm() as client:
            try:
                await client.complete_multipart_upload(
                    Bucket=self._settings.s3_bucket_name,
                    Key=key,
                    UploadId=multipart_upload_id,
                    MultipartUpload=multipart,
                )
            except ClientError as exc:
                await client.abort_multipart_upload(
                    Bucket=self._settings.s3_bucket_name,
                    Key=key,
                    UploadId=multipart_upload_id,
                )
                raise ValidationError("invalid multipart parts or upload state") from exc
            except BotoCoreError as exc:
                raise InternalError("storage transport error") from exc

    async def abort_multipart_upload(
        self,
        *,
        key: str,
        multipart_upload_id: str,
    ) -> None:
        try:
            async with self._client_cm() as client:
                await client.abort_multipart_upload(
                    Bucket=self._settings.s3_bucket_name,
                    Key=key,
                    UploadId=multipart_upload_id,
                )
        except (ClientError, BotoCoreError) as exc:
            raise InternalError("failed to abort multipart upload") from exc

    async def download_to_tempfile(self, *, key: str) -> str:
        suffix = AsyncPath(key).suffix or ".bin"
        temp_dir = AsyncPath(self._settings.download_temp_dir)
        await temp_dir.mkdir(parents=True, exist_ok=True)
        tmp_name = str(
            temp_dir / f"sootak-download-{datetime.now(tz=UTC).strftime('%Y%m%d%H%M%S%f')}{suffix}"
        )
        # Stream to disk: buffering whole objects (a long-audio raw upload can
        # be ~100MB) spiked worker RAM per concurrent task and OOMed under load.
        async with self._client_cm() as client:
            response = await client.get_object(Bucket=self._settings.s3_bucket_name, Key=key)
            try:
                async with aiofiles.open(tmp_name, "wb") as tmp:
                    async for chunk in response["Body"].iter_chunks(chunk_size=512 * 1024):
                        await tmp.write(chunk)
            finally:
                response["Body"].close()
        return tmp_name

    async def _put_bytes(
        self, client: Any, *, key: str, body: bytes, metadata: dict[str, str], content_type: str | None = None
    ) -> None:
        kwargs: dict[str, Any] = {
            "Bucket": self._settings.s3_bucket_name,
            "Key": key,
            "Body": body,
            "Metadata": metadata,
        }
        if content_type is not None:
            kwargs["ContentType"] = content_type
        await client.put_object(**kwargs)

    async def upload_file(self, *, key: str, path: str, metadata: dict[str, str]) -> str:
        async with aiofiles.open(path, "rb") as file_obj:
            data = await file_obj.read()
        async with self._client_cm() as client:
            await self._put_bytes(client, key=key, body=data, metadata=metadata)
        return key

    async def upload_files(
        self,
        *,
        items: list[tuple[str, str, dict[str, str]]],
        max_concurrency: int,
    ) -> list[str]:
        pending = list(items)
        if not pending:
            return []

        semaphore = asyncio.Semaphore(max(1, max_concurrency))

        async with self._client_cm() as client:
            async def _upload_one(item: tuple[str, str, dict[str, str]]) -> str:
                key, path, metadata = item
                async with semaphore:
                    async with aiofiles.open(path, "rb") as file_obj:
                        data = await file_obj.read()
                    await self._put_bytes(client, key=key, body=data, metadata=metadata)
                    return key

            tasks = [asyncio.create_task(_upload_one(item)) for item in pending]
            return await asyncio.gather(*tasks)

    async def upload_json(self, *, key: str, payload: dict[str, object], metadata: dict[str, str]) -> str:
        data = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        async with self._client_cm() as client:
            await self._put_bytes(
                client, key=key, body=data, metadata=metadata, content_type="application/json"
            )
        return key
