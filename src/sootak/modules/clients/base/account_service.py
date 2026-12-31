"""Shared platform command/worker services for Telegram-clone adapters.

Extracted from the Bale implementation: one parameterized implementation
serves Bale and Telegram. Platform differences live in
:class:`PlatformCommandConfig` (MiniApp URL, confirmation flow, AI/purchase
in bot, download limits) and in thin per-platform subclasses.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy import select

from sootak.app.bootstrap.billing_adapters import (
    build_billing_service,
    build_plan_repository,
    build_subscription_repository,
)
from sootak.modules.clients.base.command_helpers import (
    SUPPORT_CONTACT,
    _PENDING_TRANSCRIPTION_PREFIX,
)
from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
)
from sootak.modules.clients.base.formatter import (
    plan_name_persian as _plan_name_persian,
)
from sootak.modules.transcription.infrastructure.models import UserModel
from sootak.platform.db.session import get_async_session


logger = logging.getLogger(__name__)










if TYPE_CHECKING:
    from sootak.modules.clients.base.command_helpers import CommandServiceHost

    _HostBase = CommandServiceHost
else:
    _HostBase = object  # type: ignore[valid-type, assignment]


class AccountCommandMixin(_HostBase):
    """Extracted method cluster of PlatformCommandService (see command_service)."""

    async def _grant_welcome_credits_if_needed(self, *, chat_id: str) -> None:
        """Grant welcome credits to a user, exactly once.

        Exactly-once is guaranteed by the deterministic ledger idempotency key
        (``welcome:{user_id}``) enforced atomically in the billing service — NOT
        by a check-then-set on ``users.welcome_credits_granted`` (which raced
        under concurrent ``/start`` updates; see BUG-08). We always call the
        idempotent grant and use its return value (``None`` when already granted)
        to decide whether to send the one-time welcome message.
        """
        user_id = self._platform_user_id(chat_id)

        async for session in get_async_session():
            try:
                # Ensure the user row exists (FK target for the balance/ledger).
                result = await session.execute(select(UserModel).where(UserModel.id == user_id))
                user = result.scalar_one_or_none()

                if user is None:
                    user = UserModel(
                        id=user_id,
                        preferred_language="fa",
                        is_active=True,
                        welcome_credits_granted=False,
                    )
                    session.add(user)
                    await session.commit()
                    await session.refresh(user)

                # Idempotent grant: relies on the unique ledger idempotency_key,
                # not a prior read. Returns None when already granted for this user.
                billing_service = build_billing_service(session)
                balance = await billing_service.grant_welcome_credits(user_id)
                if balance is None:
                    return

                # Best-effort UX flag (money correctness does not depend on it).
                if not user.welcome_credits_granted:
                    user.welcome_credits_granted = True
                    await session.commit()

                # Send welcome message
                welcome_amount = self._settings.billing_welcome_credits
                cost_per_minute = self._settings.billing_transcription_cost_per_minute
                equivalent_minutes = welcome_amount / cost_per_minute if cost_per_minute > 0 else 0

                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=(
                        f"🎁 اعتبار هدیه!\n\n"
                        f"به شما {welcome_amount:,} واحد اعتبار هدیه داده شد.\n"
                        f"معادل {equivalent_minutes:.0f} دقیقه رونویسی رایگان!\n\n"
                        f"برای مشاهده موجودی: /balance\n"
                        f"برای خرید اعتبار بیشتر: /plans"
                    ),
                    markup=None,
                )

                logger.info(f"Welcome credits granted to user: {user_id}")
            except Exception as exc:
                logger.error(f"Error granting welcome credits: {exc}")


    async def settings(self, *, chat_id: str) -> None:
        # /settings stays functional for users who type it, but it is no longer
        # advertised on the main keyboard (an advertised dead-end erodes trust).
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "⚙️ تنظیمات\n\n"
                "فعلاً همین امکانات در دسترسه:\n"
                "• زبان پیش‌فرض رونویسی خودکار تشخیص داده می‌شه.\n"
                "• اعلان‌های اعتبار به‌صورت خودکار ارسال می‌شن.\n\n"
                f"پیشنهادی برای نسخه‌های بعدی؟ بهمون بگو: {SUPPORT_CONTACT}"
            ),
            markup=None,
        )


    async def privacy(self, *, chat_id: str) -> None:
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=(
                "🔒 حریم خصوصی\n\n"
                "• فایل‌های صوتی فقط برای رونویسی پردازش می‌شن و متنشون فقط به خودت تحویل داده می‌شه.\n"
                "• فایل خام بعد از ۷ روز و خروجی‌ها بعد از ۳۰ روز به‌صورت خودکار حذف می‌شن.\n"
                "• محتوای پیام‌هات برای تبلیغات یا فروش به هیچ شخص ثالثی استفاده نمی‌شه.\n\n"
                f"سوالی دارید؟ {SUPPORT_CONTACT}"
            ),
            markup=None,
        )


    async def balance(self, *, chat_id: str) -> None:
        """Handle /balance command (billing read; purchase lives in MiniApp)."""
        user_id = self._platform_user_id(chat_id)
        try:
            async for session in get_async_session():
                billing_service = build_billing_service(session)
                subscription_repo = build_subscription_repository(session)
                plan_repo = build_plan_repository(session)
                balance_info = await billing_service.get_credit_balance(user_id)
                subscription = await subscription_repo.get_user_subscription(user_id)
                plan_name = "رایگان"
                expiration_text = ""
                current_subscription = bool(
                    subscription and (subscription.is_active() or subscription.is_in_grace_period())
                )
                if current_subscription and subscription is not None:
                    plan = await plan_repo.get_plan(subscription.plan_id)
                    if plan:
                        plan_name = _plan_name_persian(plan.tier.value)
                    if subscription.expires_at:
                        expiration_text = (
                            f"\nتاریخ انقضا: {subscription.expires_at.strftime('%Y/%m/%d')}"
                        )
                spendability_text = (
                    "✅ اعتبار شما قابل استفاده است."
                    if current_subscription
                    else "🔒 اعتبار شما محفوظ است اما تا فعال‌سازی/تمدید پلن قابل استفاده نیست"
                )
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text=(
                        "💰 موجودی اعتبار شما\n\n"
                        f"🪙 اعتبار: {balance_info['available_credits']:,} واحد\n"
                        f"⏱ معادل: {balance_info['equivalent_minutes']:.1f} دقیقه\n\n"
                        f"📦 پلن فعلی: {plan_name}{expiration_text}\n\n"
                        f"{spendability_text}"
                    ),
                    markup=DeliveryMarkup(
                        rows=[
                            [DeliveryMarkupButton(label="📊 داشبورد", action="open_app:balance")],
                            [
                                DeliveryMarkupButton(
                                    label="📦 مشاهده پلن‌ها", action="open_app:plans"
                                )
                            ],
                        ]
                    ),
                )
                return
        except Exception as exc:
            logger.error(f"Error handling balance command: {exc}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در دریافت موجودی. لطفا بعدا تلاش کنید.",
                markup=None,
            )


    async def app(self, *, chat_id: str) -> None:
        await self.open_app_view(chat_id=chat_id)


    async def open_app_view(
        self,
        *,
        chat_id: str,
        view: str | None = None,
        transcription_id: str | None = None,
    ) -> None:
        miniapp_url = self._miniapp_url(
            chat_id=chat_id, view=view, transcription_id=transcription_id
        )
        if not miniapp_url:
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="مینی‌اپ هنوز فعال نشده است.",
                markup=None,
            )
            return
        if view == "balance":
            heading = "💰 برای مشاهده موجودی و تاریخچه، داشبورد را باز کنید:"
        elif view == "plans":
            heading = "📦 برای مشاهده و خرید پلن‌ها، داشبورد را باز کنید:"
        elif view == "transactions":
            heading = "📊 برای مشاهده تراکنش‌ها، داشبورد را باز کنید:"
        else:
            heading = "📱 برای باز کردن داشبورد کامل:"
        # PlatformDelivery renders http actions as URL buttons; the link is
        # also in the text for plain/recording deliveries.
        await self._adapter.delivery.send_message(
            chat_id=chat_id,
            text=f"{heading}\n\n🚀 {miniapp_url}",
            markup=DeliveryMarkup(
                rows=[[DeliveryMarkupButton(label="📱 باز کردن اپلیکیشن", action=miniapp_url)]]
            ),
        )


    def _miniapp_url(
        self, *, chat_id: str, view: str | None = None, transcription_id: str | None = None
    ) -> str:
        base_url = self._config.miniapp_url.strip()
        if not base_url:
            return ""
        params = [f"user_id={chat_id}"]
        if view:
            params.append(f"view={view}")
        resolved_tid = transcription_id
        if resolved_tid and resolved_tid.startswith(_PENDING_TRANSCRIPTION_PREFIX):
            resolved_tid = None
        if resolved_tid:
            params.append(f"transcription_id={resolved_tid}")
        separator = "&" if "?" in base_url else "?"
        return f"{base_url}{separator}{'&'.join(params)}"


    async def plans(self, *, chat_id: str) -> None:
        """Handle /plans — prices only; purchase deep-links to the MiniApp.

        Bale overrides this with its in-bot purchase flow.
        """
        try:
            async for session in get_async_session():
                plan_repo = build_plan_repository(session)
                plans = await plan_repo.get_all_active_plans()
                if not plans:
                    await self._adapter.delivery.send_message(
                        chat_id=chat_id,
                        text="در حال حاضر پلنی موجود نیست. لطفا بعدا تلاش کنید.",
                        markup=None,
                    )
                    return
                parts = ["📦 پلن‌های موجود\n"]
                for plan in sorted(plans, key=lambda p: p.credits):
                    cost_per_minute = self._settings.billing_transcription_cost_per_minute
                    equivalent_minutes = (
                        plan.credits / cost_per_minute if cost_per_minute > 0 else 0
                    )
                    features = plan.features or {}
                    ai_enabled = features.get("ai_features_enabled", False)
                    parts.append(
                        f"\n🏷 پلن {_plan_name_persian(plan.tier.value)}\n"
                        f"💰 قیمت: {plan.price.amount:,} تومان\n"
                        f"🪙 اعتبار: {plan.credits:,} واحد\n"
                        f"⏱ معادل: حدود {equivalent_minutes:.0f} دقیقه رونویسی\n"
                        + (
                            "✨ ویژگی‌های هوش مصنوعی: فعال ✅\n"
                            if ai_enabled
                            else "✨ ویژگی‌های هوش مصنوعی: ندارد\n"
                        )
                    )
                parts.append("\nبرای خرید یا شارژ، مینی‌اپ سوتک را باز کنید:")
                markup = DeliveryMarkup(
                    rows=[
                        [DeliveryMarkupButton(label="📱 خرید در مینی‌اپ", action="open_app:plans")],
                    ]
                )
                miniapp_url = self._config.miniapp_url.strip()
                if miniapp_url:
                    markup.rows[0][0] = DeliveryMarkupButton(
                        label="📱 خرید در مینی‌اپ", action=miniapp_url
                    )
                    parts.append(f"\n🚀 {miniapp_url}")
                await self._adapter.delivery.send_message(
                    chat_id=chat_id,
                    text="".join(parts),
                    markup=markup,
                )
                return
        except Exception as exc:
            logger.error(f"Error handling plans command: {exc}")
            await self._adapter.delivery.send_message(
                chat_id=chat_id,
                text="خطا در دریافت پلن‌ها. لطفا بعدا تلاش کنید.",
                markup=None,
            )


    async def open_app(self, *, chat_id: str, update_key: str | None = None) -> None:
        if not await self._claim_update(update_key=update_key):
            return
        await self.app(chat_id=chat_id)
