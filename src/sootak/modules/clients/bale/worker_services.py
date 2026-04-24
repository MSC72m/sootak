import io
from datetime import UTC
from urllib.parse import parse_qs, urlsplit

import httpx
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.clients.base.contracts import RequestStage, RequestStatusView
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.transcription.application.contracts import QueuePublisherPort, TranscriptionRepository
from sootak.modules.transcription.domain.enums import TranscriptionStatus
from sootak.platform.container.providers import get_publisher


_TRANSCRIPTION_STAGE_MAP: dict[TranscriptionStatus, RequestStage] = {
    TranscriptionStatus.UPLOADING: RequestStage.UPLOADING,
    TranscriptionStatus.QUEUED: RequestStage.QUEUED,
    TranscriptionStatus.PROCESSING: RequestStage.PROCESSING,
    TranscriptionStatus.PARTIAL_AVAILABLE: RequestStage.PARTIAL_AVAILABLE,
    TranscriptionStatus.COMPLETED: RequestStage.COMPLETED,
    TranscriptionStatus.FAILED: RequestStage.FAILED,
    TranscriptionStatus.CANCELED: RequestStage.CANCELED,
}


class BaleOrchestrateWorkerService:
    def __init__(
        self,
        *,
        repository: TranscriptionRepository,
        publisher: QueuePublisherPort,
    ) -> None:
        self._repository = repository
        self._publisher = publisher

    async def handle(self, *, transcription_id: str, chat_id: str, force: bool = False) -> None:
        entity = await self._repository.get_by_id(transcription_id)
        if entity is None:
            return

        stage = _TRANSCRIPTION_STAGE_MAP[entity.status]
        await self._publisher.publish_adapter_bale_delivery(
            transcription_id=entity.id,
            chat_id=chat_id,
            stage=stage,
            progress_percentage=entity.progress_percentage,
            chunk_total=entity.chunk_total,
            chunk_done=entity.chunk_done,
            chunk_failed=entity.chunk_failed,
            partial_preview=(entity.partial_text[-180:] if entity.partial_text else None),
            updated_at_iso=entity.updated_at.astimezone(UTC).isoformat(),
            trace_id=new_id("trc"),
            force=force or stage in {RequestStage.COMPLETED, RequestStage.FAILED, RequestStage.CANCELED},
        )


class BaleDeliveryWorkerService:
    def __init__(self, *, adapter: BaleAdapterService | None = None) -> None:
        self._adapter = adapter or BaleAdapterService()

    async def handle(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        stage: RequestStage,
        progress_percentage: int,
        chunk_total: int,
        chunk_done: int,
        chunk_failed: int,
        partial_preview: str | None,
        updated_at_iso: str,
        force: bool = False,
    ) -> str:
        view = RequestStatusView(
            transcription_id=transcription_id,
            stage=stage,
            progress_percentage=progress_percentage,
            chunk_total=chunk_total,
            chunk_done=chunk_done,
            chunk_failed=chunk_failed,
            partial_preview=partial_preview,
            updated_at_iso=updated_at_iso,
        )
        return await self._adapter.upsert_status_card(
            chat_id=chat_id,
            view=view,
            force=force,
        )


