"""Telegram ingress — shared dispatcher bound to Telegram."""

from __future__ import annotations

import argparse
import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BotCommand

from sootak.common.config import get_settings
from sootak.modules.clients.base.ingress import build_bot, build_dispatcher, run_polling
from sootak.modules.clients.telegram.delivery import TelegramDelivery
from sootak.modules.clients.telegram.service import TelegramAdapterService
from sootak.modules.clients.telegram.worker_services import TelegramCommandService
from sootak.platform.queue.broker import broker


__all__ = [
    "_BOT_COMMANDS",
    "_build_bot",
    "_dispatcher",
    "_register_bot_commands",
    "main",
    "run_ingress",
]

logger = logging.getLogger(__name__)


def _build_bot() -> Bot:
    settings = get_settings()
    if not settings.telegram_bot_token.strip():
        raise RuntimeError("TELEGRAM_BOT_TOKEN is required")
    return build_bot(
        token=settings.telegram_bot_token,
        api_base_url=settings.telegram_api_base_url,
        api_file_base_url=settings.telegram_api_file_base_url,
    )


def _dispatcher(command_service: TelegramCommandService) -> Dispatcher:
    return build_dispatcher(
        command_service,
        media_max_bytes=get_settings().telegram_max_upload_bytes,
        oversized_with_miniapp=True,
    )


_BOT_COMMANDS = [
    BotCommand(command="start", description="شروع کار با سوتک"),
    BotCommand(command="new", description="شروع رونویسی جدید"),
    BotCommand(command="history", description="آرشیو رونویسی‌ها"),
    BotCommand(command="status", description="وضعیت آخرین درخواست"),
    BotCommand(command="cancel", description="لغو درخواست در حال پردازش"),
    BotCommand(command="balance", description="موجودی و پلن فعلی"),
    BotCommand(command="plans", description="مشاهده پلن‌ها"),
    BotCommand(command="app", description="باز کردن اپلیکیشن سوتک"),
    BotCommand(command="privacy", description="حریم خصوصی"),
    BotCommand(command="help", description="راهنما"),
]


async def _register_bot_commands(bot: Bot) -> None:
    """Best-effort command-menu registration (never blocks polling startup)."""
    try:
        await bot.set_my_commands(_BOT_COMMANDS)
    except TelegramBadRequest as exc:
        logger.info(
            "telegram api rejected set_my_commands",
            extra={"detail": str(exc)[:200]},
        )
    except Exception as exc:
        logger.warning(
            "could not register bot command menu",
            extra={"error_type": type(exc).__name__},
        )


async def run_ingress() -> None:
    await run_polling(
        platform="telegram",
        build_bot_fn=_build_bot,
        make_command_service=lambda bot: TelegramCommandService(
            adapter=TelegramAdapterService(delivery=TelegramDelivery(bot=bot))
        ),
        make_dispatcher=_dispatcher,
        poll_timeout_sec=get_settings().telegram_ingress_poll_timeout_sec,
        allowed_updates=["message", "callback_query"],
        broker=broker,
        register_commands=_register_bot_commands,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Telegram long-polling ingress")
    parser.parse_args()
    asyncio.run(run_ingress())


if __name__ == "__main__":
    main()
