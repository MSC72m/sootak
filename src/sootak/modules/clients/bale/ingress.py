"""Bale ingress — shared dispatcher bound to Bale (wallet payments included)."""

from __future__ import annotations

import argparse
import asyncio
import logging
from typing import TYPE_CHECKING, cast

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BotCommand, CallbackQuery, Message, PreCheckoutQuery

from sootak.common.config import get_settings
from sootak.modules.clients.bale.delivery import BaleDelivery
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.bale.worker_services import BaleCommandService
from sootak.modules.clients.base.ingress import (
    AiErrorKind,
    _ai_error_message,
    _ai_error_toast,
    _classify_ai_error,
    _handle_ai_callback_error,
    _oversized_media_message,
    _process_media,
    _resolve_filename,
    _safe_callback_answer,
    build_bot,
    build_dispatcher,
    run_polling,
)
from sootak.platform.queue.broker import broker


if TYPE_CHECKING:
    from sootak.modules.clients.base.command_service import PlatformCommandService


__all__ = [
    "_BOT_COMMANDS",
    "_build_bot",
    "_dispatcher",
    "_oversized_media_message",
    "_register_bot_commands",
    "_resolve_filename",
    "main",
    "run_ingress",
]

logger = logging.getLogger(__name__)


def _build_bot() -> Bot:
    settings = get_settings()
    if not settings.bale_bot_token.strip():
        raise RuntimeError("BALE_BOT_TOKEN is required")
    return build_bot(
        token=settings.bale_bot_token,
        api_base_url=settings.bale_api_base_url,
        api_file_base_url=settings.bale_api_file_base_url,
    )


def _register_bale_payment_handlers(dp: Dispatcher, command_service: PlatformCommandService) -> None:
    command_service = cast(BaleCommandService, command_service)
    @dp.callback_query(F.data.startswith("purchase_plan:"))
    async def on_purchase_plan(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال آماده‌سازی پرداخت")
        chat_id = str(callback.message.chat.id)
        plan_id = callback.data.split(":", 1)[1]
        try:
            await command_service.choose_payment_method(chat_id=chat_id, plan_id=plan_id)
        except Exception:
            logger.exception(f"Error preparing purchase for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در آماده‌سازی پرداخت")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در آماده‌سازی پرداخت. لطفاً دوباره تلاش کنید.",
            )

    @dp.callback_query(F.data.startswith("pay_zp:"))
    async def on_pay_zarinpal(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال ایجاد لینک پرداخت")
        chat_id = str(callback.message.chat.id)
        plan_id = callback.data.split(":", 1)[1]
        try:
            await command_service.purchase_plan_zarinpal(chat_id=chat_id, plan_id=plan_id)
        except Exception:
            logger.exception(f"Error initiating Zarinpal purchase for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در ایجاد لینک پرداخت")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در ایجاد لینک پرداخت. لطفاً دوباره تلاش کنید.",
            )

    @dp.callback_query(F.data.startswith("pay_bw:"))
    async def on_pay_bale_wallet(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال ارسال فاکتور")
        chat_id = str(callback.message.chat.id)
        plan_id = callback.data.split(":", 1)[1]
        try:
            await command_service.purchase_plan_bale_wallet(chat_id=chat_id, plan_id=plan_id)
        except Exception:
            logger.exception(f"Error initiating Bale wallet purchase for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در ارسال فاکتور")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در ارسال فاکتور پرداخت. لطفاً دوباره تلاش کنید.",
            )

    @dp.callback_query(F.data == "show_topups")
    async def on_show_topups(callback: CallbackQuery) -> None:
        if callback.message is not None:
            await _safe_callback_answer(callback, "در حال نمایش بسته‌ها")
            await command_service.show_topups(chat_id=str(callback.message.chat.id))

    @dp.callback_query(F.data.startswith("topup:"))
    async def on_topup(callback: CallbackQuery) -> None:
        if callback.message is not None and callback.data:
            await _safe_callback_answer(callback, "انتخاب روش پرداخت")
            await command_service.choose_topup_payment_method(chat_id=str(callback.message.chat.id), credits=int(callback.data.split(":", 1)[1]))

    @dp.callback_query(F.data.startswith("topup_zp:"))
    async def on_topup_zp(callback: CallbackQuery) -> None:
        if callback.message is not None and callback.data:
            await _safe_callback_answer(callback, "در حال ایجاد لینک پرداخت")
            await command_service.purchase_topup_zarinpal(chat_id=str(callback.message.chat.id), credits=int(callback.data.split(":", 1)[1]))

    @dp.callback_query(F.data.startswith("topup_bw:"))
    async def on_topup_bw(callback: CallbackQuery) -> None:
        if callback.message is not None and callback.data:
            await _safe_callback_answer(callback, "در حال ارسال فاکتور")
            await command_service.purchase_topup_bale_wallet(chat_id=str(callback.message.chat.id), credits=int(callback.data.split(":", 1)[1]))

    @dp.pre_checkout_query()
    async def on_pre_checkout_query(pre_checkout_query: PreCheckoutQuery) -> None:
        """Handle pre-checkout query for Bale Wallet payments."""
        try:
            await command_service.handle_pre_checkout_query(pre_checkout_query)
        except Exception as exc:
            logger.error(f"Error handling pre-checkout query: {exc}")
            await pre_checkout_query.answer(ok=False, error_message="خطا در پردازش پرداخت")

    @dp.message(F.successful_payment)
    async def on_successful_payment(message: Message) -> None:
        """Handle successful payment from Bale Wallet."""
        if message.successful_payment is None:
            return

        chat_id = str(message.chat.id)
        try:
            await command_service.handle_successful_payment(
                chat_id=chat_id,
                payment=message.successful_payment,
            )
        except Exception as exc:
            logger.error(f"Error handling successful payment: {exc}")



