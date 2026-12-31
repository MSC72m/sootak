"""Shared platform command/worker services for Telegram-clone adapters.

Extracted from the Bale implementation: one parameterized implementation
serves Bale and Telegram. Platform differences live in
:class:`PlatformCommandConfig` (MiniApp URL, confirmation flow, AI/purchase
in bot, download limits) and in thin per-platform subclasses.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from sootak.common.ids import new_id
from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
)
from sootak.modules.intelligence import TRANSLATION_LANGUAGES


logger = logging.getLogger(__name__)










if TYPE_CHECKING:
    from sootak.modules.clients.base.command_helpers import CommandServiceHost

    _HostBase = CommandServiceHost
else:
    _HostBase = object  # type: ignore[valid-type, assignment]


class AiToolsCommandMixin(_HostBase):
    """Extracted method cluster of PlatformCommandService (see command_service)."""

    async def show_summary(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        transcription_id = await self._resolve_transcription_id(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=update_key,
        )
        if not transcription_id:
            return
        await self._show_ai_confirmation(
            chat_id=chat_id,
            transcription_id=transcription_id,
            feature_type="summary",
            feature_label="خلاصه‌سازی",
        )


    async def show_tasks(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        transcription_id = await self._resolve_transcription_id(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=update_key,
        )
        if not transcription_id:
            return
        await self._show_ai_confirmation(
            chat_id=chat_id,
            transcription_id=transcription_id,
            feature_type="tasks",
            feature_label="استخراج وظایف",
        )


    async def show_translation_languages(
        self,
        *,
        chat_id: str,
        transcription_id: str | None = None,
        update_key: str | None = None,
    ) -> None:
        transcription_id = await self._resolve_transcription_id(
            chat_id=chat_id,
            transcription_id=transcription_id,
            update_key=update_key,
        )
        if not transcription_id:
            return
        rows = []
        row = []
        for code, name in TRANSLATION_LANGUAGES.items():
            row.append(
                DeliveryMarkupButton(label=name, action=f"translate_lang:{transcription_id}:{code}")
            )
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append(
            [DeliveryMarkupButton(label="❌ انصراف", action=f"translate_cancel:{transcription_id}")]
        )

        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text="زبان مقصد را انتخاب کنید:",
            markup=DeliveryMarkup(rows=rows),
        )


    async def _show_ai_confirmation(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        feature_type: str,
        feature_label: str,
        target_language: str | None = None,
    ) -> None:
        result = await self._check_balance_impl(
            delivery=self._adapter.delivery,
            chat_id=chat_id,
            cost_calculator=lambda bs: bs.calculate_ai_feature_cost(feature_type),
        )
        if result is None:
            return
        estimated_cost, current_balance, remaining_balance = result

        if remaining_balance < 0:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=(
                    f"هزینه {feature_label}: {estimated_cost:,} واحد اعتبار\n"
                    f"موجودی فعلی: {current_balance:,} واحد\n\n"
                    "⚠️ اعتبار کافی ندارید!\n"
                    "لطفاً ابتدا اعتبار خریداری کنید: /balance"
                ),
                markup=None,
            )
            return

        confirmation_id = new_id("aic")

        await self._adapter.state_store.set_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
            data={
                "feature_type": feature_type,
                "transcription_id": transcription_id,
                "target_language": target_language,
                "estimated_cost": estimated_cost,
            },
        )

        markup = DeliveryMarkup(
            rows=[
                [
                    DeliveryMarkupButton(label="✅ تایید", action=f"ai_confirm:{confirmation_id}"),
                    DeliveryMarkupButton(label="❌ لغو", action=f"ai_cancel:{confirmation_id}"),
                ],
            ]
        )

        text = (
            f"گزارش هزینه {feature_label}:\n"
            f"هزینه نهایی پس از تکمیل: {estimated_cost:,} واحد اعتبار\n"
            f"موجودی فعلی: {current_balance:,} واحد\n"
            f"موجودی پس از پردازش: {remaining_balance:,} واحد\n\n"
            "بعد از تایید، نتیجه به صورت خودکار ارسال می‌شود.\n"
            "آیا ادامه می‌دهید؟"
        )
        await self._adapter.delivery.send_message(chat_id=chat_id, text=text, markup=markup)


    def _ai_result_check_action(
        self,
        *,
        transcription_id: str,
        feature_type: str,
        target_language: str | None = None,
    ) -> str:
        action = f"check_ai:{transcription_id}:{feature_type}"
        if target_language:
            action += f":{target_language}"
        return action


    def _ai_feature_result_label(
        self, *, feature_type: str, target_language: str | None = None
    ) -> str:
        if feature_type == "summary":
            return "خلاصه"
        if feature_type == "tasks":
            return "وظایف"
        if feature_type == "translation":
            if target_language:
                lang_name = TRANSLATION_LANGUAGES.get(target_language, target_language)
                return f"ترجمه به {lang_name}"
            return "ترجمه"
        return "درخواست"


    def _result_receipt_markup(self, *, transcription_id: str, feature_type: str) -> DeliveryMarkup:
        redo_action = f"{feature_type}:{transcription_id}"
        return DeliveryMarkup(
            rows=[
                [
                    DeliveryMarkupButton(label="🔄 درخواست دوباره", action=redo_action),
                    # The target really is the status/details card — label it
                    # accordingly (it used to promise the text and show metadata).
                    DeliveryMarkupButton(
                        label="🔙 بازگشت به جزئیات", action=f"status:{transcription_id}"
                    ),
                ],
            ]
        )


    def _render_ai_failure_text(
        self,
        *,
        feature_label: str,
        error_code: str | None,
        error_message: str | None,
    ) -> str:
        if error_code == "invalid_model_output":
            return f"{feature_label} این بار با خطای پردازش مدل روبه‌رو شد. لطفاً دوباره تلاش کنید."
        if error_message:
            return f"{feature_label} ناموفق بود.\n\nجزئیات: {error_message}"
        return f"{feature_label} ناموفق بود. لطفاً دوباره تلاش کنید."


    async def _poll_and_send_ai_result(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        feature_type: str,
        target_language: str | None = None,
    ) -> bool:
        # Adaptive deadline: a long transcript's summary needs many serial LLM
        # section calls; a fixed 45s expired long before the work finished and
        # left the user manually re-polling despite the "خودکار می‌فرستم" promise.
        transcript_chars = 0
        try:
            t = await self._adapter.backend_api.get_transcription_status(
                transcription_id=transcription_id, chat_id=chat_id
            )
            _ = t
            transcript_chars = len(getattr(t, "partial_preview", None) or "")
        except Exception:
            logger.debug('best-effort UI update failed; ignoring', exc_info=True)
        base_timeout = max(1.0, self._config.ai_result_poll_timeout_sec)
        adaptive_timeout = min(600.0, base_timeout + transcript_chars / 50.0)
        deadline = asyncio.get_running_loop().time() + adaptive_timeout
        interval = max(0.5, self._config.ai_result_poll_interval_sec)
        feature_label = self._ai_feature_result_label(
            feature_type=feature_type, target_language=target_language
        )
        progress_msg_id = await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=f"⏳ {feature_label} در حال پردازش...",
            markup=None,
        )
        dot_count = 0
        while True:
            outcome = await self.check_ai_result(
                chat_id=chat_id,
                transcription_id=transcription_id,
                feature_type=feature_type,
                target_language=target_language,
                send_pending=False,
            )
            if outcome == "delivered":
                try:
                    await self._adapter.delivery.edit_message(
                        chat_id=chat_id,
                        message_id=progress_msg_id,
                        text=f"✅ {feature_label} آماده شد.",
                    )
                except Exception:
                    logger.debug('best-effort UI update failed; ignoring', exc_info=True)
                return True
            if outcome == "failed":
                # A backend/model failure must not be celebrated as success.
                try:
                    await self._adapter.delivery.edit_message(
                        chat_id=chat_id,
                        message_id=progress_msg_id,
                        text=f"❌ {feature_label} با خطا مواجه شد.",
                        markup=None,
                    )
                except Exception:
                    logger.debug('best-effort UI update failed; ignoring', exc_info=True)
                return False
            if asyncio.get_running_loop().time() >= deadline:
                check_action = self._ai_result_check_action(
                    transcription_id=transcription_id,
                    feature_type=feature_type,
                    target_language=target_language,
                )
                markup = DeliveryMarkup(
                    rows=[[DeliveryMarkupButton(label="بررسی نتیجه", action=check_action)]]
                )
                try:
                    await self._adapter.delivery.edit_message(
                        chat_id=chat_id,
                        message_id=progress_msg_id,
                        text=(
                            f"{feature_label} هنوز آماده نشده است (برای متن‌های طولانی بیشتر طول می‌کشد).\n"
                            "اگر خواستید، با دکمه زیر دوباره بررسی می‌کنم."
                        ),
                        markup=markup,
                    )
                except Exception:
                    logger.debug('best-effort UI update failed; ignoring', exc_info=True)
                return False
            dot_count = (dot_count + 1) % 4
            try:
                await self._adapter.delivery.edit_message(
                    chat_id=chat_id,
                    message_id=progress_msg_id,
                    text=f"⏳ {feature_label} در حال پردازش{'.' * dot_count}",
                )
            except Exception:
                logger.debug('best-effort UI update failed; ignoring', exc_info=True)
            await asyncio.sleep(interval)


    async def handle_ai_confirm(
        self,
        *,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        data = await self._adapter.state_store.get_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        if not data:
            # Expired ✅ tap: explicit feedback instead of a silent dead button.
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="⌛ این درخواست منقضی شده. از کارت نتیجه دوباره اقدام کن.",
                markup=None,
            )
            return

        await self._adapter.state_store.delete_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )

        transcription_id = data["transcription_id"]
        feature_type = data["feature_type"]
        target_language = data.get("target_language")

        try:
            if feature_type == "summary":
                await self._adapter.backend_api.create_summary(
                    transcription_id=transcription_id,
                    chat_id=chat_id,
                    style="short",
                )
            elif feature_type == "tasks":
                await self._adapter.backend_api.create_tasks(
                    transcription_id=transcription_id,
                    chat_id=chat_id,
                )
            elif feature_type == "translation":
                await self._adapter.backend_api.create_translation(
                    transcription_id=transcription_id,
                    chat_id=chat_id,
                    target_language=target_language or "en",
                )
            else:
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="نوع درخواست نامعتبر است.",
                    markup=None,
                )
                return
        except Exception:
            logger.exception(f"Failed to create AI run for chat_id={chat_id}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در ایجاد درخواست. لطفاً دوباره تلاش کنید.",
                markup=None,
            )
            return

        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                f"{self._ai_feature_result_label(feature_type=feature_type, target_language=target_language)} ثبت شد.\n"
                "در حال پردازش هستم و نتیجه را خودکار همینجا می‌فرستم."
            ),
            markup=None,
        )
        await self._poll_and_send_ai_result(
            chat_id=chat_id,
            transcription_id=transcription_id,
            feature_type=feature_type,
            target_language=target_language,
        )


    async def handle_ai_cancel(
        self,
        *,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        existed = await self._adapter.state_store.get_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        await self._adapter.state_store.delete_pending_confirmation(
            platform=self._platform,
            chat_id=chat_id,
            confirmation_id=confirmation_id,
        )
        # Acknowledge on the thread so the ✅/❌ buttons don't linger as
        # seemingly-live dead taps.
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "لغو شد ❌"
                if existed
                else "⌛ این درخواست منقضی شده. از کارت نتیجه دوباره اقدام کن."
            ),
            markup=None,
        )


    async def check_ai_result(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        feature_type: str,
        target_language: str | None = None,
        send_pending: bool = True,
    ) -> str:
        """Return "delivered" | "pending" | "failed" (three-state).

        A bool collapsed backend errors and unknown feature types into
        ``True`` (= delivered), so the poll loop celebrated failures with a
        green checkmark.
        """
        handlers = {
            "summary": (
                "get_summary_text",
                {"style": "short"},
                "خلاصه",
                "خلاصه هنوز آماده نشده است.",
            ),
            "tasks": (
                "get_tasks",
                {},
                "وظایف استخراج شده",
                "وظایف هنوز آماده نشده است.",
            ),
            "translation": (
                "get_translation_text",
                {"target_language": target_language or "en"},
                self._ai_feature_result_label(
                    feature_type="translation", target_language=target_language
                ),
                f"{self._ai_feature_result_label(feature_type='translation', target_language=target_language)} هنوز آماده نشده است.",
            ),
        }
        entry = handlers.get(feature_type)
        if not entry:
            await self._adapter.delivery.send_message(
                chat_id=chat_id, text="نوع درخواست نامعتبر است.", markup=None
            )
            return "failed"

        method_name, extra_kwargs, label_done, label_pending = entry
        try:
            api_method = getattr(self._adapter.backend_api, method_name)
            result = await api_method(
                transcription_id=transcription_id, chat_id=chat_id, **extra_kwargs
            )
        except Exception:
            logger.exception(f"Failed to check AI result for chat_id={chat_id}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در بررسی نتیجه. لطفاً دوباره تلاش کنید.",
                markup=None,
            )
            return "failed"

        if feature_type == "tasks":
            tasks_status, tasks, tasks_text, error_code, error_message = result
            if tasks_status == "completed":
                rendered = tasks_text or "\n".join(f"- {task}" for task in (tasks or []))
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=f"{label_done}:\n\n{rendered or 'موردی پیدا نشد.'}",
                    markup=self._result_receipt_markup(
                        transcription_id=transcription_id, feature_type=feature_type
                    ),
                )
                return "delivered"
            if tasks_status == "failed":
                retry_action = self._ai_result_check_action(
                    transcription_id=transcription_id,
                    feature_type=feature_type,
                    target_language=target_language,
                )
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=self._render_ai_failure_text(
                        feature_label=label_done,
                        error_code=error_code,
                        error_message=error_message,
                    ),
                    markup=DeliveryMarkup(
                        rows=[[DeliveryMarkupButton(label="بررسی دوباره", action=retry_action)]]
                    ),
                )
                return "failed"
        else:
            status, text, error_code, error_message = result
            if status == "completed" and not (text or "").strip():
                # A finished run with empty output is a failure the user must
                # hear about — it used to look eternally "not ready yet".
                status, error_code, error_message = "failed", "empty_output", None
            if status == "completed" and text:
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=f"{label_done}:\n\n{text}",
                    markup=self._result_receipt_markup(
                        transcription_id=transcription_id, feature_type=feature_type
                    ),
                )
                return "delivered"
            if status == "failed":
                retry_action = self._ai_result_check_action(
                    transcription_id=transcription_id,
                    feature_type=feature_type,
                    target_language=target_language,
                )
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=self._render_ai_failure_text(
                        feature_label=label_done,
                        error_code=error_code,
                        error_message=error_message,
                    ),
                    markup=DeliveryMarkup(
                        rows=[[DeliveryMarkupButton(label="بررسی دوباره", action=retry_action)]]
                    ),
                )
                return "failed"

        if not send_pending:
            return "pending"

        check_action = self._ai_result_check_action(
            transcription_id=transcription_id,
            feature_type=feature_type,
            target_language=target_language,
        )
        markup = DeliveryMarkup(
            rows=[[DeliveryMarkupButton(label="بررسی دوباره", action=check_action)]]
        )
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=label_pending,
            markup=markup,
        )
        return "pending"


    async def handle_translation_language_selected(
        self,
        *,
        chat_id: str,
        transcription_id: str,
        lang: str,
    ) -> None:
        lang_name = TRANSLATION_LANGUAGES.get(lang, lang)
        await self._show_ai_confirmation(
            chat_id=chat_id,
            transcription_id=transcription_id,
            feature_type="translation",
            feature_label=f"ترجمه به {lang_name}",
            target_language=lang,
        )
