"""Shared platform command/worker services for Telegram-clone adapters.

Extracted from the Bale implementation: one parameterized implementation
serves Bale and Telegram. Platform differences live in
:class:`PlatformCommandConfig` (MiniApp URL, confirmation flow, AI/purchase
in bot, download limits) and in thin per-platform subclasses.
"""

from __future__ import annotations

from datetime import UTC, datetime
import logging
from typing import TYPE_CHECKING, Any


if TYPE_CHECKING:
    from sootak.modules.clients.base.adapter import BasePlatformAdapterService
    from sootak.modules.clients.base.command_helpers import PlatformCommandConfig
    from sootak.modules.clients.base.publisher import PlatformQueuePublisher

from sootak.common.config import get_settings
from sootak.modules.clients.base.account_service import AccountCommandMixin
from sootak.modules.clients.base.ai_tools_service import AiToolsCommandMixin
from sootak.modules.clients.base.command_helpers import (
    SUPPORT_CONTACT,
    _check_balance,
    _is_pending_transcription_id,
    send_chunked_text,
)
from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
    RequestStage,
    RequestStatusView,
)
from sootak.modules.clients.base.delivery import PlatformDelivery
from sootak.modules.clients.base.formatter import (
    _WELCOME_TEXT,
    PlatformNavFormatter,
    reply_keyboard,
)
from sootak.modules.clients.base.history_service import HistoryCommandMixin
from sootak.modules.clients.base.ingest import BaseAdapterIngestService
from sootak.modules.clients.base.media_ingest_service import MediaIngestCommandMixin
from sootak.modules.clients.base.nav_service import NavCommandMixin, PlatformNavService
from sootak.modules.clients.base.status_service import StatusResultCommandMixin


logger = logging.getLogger(__name__)









