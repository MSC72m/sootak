"""Shared navigation service for Telegram-clone adapters."""

import logging

from sootak.modules.clients.base.contracts import (
    AdapterDeliveryPermanentError,
    AdapterDeliveryPort,
    AdapterNavFormatterPort,
    AdapterStateStorePort,
    HistoryItemSummary,
    NavPageRender,
    NavPageType,
)
from sootak.modules.clients.base.formatter import PlatformNavFormatter


logger = logging.getLogger(__name__)


class PlatformNavService:
    """Manages the canonical editable navigation message for a transcription.

    The nav card replaces itself on each navigation action, keeping one
    editable message per chat instead of spamming new messages.
    """

    def __init__(
        self,
        *,
        platform: str,
        delivery: AdapterDeliveryPort,
        state_store: AdapterStateStorePort,
        formatter: AdapterNavFormatterPort | None = None,
    ) -> None:
        self._platform = platform
        self._delivery = delivery
        self._state_store = state_store
        self._formatter: AdapterNavFormatterPort = formatter or PlatformNavFormatter()

    async def show_page(
        self, *, chat_id: str, page: NavPageRender, transcription_id: str | None = None
    ) -> str:
        """Show or update the nav card with the given page content.

        Returns the message_id of the nav card.
        """
        existing_message_id = await self._state_store.get_nav_message_id(
            platform=self._platform,
            chat_id=chat_id,
        )

        if existing_message_id is not None:
            try:
                await self._delivery.edit_message(
                    chat_id=chat_id,
                    message_id=existing_message_id,
                    text=page.text,
                    markup=page.markup,
                )
                return existing_message_id
            except AdapterDeliveryPermanentError:
                existing_message_id = None
            except Exception:
                existing_message_id = None

        message_id = await self._delivery.send_message(
            chat_id=chat_id,
            text=page.text,
            markup=page.markup,
        )

        await self._state_store.set_nav_message_id(
            platform=self._platform,
            chat_id=chat_id,
            message_id=message_id,
        )
        if transcription_id:
            await self._state_store.set_nav_transcription_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
            )
        return message_id

    async def show_result_root(self, *, chat_id: str, transcription_id: str) -> str:
        page = self._formatter.render_result_root(transcription_id=transcription_id)
        return await self.show_page(chat_id=chat_id, page=page, transcription_id=transcription_id)

    async def show_text_page(self, *, chat_id: str, transcription_id: str) -> str:
        page = self._formatter.render_text_page(transcription_id=transcription_id)
        return await self.show_page(chat_id=chat_id, page=page, transcription_id=transcription_id)

    async def show_ai_page(self, *, chat_id: str, transcription_id: str) -> str:
        page = self._formatter.render_ai_page(transcription_id=transcription_id)
        return await self.show_page(chat_id=chat_id, page=page, transcription_id=transcription_id)

    async def show_export_page(self, *, chat_id: str, transcription_id: str) -> str:
        page = self._formatter.render_export_page(transcription_id=transcription_id)
        return await self.show_page(chat_id=chat_id, page=page, transcription_id=transcription_id)

    async def show_details_page(self, *, chat_id: str, transcription_id: str) -> str:
        page = self._formatter.render_details_page(transcription_id=transcription_id)
        return await self.show_page(chat_id=chat_id, page=page, transcription_id=transcription_id)

    async def show_history_root(self, *, chat_id: str, items: list[HistoryItemSummary]) -> str:
        page = self._formatter.render_history_root(items=items)
        return await self.show_page(chat_id=chat_id, page=page)

    async def show_history_item(
        self, *, chat_id: str, transcription_id: str, item: HistoryItemSummary
    ) -> str:
        page = self._formatter.render_history_item(transcription_id=transcription_id, item=item)
        return await self.show_page(chat_id=chat_id, page=page, transcription_id=transcription_id)

    async def show_home_page(self, *, chat_id: str) -> str:
        page = self._formatter.render_home_page()
        return await self.show_page(chat_id=chat_id, page=page)

    async def show_billing_page(self, *, chat_id: str) -> str:
        page = self._formatter.render_billing_page()
        return await self.show_page(chat_id=chat_id, page=page)

    async def clear_nav(self, *, chat_id: str) -> None:
        await self._state_store.clear_nav_state(platform=self._platform, chat_id=chat_id)
