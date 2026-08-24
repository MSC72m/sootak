import argparse
import asyncio
from enum import StrEnum
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.filters import Command
from aiogram.types import BotCommand, CallbackQuery, Message, PreCheckoutQuery
import httpx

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


# --------------------------------------------------------------------------- #
# AI feature error taxonomy (audit C3)
#
# The Bale AI callbacks (summary / tasks / translation / ai_confirm / check_ai)
# previously caught a bare ``Exception`` and showed ONE generic Persian message
# for every failure — entitlement, insufficient credits, rate limit, and
# provider/timeout errors all looked identical, which is confusing for users and
# opaque to operators. The backend API surfaces these as distinct HTTP status
# codes (``402`` insufficient credits, ``403`` not-entitled / feature-not-
# available, ``429`` rate limit) via ``httpx.HTTPStatusError``, and the
# entitlement layer tags its exceptions with an ``error_code``. We classify on
# both signals so the user gets a distinct, actionable message and the log keeps
# the full traceback.
# --------------------------------------------------------------------------- #

_AI_ERROR_MSG_NOT_ENTITLED = (
    "این ویژگی در پلن فعلی شما فعال نیست. برای فعال‌سازی، پلن خود را ارتقا دهید: /plans"
)
_AI_ERROR_MSG_INSUFFICIENT_CREDITS = (
    "اعتبار کافی برای این پردازش ندارید. لطفاً ابتدا اعتبار خریداری کنید: /balance"
)
_AI_ERROR_MSG_RATE_LIMIT = (
    "تعداد درخواست‌های شما بیش از حد مجاز است. لطفاً کمی صبر کنید و دوباره تلاش کنید."
)
_AI_ERROR_MSG_GENERIC = "خطا در پردازش درخواست. لطفاً دوباره تلاش کنید."


class AiErrorKind(StrEnum):
    """Distinct, user-actionable categories for an AI-feature failure (C3)."""

    NOT_ENTITLED = "not_entitled"
    INSUFFICIENT_CREDITS = "insufficient_credits"
    RATE_LIMIT = "rate_limit"
    GENERIC = "generic"


_AI_ERROR_MESSAGES: dict[AiErrorKind, str] = {
    AiErrorKind.NOT_ENTITLED: _AI_ERROR_MSG_NOT_ENTITLED,
    AiErrorKind.INSUFFICIENT_CREDITS: _AI_ERROR_MSG_INSUFFICIENT_CREDITS,
    AiErrorKind.RATE_LIMIT: _AI_ERROR_MSG_RATE_LIMIT,
    AiErrorKind.GENERIC: _AI_ERROR_MSG_GENERIC,
}

_AI_ERROR_TOASTS: dict[AiErrorKind, str] = {
    AiErrorKind.NOT_ENTITLED: "این ویژگی در پلن شما فعال نیست",
    AiErrorKind.INSUFFICIENT_CREDITS: "اعتبار کافی ندارید",
    AiErrorKind.RATE_LIMIT: "محدودیت تعداد درخواست",
    AiErrorKind.GENERIC: "خطا در پردازش",
}

# ``error_code`` strings emitted by the billing entitlement layer.
_AI_ERROR_CODE_KINDS: dict[str, AiErrorKind] = {
    "feature_not_available": AiErrorKind.NOT_ENTITLED,
    "insufficient_credits": AiErrorKind.INSUFFICIENT_CREDITS,
    "rate_limit_exceeded": AiErrorKind.RATE_LIMIT,
}

# HTTP status codes surfaced by the Bale backend API client.
_AI_ERROR_STATUS_KINDS: dict[int, AiErrorKind] = {
    402: AiErrorKind.INSUFFICIENT_CREDITS,
    403: AiErrorKind.NOT_ENTITLED,
    429: AiErrorKind.RATE_LIMIT,
}