class PlatformCommandService(
    HistoryCommandMixin,
    AccountCommandMixin,
    AiToolsCommandMixin,
    StatusResultCommandMixin,
    MediaIngestCommandMixin,
    NavCommandMixin,
):
    def __init__(
        self,
        *,
        adapter: BasePlatformAdapterService,
        config: PlatformCommandConfig,
        publisher: PlatformQueuePublisher,
    ) -> None:
        self._adapter = adapter
        self._config = config
        self._platform = config.platform
        self._publisher = publisher
        self._settings = get_settings()
        self._nav_formatter = PlatformNavFormatter(
            ai_in_bot=config.ai_in_bot, in_bot_purchase=config.in_bot_purchase
        )
        self._nav_service = PlatformNavService(
            platform=self._platform,
            delivery=self._adapter.delivery,
            state_store=self._adapter.state_store,
            formatter=self._nav_formatter,
        )
        self._ingest_service = BaseAdapterIngestService(
            platform=self._platform,
            backend_api=self._adapter.backend_api,
            state_store=self._adapter.state_store,
            publish_orchestrate=self._publisher.publish_orchestrate,
        )

    def _platform_user_id(self, chat_id: str) -> str:
        return f"{self._platform}:{chat_id}"

    async def _check_balance_impl(self, **kwargs: Any) -> Any:
        return await _check_balance(platform=self._platform, **kwargs)

    async def _claim_update(self, *, update_key: str | None) -> bool:
        if not update_key:
            return True
        return bool(
            await self._adapter.state_store.mark_processed_update(
                platform=self._platform,
                update_key=update_key,
            )
        )

    async def _send_full_result_text(self, *, chat_id: str, result_text: str) -> None:
        await send_chunked_text(self._adapter.delivery, chat_id=chat_id, result_text=result_text)

                # Don't fail the start command if welcome credits fail

    async def start(self, *, chat_id: str) -> None:
        # Grant welcome credits on first interaction
        await self._grant_welcome_credits_if_needed(chat_id=chat_id)

        delivery = self._adapter.delivery
        if isinstance(delivery, PlatformDelivery):
            await delivery.send_message_with_reply_keyboard(
                chat_id=chat_id,
                text=_WELCOME_TEXT,
                keyboard_labels=reply_keyboard(),
                markup=None,
            )
        else:
            await delivery.send_message(
                chat_id=chat_id,
                text=_WELCOME_TEXT,
                markup=None,
            )

    async def help(self, *, chat_id: str) -> None:
        miniapp_line = ""
        if self._config.miniapp_url:
            miniapp_line = "/app - باز کردن اپلیکیشن\n"
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "🤖 راهنمای سوتک\n\n"
                "🎙 کافیه یه ویس یا فایل صوتی بفرستی تا متنش رو تحویل بگیری.\n\n"
                "با دکمه‌های پایین صفحه هم می‌تونی از همه امکانات استفاده کنی:\n\n"
                "🎙 شروع رونویسی — یه فایل صوتی بفرست تا برات متن کنم\n"
                "📂 آرشیو من — رونویسی‌های قبلی و وضعیتشون رو ببین\n"
                "🧠 هوش مصنوعی — خلاصه، ترجمه و استخراج وظایف\n"
                "💳 کیف پول — موجودی، شارژ و خرید پلن\n"
                "❓ راهنما — همین راهنما\n\n"
                "💡 دستورهای میان‌بر:\n"
                "/balance - موجودی اعتبار\n"
                "/plans - خرید پلن و شارژ\n"
                "/history - آرشیو رونویسی‌ها\n"
                "/status - وضعیت آخرین درخواست\n"
                "/cancel - لغو درخواست در حال پردازش\n"
                f"{miniapp_line}"
                "\n📞 سوالی داشتی؟ به پشتیبانی پیام بده:"
                f" {SUPPORT_CONTACT}"
            ),
            markup=None,
        )
















    async def new(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="🎙 باشه! یه ویس یا فایل صوتی بفرست تا رونویسیش کنم.",
            markup=None,
        )

    async def on_unrecognized_text(self, *, chat_id: str, text: str) -> None:
        """Fallback for plain text / unknown commands — never stay silent."""
        stripped = (text or "").strip()
        if stripped.startswith("/"):
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=(
                    f"🤔 دستور «{stripped.split()[0]}» رو نمی‌شناسم.\n"
                    "برای دیدن همه‌ی امکانات /help رو بزن."
                ),
                markup=None,
            )
            return
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "🤔 متوجه نشدم!\n"
                "من روی فایل‌های صوتی کار می‌کنم 🎙 — یه ویس بفرست تا متنش رو برات بنویسم.\n"
                "برای دیدن امکانات هم /help یا دکمه‌های پایین صفحه در خدمته."
            ),
            markup=None,
        )

















    async def send_error_message(self, *, chat_id: str, text: str) -> None:
        await self._adapter.delivery.send_message(chat_id=chat_id, text=text, markup=None)




    async def cancel(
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
                            action=f"cancel:{item['transcription_id']}",
                        )
                    ]
                    for item in running
                ]
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="برای لغو، درخواست موردنظر را انتخاب کنید:",
                    markup=DeliveryMarkup(rows=rows),
                )
                return
            if len(running) == 1:
                transcription_id = running[0]["transcription_id"]
            else:
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="درخواست فعالی برای لغو وجود ندارد.",
                    markup=None,
                )
                return
        assert transcription_id is not None
        if _is_pending_transcription_id(transcription_id):
            canceled_view = RequestStatusView(
                transcription_id=transcription_id,
                stage=RequestStage.CANCELED,
                progress_percentage=100,
                chunk_total=0,
                chunk_done=0,
                chunk_failed=0,
                partial_preview=None,
                updated_at_iso=datetime.now(tz=UTC).isoformat(),
            )
            await self._adapter.upsert_status_card(
                chat_id=chat_id,
                view=canceled_view,
                force=True,
            )
            await self._adapter.state_store.set_recent_last_transcription_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
            )
            await self._adapter.state_store.clear_active_transcription_id(
                platform=self._platform, chat_id=chat_id
            )
            return
        await self._adapter.backend_api.cancel_transcription(
            transcription_id=transcription_id,
            chat_id=chat_id,
        )
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="درخواست لغو شد، در حال اعمال...",
            markup=None,
        )
        await self._publish_current_status(
            chat_id=chat_id, transcription_id=transcription_id, force=True
        )









