"""Shared ingress dispatcher + polling loop for Telegram-clone adapters.

One dispatcher serves Bale and Telegram; platform differences are the bot
construction (API base URL/token), the media size ceiling, whether oversized
media deep-links to the MiniApp, and optional extra handlers (e.g. Bale
Wallet payments + pre-checkout, registered by the Bale ingress).
"""

from __future__ import annotations

import asyncio
from enum import StrEnum
import logging
from typing import TYPE_CHECKING, Any

from aiogram import Bot, Dispatcher, F
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
import httpx

from sootak.modules.clients.base.contracts import AdapterCommandType


if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sootak.modules.clients.base.command_service import PlatformCommandService

from sootak.modules.clients.base.formatter import reply_keyboard


logger = logging.getLogger(__name__)


def build_bot(*, token: str, api_base_url: str, api_file_base_url: str | None) -> Bot:
    """Construct an aiogram Bot for a Telegram-clone API base URL."""
    base_url = api_base_url.rstrip("/")
    file_url = (api_file_base_url or api_base_url).rstrip("/")
    if file_url == base_url:
        server = TelegramAPIServer.from_base(base_url)
    else:
        server = TelegramAPIServer(
            base=f"{base_url}/bot{{token}}/{{method}}",
            file=f"{file_url}/file/bot{{token}}/{{path}}",
        )
    return Bot(token=token, session=AiohttpSession(api=server))