def _classify_ai_error(exc: BaseException) -> AiErrorKind:
    """Map an AI-handler failure onto a distinct :class:`AiErrorKind`."""
    error_code = getattr(exc, "error_code", None)
    if isinstance(error_code, str):
        kind = _AI_ERROR_CODE_KINDS.get(error_code)
        if kind is not None:
            return kind
    if isinstance(exc, httpx.HTTPStatusError):
        kind = _AI_ERROR_STATUS_KINDS.get(exc.response.status_code)
        if kind is not None:
            return kind
    return AiErrorKind.GENERIC


def _ai_error_message(exc: BaseException, *, feature_label: str | None = None) -> str:
    """Return the actionable Persian message for ``exc``.

    A generic failure keeps its per-feature wording (e.g. "خلاصه ناموفق بود…")
    when ``feature_label`` is supplied; the entitlement/credit/rate-limit
    categories always use their specific, category-level message.
    """
    kind = _classify_ai_error(exc)
    if kind is AiErrorKind.GENERIC and feature_label:
        return f"{feature_label} ناموفق بود. لطفاً دوباره تلاش کنید."
    return _AI_ERROR_MESSAGES[kind]


def _ai_error_toast(exc: BaseException, *, generic_toast: str | None = None) -> str:
    """Return the short callback-answer toast for ``exc``."""
    kind = _classify_ai_error(exc)
    if kind is AiErrorKind.GENERIC and generic_toast:
        return generic_toast
    return _AI_ERROR_TOASTS[kind]


async def _handle_ai_callback_error(
    command_service: "BaleCommandService",
    callback: CallbackQuery,
    exc: BaseException,
    *,
    feature_label: str | None,
    log_message: str,
    generic_toast: str | None = None,
) -> None:
    """Log an AI-handler failure and deliver a distinct, actionable message (C3)."""
    logger.exception(log_message)
    await _safe_callback_answer(callback, _ai_error_toast(exc, generic_toast=generic_toast))
    if callback.message is None:
        return
    await command_service.send_error_message(
        chat_id=str(callback.message.chat.id),
        text=_ai_error_message(exc, feature_label=feature_label),
    )


# --------------------------------------------------------------------------- #
# Inbound media size ceiling (audit B3)
# --------------------------------------------------------------------------- #
def _oversized_media_message(max_upload_bytes: int) -> str:
    """Persian rejection message for media exceeding the configured ceiling."""
    max_mb = max_upload_bytes / (1024 * 1024)
    return (
        f"حجم فایل ارسالی بیش از حد مجاز است. حداکثر حجم قابل قبول {max_mb:.0f} مگابایت است. "
        "لطفاً فایل کوچک‌تری ارسال کنید."
    )


