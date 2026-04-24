from collections.abc import Awaitable, Callable
from urllib.parse import parse_qs, urlsplit

import httpx

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.clients.base.contracts import AdapterBackendApiPort, AdapterStateStorePort


class BaseAdapterIngestService:
    def __init__(
        self,
        *,
        platform: str,
        backend_api: AdapterBackendApiPort,
        state_store: AdapterStateStorePort,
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
        init = await self._backend_api.initiate_upload(
            filename=filename,
            size_bytes=max(1, len(audio_bytes)),
            user_id=chat_id,
        )
        upload_id = str(getattr(init, "upload_id"))
        total_parts = int(getattr(init, "total_parts"))
        parts = await self._backend_api.sign_upload_parts(
            upload_id=upload_id,
            total_parts=total_parts,
        )

        part_size_bytes = self._settings.s3_upload_multipart_chunksize_mb * 1024 * 1024
        payload_parts = [
            audio_bytes[idx : idx + part_size_bytes]
            for idx in range(0, len(audio_bytes), part_size_bytes)
        ] or [audio_bytes]

        if len(payload_parts) != len(parts):
            raise RuntimeError("backend part planning mismatch for adapter upload")

        completed_parts: list[dict[str, object]] = []
        for part, payload in zip(parts, payload_parts, strict=True):
            part_number = int(getattr(part, "part_number"))
            upload_url = str(getattr(part, "url"))
            etag = await self._upload_part(url=upload_url, content=payload)
            completed_parts.append({"part_number": part_number, "etag": etag})
            await self._backend_api.report_upload_progress(
                upload_id=upload_id,
                uploaded_parts=part_number,
            )

        await self._backend_api.complete_upload(
            upload_id=upload_id,
            completed_parts=completed_parts,
        )

        created = await self._backend_api.create_transcription(upload_id=upload_id)
        transcription_id = str(getattr(created, "transcription_id"))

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

        await self._publish_orchestrate(transcription_id=transcription_id, chat_id=chat_id, trace_id=new_id("trc"))
        return transcription_id

    async def _upload_part(self, *, url: str, content: bytes) -> str:
        async with httpx.AsyncClient(timeout=60.0) as client:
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
