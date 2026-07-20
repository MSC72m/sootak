import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
from typing import Any

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import (
    AdapterDeliveryPermanentError,
    AdapterDeliveryPort,
    DeliveryMarkup,
)
from sootak.platform.metrics.store import get_metrics_store


logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()
_PERMANENT_TELEGRAM_ERROR_NAMES = {
    "TelegramBadRequest",
    "TelegramForbiddenError",
    "TelegramNotFound",
}


@dataclass(slots=True, frozen=True)
class BaleRetryPolicy:
    max_attempts: int
    base_delay_sec: float
    max_delay_sec: float


class BaleDeliveryConfigurationError(RuntimeError):
    pass


class BaleDelivery(AdapterDeliveryPort):
    def __init__(
        self,
        *,
        bot: Bot | None = None,
        retry_policy: BaleRetryPolicy | None = None,
    ) -> None:
        settings = get_settings()
        self._retry_policy = retry_policy or BaleRetryPolicy(
            max_attempts=max(1, settings.bale_delivery_retry_max),
            base_delay_sec=max(0.1, settings.bale_delivery_retry_base_delay_sec),
            max_delay_sec=max(0.1, settings.bale_delivery_retry_max_delay_sec),
        )
        self._owns_bot = bot is None
        self._bot = bot or self._build_bot()

    @property
    def bot(self) -> Bot:
        return self._bot

    async def close(self) -> None:
        if self._owns_bot:
            await self._bot.session.close()

    def _build_bot(self) -> Bot:
        settings = get_settings()
        if not settings.bale_bot_token.strip():
            raise BaleDeliveryConfigurationError("bale_bot_token is required for Bale delivery")

        file_base = settings.bale_api_file_base_url or settings.bale_api_base_url
        base_url = settings.bale_api_base_url.rstrip("/")
        file_url = file_base.rstrip("/")
        if file_url == base_url:
            server = TelegramAPIServer.from_base(base_url)
        else:
            server = TelegramAPIServer(
                base=f"{base_url}/bot{{token}}/{{method}}",
                file=f"{file_url}/file/bot{{token}}/{{path}}",
            )
        return Bot(token=settings.bale_bot_token, session=AiohttpSession(api=server))

    @staticmethod
    def _normalize_chat_id(chat_id: str) -> str:
        """Strip a ``bale:`` platform prefix from a chat id.

        Billing keys users as ``bale:{chat_id}`` and the notification worker
        currently uses that ``user_id`` verbatim as the delivery target (a
        documented temporary assumption to be replaced by an IdentityPort). The
        Bale bot API expects the bare numeric chat id, so we normalize here at
        the transport boundary; this is a no-op for the bare ids used by the
        interactive command handlers.
        """
        if isinstance(chat_id, str) and chat_id.startswith("bale:"):
            return chat_id[len("bale:") :]
        return chat_id

    @staticmethod
    def _to_inline_markup(markup: DeliveryMarkup | None) -> InlineKeyboardMarkup | None:
        if markup is None:
            return None

        rows = [
            [InlineKeyboardButton(text=button.label, callback_data=button.action) for button in row]
            for row in markup.rows
        ]
        return InlineKeyboardMarkup(inline_keyboard=rows)

    @staticmethod
    def _is_permanent_error(exc: Exception) -> bool:
        return exc.__class__.__name__ in _PERMANENT_TELEGRAM_ERROR_NAMES

    async def _run_with_retry(
        self,
        *,
        operation: str,
        call: Callable[[], Awaitable[Any]],
        chat_id: str,
        message_id: str | None = None,
    ) -> Any:
        delay_sec = self._retry_policy.base_delay_sec
        last_error: Exception | None = None
        for attempt in range(1, self._retry_policy.max_attempts + 1):
            try:
                result = await call()
                await metrics_store.record(
                    metric_name="adapter_delivery_error_rate",
                    value=0.0,
                    tags={"platform": "bale", "operation": operation, "result": "ok"},
                )
                return result
            except TimeoutError as exc:
                last_error = exc
            except OSError as exc:
                last_error = exc
            except TelegramNetworkError as exc:
                last_error = exc
            except RuntimeError as exc:
                if operation == "edit_message" and "not modified" in str(exc).lower():
                    return None
                if self._is_permanent_error(exc):
                    await metrics_store.record(
                        metric_name="adapter_delivery_error_rate",
                        value=1.0,
                        tags={"platform": "bale", "operation": operation, "result": "permanent_error"},
                    )
                    logger.info(
                        "bale delivery permanently rejected",
                        extra={
                            "trace_id": "n/a",
                            "chat_id": chat_id,
                            "transcription_id": "n/a",
                            "message_id": message_id or "n/a",
                            "operation": operation,
                            "error_type": exc.__class__.__name__,
                        },
                    )
                    await metrics_store.record(
                        metric_name="operational_alert_total",
                        value=1.0,
                        tags={
                            "alert_type": "bale_delivery_permanent_rejection",
                            "chat_id": chat_id,
                            "operation": operation,
                        },
                    )
                    raise AdapterDeliveryPermanentError(str(exc)) from exc
                last_error = exc
            except Exception as exc:
                if self._is_permanent_error(exc):
                    await metrics_store.record(
                        metric_name="adapter_delivery_error_rate",
                        value=1.0,
                        tags={"platform": "bale", "operation": operation, "result": "permanent_error"},
                    )
                    logger.info(
                        "bale delivery permanently rejected",
                        extra={
                            "trace_id": "n/a",
                            "chat_id": chat_id,
                            "transcription_id": "n/a",
                            "message_id": message_id or "n/a",
                            "operation": operation,
                            "error_type": exc.__class__.__name__,
                        },
                    )
                    await metrics_store.record(
                        metric_name="operational_alert_total",
                        value=1.0,
                        tags={
                            "alert_type": "bale_delivery_permanent_rejection",
                            "chat_id": chat_id,
                            "operation": operation,
                        },
                    )
                    raise AdapterDeliveryPermanentError(str(exc)) from exc
                last_error = exc

            if attempt < self._retry_policy.max_attempts:
                await asyncio.sleep(delay_sec)
                delay_sec = min(self._retry_policy.max_delay_sec, delay_sec * 2)

        if last_error is not None:
            await metrics_store.record(
                metric_name="adapter_delivery_error_rate",
                value=1.0,
                tags={"platform": "bale", "operation": operation, "result": "error"},
            )
            logger.warning(
                "bale delivery failed",
                extra={
                    "trace_id": "n/a",
                    "chat_id": chat_id,
                    "transcription_id": "n/a",
                    "message_id": message_id or "n/a",
                    "operation": operation,
                },
            )
            raise last_error
        raise RuntimeError(f"{operation} failed without error context")

    async def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        markup: DeliveryMarkup | None = None,
    ) -> str:
        chat_id = self._normalize_chat_id(chat_id)
        inline_markup = self._to_inline_markup(markup)

        async def _call() -> Any:
            return await self._bot.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=inline_markup,
            )

        message = await self._run_with_retry(operation="send_message", call=_call, chat_id=chat_id)
        message_id = getattr(message, "message_id", None)
        if message_id is None:
            raise RuntimeError("bale send_message did not return message_id")
        return str(message_id)

    async def send_message_with_reply_keyboard(
        self,
        *,
        chat_id: str,
        text: str,
        keyboard_labels: list[list[str]],
        markup: DeliveryMarkup | None = None,
        resize_keyboard: bool = True,
        one_time_keyboard: bool = False,
    ) -> str:
        chat_id = self._normalize_chat_id(chat_id)
        reply_keyboard = ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text=label) for label in row]
                for row in keyboard_labels
            ],
            resize_keyboard=resize_keyboard,
            one_time_keyboard=one_time_keyboard,
        )
        inline_markup = self._to_inline_markup(markup)

        async def _call() -> Any:
            return await self._bot.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=inline_markup or reply_keyboard,
            )

        message = await self._run_with_retry(operation="send_message", call=_call, chat_id=chat_id)
        message_id = getattr(message, "message_id", None)
        if message_id is None:
            raise RuntimeError("bale send_message did not return message_id")
        return str(message_id)

    async def edit_message(
        self,
        *,
        chat_id: str,
        message_id: str,
        text: str,
        markup: DeliveryMarkup | None = None,
    ) -> None:
        chat_id = self._normalize_chat_id(chat_id)
        inline_markup = self._to_inline_markup(markup)

        async def _call() -> Any:
            return await self._bot.edit_message_text(
                chat_id=chat_id,
                message_id=int(message_id),
                text=text,
                reply_markup=inline_markup,
            )

        await self._run_with_retry(
            operation="edit_message",
            call=_call,
            chat_id=chat_id,
            message_id=message_id,
        )
