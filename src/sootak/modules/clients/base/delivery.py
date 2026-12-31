import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
from typing import Any, ClassVar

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
class PlatformRetryPolicy:
    max_attempts: int
    base_delay_sec: float
    max_delay_sec: float


class PlatformDeliveryConfigurationError(RuntimeError):
    pass


@dataclass(slots=True, frozen=True)
class PlatformDeliveryConfig:
    """Per-platform wiring for :class:`PlatformDelivery`."""

    platform: str
    bot_token: str
    api_base_url: str
    api_file_base_url: str | None = None
    url_buttons: bool = False
    retry_max_attempts: int = 3
    retry_base_delay_sec: float = 0.75
    retry_max_delay_sec: float = 5.0


class PlatformDelivery(AdapterDeliveryPort):
    def __init__(
        self,
        *,
        config: PlatformDeliveryConfig,
        bot: Bot | None = None,
        retry_policy: PlatformRetryPolicy | None = None,
    ) -> None:
        self._config = config
        self._platform = config.platform
        self._url_buttons = config.url_buttons
        self._retry_policy = retry_policy or PlatformRetryPolicy(
            max_attempts=max(1, config.retry_max_attempts),
            base_delay_sec=max(0.1, config.retry_base_delay_sec),
            max_delay_sec=max(0.1, config.retry_max_delay_sec),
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
        config = self._config
        if not config.bot_token.strip():
            raise PlatformDeliveryConfigurationError(
                f"{config.platform}_bot_token is required for {config.platform} delivery"
            )
        file_base = config.api_file_base_url or config.api_base_url
        base_url = config.api_base_url.rstrip("/")
        file_url = file_base.rstrip("/")
        if file_url == base_url:
            server = TelegramAPIServer.from_base(base_url)
        else:
            server = TelegramAPIServer(
                base=f"{base_url}/bot{{token}}/{{method}}",
                file=f"{file_url}/file/bot{{token}}/{{path}}",
            )
        return Bot(token=config.bot_token, session=AiohttpSession(api=server))

    _PLATFORM: ClassVar[str] = ""

    @classmethod
    def _normalize_chat_id(cls, chat_id: str) -> str:
        """Strip the platform prefix from a chat id.

        Billing keys users as ``{platform}:{chat_id}`` and the notification worker
        currently uses that ``user_id`` verbatim as the delivery target (a
        documented temporary assumption to be replaced by an IdentityPort). The
        bot API expects the bare numeric chat id, so we normalize here at
        the transport boundary; this is a no-op for the bare ids used by the
        interactive command handlers.
        """
        if not isinstance(chat_id, str):
            return chat_id
        if cls._PLATFORM and chat_id.startswith(f"{cls._PLATFORM}:"):
            return chat_id[len(cls._PLATFORM) + 1 :]
        head, sep, tail = chat_id.partition(":")
        if sep and head.isalpha() and tail.isdigit():
            return tail
        return chat_id

    def _to_inline_markup(self, markup: DeliveryMarkup | None) -> InlineKeyboardMarkup | None:
        if markup is None:
            return None

        rows = []
        for row in markup.rows:
            rendered_row = []
            for button in row:
                # Platforms with native URL-button support render http(s)
                # actions as deep links straight to the MiniApp.
                if self._url_buttons and button.action.startswith(("http://", "https://")):
                    rendered_row.append(InlineKeyboardButton(text=button.label, url=button.action))
                else:
                    rendered_row.append(
                        InlineKeyboardButton(text=button.label, callback_data=button.action)
                    )
            rows.append(rendered_row)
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
                    tags={"platform": self._platform, "operation": operation, "result": "ok"},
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
                        tags={
                            "platform": self._platform,
                            "operation": operation,
                            "result": "permanent_error",
                        },
                    )
                    logger.info(
                        f"{self._platform} delivery permanently rejected",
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
                            "alert_type": f"{self._platform}_delivery_permanent_rejection",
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
                        tags={
                            "platform": self._platform,
                            "operation": operation,
                            "result": "permanent_error",
                        },
                    )
                    logger.info(
                        f"{self._platform} delivery permanently rejected",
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
                            "alert_type": f"{self._platform}_delivery_permanent_rejection",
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
                tags={"platform": self._platform, "operation": operation, "result": "error"},
            )
            logger.warning(
                f"{self._platform} delivery failed",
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
            raise RuntimeError(f"{self._platform} send_message did not return message_id")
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
            keyboard=[[KeyboardButton(text=label) for label in row] for row in keyboard_labels],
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
            raise RuntimeError(f"{self._platform} send_message did not return message_id")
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