# Persian command menu shown in the client's command picker. Without this the
# commands are undiscoverable except through /help.


def _dispatcher(command_service: BaleCommandService) -> Dispatcher:
    return build_dispatcher(
        command_service,
        media_max_bytes=get_settings().bale_max_upload_bytes,
        oversized_with_miniapp=False,
        register_extra=_register_bale_payment_handlers,
    )


_BOT_COMMANDS: list[BotCommand] = [
    BotCommand(command="start", description="شروع و معرفی سوتک"),
    BotCommand(command="balance", description="موجودی اعتبار"),
    BotCommand(command="plans", description="خرید پلن و شارژ کیف پول"),
    BotCommand(command="history", description="آرشیو رونویسی‌ها"),
    BotCommand(command="status", description="وضعیت آخرین درخواست"),
    BotCommand(command="cancel", description="لغو درخواست در حال پردازش"),
    BotCommand(command="app", description="باز کردن اپلیکیشن سوتک"),
    BotCommand(command="privacy", description="حریم خصوصی"),
    BotCommand(command="help", description="راهنما"),
]



async def _register_bot_commands(bot: Bot) -> None:
    """Best-effort command-menu registration (never blocks polling startup).

    Bale's Bot API does not implement ``setMyCommands`` yet ("Coming soon"),
    so this typically no-ops with a TelegramServerError; commands stay
    discoverable through /help and the reply keyboard.
    """
    try:
        await bot.set_my_commands(_BOT_COMMANDS)
    except TelegramBadRequest as exc:
        logger.info(
            "bale api rejected set_my_commands; relying on /help for discovery",
            extra={"detail": str(exc)[:200]},
        )
    except Exception as exc:
        logger.warning(
            "could not register bot command menu",
            extra={"error_type": type(exc).__name__},
        )




async def run_ingress() -> None:
    await run_polling(
        platform="bale",
        build_bot_fn=_build_bot,
        make_command_service=lambda bot: BaleCommandService(
            adapter=BaleAdapterService(delivery=BaleDelivery(bot=bot))
        ),
        make_dispatcher=_dispatcher,
        poll_timeout_sec=get_settings().bale_ingress_poll_timeout_sec,
        allowed_updates=["message", "callback_query", "pre_checkout_query"],
        broker=broker,
        register_commands=_register_bot_commands,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Bale long-polling ingress")
    parser.parse_args()
    asyncio.run(run_ingress())


if __name__ == "__main__":
    main()