async def run_polling(
    *,
    platform: str,
    build_bot_fn: Callable[[], Bot],
    make_command_service: Callable[[Bot], Any],
    make_dispatcher: Callable[[Any], Dispatcher],
    poll_timeout_sec: int,
    allowed_updates: list[str],
    broker: Any,
    register_commands: Callable[[Bot], Awaitable[None]] | None = None,
) -> None:
    """Long-polling loop with broker lifecycle and transient-failure backoff."""
    from sootak.common.logging_setup import configure_logging
    from sootak.common.tracing import configure_tracing

    configure_logging()
    configure_tracing("sootak-bot-ingress")
    # httpx INFO logs include full request URLs; presigned S3 URLs in them are
    # bearer-like credentials, so keep transport logging out of service logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    delay_sec = 1.0
    await broker.startup()
    try:
        while True:
            bot = build_bot_fn()
            command_service = make_command_service(bot)
            dp = make_dispatcher(command_service)
            logger.info("starting %s long-polling ingress", platform)
            try:
                if register_commands is not None:
                    await register_commands(bot)
                await dp.start_polling(
                    bot,
                    polling_timeout=poll_timeout_sec,
                    allowed_updates=allowed_updates,
                )
                return
            except asyncio.CancelledError:
                raise
            except (TelegramNetworkError, TimeoutError, OSError) as exc:
                logger.warning(
                    "%s ingress polling failed; retrying",
                    platform,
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
    command_service: PlatformCommandService,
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
    command_service: PlatformCommandService,
    message: Message,
    *,
    max_upload_bytes: int,
    oversized_with_miniapp: bool = False,
) -> None:
    """Validate and enqueue an inbound media message.

    Enforces a configurable upload-size ceiling (``max_upload_bytes``; ``0``
    disables it) BEFORE enqueue so oversized/abusive uploads never reach the ASR
    or storage pipeline (audit B3).
    """
    chat_id = str(message.chat.id)
    media = message.voice or message.audio or message.document or message.video_note
    if media is None:
        logger.warning(
            "media update matched but no voice/audio/document payload chat_id=%s", chat_id
        )
        return

    file_id = media.file_id
    file_size = int(getattr(media, "file_size", 0) or 0)
    file_name = _resolve_filename(message)
    logger.info(
        "received media chat_id=%s file_id=%s file_size=%s file_name=%s",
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
            "rejecting oversized media chat_id=%s file_size=%s max=%s",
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
        if oversized_with_miniapp:
            await command_service.send_oversized_media_message(
                chat_id=chat_id, max_upload_bytes=max_upload_bytes
            )
        else:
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


def _resolve_filename(message: Message) -> str:
    if message.voice is not None:
        return f"voice_{message.voice.file_unique_id}.ogg"
    if message.audio is not None:
        return str(message.audio.file_name or f"audio_{message.audio.file_unique_id}.ogg")
    if message.document is not None:
        return str(message.document.file_name or f"doc_{message.document.file_unique_id}.bin")
    if message.video_note is not None:
        return f"video_note_{message.video_note.file_unique_id}.mp4"
    return "voice.ogg"


def _simple_command_handler(command_service: PlatformCommandService, method_name: str) -> Any:
    async def handler(message: Message) -> None:
        await getattr(command_service, method_name)(chat_id=str(message.chat.id))

    return handler


def _keyed_command_handler(command_service: PlatformCommandService, method_name: str) -> Any:
    async def handler(message: Message) -> None:
        chat_id = str(message.chat.id)
        await getattr(command_service, method_name)(
            chat_id=chat_id,
            update_key=f"msg:{chat_id}:{message.message_id}:{method_name}",
        )

    return handler


def _register_reply_keyboard_handlers(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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

def _register_message_handlers(dp: Dispatcher, command_service: PlatformCommandService) -> None:
    dp.message(Command("start"))(_simple_command_handler(command_service, "start"))
    _register_reply_keyboard_handlers(dp, command_service)
    dp.message(Command("new"))(_simple_command_handler(command_service, "new"))
    dp.message(Command("status"))(_keyed_command_handler(command_service, "status"))
    dp.message(Command("cancel"))(_keyed_command_handler(command_service, "cancel"))
    for command_name, method_name in [
        ("history", "history"),
        ("settings", "settings"),
        ("help", "help"),
        ("balance", "balance"),
        ("plans", "plans"),
        ("app", "app"),
        ("privacy", "privacy"),
    ]:
        dp.message(Command(command_name))(_simple_command_handler(command_service, method_name))

    @dp.message(F.text)
    async def on_unhandled_text(message: Message) -> None:
        """Fallback for plain text / unknown commands.

        Previously any non-command text («سلام», a pasted note, an unknown
        /typo) was silently ignored — the single biggest drop-off point for
        chat-first users.
        """
        chat_id = str(message.chat.id)
        await command_service.on_unrecognized_text(chat_id=chat_id, text=message.text or "")


def _task_callback_handler(
    command_service: PlatformCommandService,
    *,
    method_name: str,
    toast: str,
    with_transcription: bool,
) -> Any:
    async def handler(callback: CallbackQuery) -> None:
        if callback.message is None or (with_transcription and not callback.data):
            return
        await _safe_callback_answer(callback, toast)
        chat_id = str(callback.message.chat.id)
        if with_transcription:
            assert callback.data is not None  # narrowed by the guard above
            await getattr(command_service, method_name)(
                chat_id=chat_id,
                transcription_id=callback.data.split(":", 1)[1],
                update_key=f"cb:{callback.id}",
            )
        else:
            await getattr(command_service, method_name)(
                chat_id=chat_id,
                update_key=f"cb:{callback.id}",
            )

    return handler


def _register_task_callback_handlers(dp: Dispatcher, command_service: PlatformCommandService) -> None:
    dp.callback_query(F.data == AdapterCommandType.REFRESH.value)(
        _task_callback_handler(command_service, method_name="status", toast="در حال به‌روزرسانی", with_transcription=False)
    )
    dp.callback_query(F.data.startswith("refresh:"))(
        _task_callback_handler(command_service, method_name="status", toast="در حال به‌روزرسانی", with_transcription=True)
    )
    dp.callback_query(F.data == AdapterCommandType.CANCEL.value)(
        _task_callback_handler(command_service, method_name="cancel", toast="در حال لغو", with_transcription=False)
    )
    dp.callback_query(F.data.startswith("status:"))(
        _task_callback_handler(command_service, method_name="status", toast="در حال بررسی", with_transcription=True)
    )
    dp.callback_query(F.data.startswith("cancel:"))(
        _task_callback_handler(command_service, method_name="cancel", toast="در حال لغو", with_transcription=True)
    )


def _register_confirm_proceed_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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


def _register_confirm_cancel_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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


def _register_result_handlers(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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



def _ai_show_handler(
    command_service: PlatformCommandService,
    *,
    method_name: str,
    toast: str,
    feature_label: str,
    log_prefix: str,
    generic_toast: str,
) -> Any:
    async def handler(callback: CallbackQuery) -> None:
        if callback.message is None or not callback.data:
            return
        await _safe_callback_answer(callback, toast)
        chat_id = str(callback.message.chat.id)
        transcription_id = callback.data.split(":", 1)[1]
        try:
            await getattr(command_service, method_name)(
                chat_id=chat_id,
                transcription_id=transcription_id,
                update_key=f"cb:{callback.id}",
            )
        except Exception as exc:
            await _handle_ai_callback_error(
                command_service,
                callback,
                exc,
                feature_label=feature_label,
                log_message=f"{log_prefix} chat_id={chat_id}",
                generic_toast=generic_toast,
            )

    return handler


def _register_ai_show_handlers(dp: Dispatcher, command_service: PlatformCommandService) -> None:
    variants = [
        ("summary:", "show_summary", "در حال آماده سازی خلاصه", "خلاصه", "Error showing summary for", "خطا در تولید خلاصه"),
        ("tasks:", "show_tasks", "در حال استخراج وظایف", "استخراج وظایف", "Error showing tasks for", "خطا در استخراج وظایف"),
        ("translation:", "show_translation_languages", "در حال بارگذاری", "نمایش زبان‌ها", "Error showing translation languages for", "خطا در نمایش زبان‌ها"),
    ]
    for prefix, method_name, toast, label, log_prefix, generic_toast in variants:
        dp.callback_query(F.data.startswith(prefix))(
            _ai_show_handler(
                command_service,
                method_name=method_name,
                toast=toast,
                feature_label=label,
                log_prefix=log_prefix,
                generic_toast=generic_toast,
            )
        )


def _register_translate_lang_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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


def _register_translate_cancel_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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
                message_id=str(callback.message.message_id),
                text="لغو شد ❌",
                markup=None,
            )
        except Exception:
            logger.debug('best-effort UI update failed; ignoring', exc_info=True)


def _register_ai_confirm_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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


def _register_ai_cancel_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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


def _register_check_ai_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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


def _register_nav_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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


def _register_show_plans_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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


def _register_open_app_handler(dp: Dispatcher, command_service: PlatformCommandService) -> None:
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



def build_dispatcher(
    command_service: PlatformCommandService,
    *,
    media_max_bytes: int,
    oversized_with_miniapp: bool = False,
    register_extra: Callable[[Dispatcher, PlatformCommandService], None] | None = None,
) -> Dispatcher:
    dp = Dispatcher()
    _register_message_handlers(dp, command_service)
    _register_task_callback_handlers(dp, command_service)
    _register_confirm_proceed_handler(dp, command_service)
    _register_confirm_cancel_handler(dp, command_service)
    _register_result_handlers(dp, command_service)
    _register_ai_show_handlers(dp, command_service)
    _register_translate_lang_handler(dp, command_service)
    _register_translate_cancel_handler(dp, command_service)
    _register_ai_confirm_handler(dp, command_service)
    _register_ai_cancel_handler(dp, command_service)
    _register_check_ai_handler(dp, command_service)
    _register_nav_handler(dp, command_service)
    _register_show_plans_handler(dp, command_service)
    _register_open_app_handler(dp, command_service)

    @dp.message(F.voice | F.audio | F.document | F.video_note)
    async def on_media(message: Message) -> None:
        await _process_media(
            command_service,
            message,
            max_upload_bytes=media_max_bytes,
            oversized_with_miniapp=oversized_with_miniapp,
        )

    if register_extra is not None:
        register_extra(dp, command_service)

    return dp