async def _process_media(
    command_service: "BaleCommandService",
    message: Message,
    *,
    max_upload_bytes: int,
) -> None:
    """Validate and enqueue an inbound media message.

    Enforces a configurable upload-size ceiling (``max_upload_bytes``; ``0``
    disables it) BEFORE enqueue so oversized/abusive uploads never reach the ASR
    or storage pipeline (audit B3).
    """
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

    if max_upload_bytes > 0 and file_size > max_upload_bytes:
        logger.warning(
            "rejecting oversized bale media chat_id=%s file_size=%s max=%s",
            chat_id,
            file_size,
            max_upload_bytes,
            extra={
                "trace_id": "n/a",
                "chat_id": chat_id,
                "transcription_id": "n/a",
                "message_id": str(message.message_id),
            },
        )
        await command_service.send_error_message(
            chat_id=chat_id,
            text=_oversized_media_message(max_upload_bytes),
        )
        return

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

    @dp.message(F.text)
    async def on_unhandled_text(message: Message) -> None:
        """Fallback for plain text / unknown commands.

        Previously any non-command text («سلام», a pasted note, an unknown
        /typo) was silently ignored — the single biggest drop-off point for
        chat-first users.
        """
        chat_id = str(message.chat.id)
        await command_service.on_unrecognized_text(chat_id=chat_id, text=message.text or "")

    @dp.callback_query(F.data == AdapterCommandType.REFRESH.value)
    async def on_refresh(callback: CallbackQuery) -> None:
        if callback.message is None:
            return
        await _safe_callback_answer(callback, "در حال به‌روزرسانی")
        chat_id = str(callback.message.chat.id)
        await command_service.status(
            chat_id=chat_id,
            update_key=f"cb:{callback.id}",
        )

    @dp.callback_query(F.data.startswith("refresh:"))
    async def on_refresh_for_task(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال به‌روزرسانی")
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
        except Exception as exc:
            await _handle_ai_callback_error(
                command_service,
                callback,
                exc,
                feature_label="خلاصه",
                log_message=f"Error showing summary for chat_id={chat_id}",
                generic_toast="خطا در تولید خلاصه",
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
        except Exception as exc:
            await _handle_ai_callback_error(
                command_service,
                callback,
                exc,
                feature_label="استخراج وظایف",
                log_message=f"Error showing tasks for chat_id={chat_id}",
                generic_toast="خطا در استخراج وظایف",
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
        except Exception as exc:
            await _handle_ai_callback_error(
                command_service,
                callback,
                exc,
                feature_label="نمایش زبان‌ها",
                log_message=f"Error showing translation languages for chat_id={chat_id}",
                generic_toast="خطا در نمایش زبان‌ها",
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
        except Exception as exc:
            await _handle_ai_callback_error(
                command_service,
                callback,
                exc,
                feature_label="انتخاب زبان",
                log_message=f"Error handling translation language for chat_id={chat_id}",
                generic_toast="خطا در انتخاب زبان",
            )

    @dp.callback_query(F.data.startswith("translate_cancel:"))
    async def on_translate_cancel(callback: CallbackQuery) -> None:
        if callback.message is None:
            return
        await _safe_callback_answer(callback, "لغو شد")
        # Acknowledge on the thread so the picker doesn't linger as a live-looking
        # dead-end (tapping its buttons afterwards would silently no-op).
        try:
            await command_service._adapter.delivery.edit_message(
                chat_id=str(callback.message.chat.id),
                message_id=callback.message.message_id,
                text="لغو شد ❌",
                markup=None,
            )
        except Exception:
            pass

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
        except Exception as exc:
            await _handle_ai_callback_error(
                command_service,
                callback,
                exc,
                feature_label="ایجاد درخواست",
                log_message=f"Error handling AI confirm for chat_id={chat_id}",
                generic_toast="خطا در ایجاد درخواست",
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
        except Exception as exc:
            await _handle_ai_callback_error(
                command_service,
                callback,
                exc,
                feature_label="بررسی نتیجه",
                log_message=f"Error checking AI result for chat_id={chat_id}",
                generic_toast="خطا در بررسی نتیجه",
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
            "history_item": "در حال باز کردن",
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

    @dp.callback_query(F.data == "show_plans")
    async def on_show_plans(callback: CallbackQuery) -> None:
        if callback.message is None:
            return
        await _safe_callback_answer(callback, "در حال بارگذاری پلن‌ها")
        chat_id = str(callback.message.chat.id)
        try:
            await command_service.plans(chat_id=chat_id)
        except Exception:
            logger.exception(f"Error showing plans for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در نمایش پلن‌ها")

    @dp.callback_query(F.data.startswith("open_app:"))
    async def on_open_app(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, "در حال باز کردن داشبورد")
        chat_id = str(callback.message.chat.id)
        view = callback.data.split(":", 1)[1] or None
        try:
            await command_service.open_app_view(chat_id=chat_id, view=view)
        except Exception:
            logger.exception(f"Error opening app view for chat_id={chat_id}")
            await _safe_callback_answer(callback, "خطا در باز کردن داشبورد")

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

    @dp.message(F.voice | F.audio | F.document)
    async def on_media(message: Message) -> None:
        await _process_media(
            command_service,
            message,
            max_upload_bytes=get_settings().bale_max_upload_bytes,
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


# Persian command menu shown in the client's command picker. Without this the
# commands are undiscoverable except through /help.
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
    logging.basicConfig(level=logging.INFO)
    # httpx INFO logs include full request URLs. Bale uploads use presigned S3
    # URLs whose query parameters are bearer-like credentials, so keep transport
    # request logging out of normal service logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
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
                await _register_bot_commands(bot)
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
