import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import aioboto3
import aiofiles
from fastapi import UploadFile

from sootak.common.config import get_settings


class S3Storage:
    def __init__(self) -> None:
        self._settings = get_settings()
        self._session = aioboto3.Session()

    async def upload_raw_audio(
        self, *, transcription_id: str, file: UploadFile, user_id: str
    ) -> str:
        timestamp = datetime.now(tz=UTC)
        suffix = Path(file.filename or "audio.bin").suffix.lstrip(".") or "bin"
        key = f"raw/{timestamp:%Y/%m}/{transcription_id}/input.{suffix}"
        metadata = {
            "job-id": transcription_id,
            "user-id": user_id,
            "artifact-type": "raw",
            "created-at": timestamp.isoformat(),
        }

        body = await file.read()
        async with self._session.client(
            "s3",
            endpoint_url=self._settings.s3_endpoint_url,
            region_name=self._settings.s3_region,
            aws_access_key_id=self._settings.s3_access_key_id,
            aws_secret_access_key=self._settings.s3_secret_access_key,
        ) as client:
            await client.put_object(
                Bucket=self._settings.s3_bucket_name,
                Key=key,
                Body=body,
                Metadata=metadata,
            )
        return key

    async def download_to_tempfile(self, *, key: str) -> str:
        suffix = Path(key).suffix or ".bin"
        async with self._session.client(
            "s3",
            endpoint_url=self._settings.s3_endpoint_url,
            region_name=self._settings.s3_region,
            aws_access_key_id=self._settings.s3_access_key_id,
            aws_secret_access_key=self._settings.s3_secret_access_key,
        ) as client:
            response = await client.get_object(Bucket=self._settings.s3_bucket_name, Key=key)
            body = await response["Body"].read()
        with tempfile.NamedTemporaryFile(prefix="sootak-", suffix=suffix, delete=False) as tmp:
            tmp_name = tmp.name
        async with aiofiles.open(tmp_name, "wb") as tmp:
            await tmp.write(body)
        return tmp_name

    async def upload_file(self, *, key: str, path: str, metadata: dict[str, str]) -> str:
        async with aiofiles.open(path, "rb") as file_obj:
            data = await file_obj.read()
        async with self._session.client(
            "s3",
            endpoint_url=self._settings.s3_endpoint_url,
            region_name=self._settings.s3_region,
            aws_access_key_id=self._settings.s3_access_key_id,
            aws_secret_access_key=self._settings.s3_secret_access_key,
        ) as client:
            await client.put_object(
                Bucket=self._settings.s3_bucket_name,
                Key=key,
                Body=data,
                Metadata=metadata,
            )
        return key

    async def upload_json(self, *, key: str, payload: dict[str, object], metadata: dict[str, str]) -> str:
        data = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        async with self._session.client(
            "s3",
            endpoint_url=self._settings.s3_endpoint_url,
            region_name=self._settings.s3_region,
            aws_access_key_id=self._settings.s3_access_key_id,
            aws_secret_access_key=self._settings.s3_secret_access_key,
        ) as client:
            await client.put_object(
                Bucket=self._settings.s3_bucket_name,
                Key=key,
                Body=data,
                Metadata=metadata,
                ContentType="application/json",
            )
        return key
