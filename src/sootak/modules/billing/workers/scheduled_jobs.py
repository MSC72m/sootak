"""Scheduled jobs for billing maintenance tasks."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
import logging
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.bootstrap.providers import get_publisher
from sootak.common.clock import ClockPort, SystemClock
from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.billing.domain.enums import CreditSource, SubscriptionStatus
from sootak.modules.billing.infrastructure.models import (
    AuthTokenModel,
    CreditBalanceModel,
    CreditExpirationModel,
    CreditLedgerModel,
    SubscriptionModel,
)
from sootak.modules.billing.infrastructure.repositories import (
    SubscriptionRepository,
)
from sootak.platform.db.session import get_async_session


logger = logging.getLogger(__name__)


def _now() -> datetime:
    """Timezone-aware UTC now (matches the ``timestamptz`` columns).

    Naive ``datetime.utcnow()`` here silently shifted expiry/grace windows by
    the DB session timezone; always compare aware datetimes.
    """
    return SystemClock().now()


async def _publish_notification(notification: dict[str, Any]) -> None:
    """Enqueue a user-facing notification via the queue publisher."""
    await get_publisher().publish_billing_notification(notification)


async def expire_credits_job(
    session: AsyncSession, *, clock: ClockPort
) -> dict[str, Any]:
    """
    Expire credits that have passed their expiration date.

    Past-due live buckets are zeroed, the owning balance is decremented, and a
    compensating deduction ledger entry is written so the ledger, the stored
    balance, and the live expiration buckets stay reconciled (BUG-19/BUG-22).

    Args:
        session: Active DB session (single transaction, one commit).
        clock: Injected time source (from the composition root). Tests pass a
            fixed clock so expiration is deterministic (Req 3.5).

    Returns:
        dict with job result
    """
    settings = get_settings()

    if not settings.billing_enabled:
        logger.info("Billing disabled, skipping credit expiration job")
        return {"status": "skipped", "reason": "billing_disabled"}

    logger.info("Starting credit expiration job")

    try:
        now = clock.now()

        # Find live buckets that have passed their expiration date, locking them
        # so a concurrent deduction cannot draw them down mid-reconciliation.
        stmt = (
            select(CreditExpirationModel)
            .where(
                CreditExpirationModel.is_expired.is_(False),
                CreditExpirationModel.expires_at <= now,
                CreditExpirationModel.credits > 0,
            )
            .with_for_update()
        )
        result = await session.execute(stmt)
        buckets = result.scalars().all()

        expired_count = 0
        expired_credits_total = 0
        for bucket in buckets:
            remaining = bucket.credits
            if remaining <= 0:
                continue

            # Lock the owning balance row and decrement it so the ledger, the
            # stored balance, and the live expiration buckets stay reconciled.
            balance_row = (
                await session.execute(
                    select(CreditBalanceModel)
                    .where(CreditBalanceModel.user_id == bucket.user_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()

            if balance_row is not None:
                decrement = min(remaining, balance_row.total_credits - balance_row.reserved_credits)
                if decrement > 0:
                    balance_row.total_credits -= decrement
                    balance_row.version += 1
                    balance_row.updated_at = now
                    session.add(
                        CreditLedgerModel(
                            id=new_id("cld"),
                            user_id=bucket.user_id,
                            transaction_type="deduction",
                            amount=decrement,
                            balance_after=balance_row.total_credits,
                            source=CreditSource.EXPIRATION.value,
                            reference_id=bucket.id,
                            idempotency_key=f"expire:{bucket.id}",
                            extra_data={"expired_at": now.isoformat()},
                        )
                    )
                    expired_credits_total += decrement

            # Remove the expired bucket so the ``credits > 0`` CHECK holds and
            # ``sum(live buckets) == total_credits`` stays reconciled (the ledger
            # entry above is the durable audit record of the expiry).
            await session.delete(bucket)
            expired_count += 1

        await session.commit()

        logger.info(
            "Credit expiration job completed: expired=%s credits=%s",
            expired_count,
            expired_credits_total,
        )

        return {
            "status": "success",
            "expired_count": expired_count,
            "expired_credits": expired_credits_total,
        }

    except Exception:
        logger.exception("Error in credit expiration job")
        await session.rollback()
        raise


async def expire_subscriptions_job(session: AsyncSession) -> dict[str, Any]:
    """
    Expire subscriptions that have passed their expiration date.

    This job:
    1. Moves active subscriptions to grace period when expired
    2. Moves grace period subscriptions to expired when grace period ends

    Returns:
        dict with job result
    """
    settings = get_settings()

    if not settings.billing_enabled:
        logger.info("Billing disabled, skipping subscription expiration job")
        return {"status": "skipped", "reason": "billing_disabled"}

    logger.info("Starting subscription expiration job")

    try:
        subscription_repo = SubscriptionRepository(session, clock=SystemClock())

        # Find active subscriptions that have expired
        now = _now()
        stmt = select(SubscriptionModel).where(
            SubscriptionModel.status == SubscriptionStatus.ACTIVE,
            SubscriptionModel.expires_at <= now,
        )
        result = await session.execute(stmt)
        expired_active = result.scalars().all()

        # Move to grace period
        grace_period_days = settings.billing_subscription_grace_period_days
        moved_to_grace = 0
        for sub in expired_active:
            grace_until = now + timedelta(days=grace_period_days)
            await subscription_repo.update_subscription(
                subscription_id=sub.id,
                updates={
                    "status": SubscriptionStatus.GRACE_PERIOD,
                    "grace_period_until": grace_until,
                },
            )
            moved_to_grace += 1

        # Find grace period subscriptions that have ended
        stmt = select(SubscriptionModel).where(
            SubscriptionModel.status == SubscriptionStatus.GRACE_PERIOD,
            SubscriptionModel.grace_period_until <= _now(),
        )
        result = await session.execute(stmt)
        expired_grace = result.scalars().all()

        # Move to expired
        moved_to_expired = 0
        for sub in expired_grace:
            await subscription_repo.update_subscription(
                subscription_id=sub.id,
                updates={"status": SubscriptionStatus.EXPIRED},
            )
            moved_to_expired += 1

        await session.commit()

        logger.info(
            f"Subscription expiration job completed: "
            f"moved_to_grace={moved_to_grace}, moved_to_expired={moved_to_expired}"
        )

        return {
            "status": "success",
            "moved_to_grace_period": moved_to_grace,
            "moved_to_expired": moved_to_expired,
        }

    except Exception:
        logger.exception("Error in subscription expiration job")
        await session.rollback()
        raise


async def send_expiration_warnings_job(session: AsyncSession) -> dict[str, Any]:
    """
    Send warnings for credits expiring soon.

    This job sends notifications for credits expiring in:
    - 7 days
    - 1 day

    Returns:
        dict with job result
    """
    settings = get_settings()

    if not settings.billing_enabled:
        logger.info("Billing disabled, skipping expiration warnings job")
        return {"status": "skipped", "reason": "billing_disabled"}

    logger.info("Starting expiration warnings job")

    try:
        warnings_sent = 0
        now = _now()

        # Find credits expiring in 7 days
        seven_days_from_now = now + timedelta(days=7)
        six_days_from_now = now + timedelta(days=6)

        stmt = select(CreditExpirationModel).where(
            CreditExpirationModel.is_expired == False,  # noqa: E712
            CreditExpirationModel.credits > 0,
            CreditExpirationModel.expires_at >= six_days_from_now,
            CreditExpirationModel.expires_at <= seven_days_from_now,
        )
        result = await session.execute(stmt)
        expiring_7d = result.scalars().all()

        for exp in expiring_7d:
            days_until_expiry = max(1, int((exp.expires_at - now).total_seconds() // 86400))
            await _publish_notification(
                {
                    "type": "expiration_warning",
                    "user_id": exp.user_id,
                    "expiring_credits": exp.credits,
                    "expires_at": exp.expires_at.isoformat(),
                    "days_until_expiry": days_until_expiry,
                }
            )
            logger.info(
                f"7-day expiration warning queued: user_id={exp.user_id}, "
                f"credits={exp.credits}, expires_at={exp.expires_at}"
            )
            warnings_sent += 1

        # Find credits expiring in 1 day
        tomorrow = now + timedelta(days=1)

        stmt = select(CreditExpirationModel).where(
            CreditExpirationModel.is_expired == False,  # noqa: E712
            CreditExpirationModel.credits > 0,
            CreditExpirationModel.expires_at >= now,
            CreditExpirationModel.expires_at <= tomorrow,
        )
        result = await session.execute(stmt)
        expiring_1d = result.scalars().all()

        for exp in expiring_1d:
            hours_remaining = (exp.expires_at - now).total_seconds() / 3600.0
            await _publish_notification(
                {
                    "type": "expiration_warning",
                    "user_id": exp.user_id,
                    "expiring_credits": exp.credits,
                    "expires_at": exp.expires_at.isoformat(),
                    # <=1 keeps the worker's urgent wording.
                    "days_until_expiry": 1 if hours_remaining <= 24 else 0,
                }
            )
            logger.info(
                f"1-day expiration warning queued: user_id={exp.user_id}, "
                f"credits={exp.credits}, expires_at={exp.expires_at}"
            )
            warnings_sent += 1

        logger.info(f"Expiration warnings job completed: warnings_sent={warnings_sent}")

        return {
            "status": "success",
            "warnings_sent": warnings_sent,
            "expiring_7d": len(expiring_7d),
            "expiring_1d": len(expiring_1d),
        }

    except Exception:
        logger.exception("Error in expiration warnings job")
        raise


async def cleanup_expired_tokens_job(session: AsyncSession) -> dict[str, Any]:
    """
    Clean up expired auth tokens.

    This job removes auth tokens that have expired to keep the
    database clean and performant. Auth hygiene is independent of the billing
    feature flag (it was wrongly gated on it, silently disabling cleanup when
    billing was toggled off).

    Returns:
        dict with job result
    """
    logger.info("Starting token cleanup job")

    try:
        # Delete expired tokens
        stmt = delete(AuthTokenModel).where(
            AuthTokenModel.expires_at <= _now()
        )

        result = await session.execute(stmt)
        deleted_count = int(getattr(result, "rowcount", 0) or 0)

        await session.commit()

        logger.info(f"Token cleanup job completed: deleted={deleted_count}")

        return {
            "status": "success",
            "deleted_count": deleted_count,
        }

    except Exception:
        logger.exception("Error in token cleanup job")
        await session.rollback()
        raise


async def reconcile_pending_payments_job(
    session: AsyncSession, *, settings: Any = None
) -> dict[str, Any]:
    """Resolve payments left hanging in INITIATED/PENDING (Req: no money in limbo).

    Delegates to :meth:`PaymentService.reconcile_pending_payments`, which
    re-verifies stale Zarinpal authorities (paid -> completed+credited exactly
    once; unpaid -> failed, matching Zarinpal's auto-refund of unverified
    authorities) and skips stale Bale-wallet transactions (their charges cannot
    be verified server-side, so they are never auto-failed). Gated by
    ``billing_enabled`` like the other maintenance jobs.

    Args:
        session: Active DB session (the reconciliation path owns its own commits).
        settings: Optional settings override (tests inject a fake); defaults to
            the app-wide settings singleton.

    Returns:
        dict with the reconciliation summary (examined/completed/failed/skipped).
    """
    settings = settings if settings is not None else get_settings()

    if not settings.billing_enabled:
        logger.info("Billing disabled, skipping pending-payment reconciliation job")
        return {"status": "skipped", "reason": "billing_disabled"}

    logger.info("Starting pending-payment reconciliation job")

    try:
        # Built at the composition root so the job runs against the real,
        # fully-wired Zarinpal gateway in production.
        from sootak.app.bootstrap.billing_adapters import (
            build_billing_service,
            build_payment_service,
        )

        payment_service = build_payment_service(session, settings=settings)
        summary = await payment_service.reconcile_pending_payments()

        # Same sweep also releases stale HELD credit reservations: holds leaked
        # by permanently-dead jobs (retry exhaustion / crash mid-flight) would
        # otherwise lock users' credits forever.
        stale_holds = await build_billing_service(session).release_stale_reservations()
        summary["stale_reservations_released"] = stale_holds["released"]

        logger.info("Pending-payment reconciliation job completed: %s", summary)
        return {"status": "success", **summary}

    except Exception:
        logger.exception("Error in pending-payment reconciliation job")
        await session.rollback()
        raise


# Job entry points for Taskiq scheduler


async def _run_with_session(job: Callable[..., Awaitable[dict[str, Any]]], **kwargs: Any) -> dict[str, Any]:
    """Open a session and run one cron job callable ``job(session, **kwargs)``."""
    async for session in get_async_session():
        return await job(session, **kwargs)
    return {}


async def run_expire_credits_job(clock: ClockPort) -> dict[str, Any]:
    """Entry point for credit expiration job."""
    return await _run_with_session(expire_credits_job, clock=clock)


async def run_expire_subscriptions_job() -> dict[str, Any]:
    """Entry point for subscription expiration job."""
    return await _run_with_session(expire_subscriptions_job)


async def run_send_expiration_warnings_job() -> dict[str, Any]:
    """Entry point for expiration warnings job."""
    return await _run_with_session(send_expiration_warnings_job)


async def run_cleanup_expired_tokens_job() -> dict[str, Any]:
    """Entry point for token cleanup job."""
    return await _run_with_session(cleanup_expired_tokens_job)


async def run_reconcile_pending_payments_job() -> dict[str, Any]:
    """Entry point for the hanging-payment reconciliation job."""
    return await _run_with_session(reconcile_pending_payments_job)
