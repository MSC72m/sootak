"""Shared platform command/worker services for Telegram-clone adapters.

Extracted from the Bale implementation: one parameterized implementation
serves Bale and Telegram. Platform differences live in
:class:`PlatformCommandConfig` (MiniApp URL, confirmation flow, AI/purchase
in bot, download limits) and in thin per-platform subclasses.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import io
import logging
import os
import tempfile
from typing import TYPE_CHECKING

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError

from sootak.common.ids import new_id
from sootak.modules.audio_chunking.media import probe_media_duration
from sootak.modules.clients.base.command_helpers import (
    _PENDING_TRANSCRIPTION_PREFIX,
    IngestUserNotifiedError,
    _is_pending_transcription_id,
)
from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
    RequestStage,
    RequestStatusView,
)
from sootak.modules.transcription.infrastructure.models import UserModel


logger = logging.getLogger(__name__)










if TYPE_CHECKING:
    from sootak.modules.clients.base.command_helpers import CommandServiceHost

    _HostBase = CommandServiceHost
else:
    _HostBase = object  # type: ignore[valid-type, assignment]


class MediaIngestCommandMixin(_HostBase):
    """Extracted method cluster of PlatformCommandService (see command_service)."""

    async def send_oversized_media_message(self, *, chat_id: str, max_upload_bytes: int) -> None:
        """Persian rejection for media over the platform ingest ceiling."""
        max_mb = max_upload_bytes / (1024 * 1024)
        miniapp_url = self._config.miniapp_url.strip()
        lines = [
            "حجم فایل ارسالی بیش از حد مجاز ارسال از تلگرام است.",
            f"حداکثر حجم قابل قبول {max_mb:.0f} مگابایت است.",
            "برای فایل‌های بزرگ‌تر، از مینی‌اپ سوتک (/app) استفاده کنید؛ "
            "آنجا می‌توانید فایل را مستقیم بارگذاری کنید.",
        ]
        markup: DeliveryMarkup | None = None
        if miniapp_url:
            full_url = self._miniapp_url(chat_id=chat_id, view="upload")
            lines.append(f"\n🚀 {full_url}")
            markup = DeliveryMarkup(
                rows=[[DeliveryMarkupButton(label="📱 آپلود در مینی‌اپ", action=full_url)]]
            )
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="\n".join(lines),
            markup=markup,
        )


    async def enqueue_media_ingest(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
        update_key: str | None = None,
    ) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        pending_id = f"{_PENDING_TRANSCRIPTION_PREFIX}{new_id('ing')}"
        await self._adapter.state_store.set_active_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=pending_id,
        )
        uploading_view = RequestStatusView(
            transcription_id=pending_id,
            stage=RequestStage.UPLOADING,
            progress_percentage=0,
            chunk_total=0,
            chunk_done=0,
            chunk_failed=0,
            partial_preview=None,
            updated_at_iso=datetime.now(tz=UTC).isoformat(),
        )
        await self._adapter.upsert_status_card(chat_id=chat_id, view=uploading_view, force=True)
        stream_message_id = await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="متن در حال آماده‌سازی است...",
            markup=None,
        )
        await self._adapter.state_store.set_stream_message_id(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=pending_id,
            message_id=stream_message_id,
        )
        await self._publisher.publish_media_ingest(
            chat_id=chat_id,
            file_id=file_id,
            filename=filename,
            file_size_bytes=file_size_bytes,
            trace_id=new_id("trc"),
        )


    async def ingest_voice(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
    ) -> str:
        delivery = self._adapter.delivery
        bot = getattr(delivery, "bot", None)
        audio_bytes = await self._download_file_bytes(
            bot=bot,
            file_id=file_id,
            file_size_bytes=file_size_bytes,
        )

        # Extract audio duration for cost estimation
        duration_sec = 0.0
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".audio") as tmp_file:
                tmp_file.write(audio_bytes)
                tmp_path = tmp_file.name

            try:
                duration_sec = probe_media_duration(
                    tmp_path,
                    ffprobe_binary=self._settings.asr_ffprobe_binary,
                )
            finally:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
        except Exception as exc:
            logger.warning(f"Failed to extract audio duration: {exc}")
            # Continue without duration - will use default estimation

        if not self._config.require_confirmation:
            return await self._start_transcription_from_bytes(
                chat_id=chat_id, filename=filename, audio_bytes=audio_bytes
            )

        # Calculate estimated cost and get user balance
        _ = UserModel  # Ensure the shared users table is registered in SQLAlchemy metadata.
        result = await self._check_balance_impl(
            delivery=self._adapter.delivery,
            chat_id=chat_id,
            cost_calculator=(
                lambda bs: bs.calculate_transcription_cost(duration_sec) if duration_sec > 0 else 10
            ),
            on_error="raise",
        )
        assert result is not None  # on_error="raise" guarantees non-None
        estimated_cost, current_balance, remaining_balance = result

        if remaining_balance < 0:
            insufficient_minutes = duration_sec / 60.0 if duration_sec > 0 else 1.0
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=(
                    f"😔 اعتبار کافی نداری!\n\n"
                    f"⏱ مدت فایل: حدود {insufficient_minutes:.1f} دقیقه\n"
                    f"💰 هزینه لازم: {estimated_cost:,} واحد (موجودی فعلی: {current_balance:,})\n\n"
                    "برای شارژ، /plans یا دکمه‌ی «💳 کیف پول» رو بزن."
                ),
                markup=None,
            )
            raise IngestUserNotifiedError("Insufficient credits for transcription")

        estimated_minutes = duration_sec / 60.0 if duration_sec > 0 else 1.0

        # Cost confirmation (PRODUCT DECISION): always show the estimate and
        # require an explicit opt-in before spending credits — the user stays
        # in control of every charge.
        confirmation_text = (
            f"📊 برآورد هزینه رونویسی\n\n"
            f"⏱ مدت زمان: حدود {estimated_minutes:.1f} دقیقه\n"
            f"💰 هزینه تخمینی: {estimated_cost:,} واحد اعتبار\n"
            f"💳 موجودی فعلی: {current_balance:,} واحد\n"
            f"📉 موجودی پس از پردازش: {max(0, remaining_balance):,} واحد\n\n"
            "رونویسی شروع شود؟"
        )

        confirmation_id = new_id("cnf")
        await self._adapter.state_store.set_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
            data={
                "file_id": file_id,
                "filename": filename,
                "audio_bytes_size": len(audio_bytes),
                "duration_sec": duration_sec,
                "estimated_cost": estimated_cost,
            },
        )
        await self._adapter.state_store.set_pending_audio_bytes(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
            audio_bytes=audio_bytes,
        )

        markup = DeliveryMarkup(
            rows=[
                [
                    DeliveryMarkupButton(
                        label="✅ ادامه", action=f"confirm_proceed:{confirmation_id}"
                    ),
                    DeliveryMarkupButton(
                        label="❌ لغو", action=f"confirm_cancel:{confirmation_id}"
                    ),
                ],
            ]
        )
        await self._adapter.delivery.send_message(
            chat_id=chat_id, text=confirmation_text, markup=markup
        )

        timeout_sec = self._config.confirmation_timeout_sec
        await self._adapter.state_store.set_confirmation_timeout(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
            timeout_sec=timeout_sec,
        )

        return f"pending:{confirmation_id}"


    async def _start_transcription_from_bytes(
        self, *, chat_id: str, filename: str, audio_bytes: bytes
    ) -> str:
        """Upload ``audio_bytes`` and create the transcription job.

        Shared by the direct voice flow and the legacy cost-confirmation path.
        """
        pending_id = await self._adapter.state_store.get_active_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
        )

        # The upload chain runs through the shared BaseAdapterIngestService,
        # which issues the initiate/sign/progress/complete/create calls without
        # an explicit chat_id. Bind the platform identity for the whole flow so each
        # of those Task-24-protected endpoints receives the owner's JWT.
        with self._adapter.backend_api.auth_scope(chat_id):
            transcription_id = await self._ingest_service.create_transcription_from_audio_bytes(
                chat_id=chat_id,
                filename=filename,
                audio_bytes=audio_bytes,
            )
        assert transcription_id is not None

        if _is_pending_transcription_id(pending_id):
            assert pending_id is not None
            await self._migrate_pending_delivery_state(
                chat_id=chat_id,
                pending_transcription_id=pending_id,
                transcription_id=transcription_id,
            )

        await self._publish_current_status(
            chat_id=chat_id,
            transcription_id=transcription_id,
            force=True,
        )

        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="✅ پردازش شروع شد...",
            markup=None,
        )

        return transcription_id


    async def handle_confirmation_proceed(
        self,
        *,
        chat_id: str,
        confirmation_id: str,
    ) -> str | None:
        """Handle a legacy ✅ ادامه tap on an old cost-confirmation message.

        New voices start automatically (see :meth:`ingest_voice`); this path
        only serves buttons still on screen. An expired/unknown confirmation
        now gets explicit feedback instead of a silent no-op.
        """
        confirmation_data = await self._adapter.state_store.get_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        if not confirmation_data:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="⌛ این درخواست منقضی شده. فایل صوتی رو دوباره بفرست.",
                markup=None,
            )
            return None

        audio_bytes = await self._adapter.state_store.get_pending_audio_bytes(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        if not audio_bytes:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="❌ خطا در بازیابی فایل صوتی. لطفاً دوباره ارسال کنید.",
                markup=None,
            )
            raise RuntimeError("Audio bytes not found")

        await self._adapter.state_store.delete_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        await self._adapter.state_store.delete_pending_audio_bytes(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )

        filename = str(confirmation_data.get("filename") or "audio.ogg")
        return await self._start_transcription_from_bytes(
            chat_id=chat_id, filename=filename, audio_bytes=audio_bytes
        )


    async def handle_confirmation_cancel(
        self,
        *,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        """Handle user canceling transcription after cost confirmation."""
        # Clean up confirmation state
        await self._adapter.state_store.delete_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        await self._adapter.state_store.delete_pending_audio_bytes(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )

        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="❌ درخواست لغو شد.\n\nبرای شروع مجدد، یک فایل صوتی ارسال کنید.",
            markup=None,
        )


    async def _migrate_pending_delivery_state(
        self,
        *,
        chat_id: str,
        pending_transcription_id: str,
        transcription_id: str,
    ) -> None:
        state_store = self._adapter.state_store
        platform = self._platform

        async def _migrate(getter: str, setter: str, param: str, **extra) -> None:
            value = await getattr(state_store, getter)(
                platform=platform,
                chat_id=chat_id,
                transcription_id=pending_transcription_id,
                **extra,
            )
            if value is not None:
                await getattr(state_store, setter)(
                    platform=platform,
                    chat_id=chat_id,
                    transcription_id=transcription_id,
                    **{param: value, **extra},
                )

        await _migrate("get_status_message_id", "set_status_message_id", "message_id")
        await _migrate("get_last_render_hash", "set_last_render_hash", "render_hash")
        await _migrate("get_last_edit_ts", "set_last_edit_ts", "timestamp_sec")
        await _migrate("get_stream_message_id", "set_stream_message_id", "message_id")
        await _migrate("get_last_stream_revision", "set_last_stream_revision", "revision")
        await _migrate("get_last_stream_hash", "set_last_stream_hash", "stream_hash")

        segment_count = int(
            await state_store.get_stream_segment_count(
                platform=platform,
                chat_id=chat_id,
                transcription_id=pending_transcription_id,
            )
            or 0
        )
        if segment_count <= 0:
            return

        await state_store.set_stream_segment_count(
            platform=platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
            count=segment_count,
        )
        for segment_index in range(segment_count):
            await _migrate(
                "get_stream_segment_message_id",
                "set_stream_segment_message_id",
                "message_id",
                segment_index=segment_index,
            )
            await _migrate(
                "get_stream_segment_chars",
                "set_stream_segment_chars",
                "char_count",
                segment_index=segment_index,
            )
            await _migrate(
                "get_stream_segment_text",
                "set_stream_segment_text",
                "text",
                segment_index=segment_index,
            )


    async def _publish_current_status(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        force: bool,
    ) -> None:
        view = await self._adapter.backend_api.get_transcription_status(
            transcription_id=transcription_id,
            chat_id=chat_id,
        )
        await self._adapter.upsert_status_card(chat_id=chat_id, view=view, force=force)


    async def _download_file_bytes(
        self,
        *,
        bot: Bot | None,
        file_id: str,
        file_size_bytes: int,
    ) -> bytes:
        if bot is None:
            raise RuntimeError(
                f"{self._platform} delivery implementation does not expose bot transport"
            )
        attempts = max(1, self._config.media_download_retries)
        delay_sec = 0.6
        timeout_sec = self._download_timeout_sec(file_size_bytes=file_size_bytes)
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            buffer = io.BytesIO()
            try:
                try:
                    await bot.download(
                        file_id,
                        destination=buffer,
                        timeout=int(timeout_sec),
                    )
                except TelegramBadRequest:
                    file = await bot.get_file(file_id)
                    if not file.file_path:
                        raise RuntimeError(
                            f"{self._platform} get_file returned empty file_path"
                        ) from None
                    await bot.download(
                        file.file_path,
                        destination=buffer,
                        timeout=int(timeout_sec),
                    )
                return buffer.getvalue()
            except (TelegramNetworkError, OSError, TimeoutError) as exc:
                last_exc = exc
                logger.warning(
                    f"{self._platform} media download retry",
                    extra={
                        "trace_id": "n/a",
                        "chat_id": "n/a",
                        "transcription_id": "n/a",
                        "message_id": "n/a",
                        "file_id": file_id,
                        "file_size_bytes": file_size_bytes,
                        "attempt": attempt,
                        "attempts": attempts,
                        "timeout_sec": timeout_sec,
                        "error_type": type(exc).__name__,
                    },
                )
                if attempt < attempts:
                    await asyncio.sleep(delay_sec)
                    delay_sec = min(2.0, delay_sec * 2)
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"failed to download file from {self._platform}")


    def _download_timeout_sec(self, *, file_size_bytes: int) -> float:
        configured_timeout = float(self._config.media_download_timeout_sec)
        baseline = max(30.0, configured_timeout)
        if file_size_bytes <= 0:
            return baseline
        # Keep headroom for slower links without waiting forever.
        size_mb = file_size_bytes / (1024 * 1024)
        adaptive = 45.0 + (size_mb * 8.0)
        return min(600.0, max(baseline, adaptive))
