import argparse
import asyncio
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.client.telegram import TelegramAPIServer
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import AdapterCommandType
from sootak.modules.clients.bale.worker_services import BaleCommandService
from sootak.platform.queue.broker import broker


logger = logging.getLogger(__name__)


def _build_bot() -> Bot:
    settings = get_settings()
    if not settings.bale_bot_token.strip():
        raise RuntimeError("BALE_BOT_TOKEN is required")
    file_base = settings.bale_api_file_base_url or settings.bale_api_base_url
    server = TelegramAPIServer.from_base(
        settings.bale_api_base_url.rstrip("/"),
        file=file_base.rstrip("/"),
    )
    return Bot(token=settings.bale_bot_token, server=server)


def _resolve_filename(message: Message) -> str:
    if message.voice is not None:
        return f"voice_{message.voice.file_unique_id}.ogg"
    if message.audio is not None:
        return str(message.audio.file_name or f"audio_{message.audio.file_unique_id}.ogg")
    if message.document is not None:
        return str(message.document.file_name or f"doc_{message.document.file_unique_id}.bin")
    return "voice.ogg"


def _dispatcher(command_service: BaleCommandService) -> Dispatcher:
    dp = Dispatcher()

    @dp.message(Command("start"))
    async def on_start(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.start(chat_id=chat_id)

    @dp.message(Command("new"))
    async def on_new(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.new(chat_id=chat_id)

    @dp.message(Command("status"))
    async def on_status(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.status(chat_id=chat_id)

    @dp.message(Command("cancel"))
    async def on_cancel(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.cancel(chat_id=chat_id)

    @dp.callback_query(F.data == AdapterCommandType.REFRESH.value)
    async def on_refresh(callback: CallbackQuery) -> None:
        if callback.message is None:
            return
        chat_id = str(callback.message.chat.id)
        await command_service.status(chat_id=chat_id)
        await callback.answer("بروزرسانی شد")

    @dp.callback_query(F.data == AdapterCommandType.CANCEL.value)
    async def on_cancel_callback(callback: CallbackQuery) -> None:
        if callback.message is None:
            return
        chat_id = str(callback.message.chat.id)
        await command_service.cancel(chat_id=chat_id)
        await callback.answer("در حال لغو")

    @dp.message(F.voice | F.audio | F.document)
    async def on_media(message: Message) -> None:
        chat_id = str(message.chat.id)
        media = message.voice or message.audio or message.document
        if media is None:
            return

        file_id = media.file_id
        file_size = int(getattr(media, "file_size", 0) or 0)
        file_name = _resolve_filename(message)
        await command_service.ingest_voice(
            chat_id=chat_id,
            file_id=file_id,
            filename=file_name,
            file_size_bytes=max(1, file_size),
        )

    return dp


async def run_ingress() -> None:
    logging.basicConfig(level=logging.INFO)
    bot = _build_bot()
    command_service = BaleCommandService()
    dp = _dispatcher(command_service)
    logger.info("starting bale long-polling ingress")
    try:
        await broker.startup()
        await dp.start_polling(
            bot,
            polling_timeout=get_settings().bale_ingress_poll_timeout_sec,
            allowed_updates=["message", "callback_query"],
        )
    finally:
        await broker.shutdown()
        await bot.session.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Bale long-polling ingress")
    parser.parse_args()
    asyncio.run(run_ingress())


if __name__ == "__main__":
    main()
