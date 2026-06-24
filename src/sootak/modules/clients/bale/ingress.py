import argparse
import asyncio
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message, PreCheckoutQuery

from sootak.common.config import get_settings
from sootak.modules.clients.bale.delivery import BaleDelivery
from sootak.modules.clients.bale.formatter import reply_keyboard
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.bale.worker_services import BaleCommandService
from sootak.modules.clients.base.contracts import AdapterCommandType
from sootak.platform.queue.broker import broker


logger = logging.getLogger(__name__)


async def _safe_callback_answer(callback: CallbackQuery, text: str) -> None:
    try:
        await callback.answer(text)
    except TelegramBadRequest as exc:
        message = str(exc).lower()
        if "query is too old" in message or "query id is invalid" in message:
            logger.info(
                "ignored stale callback answer",
                extra={
                    "trace_id": "n/a",
                    "chat_id": str(callback.message.chat.id) if callback.message else "n/a",
                    "transcription_id": "n/a",
                    "message_id": str(callback.message.message_id) if callback.message else "n/a",
                    "callback_id": callback.id,
                },
            )
            return
        raise


def _build_bot() -> Bot:
    settings = get_settings()
    if not settings.bale_bot_token.strip():
        raise RuntimeError("BALE_BOT_TOKEN is required")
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

    @dp.message(F.text.in_(reply_keyboard()[0]))
    async def on_reply_text_row1(message: Message) -> None:
        chat_id = str(message.chat.id)
        if message.text == reply_keyboard()[0][0]:
            await command_service.new(chat_id=chat_id)
        elif message.text == reply_keyboard()[0][1]:
            await command_service.history(chat_id=chat_id)

    @dp.message(F.text.in_(reply_keyboard()[1]))
    async def on_reply_text_row2(message: Message) -> None:
        chat_id = str(message.chat.id)
        if message.text == reply_keyboard()[1][0]:
            await command_service.send_ai_tools_home(chat_id=chat_id)
        elif message.text == reply_keyboard()[1][1]:
            await command_service.balance(chat_id=chat_id)

    @dp.message(F.text.in_(reply_keyboard()[2]))
    async def on_reply_text_row3(message: Message) -> None:
        chat_id = str(message.chat.id)
        if message.text == reply_keyboard()[2][0]:
            await command_service.help(chat_id=chat_id)
        elif message.text == reply_keyboard()[2][1]:
            await command_service.settings(chat_id=chat_id)

    @dp.message(Command("new"))
    async def on_new(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.new(chat_id=chat_id)

    @dp.message(Command("status"))
    async def on_status(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.status(
            chat_id=chat_id,
            update_key=f"msg:{chat_id}:{message.message_id}:status",
        )

    @dp.message(Command("cancel"))
    async def on_cancel(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.cancel(
            chat_id=chat_id,
            update_key=f"msg:{chat_id}:{message.message_id}:cancel",
        )

    @dp.message(Command("history"))
    async def on_history(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.history(chat_id=chat_id)

    @dp.message(Command("settings"))
    async def on_settings(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.settings(chat_id=chat_id)

    @dp.message(Command("help"))
    async def on_help(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.help(chat_id=chat_id)

    @dp.message(Command("balance"))
    async def on_balance(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.balance(chat_id=chat_id)

    @dp.message(Command("plans"))
    async def on_plans(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.plans(chat_id=chat_id)

    @dp.message(Command("app"))
    async def on_app(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.app(chat_id=chat_id)

    @dp.message(Command("privacy"))
    async def on_privacy(message: Message) -> None:
        chat_id = str(message.chat.id)
        await command_service.privacy(chat_id=chat_id)

    @dp.callback_query(F.data == AdapterCommandType.REFRESH.value)
    async def on_refresh(callback: CallbackQuery) -> None:
        if callback.message is None:
            return
        await _safe_callback_answer(callback, "در حال بروزرسانی")
        chat_id = str(callback.message.chat.id)
        await command_service.status(
            chat_id=chat_id,
            update_key=f"cb:{callback.id}",
        )

    @dp.callback_query(F.data.startswith("refresh:"))
    async def on_refresh_for_task(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال بروزرسانی")
        chat_id = str(callback.message.chat.id)
        transcription_id = callback.data.split(":", 1)[1]
        await command_service.status(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=f"cb:{callback.id}",
        )

    @dp.callback_query(F.data == AdapterCommandType.CANCEL.value)
    async def on_cancel_callback(callback: CallbackQuery) -> None:
        if callback.message is None:
            return
        await _safe_callback_answer(callback, "در حال لغو")
        chat_id = str(callback.message.chat.id)
        await command_service.cancel(
            chat_id=chat_id,
            update_key=f"cb:{callback.id}",
        )

    @dp.callback_query(F.data.startswith("status:"))
    async def on_status_for_task(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال بررسی")
        chat_id = str(callback.message.chat.id)
        transcription_id = callback.data.split(":", 1)[1]
        await command_service.status(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=f"cb:{callback.id}",
        )

    @dp.callback_query(F.data.startswith("cancel:"))
    async def on_cancel_for_task(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال لغو")
        chat_id = str(callback.message.chat.id)
        transcription_id = callback.data.split(":", 1)[1]
        await command_service.cancel(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=f"cb:{callback.id}",
        )

    @dp.callback_query(F.data.startswith("confirm_proceed:"))
    async def on_confirm_proceed(callback: CallbackQuery) -> None:
        """Handle user confirming to proceed with transcription."""
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال شروع پردازش...")
        chat_id = str(callback.message.chat.id)
        confirmation_id = callback.data.split(":", 1)[1]

        dedup_key = f"confirm_proceed:{chat_id}:{confirmation_id}"
        claimed = await command_service._claim_update(update_key=dedup_key)
        if not claimed:
            return

        try:
            await command_service.handle_confirmation_proceed(
                chat_id=chat_id,
                confirmation_id=confirmation_id,
            )
        except Exception as exc:
            logger.error(f"Error handling confirmation proceed: {exc}")
            await _safe_callback_answer(callback, "خطا در شروع پردازش")

    @dp.callback_query(F.data.startswith("confirm_cancel:"))
    async def on_confirm_cancel(callback: CallbackQuery) -> None:
        """Handle user canceling transcription confirmation."""
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "لغو شد")
        chat_id = str(callback.message.chat.id)
        confirmation_id = callback.data.split(":", 1)[1]

        try:
            await command_service.handle_confirmation_cancel(
                chat_id=chat_id,
                confirmation_id=confirmation_id,
            )
        except Exception as exc:
            logger.error(f"Error handling confirmation cancel: {exc}")

    @dp.callback_query(F.data == "result")
    async def on_result(callback: CallbackQuery) -> None:
        if callback.message is None:
            return
        await _safe_callback_answer(callback, "در حال ارسال")
        chat_id = str(callback.message.chat.id)
        await command_service.show_result(chat_id=chat_id, update_key=f"cb:{callback.id}")

    @dp.callback_query(F.data.startswith("result:"))
    async def on_result_for_task(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال ارسال")
        chat_id = str(callback.message.chat.id)
        transcription_id = callback.data.split(":", 1)[1]
        await command_service.show_result(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=f"cb:{callback.id}",
        )

    @dp.callback_query(F.data.startswith("summary:"))
    async def on_summary_for_task(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال آماده سازی خلاصه")
        chat_id = str(callback.message.chat.id)
        transcription_id = callback.data.split(":", 1)[1]
        try:
            await command_service.show_summary(
                chat_id=chat_id,
                transcription_id=transcription_id,
                update_key=f"cb:{callback.id}",
            )
        except Exception:
            logger.exception(f"Error showing summary for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در تولید خلاصه")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در تولید خلاصه. لطفاً دوباره تلاش کنید.",
            )

    @dp.callback_query(F.data.startswith("tasks:"))
    async def on_tasks_for_task(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال استخراج وظایف")
        chat_id = str(callback.message.chat.id)
        transcription_id = callback.data.split(":", 1)[1]
        try:
            await command_service.show_tasks(
                chat_id=chat_id,
                transcription_id=transcription_id,
                update_key=f"cb:{callback.id}",
            )
        except Exception:
            logger.exception(f"Error showing tasks for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در استخراج وظایف")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در استخراج وظایف. لطفاً دوباره تلاش کنید.",
            )

    @dp.callback_query(F.data.startswith("translation:"))
    async def on_translation(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال بارگذاری")
        chat_id = str(callback.message.chat.id)
        transcription_id = callback.data.split(":", 1)[1]
        try:
            await command_service.show_translation_languages(
                chat_id=chat_id,
                transcription_id=transcription_id,
                update_key=f"cb:{callback.id}",
            )
        except Exception:
            logger.exception(f"Error showing translation languages for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در نمایش زبان‌ها")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در نمایش زبان‌ها. لطفاً دوباره تلاش کنید.",
            )

    @dp.callback_query(F.data.startswith("translate_lang:"))
    async def on_translate_lang_selected(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال بررسی")
        chat_id = str(callback.message.chat.id)
        parts = callback.data.split(":", 2)
        transcription_id, lang = parts[1], parts[2]
        try:
            await command_service.handle_translation_language_selected(
                chat_id=chat_id,
                transcription_id=transcription_id,
                lang=lang,
            )
        except Exception:
            logger.exception(f"Error handling translation language for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در انتخاب زبان")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در انتخاب زبان. لطفاً دوباره تلاش کنید.",
            )

    @dp.callback_query(F.data.startswith("translate_cancel:"))
    async def on_translate_cancel(callback: CallbackQuery) -> None:
        if callback.message is None:
            return
        await _safe_callback_answer(callback, "لغو شد")
        # Translation language picker dismissed, no further action needed

    @dp.callback_query(F.data.startswith("ai_confirm:"))
    async def on_ai_confirm(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال ایجاد درخواست...")
        chat_id = str(callback.message.chat.id)
        confirmation_id = callback.data.split(":", 1)[1]

        dedup_key = f"ai_confirm:{chat_id}:{confirmation_id}"
        claimed = await command_service._claim_update(update_key=dedup_key)
        if not claimed:
            return

        try:
            await command_service.handle_ai_confirm(
                chat_id=chat_id,
                confirmation_id=confirmation_id,
            )
        except Exception:
            logger.exception(f"Error handling AI confirm for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در ایجاد درخواست")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در ایجاد درخواست. لطفاً دوباره تلاش کنید.",
            )

    @dp.callback_query(F.data.startswith("ai_cancel:"))
    async def on_ai_cancel(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "لغو شد")
        chat_id = str(callback.message.chat.id)
        confirmation_id = callback.data.split(":", 1)[1]
        try:
            await command_service.handle_ai_cancel(
                chat_id=chat_id,
                confirmation_id=confirmation_id,
            )
        except Exception:
            logger.exception(f"Error handling AI cancel for chat_id={chat_id}")

    @dp.callback_query(F.data.startswith("check_ai:"))
    async def on_check_ai_result(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال بررسی")
        chat_id = str(callback.message.chat.id)
        parts = callback.data.split(":")
        transcription_id, feature_type = parts[1], parts[2]
        target_language = parts[3] if len(parts) > 3 else None
        try:
            await command_service.check_ai_result(
                chat_id=chat_id,
                transcription_id=transcription_id,
                feature_type=feature_type,
                target_language=target_language,
            )
        except Exception:
            logger.exception(f"Error checking AI result for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در بررسی نتیجه")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در بررسی نتیجه. لطفاً دوباره تلاش کنید.",
            )

    @dp.callback_query(F.data.startswith("nav:"))
    async def on_nav(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        chat_id = str(callback.message.chat.id)
        parts = callback.data.split(":", 2)
        nav_type = parts[1] if len(parts) > 1 else ""
        transcription_id = parts[2] if len(parts) > 2 else None

        labels = {
            "root": "صفحه اصلی",
            "text": "متن",
            "ai": "پردازش",
            "export": "خروجی",
            "details": "جزئیات",
            "home": "خانه",
            "history_root": "تاریخچه",
            "history_item": "در حال بررسی",
        }
        label = labels.get(nav_type, "در حال انتقال")
        await _safe_callback_answer(callback, label)

        try:
            if nav_type == "home":
                await command_service.handle_nav(chat_id=chat_id, nav_type="home")
            elif nav_type == "history_root":
                await command_service.handle_nav(chat_id=chat_id, nav_type="history_root")
            elif nav_type == "history_item" and transcription_id:
                await command_service.handle_nav_history_item(
                    chat_id=chat_id, transcription_id=transcription_id
                )
            elif transcription_id:
                await command_service.handle_nav(
                    chat_id=chat_id, nav_type=nav_type, transcription_id=transcription_id
                )
        except Exception:
            logger.exception(f"nav handler failed for chat_id={chat_id} nav_type={nav_type}")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در انجام عملیات. لطفاً دوباره تلاش کنید.",
            )

    @dp.message(F.voice | F.audio | F.document)
    async def on_media(message: Message) -> None:
        chat_id = str(message.chat.id)
        media = message.voice or message.audio or message.document
        if media is None:
            logger.warning("media update matched but no voice/audio/document payload chat_id=%s", chat_id)
            return

        file_id = media.file_id
        file_size = int(getattr(media, "file_size", 0) or 0)
        file_name = _resolve_filename(message)
        logger.info(
            "received media from bale chat_id=%s file_id=%s file_size=%s file_name=%s",
            chat_id,
            file_id,
            file_size,
            file_name,
            extra={
                "trace_id": "n/a",
                "chat_id": chat_id,
                "transcription_id": "n/a",
                "message_id": str(message.message_id),
            },
        )
        try:
            await command_service.enqueue_media_ingest(
                chat_id=chat_id,
                file_id=file_id,
                filename=file_name,
                file_size_bytes=max(1, file_size),
                update_key=f"msg:{chat_id}:{message.message_id}:media",
            )
        except Exception:
            logger.exception(f"Error enqueueing media ingest for chat_id={chat_id}")
            await command_service.send_error_message(
                chat_id=chat_id,
                text="خطا در پردازش فایل صوتی. لطفاً دوباره ارسال کنید.",
            )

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

    return dp


async def run_ingress() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    delay_sec = 1.0
    await broker.startup()
    try:
        while True:
            bot = _build_bot()
            adapter = BaleAdapterService(delivery=BaleDelivery(bot=bot))
            command_service = BaleCommandService(adapter=adapter)
            dp = _dispatcher(command_service)
            logger.info("starting bale long-polling ingress")
            try:
                await dp.start_polling(
                    bot,
                    polling_timeout=settings.bale_ingress_poll_timeout_sec,
                    allowed_updates=["message", "callback_query", "pre_checkout_query"],
                )
                return
            except asyncio.CancelledError:
                raise
            except (TelegramNetworkError, TimeoutError, OSError) as exc:
                logger.warning(
                    "bale ingress polling failed; retrying",
                    extra={
                        "error_type": type(exc).__name__,
                        "retry_delay_sec": round(delay_sec, 3),
                    },
                )
                await asyncio.sleep(delay_sec)
                delay_sec = min(30.0, delay_sec * 2)
            finally:
                await bot.session.close()
    finally:
        await broker.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Bale long-polling ingress")
    parser.parse_args()
    asyncio.run(run_ingress())


if __name__ == "__main__":
    main()
