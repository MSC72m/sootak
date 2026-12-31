import asyncio
from collections.abc import Awaitable, Callable
import logging
import time
from urllib.parse import parse_qs, urlsplit

import httpx

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.clients.base.contracts import AdapterBackendApiPort, TranscriptionPointerPort
from sootak.platform.metrics.store import get_metrics_store


logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()


class BaseAdapterIngestService:
    def __init__(
        self,
        *,
        platform: str,
        backend_api: AdapterBackendApiPort,
        state_store: TranscriptionPointerPort,
        publish_orchestrate: Callable[..., Awaitable[None]],
    ) -> None:
        self._platform = platform
        self._backend_api = backend_api
        self._state_store = state_store
        self._publish_orchestrate = publish_orchestrate
        self._settings = get_settings()

    async def create_transcription_from_audio_bytes(
        self,
        *,
        chat_id: str,
        filename: str,
        audio_bytes: bytes,
    ) -> str:
        started_total = time.monotonic()
        upload_part_ms = 0.0

        started = time.monotonic()
        init = await self._backend_api.initiate_upload(
            filename=filename,
            size_bytes=max(1, len(audio_bytes)),
            user_id=f"{self._platform}:{chat_id}",
        )
        initiate_upload_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        upload_id = str(init.upload_id)
        total_parts = int(init.total_parts)

        started = time.monotonic()
        parts = await self._backend_api.sign_upload_parts(
            upload_id=upload_id,
            total_parts=total_parts,
        )
        sign_upload_parts_ms = max(0.0, (time.monotonic() - started) * 1000.0)

        part_size_bytes = self._settings.s3_upload_multipart_chunksize_mb * 1024 * 1024
        payload_parts = [
            audio_bytes[idx : idx + part_size_bytes]
            for idx in range(0, len(audio_bytes), part_size_bytes)
        ] or [audio_bytes]

        if len(payload_parts) != len(parts):
            raise RuntimeError("backend part planning mismatch for adapter upload")

        completed_parts: list[dict[str, object]] = []
        for part, payload in zip(parts, payload_parts, strict=True):
            part_number = int(part.part_number)
            upload_url = str(part.url)
            started = time.monotonic()
            etag = await self._upload_part(url=upload_url, content=payload)
            upload_part_ms += max(0.0, (time.monotonic() - started) * 1000.0)
            completed_parts.append({"part_number": part_number, "etag": etag})
            await self._backend_api.report_upload_progress(
                upload_id=upload_id,
                uploaded_parts=part_number,
            )

        started = time.monotonic()
        await self._backend_api.complete_upload(
            upload_id=upload_id,
            completed_parts=completed_parts,
        )
        complete_upload_ms = max(0.0, (time.monotonic() - started) * 1000.0)

        started = time.monotonic()
        created = await self._backend_api.create_transcription(upload_id=upload_id)
        create_transcription_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        transcription_id = str(created.transcription_id)

        await self._state_store.set_active_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
        )
        await self._state_store.set_transcription_chat_id(
            platform=self._platform,
            transcription_id=transcription_id,
            chat_id=chat_id,
        )

        started = time.monotonic()
        await self._publish_orchestrate(
            transcription_id=transcription_id,
            chat_id=chat_id,
            trace_id=new_id("trc"),
            force=True,
        )
        publish_orchestrate_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        total_ms = max(0.0, (time.monotonic() - started_total) * 1000.0)

        tags = {"platform": self._platform}
        timing_metrics = {
            "adapter_ingest_initiate_upload_ms": initiate_upload_ms,
            "adapter_ingest_sign_upload_parts_ms": sign_upload_parts_ms,
            "adapter_ingest_upload_part_ms": upload_part_ms,
            "adapter_ingest_complete_upload_ms": complete_upload_ms,
            "adapter_ingest_create_transcription_ms": create_transcription_ms,
            "adapter_ingest_publish_orchestrate_ms": publish_orchestrate_ms,
            "adapter_ingest_total_ms": total_ms,
        }
        for metric_name, value in timing_metrics.items():
            await metrics_store.record(metric_name=metric_name, value=value, tags=tags)
        logger.info(
            "adapter ingest completed",
            extra={
                "platform": self._platform,
                "chat_id": chat_id,
                "transcription_id": transcription_id,
                "upload_id": upload_id,
                "file_size_bytes": len(audio_bytes),
                "total_parts": total_parts,
                "initiate_upload_ms": round(initiate_upload_ms, 3),
                "sign_upload_parts_ms": round(sign_upload_parts_ms, 3),
                "upload_part_ms": round(upload_part_ms, 3),
                "complete_upload_ms": round(complete_upload_ms, 3),
                "create_transcription_ms": round(create_transcription_ms, 3),
                "publish_orchestrate_ms": round(publish_orchestrate_ms, 3),
                "total_ms": round(total_ms, 3),
            },
        )

        return transcription_id

    async def _upload_part(self, *, url: str, content: bytes) -> str:
        timeout = httpx.Timeout(
            connect=max(1.0, float(self._settings.s3_connect_timeout_sec)),
            read=max(1.0, float(self._settings.s3_read_timeout_sec)),
            write=max(1.0, float(self._settings.s3_read_timeout_sec)),
            pool=max(1.0, float(self._settings.s3_connect_timeout_sec)),
        )
        delay_sec = 0.5
        attempts = max(1, int(self._settings.s3_retries_max_attempts))
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.put(url, content=content)
                response.raise_for_status()
                etag = response.headers.get("ETag") or response.headers.get("etag")
                if etag:
                    return str(etag)
                parsed = parse_qs(urlsplit(url).query)
                candidate = parsed.get("etag", [])
                if candidate:
                    return str(candidate[0])
                return '"etag-fallback"'
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                last_error = exc
                if attempt >= attempts:
                    break
                await asyncio.sleep(delay_sec)
                delay_sec = min(5.0, delay_sec * 2)
        if last_error is not None:
            raise last_error
        raise RuntimeError("upload part failed without a captured exception")
