"""Shared platform command/worker services for Telegram-clone adapters.

Extracted from the Bale implementation: one parameterized implementation
serves Bale and Telegram. Platform differences live in
:class:`PlatformCommandConfig` (MiniApp URL, confirmation flow, AI/purchase
in bot, download limits) and in thin per-platform subclasses.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sootak.modules.clients.base.command_helpers import (
    _is_pending_transcription_id,
)
from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
)


logger = logging.getLogger(__name__)










if TYPE_CHECKING:
    from sootak.modules.clients.base.command_helpers import CommandServiceHost

    _HostBase = CommandServiceHost
else:
    _HostBase = object  # type: ignore[valid-type, assignment]


class StatusResultCommandMixin(_HostBase):
    """Extracted method cluster of PlatformCommandService (see command_service)."""

    async def status(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        if transcription_id is None:
            running = await self._running_task_summaries(chat_id=chat_id, limit=5)
            if len(running) > 1:
                rows = [
                    [
                        DeliveryMarkupButton(
                            label=f"{item['stage_label']} • {item['progress']}",
                            action=f"status:{item['transcription_id']}",
                        )
                    ]
                    for item in running
                ]
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="برای مشاهده وضعیت، درخواست موردنظر را انتخاب کنید:",
                    markup=DeliveryMarkup(rows=rows),
                )
                return
            if len(running) == 1:
                transcription_id = running[0]["transcription_id"]
            else:
                recent = await self._recent_task_summaries(chat_id=chat_id, limit=1)
                if recent:
                    item = recent[0]
                    await self._adapter.delivery.send_message(
                        chat_id=chat_id,
                        text=(
                            "درخواست فعالی پیدا نشد.\n"
                            f"آخرین وضعیت: {item['stage_label']} • {item['progress']}\n"
                            f"آخرین بخش متن: {item['snippet']}"
                        ),
                        markup=None,
                    )
                    return
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="درخواست فعالی پیدا نشد. یک فایل جدید ارسال کنید.",
                    markup=None,
                )
                return

        assert transcription_id is not None
        if _is_pending_transcription_id(transcription_id):
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="فایل دریافت شده و در صف بارگذاری است. چند ثانیه بعد دوباره /status را بزنید.",
                markup=None,
            )
            return
        await self._publish_current_status(
            chat_id=chat_id, transcription_id=transcription_id, force=True
        )


    async def show_result(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        if transcription_id is None:
            transcription_id = await self._resolve_active_transcription_id(chat_id=chat_id)
        if not transcription_id:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="درخواست فعالی پیدا نشد.",
                markup=None,
            )
            return
        text = await self._adapter.backend_api.get_transcription_result_text(
            transcription_id=transcription_id,
            chat_id=chat_id,
        )
        if not text:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="متن کامل هنوز آماده نیست.",
                markup=None,
            )
            return
        await self._send_full_result_text(chat_id=chat_id, result_text=text)


    async def _resolve_transcription_id(
        self,
        *,
        chat_id: str,
        transcription_id: str | None,
        update_key: str | None,
    ) -> str | None:
        if not await self._claim_update(update_key=update_key):
            return None
        if transcription_id is None:
            transcription_id = await self._resolve_active_transcription_id(chat_id=chat_id)
        if not transcription_id:
            await self._adapter.delivery.send_message(
                chat_id=chat_id, text="درخواستی پیدا نشد.", markup=None
            )
            return None
        return transcription_id