class BaleCommandService:
    def __init__(self, *, adapter: BaleAdapterService | None = None) -> None:
        self._adapter = adapter or BaleAdapterService()
        self._settings = get_settings()

    async def start(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "سلام!\n"
                "برای شروع یک فایل صوتی بفرستید یا از /new استفاده کنید.\n"
                "برای پیگیری وضعیت از /status و برای لغو از /cancel استفاده کنید."
            ),
            markup=None,
        )

    async def new(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="فایل صوتی را بفرستید تا درخواست رونویسی جدید ایجاد شود.",
            markup=None,
        )

    async def status(self, *, chat_id: str) -> None:
        transcription_id = await self._adapter.state_store.get_active_transcription_id(
            platform="bale",
            chat_id=chat_id,
        )
        if not transcription_id:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="درخواست فعال پیدا نشد. یک فایل جدید ارسال کنید.",
                markup=None,
            )
            return
        await self._publish_current_status(chat_id=chat_id, transcription_id=transcription_id, force=True)

    async def cancel(self, *, chat_id: str) -> None:
        transcription_id = await self._adapter.state_store.get_active_transcription_id(
            platform="bale",
            chat_id=chat_id,
        )
        if not transcription_id:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="درخواست فعالی برای لغو وجود ندارد.",
                markup=None,
            )
            return
        await self._adapter.backend_api.cancel_transcription(transcription_id=transcription_id)
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="درخواست لغو شد، در حال اعمال...",
            markup=None,
        )
        await self._publish_current_status(chat_id=chat_id, transcription_id=transcription_id, force=True)

    async def ingest_voice(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
    ) -> str:
        del file_size_bytes
        bot = self._adapter.delivery.bot
        audio_bytes = await self._download_file_bytes(bot=bot, file_id=file_id)

        init = await self._adapter.backend_api.initiate_upload(
            filename=filename,
            size_bytes=max(1, len(audio_bytes)),
            user_id=chat_id,
        )
        parts = await self._adapter.backend_api.sign_upload_parts(
            upload_id=init.upload_id,
            total_parts=init.total_parts,
        )

        part_size_bytes = self._settings.s3_upload_multipart_chunksize_mb * 1024 * 1024
        payload_parts = [
            audio_bytes[idx : idx + part_size_bytes]
            for idx in range(0, len(audio_bytes), part_size_bytes)
        ] or [audio_bytes]

        if len(payload_parts) != len(parts):
            raise RuntimeError("backend part planning mismatch for bale upload")

        completed_parts: list[dict[str, object]] = []
        for part, payload in zip(parts, payload_parts, strict=True):
            part_number = int(part["part_number"])
            upload_url = str(part["url"])
            etag = await self._upload_part(url=upload_url, content=payload)
            completed_parts.append({"part_number": part_number, "etag": etag})
            await self._adapter.backend_api.report_upload_progress(
                upload_id=init.upload_id,
                uploaded_parts=part_number,
            )

        await self._adapter.backend_api.complete_upload(
            upload_id=init.upload_id,
            completed_parts=completed_parts,
        )

        created = await self._adapter.backend_api.create_transcription(upload_id=init.upload_id)
        await self._adapter.state_store.set_active_transcription_id(
            platform="bale",
            chat_id=chat_id,
            transcription_id=created.transcription_id,
        )
        await self._adapter.state_store.set_transcription_chat_id(
            platform="bale",
            transcription_id=created.transcription_id,
            chat_id=chat_id,
        )
        await self._publish_current_status(
            chat_id=chat_id,
            transcription_id=created.transcription_id,
            force=True,
        )
        await get_publisher().publish_adapter_bale_orchestrate(
            transcription_id=created.transcription_id,
            chat_id=chat_id,
            trace_id=new_id("trc"),
            force=False,
        )
        return created.transcription_id

    async def _publish_current_status(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        force: bool,
    ) -> None:
        view = await self._adapter.backend_api.get_transcription_status(transcription_id=transcription_id)
        await self._adapter.upsert_status_card(chat_id=chat_id, view=view, force=force)

    async def _download_file_bytes(self, *, bot: Bot, file_id: str) -> bytes:
        buffer = io.BytesIO()
        try:
            await bot.download(file_id, destination=buffer)
        except TelegramBadRequest:
            file = await bot.get_file(file_id)
            await bot.download(file.file_path, destination=buffer)
        return buffer.getvalue()

    async def _upload_part(self, *, url: str, content: bytes) -> str:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.put(url, content=content)
        response.raise_for_status()
        etag = response.headers.get("ETag") or response.headers.get("etag")
        if etag:
            return etag
        parsed = parse_qs(urlsplit(url).query)
        candidate = parsed.get("etag", [])
        if candidate:
            return candidate[0]
        return '"etag-fallback"'
