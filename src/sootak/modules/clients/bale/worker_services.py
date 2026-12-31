import asyncio
from datetime import UTC, datetime
import hashlib
import inspect
import io
import logging
import os
import tempfile
from typing import TYPE_CHECKING, Any, cast

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from sqlalchemy import select

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.audio_chunking.ffmpeg_analysis import probe_media_duration
from sootak.modules.billing.domain.entities import (
    DowngradeNotAllowedError,
    SubscriptionRequiredError,
)
from sootak.modules.clients.bale.formatter import (
    _WELCOME_TEXT,
    BaleNavFormatter,
    BaleStatusFormatter,
    reply_keyboard,
)
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.base.contracts import (
    AdapterDeliveryPort,
    AdapterStateStorePort,
    DeliveryMarkup,
    DeliveryMarkupButton,
    HistoryItemSummary,
    NavPageType,
    RequestStage,
    RequestStatusView,
    display_progress,
)
from sootak.modules.clients.base.ingest import BaseAdapterIngestService
from sootak.modules.clients.base.state_store import RedisAdapterStateStore
from sootak.modules.intelligence import TRANSLATION_LANGUAGES
from sootak.modules.transcription.application.contracts import (
    QueuePublisherPort,
    TranscriptionRepository,
)
from sootak.modules.transcription.domain.enums import TranscriptionStatus
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.modules.transcription.infrastructure.models import UserModel
from sootak.platform.container.billing_adapters import (
    build_billing_service,
    build_payment_service,
    build_plan_repository,
    build_subscription_repository,
)
from sootak.platform.container.providers import get_publisher
from sootak.platform.db.session import get_async_session
from sootak.platform.metrics.store import get_metrics_store


logger = logging.getLogger(__name__)


from sootak.modules.clients.base.command_service import (
    SUPPORT_CONTACT,
    IngestUserNotifiedError,
    PlatformCommandConfig,
    PlatformCommandService,
    PlatformDeliveryWorkerService,
    PlatformMediaIngestWorkerService,
    PlatformOrchestrateWorkerService,
    _check_balance,
    _is_pending_transcription_id,
    _plan_name_persian,
    send_chunked_text,
)
from sootak.modules.clients.base.publisher import PlatformQueuePublisher


__all__ = [
    "SUPPORT_CONTACT",
    "BaleCommandService",
    "BaleDeliveryWorkerService",
    "BaleMediaIngestWorkerService",
    "BaleOrchestrateWorkerService",
    "IngestUserNotifiedError",
    "send_chunked_text",
]


def _bale_config() -> PlatformCommandConfig:
    settings = get_settings()
    return PlatformCommandConfig(
        platform="bale",
        miniapp_url=settings.bale_miniapp_url,
        require_confirmation=True,
        ai_in_bot=True,
        in_bot_purchase=True,
        confirmation_timeout_sec=settings.bale_confirmation_timeout_sec,
        delivery_flush_interval_sec=settings.bale_delivery_flush_interval_sec,
        delivery_flush_claim_ttl_sec=settings.bale_delivery_flush_claim_ttl_sec,
        ai_result_poll_interval_sec=settings.bale_ai_result_poll_interval_sec,
        ai_result_poll_timeout_sec=settings.bale_ai_result_poll_timeout_sec,
        media_download_timeout_sec=settings.bale_media_download_timeout_sec,
        media_download_retries=settings.bale_media_download_retries,
        media_ingest_failure_cause=FailureCause.BALE_MEDIA_INGEST_FAILED,
    )


class BaleOrchestrateWorkerService(PlatformOrchestrateWorkerService):
    pass


class BaleDeliveryWorkerService(PlatformDeliveryWorkerService):
    def __init__(self, *, adapter: BaleAdapterService | None = None) -> None:
        super().__init__(adapter=adapter or BaleAdapterService(), config=_bale_config())


