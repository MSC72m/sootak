from types import SimpleNamespace
from typing import cast

from aiogram import Bot
import pytest

from sootak.modules.clients.bale.delivery import BaleDelivery, BaleRetryPolicy
from sootak.modules.clients.base.contracts import AdapterDeliveryPermanentError


class _FakeBot:
    def __init__(self, *, send_failures: int = 0, edit_failures: int = 0) -> None:
        self.send_failures = send_failures
        self.edit_failures = edit_failures
        self.send_calls = 0
        self.edit_calls = 0

    async def send_message(self, *, chat_id: str, text: str, reply_markup: object | None = None) -> object:
        del chat_id, text, reply_markup
        self.send_calls += 1
        if self.send_calls <= self.send_failures:
            raise TimeoutError("send timeout")
        return SimpleNamespace(message_id=777)

    async def edit_message_text(
        self,
        *,
        chat_id: str,
        message_id: int,
        text: str,
        reply_markup: object | None = None,
    ) -> object:
        del chat_id, message_id, text, reply_markup
        self.edit_calls += 1
        if self.edit_calls <= self.edit_failures:
            raise OSError("network reset")
        return True


@pytest.mark.asyncio
async def test_bale_delivery_send_retries_then_succeeds() -> None:
    bot = _FakeBot(send_failures=1)
    delivery = BaleDelivery(
        bot=cast(Bot, bot),
        retry_policy=BaleRetryPolicy(max_attempts=3, base_delay_sec=0.001, max_delay_sec=0.005),
    )

    message_id = await delivery.send_message(chat_id="100", text="hello")

    assert message_id == "777"
    assert bot.send_calls == 2


@pytest.mark.asyncio
async def test_bale_delivery_edit_retries_then_succeeds() -> None:
    bot = _FakeBot(edit_failures=2)
    delivery = BaleDelivery(
        bot=cast(Bot, bot),
        retry_policy=BaleRetryPolicy(max_attempts=4, base_delay_sec=0.001, max_delay_sec=0.005),
    )

    await delivery.edit_message(chat_id="100", message_id="7", text="updated")

    assert bot.edit_calls == 3


@pytest.mark.asyncio
async def test_bale_delivery_handles_message_not_modified() -> None:
    class _NotModifiedBot(_FakeBot):
        async def edit_message_text(
            self,
            *,
            chat_id: str,
            message_id: int,
            text: str,
            reply_markup: object | None = None,
        ) -> object:
            del chat_id, message_id, text, reply_markup
            self.edit_calls += 1
            raise RuntimeError("Message is not modified")

    bot = _NotModifiedBot()
    delivery = BaleDelivery(bot=cast(Bot, bot))

    await delivery.edit_message(
        chat_id="100",
        message_id="9",
        text="same",
    )

    assert bot.edit_calls == 1


@pytest.mark.asyncio
async def test_bale_delivery_send_raises_permanent_error() -> None:
    TelegramForbiddenError = type("TelegramForbiddenError", (Exception,), {})

    class _PermanentBot(_FakeBot):
        async def send_message(self, *, chat_id: str, text: str, reply_markup: object | None = None) -> object:
            del chat_id, text, reply_markup
            raise TelegramForbiddenError("bot was blocked")

    delivery = BaleDelivery(bot=cast(Bot, _PermanentBot()))

    with pytest.raises(AdapterDeliveryPermanentError):
        await delivery.send_message(chat_id="100", text="hello")


@pytest.mark.asyncio
async def test_bale_delivery_edit_raises_permanent_error() -> None:
    TelegramBadRequest = type("TelegramBadRequest", (RuntimeError,), {})

    class _PermanentEditBot(_FakeBot):
        async def edit_message_text(
            self,
            *,
            chat_id: str,
            message_id: int,
            text: str,
            reply_markup: object | None = None,
        ) -> object:
            del chat_id, message_id, text, reply_markup
            raise TelegramBadRequest("message to edit not found")

    delivery = BaleDelivery(bot=cast(Bot, _PermanentEditBot()))

    with pytest.raises(AdapterDeliveryPermanentError):
        await delivery.edit_message(chat_id="100", message_id="7", text="updated")
