import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aioboto3
import aiofiles
import boto3
from botocore.config import Config
from boto3.s3.transfer import TransferConfig
from fastapi import UploadFile
from sootak.common.config import get_settings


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
        self._transfer_config = TransferConfig(
            multipart_threshold=self._settings.s3_upload_multipart_threshold_mb * 1024 * 1024,
            multipart_chunksize=self._settings.s3_upload_multipart_chunksize_mb * 1024 * 1024,
            max_concurrency=self._settings.s3_upload_max_concurrency,
            use_threads=True,
        )

    def build_raw_audio_key(self, *, transcription_id: str, filename: str | None) -> str:
        timestamp = datetime.now(tz=UTC)
        suffix = Path(filename or "audio.bin").suffix.lstrip(".") or "bin"
        return f"raw/{timestamp:%Y/%m}/{transcription_id}/input.{suffix}"

    def build_raw_audio_metadata(self, *, transcription_id: str, user_id: str) -> dict[str, str]:
        return {
            "job-id": transcription_id,
            "user-id": user_id,
            "artifact-type": "raw",
            "created-at": datetime.now(tz=UTC).isoformat(),
        }

    async def persist_upload_to_temp(self, *, file: UploadFile) -> str:
        suffix = Path(file.filename or "audio.bin").suffix or ".bin"
        temp_dir = Path(self._settings.upload_temp_dir)
        temp_dir.mkdir(parents=True, exist_ok=True)
        tmp_name = str(
            temp_dir / f"sootak-upload-{datetime.now(tz=UTC).strftime('%Y%m%d%H%M%S%f')}{suffix}"
        )

        await file.seek(0)
        async with aiofiles.open(tmp_name, "wb") as tmp:
            while True:
                chunk = await file.read(self._settings.upload_spool_chunk_size_kb * 1024)
                if not chunk:
                    break
                await tmp.write(chunk)
        return tmp_name

    def _upload_fileobj_managed(
        self,
        *,
        bucket: str,
        key: str,
        metadata: dict[str, str],
        file_obj: Any,
    ) -> None:
        client = boto3.client(
            "s3",
            endpoint_url=self._settings.s3_endpoint_url,
            region_name=self._settings.s3_region,
            aws_access_key_id=self._settings.s3_access_key_id,
            aws_secret_access_key=self._settings.s3_secret_access_key,
            config=self._client_config,
        )
        extra_args = {"Metadata": metadata}
        client.upload_fileobj(
            Fileobj=file_obj,
            Bucket=bucket,
            Key=key,
            ExtraArgs=extra_args,
            Config=self._transfer_config,
        )

    def _upload_path_managed(
        self,
        *,
        bucket: str,
        key: str,
        metadata: dict[str, str],
        path: str,
    ) -> None:
        client = boto3.client(
            "s3",
            endpoint_url=self._settings.s3_endpoint_url,
            region_name=self._settings.s3_region,
            aws_access_key_id=self._settings.s3_access_key_id,
            aws_secret_access_key=self._settings.s3_secret_access_key,
            config=self._client_config,
        )
        client.upload_file(
            Filename=path,
            Bucket=bucket,
            Key=key,
            ExtraArgs={"Metadata": metadata},
            Config=self._transfer_config,
        )

    async def upload_path_as_raw_audio(
        self,
        *,
        key: str,
        path: str,
        metadata: dict[str, str],
    ) -> None:
        started = time.perf_counter()
        await asyncio.to_thread(
            self._upload_path_managed,
            bucket=self._settings.s3_bucket_name,
            key=key,
            metadata=metadata,
            path=path,
        )
        elapsed = round(time.perf_counter() - started, 3)
        print(f"[s3] upload_path_as_raw_audio key={key} seconds={elapsed}")

    async def download_to_tempfile(self, *, key: str) -> str:
        suffix = Path(key).suffix or ".bin"
        async with self._session.client(
            "s3",
            endpoint_url=self._settings.s3_endpoint_url,
            region_name=self._settings.s3_region,
            aws_access_key_id=self._settings.s3_access_key_id,
            aws_secret_access_key=self._settings.s3_secret_access_key,
            config=self._client_config,
        ) as client:
            response = await client.get_object(Bucket=self._settings.s3_bucket_name, Key=key)
            body = await response["Body"].read()
        temp_dir = Path(self._settings.upload_temp_dir)
        temp_dir.mkdir(parents=True, exist_ok=True)
        tmp_name = str(temp_dir / f"sootak-download-{datetime.now(tz=UTC).strftime('%Y%m%d%H%M%S%f')}{suffix}")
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
            config=self._client_config,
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
            config=self._client_config,
        ) as client:
            await client.put_object(
                Bucket=self._settings.s3_bucket_name,
                Key=key,
                Body=data,
                Metadata=metadata,
                ContentType="application/json",
            )
        return key