class BaleCommandService(PlatformCommandService):
    def __init__(
        self,
        *,
        adapter: BaleAdapterService | None = None,
        publisher: Any | None = None,
    ) -> None:
        super().__init__(
            adapter=adapter or BaleAdapterService(),
            config=_bale_config(),
            publisher=PlatformQueuePublisher.from_legacy("bale", publisher or get_publisher()),
        )

    async def _check_balance_impl(self, **kwargs: Any) -> Any:
        # Resolved via this module's globals so tests can monkeypatch
        # ``sootak.modules.clients.bale.worker_services._check_balance``.
        kwargs.setdefault("platform", "bale")
        return await _check_balance(**kwargs)

    async def plans(self, *, chat_id: str) -> None:
        """Handle /plans command."""
        from sootak.modules.clients.bale.commands.plans import handle_plans_command

        async for session in get_async_session():
            try:
                await handle_plans_command(
                    chat_id=chat_id,
                    user_id=self._platform_user_id(chat_id),
                    delivery=self._adapter.delivery,
                    session=session,
                )
            except Exception as exc:
                logger.error(f"Error handling plans command: {exc}")
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="خطا در دریافت پلن‌ها. لطفا بعدا تلاش کنید.",
                    markup=None,
                )

    async def show_purchase_options(self, *, chat_id: str) -> None:
        """Alias for the plans listing (entry point of the in-bot purchase flow)."""
        await self.plans(chat_id=chat_id)

    async def choose_payment_method(self, *, chat_id: str, plan_id: str) -> None:
        """Present payment-method choices (Zarinpal link vs Bale wallet) for a plan.

        This is the first purchase step: the user has picked a plan and now
        chooses how to pay. No transaction is created yet — that happens once a
        concrete method is selected (see :meth:`purchase_plan_zarinpal` /
        :meth:`purchase_plan_bale_wallet`).
        """
        async for session in get_async_session():
            try:
                plan = await build_plan_repository(session).get_plan(plan_id)
            except Exception as exc:
                logger.error(f"Error loading plan {plan_id} for purchase: {exc}")
                plan = None

            if plan is None:
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="پلن انتخاب‌شده یافت نشد. لطفاً دوباره از /plans انتخاب کنید.",
                    markup=None,
                )
                return

            plan_name = _plan_name_persian(plan.tier.value)
            text = (
                f"🛒 خرید پلن {plan_name}\n"
                f"💰 مبلغ: {plan.price.amount:,} تومان\n"
                f"🪙 اعتبار: {plan.credits:,} واحد\n\n"
                "روش پرداخت را انتخاب کنید:"
            )
            markup = DeliveryMarkup(
                rows=[
                    [DeliveryMarkupButton(label="💳 پرداخت با زرین‌پال", action=f"pay_zp:{plan_id}")],
                    [DeliveryMarkupButton(label="👛 پرداخت با کیف پول بله", action=f"pay_bw:{plan_id}")],
                ]
            )
            await self._adapter.delivery.send_message(chat_id=chat_id, text=text, markup=markup)
            return

    async def show_topups(self, *, chat_id: str) -> None:
        """Offer configured top-up packs only while credits are spendable."""
        async for session in get_async_session():
            try:
                subscription = await build_subscription_repository(session).get_user_subscription(self._platform_user_id(chat_id))
                if subscription is None or not (subscription.is_active() or subscription.is_in_grace_period()):
                    raise SubscriptionRequiredError("subscription required")
                options = get_settings().billing_top_up_options
            except SubscriptionRequiredError:
                await self._adapter.delivery.send_message(chat_id=chat_id, text="برای خرید اعتبار ابتدا باید پلن فعال یا در دوره مهلت داشته باشید. لطفاً از /plans پلن تهیه یا تمدید کنید.", markup=None)
                return
            # Price shown directly on the button — previously it appeared only
            # after selection, forcing a tap just to learn the cost.
            rows = [
                [
                    DeliveryMarkupButton(
                        label=f"{credits:,} اعتبار — {options[credits]:,} تومان",
                        action=f"topup:{credits}",
                    )
                ]
                for credits in sorted(options)
            ]
            await self._adapter.delivery.send_message(chat_id=chat_id, text="🪙 بسته اعتبار موردنظر رو انتخاب کن:", markup=DeliveryMarkup(rows=rows))

    async def choose_topup_payment_method(self, *, chat_id: str, credits: int) -> None:
        options = get_settings().billing_top_up_options
        if credits not in options:
            await self._adapter.delivery.send_message(chat_id=chat_id, text="بسته اعتبار انتخاب‌شده معتبر نیست.", markup=None)
            return
        async for session in get_async_session():
            try:
                subscription = await build_subscription_repository(session).get_user_subscription(self._platform_user_id(chat_id))
                if subscription is None or not (subscription.is_active() or subscription.is_in_grace_period()):
                    raise SubscriptionRequiredError("subscription required")
            except SubscriptionRequiredError:
                await self._adapter.delivery.send_message(chat_id=chat_id, text="برای شارژ اعتبار ابتدا پلن خود را فعال یا تمدید کنید: /plans", markup=None)
                return
        await self._adapter.delivery.send_message(chat_id=chat_id, text=f"شارژ {credits:,} اعتبار ({options[credits]:,} تومان)\nروش پرداخت را انتخاب کنید:", markup=DeliveryMarkup(rows=[[DeliveryMarkupButton(label="💳 زرین‌پال", action=f"topup_zp:{credits}")], [DeliveryMarkupButton(label="👛 کیف پول بله", action=f"topup_bw:{credits}")]]))

    async def purchase_topup_zarinpal(self, *, chat_id: str, credits: int) -> None:
        async for session in get_async_session():
            try:
                result = await build_payment_service(session).initiate_zarinpal_top_up(self._platform_user_id(chat_id), credits)
            except SubscriptionRequiredError:
                await self._adapter.delivery.send_message(chat_id=chat_id, text="برای شارژ اعتبار ابتدا پلن خود را فعال یا تمدید کنید: /plans", markup=None)
                return
            except Exception:
                logger.exception("top-up zarinpal initiation failed")
                await self._adapter.delivery.send_message(chat_id=chat_id, text="خطا در ایجاد لینک شارژ اعتبار.", markup=None)
                return
            await self._adapter.delivery.send_message(chat_id=chat_id, text=f"لینک پرداخت شارژ اعتبار:\n💳 {result['payment_url']}", markup=None)

    async def purchase_topup_bale_wallet(self, *, chat_id: str, credits: int) -> None:
        from sootak.modules.billing.infrastructure.payment_adapters import BaleWalletAdapter
        async for session in get_async_session():
            try:
                bot = getattr(self._adapter.delivery, "bot", None)
                await build_payment_service(session, bale_wallet_adapter=BaleWalletAdapter(bot=bot) if bot else None).initiate_bale_wallet_top_up(self._platform_user_id(chat_id), int(chat_id), credits)
            except SubscriptionRequiredError:
                await self._adapter.delivery.send_message(chat_id=chat_id, text="برای شارژ اعتبار ابتدا پلن خود را فعال یا تمدید کنید: /plans", markup=None)
                return
            except Exception:
                logger.exception("top-up bale wallet initiation failed")
                await self._adapter.delivery.send_message(chat_id=chat_id, text="خطا در ارسال فاکتور شارژ اعتبار.", markup=None)
                return
            await self._adapter.delivery.send_message(chat_id=chat_id, text="👛 فاکتور شارژ اعتبار ارسال شد. آن را پرداخت کنید.", markup=None)

    async def purchase_plan_zarinpal(self, *, chat_id: str, plan_id: str) -> None:
        """Initiate a Zarinpal payment for ``plan_id`` and deliver the payment link.

        Calls :class:`PaymentService` to create a real transaction and obtain the
        gateway payment URL, then sends it to the chat as a tappable link (the
        Bale delivery layer cannot render URL buttons).
        """
        user_id = self._platform_user_id(chat_id)
        async for session in get_async_session():
            payment_service = build_payment_service(session)
            try:
                result = await payment_service.initiate_zarinpal_payment(user_id, plan_id)
            except DowngradeNotAllowedError:
                await self._adapter.delivery.send_message(chat_id=chat_id, text="کاهش پلن ممکن نیست؛ پلن فعلی را تمدید یا ارتقا دهید.", markup=None)
                return
            except Exception as exc:
                logger.error(f"Zarinpal purchase initiation failed for {user_id}/{plan_id}: {exc}")
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="خطا در ایجاد لینک پرداخت. لطفاً بعداً دوباره تلاش کنید.",
                    markup=None,
                )
                return

            if result.get("reused"):
                await self._adapter.delivery.send_message(chat_id=chat_id, text="⚠️ یه پرداخت نیمه‌تمام برای این پلن داری.\n\nپرداخت قبلی رو کامل کن یا چند دقیقه صبر کن تا خودکار لغو بشه و دوباره تلاش کن.")
                return
            payment_url = result.get("payment_url")
            if not payment_url:
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="در حال حاضر امکان پرداخت با زرین‌پال وجود ندارد. لطفاً بعداً تلاش کنید.",
                    markup=None,
                )
                return

            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=(
                    "✅ لینک پرداخت زرین‌پال ایجاد شد.\n\n"
                    "برای تکمیل خرید، روی لینک زیر بزنید:\n"
                    f"💳 {payment_url}\n\n"
                    "پس از پرداخت موفق، اعتبار شما به‌صورت خودکار شارژ می‌شود."
                ),
                markup=None,
            )
            return

    async def purchase_plan_bale_wallet(self, *, chat_id: str, plan_id: str) -> None:
        """Initiate a Bale wallet payment for ``plan_id`` (sends an in-bot invoice).

        The invoice is delivered by the Bale wallet gateway adapter through the
        Bale bot API; here we create the transaction via :class:`PaymentService`
        and confirm the invoice was sent.
        """
        from sootak.modules.billing.infrastructure.payment_adapters import BaleWalletAdapter

        user_id = self._platform_user_id(chat_id)
        bot = getattr(self._adapter.delivery, "bot", None)
        bale_wallet_adapter = BaleWalletAdapter(bot=bot) if bot is not None else None

        async for session in get_async_session():
            payment_service = build_payment_service(
                session, bale_wallet_adapter=bale_wallet_adapter
            )
            try:
                await payment_service.initiate_bale_wallet_payment(
                    user_id=user_id,
                    chat_id=int(chat_id),
                    plan_id=plan_id,
                )
            except DowngradeNotAllowedError:
                await self._adapter.delivery.send_message(chat_id=chat_id, text="کاهش پلن ممکن نیست؛ پلن فعلی را تمدید یا ارتقا دهید.", markup=None)
                return
            except Exception as exc:
                logger.error(f"Bale wallet purchase initiation failed for {user_id}/{plan_id}: {exc}")
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="خطا در ارسال فاکتور کیف پول بله. لطفاً بعداً دوباره تلاش کنید.",
                    markup=None,
                )
                return

            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text=(
                    "👛 فاکتور پرداخت کیف پول بله ارسال شد.\n"
                    "برای تکمیل خرید، فاکتور بالا را پرداخت کنید."
                ),
                markup=None,
            )
            return

    async def handle_pre_checkout_query(self, pre_checkout_query) -> None:
        """Handle a Bale pre-checkout query, answering it EXACTLY ONCE.

        Single responsibility (P0 double-answer fix): ``PaymentService`` only
        VALIDATES the transaction and returns an approve/reject bool; this
        handler is the SOLE place that answers the pre-checkout query. A Bale
        pre-checkout may be answered only once within a ~10s window, so we keep
        validation to a single fast DB lookup and issue exactly one
        ``answer(...)`` call — never two. Completion/crediting happens later on
        the ``successful_payment`` callback.
        """
        from sootak.modules.billing.infrastructure.payment_adapters import BaleWalletAdapter

        query_data = {
            "id": pre_checkout_query.id,
            "from_user": pre_checkout_query.from_user,
            "currency": pre_checkout_query.currency,
            "total_amount": pre_checkout_query.total_amount,
            "invoice_payload": pre_checkout_query.invoice_payload,
        }

        # Wire the Bale wallet gateway to the live bot (same pattern as
        # ``purchase_plan_bale_wallet``). Without it, PaymentService cannot find
        # the ``bale_wallet`` gateway and auto-REJECTS the payment (Req 7.1).
        bot = getattr(self._adapter.delivery, "bot", None)
        bale_wallet_adapter = BaleWalletAdapter(bot=bot) if bot is not None else None

        # Step 1: validate quickly (fast DB lookup only, no network call) and
        # decide approve/reject. Any validation error fails closed (reject).
        approved = False
        error_message = "پرداخت تأیید نشد. لطفاً دوباره تلاش کنید."
        async for session in get_async_session():
            payment_service = build_payment_service(
                session, bale_wallet_adapter=bale_wallet_adapter
            )
            try:
                approved = await payment_service.handle_pre_checkout_query(query_data)
            except Exception as exc:
                logger.error(f"Error validating pre-checkout query: {exc}")
                approved = False
                error_message = "خطا در پردازش پرداخت"

        # Step 2: answer the pre-checkout query EXACTLY ONCE, based on the
        # decision. This is the only answer sent to Bale for this query.
        try:
            if approved:
                await pre_checkout_query.answer(ok=True)
            else:
                await pre_checkout_query.answer(ok=False, error_message=error_message)
            logger.info(f"Pre-checkout query answered exactly once: approved={approved}")
        except Exception as exc:
            logger.error(f"Failed to answer pre-checkout query: {exc}")

    async def handle_successful_payment(self, chat_id: str, payment) -> None:
        """Handle successful payment from Bale Wallet."""
        from sootak.modules.billing.infrastructure.payment_adapters import BaleWalletAdapter

        payment_data = {
            "invoice_payload": payment.invoice_payload,
            "telegram_payment_charge_id": payment.telegram_payment_charge_id,
            "provider_payment_charge_id": payment.provider_payment_charge_id,
            "total_amount": payment.total_amount,
            "currency": payment.currency,
        }

        # Wire the Bale wallet gateway to the live bot (same pattern as
        # ``purchase_plan_bale_wallet``). Without it, PaymentService cannot find
        # the ``bale_wallet`` gateway and a paid charge would never credit the user.
        bot = getattr(self._adapter.delivery, "bot", None)
        bale_wallet_adapter = BaleWalletAdapter(bot=bot) if bot is not None else None

        async for session in get_async_session():
            payment_service = build_payment_service(
                session, bale_wallet_adapter=bale_wallet_adapter
            )
            try:
                result = await payment_service.handle_successful_payment(payment_data)
                # Redact gateway charge ids: they are bearer-like refund
                # capabilities and must not land verbatim in service logs.
                safe_result = {
                    k: (v[:6] + "…(redacted)" if isinstance(v, str) and "charge_id" in k and v else v)
                    for k, v in result.items()
                }
                logger.info(f"Payment completed: {safe_result}")

                if result.get("status") == "already_completed":
                    # A duplicate successful_payment (re-tap on a paid invoice)
                    # previously vanished silently — the user had no idea
                    # whether they'd been charged twice.
                    await self._adapter.delivery.send_message(
                        chat_id=chat_id,
                        text="✅ این پرداخت قبلاً ثبت شده و اعتبارش اضافه شده. نگران چیزی نباش!",
                        markup=None,
                    )
                    return
                completion = result.get("completion") or {}
                kind = completion.get("kind")
                tier = completion.get("tier")
                completion_action = completion.get("action")
                action = {"activated": "فعال شد", "renewed": "تمدید شد", "upgraded": "ارتقا یافت"}.get(str(completion_action or ""), "فعال شد")
                subject = "شارژ اعتبار" if kind == "top_up" else f"پلن {_plan_name_persian(tier or '')} {action}"
                expiry = completion.get("expires_at")
                expiry_text = ""
                if expiry:
                    try:
                        from datetime import datetime as _dt

                        parsed = (
                            _dt.fromisoformat(expiry) if isinstance(expiry, str) else expiry
                        )
                        expiry_text = f"\n📅 اعتبار پلن تا: {parsed.strftime('%Y/%m/%d')}"
                    except (TypeError, ValueError):
                        expiry_text = f"\n📅 اعتبار پلن تا: {expiry}"
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=(f"🎉 پرداخت با موفقیت انجام شد؛ {subject}.\n"
                          f"🪙 اعتبار افزوده: {completion.get('credits_added', 0):,} واحد\n"
                          f"💰 موجودی قابل استفاده: {completion.get('new_available_balance', 0):,} واحد"
                          f"{expiry_text}\n\n"
                          f"مشکلی پیش اومد؟ {SUPPORT_CONTACT}"),
                    markup=None,
                )
            except Exception as exc:
                logger.error(f"Error in payment handler: {exc}")
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="❌ خطا در ثبت پرداخت. لطفا با پشتیبانی تماس بگیرید.",
                    markup=None,
                )
                # Do NOT re-raise — the user already saw the error message,
                # and re-raising causes double-logging and false error propagation.

    async def balance(self, *, chat_id: str) -> None:
        """Handle /balance command."""
        from sootak.modules.clients.bale.commands.balance import handle_balance_command

        async for session in get_async_session():
            try:
                await handle_balance_command(
                    chat_id=chat_id,
                    user_id=self._platform_user_id(chat_id),
                    delivery=self._adapter.delivery,
                    session=session,
                )
            except Exception as exc:
                logger.error(f"Error handling balance command: {exc}")
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="خطا در دریافت موجودی. لطفا بعدا تلاش کنید.",
                    markup=None,
                )

    async def app(self, *, chat_id: str) -> None:
        """Handle /app command."""
        from sootak.modules.clients.bale.commands.app import handle_app_command

        try:
            await handle_app_command(
                chat_id=chat_id,
                user_id=self._platform_user_id(chat_id),
                delivery=self._adapter.delivery,
                state_store=self._adapter.state_store,
                view=None,
                transcription_id=None,
            )
        except Exception as exc:
            logger.error(f"Error handling app command: {exc}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در باز کردن داشبورد. لطفا بعدا تلاش کنید.",
                markup=None,
            )

    async def open_app_view(
        self, *, chat_id: str, view: str | None = None, transcription_id: str | None = None
    ) -> None:
        """Open the mini app deep-linked to a specific ``view`` (balance/plans/...)."""
        from sootak.modules.clients.bale.commands.app import handle_app_command

        try:
            await handle_app_command(
                chat_id=chat_id,
                user_id=self._platform_user_id(chat_id),
                delivery=self._adapter.delivery,
                state_store=self._adapter.state_store,
                view=view,
                transcription_id=transcription_id,
            )
        except Exception as exc:
            logger.error(f"Error opening app view {view}: {exc}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در باز کردن داشبورد. لطفا بعدا تلاش کنید.",
                markup=None,
            )



class BaleMediaIngestWorkerService(PlatformMediaIngestWorkerService):
    def __init__(
        self,
        *,
        command_service: BaleCommandService | None = None,
        adapter: BaleAdapterService | None = None,
    ) -> None:
        resolved_adapter = adapter or BaleAdapterService()
        super().__init__(
            command_service=command_service or BaleCommandService(adapter=resolved_adapter),
            adapter=resolved_adapter,
        )
