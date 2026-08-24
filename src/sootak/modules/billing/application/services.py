"""Billing application service."""

from datetime import timedelta
import logging
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.domain.entities import CreditBalance
from sootak.modules.billing.domain.enums import CreditSource, DeductionReason
from sootak.modules.billing.domain.events import (
    CreditAdded,
    CreditDeducted,
    LowBalanceDetected,
)
from sootak.modules.billing.domain.ports import (
    ClockPort,
    EventPublisherPort,
    IdGeneratorPort,
    SettingsPort,
)
from sootak.modules.billing.infrastructure.repositories import BillingRepository


if TYPE_CHECKING:
    from datetime import datetime


logger = logging.getLogger(__name__)


class BillingService:
    """Service for billing operations."""

    def __init__(
        self,
        session: AsyncSession,
        event_publisher: EventPublisherPort | None = None,
        usage_cost_recorder: Any = None,
        *,
        config: SettingsPort,
        clock: ClockPort,
        id_generator: IdGeneratorPort,
    ):
        self._session = session
        self._clock: ClockPort = clock
        self._ids: IdGeneratorPort = id_generator
        self._repository = BillingRepository(
            session, clock=self._clock, id_generator=self._ids
        )
        self._settings: SettingsPort = config
        self._event_publisher = event_publisher
        self._usage_cost_recorder = usage_cost_recorder

    async def _publish(self, event: Any) -> None:
        """Publish a domain event through the injected publisher.

        No-op when no publisher is wired (e.g. legacy call sites / unit tests).
        Publishing is best-effort and must never break the billing operation:
        a failing publisher is logged and swallowed.
        """
        if self._event_publisher is None:
            return
        try:
            await self._event_publisher.publish(event)
        except Exception:  # pragma: no cover - defensive; publisher owns retries
            logger.exception(
                "Failed to publish billing event: %s", type(event).__name__
            )


    async def get_credit_balance(self, user_id: str) -> dict[str, Any]:
        """
        Get user's credit balance with minute equivalency.

        Returns:
            dict with credits, minutes, and balance details
        """
        balance = await self._repository.get_or_create_credit_balance(user_id)

        # Calculate minute equivalency
        cost_per_minute = self._settings.billing_transcription_cost_per_minute
        available_credits = balance.available_credits
        equivalent_minutes = available_credits / cost_per_minute if cost_per_minute > 0 else 0

        return {
            "user_id": user_id,
            "total_credits": balance.total_credits,
            "reserved_credits": balance.reserved_credits,
            "available_credits": available_credits,
            "equivalent_minutes": round(equivalent_minutes, 2),
            "last_deduction_at": balance.last_deduction_at,
            "last_addition_at": balance.last_addition_at,
        }

    async def add_credits(
        self,
        user_id: str,
        amount: int,
        source: CreditSource,
        transaction_id: str | None = None,
        expiration_days: int | None = None,
        metadata: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> CreditBalance:
        """
        Add credits to user's balance.

        Args:
            user_id: User ID
            amount: Credit amount to add
            source: Source of credits
            transaction_id: Related transaction ID
            expiration_days: Days until credits expire (None = never)
            metadata: Optional metadata
            idempotency_key: Deterministic idempotency key. When omitted, a stable
                key is derived from ``user_id``/``source``/``transaction_id``. There
                is NO random fallback — a repeated add with the same effective key
                is applied exactly once (see BUG-07).

        Returns:
            Updated credit balance
        """
        # Calculate expiration
        expiration: datetime | None = None
        if expiration_days is not None:
            expiration = self._clock.now() + timedelta(days=expiration_days)

        # Deterministic idempotency key (no random fallback — BUG-07). Callers
        # that need per-user exactly-once (e.g. welcome grants) pass an explicit
        # stable key; otherwise it is derived from the stable inputs.
        if idempotency_key is None:
            idempotency_key = f"credit_add:{user_id}:{source.value}:{transaction_id}"

        # Add credits
        balance = await self._repository.add_credits(
            user_id=user_id,
            amount=amount,
            source=source,
            transaction_id=transaction_id,
            expiration=expiration,
            idempotency_key=idempotency_key,
        )

        # Emit domain event
        await self._publish(
            CreditAdded(
                event_id=self._ids.new_id("evt"),
                user_id=user_id,
                amount=amount,
                source=source,
                transaction_id=transaction_id,
                balance_after=balance.total_credits,
                expires_at=expiration,
            )
        )
        logger.info(
            f"Credits added: user_id={user_id}, amount={amount}, source={source.value}, "
            f"balance={balance.total_credits}"
        )

        return balance

    async def deduct_credits(
        self,
        user_id: str,
        amount: int,
        reason: DeductionReason,
        idempotency_key: str,
        reference_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> CreditBalance:
        """
        Deduct credits from user's balance.

        Args:
            user_id: User ID
            amount: Credit amount to deduct
            reason: Reason for deduction
            idempotency_key: Idempotency key for deduplication
            reference_id: Related reference ID (e.g., transcription_id)
            metadata: Optional metadata

        Returns:
            Updated credit balance

        Raises:
            InsufficientCreditsError: If insufficient credits
        """
        # Deduct credits
        ledger_metadata = dict(metadata or {})
        if reference_id is not None:
            ledger_metadata.setdefault("reference_id", reference_id)

        balance = await self._repository.deduct_credits(
            user_id=user_id,
            amount=amount,
            reason=reason.value,
            idempotency_key=idempotency_key,
            metadata=ledger_metadata,
        )

        # Emit domain event
        await self._publish(
            CreditDeducted(
                event_id=self._ids.new_id("evt"),
                user_id=user_id,
                amount=amount,
                reason=reason,
                reference_id=reference_id,
                balance_after=balance.total_credits,
                idempotency_key=idempotency_key,
            )
        )
        logger.info(
            f"Credits deducted: user_id={user_id}, amount={amount}, reason={reason.value}, "
            f"balance={balance.total_credits}"
        )

        # Check for low balance
        await self._check_low_balance_internal(user_id, balance)

        return balance

    async def reserve(
        self,
        user_id: str,
        reservation_id: str,
        amount: int,
        reference_id: str | None = None,
    ) -> dict[str, Any]:
        """Reserve credits against available balance (pre-paid model).

        Holds ``amount`` credits so an in-flight job cannot be over-committed.
        Idempotent by ``reservation_id`` — repeating the call is a no-op.

        Args:
            user_id: User ID.
            reservation_id: Stable id used as the idempotency key.
            amount: Credits to hold.
            reference_id: Optional related reference (e.g. transcription id).

        Returns:
            The updated credit balance snapshot.

        Raises:
            InsufficientCreditsError: If available credits < amount.
        """
        balance = await self._repository.reserve(
            user_id=user_id,
            reservation_id=reservation_id,
            amount=amount,
            reference_id=reference_id,
        )
        logger.info(
            "Credits reserved: user_id=%s, reservation_id=%s, amount=%s, reserved=%s",
            user_id,
            reservation_id,
            amount,
            balance.reserved_credits,
        )
        return self._balance_snapshot(balance)

    async def settle(
        self,
        reservation_id: str,
        actual_amount: int,
        reason: DeductionReason = DeductionReason.TRANSCRIPTION,
        *,
        # Optional cost metadata for usage-cost ledger
        cost_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Settle a held reservation: deduct the actual cost, release the rest.

        Deducts ``actual_amount`` from ``total_credits`` via the atomic ledger
        path, releases the originally reserved hold, and writes a deduction
        ledger entry. Idempotent by ``reservation_id`` (double-settle is a no-op).

        If ``cost_metadata`` is provided and a usage_cost_recorder is wired,
        records an immutable usage-cost entry for pricing/margin analysis.

        Args:
            reservation_id: The reservation to settle.
            actual_amount: The actually-consumed credit amount to deduct.
            reason: Deduction reason recorded on the ledger entry.
            cost_metadata: Optional dict with provider, model, tokens, latency, etc.

        Returns:
            The updated credit balance snapshot.
        """
        balance = await self._repository.settle(
            reservation_id=reservation_id,
            actual_amount=actual_amount,
            reason=reason.value,
        )
        logger.info(
            "Reservation settled: reservation_id=%s, actual_amount=%s, balance=%s",
            reservation_id,
            actual_amount,
            balance.total_credits,
        )

        # Record usage-cost if metadata provided and recorder is wired
        if cost_metadata and self._usage_cost_recorder:
            try:
                await self._usage_cost_recorder.record(
                    user_id=balance.user_id,
                    idempotency_key=f"cost:{reservation_id}",
                    feature_type=cost_metadata.get("feature_type", reason.value),
                    provider=cost_metadata.get("provider", "unknown"),
                    model=cost_metadata.get("model", "unknown"),
                    reference_id=cost_metadata.get("reference_id"),
                    audio_duration_sec=cost_metadata.get("audio_duration_sec"),
                    asr_request_count=cost_metadata.get("asr_request_count"),
                    asr_retry_count=cost_metadata.get("asr_retry_count"),
                    asr_latency_ms=cost_metadata.get("asr_latency_ms"),
                    estimated_tokens=cost_metadata.get("estimated_tokens"),
                    input_tokens=cost_metadata.get("input_tokens"),
                    output_tokens=cost_metadata.get("output_tokens"),
                    storage_bytes=cost_metadata.get("storage_bytes"),
                    storage_retention_days=cost_metadata.get("storage_retention_days"),
                    egress_bytes=cost_metadata.get("egress_bytes"),
                    provider_cost=cost_metadata.get("provider_cost"),
                    provider_currency=cost_metadata.get("provider_currency"),
                    cost_toman=cost_metadata.get("cost_toman"),
                    fx_rate=cost_metadata.get("fx_rate"),
                    credits_charged=actual_amount,
                    worker_cpu_sec=cost_metadata.get("worker_cpu_sec"),
                    queue_wait_sec=cost_metadata.get("queue_wait_sec"),
                    metadata=cost_metadata.get("metadata"),
                )
            except Exception:
                logger.exception("Failed to record usage cost for %s", reservation_id)

        await self._check_low_balance_internal(balance.user_id, balance)
        return self._balance_snapshot(balance)

    async def release(self, reservation_id: str) -> dict[str, Any]:
        """Release a held reservation without deducting credits.

        Returns the reserved amount to available balance. Idempotent by
        ``reservation_id`` (double-release is a no-op).

        Args:
            reservation_id: The reservation to release.

        Returns:
            The updated credit balance snapshot.
        """
        balance = await self._repository.release(reservation_id=reservation_id)
        logger.info(
            "Reservation released: reservation_id=%s, reserved=%s",
            reservation_id,
            balance.reserved_credits,
        )
        return self._balance_snapshot(balance)

    def _balance_snapshot(self, balance: CreditBalance) -> dict[str, Any]:
        """Build a serializable balance snapshot for reservation operations."""
        return {
            "user_id": balance.user_id,
            "total_credits": balance.total_credits,
            "reserved_credits": balance.reserved_credits,
            "available_credits": balance.available_credits,
        }

    async def release_stale_reservations(
        self, *, older_than_hours: float = 24.0, limit: int = 500
    ) -> dict[str, Any]:
        """Release HELD reservations that outlived their job (stale-hold sweeper).

        A reservation leaks when the job that would settle/release it dies
        permanently — prepare/chunk retry exhaustion, a worker crash
        mid-flight, or a cancel that skipped the release path. Leaked holds
        lock the user's credits in ``reserved_credits`` forever.

        The hold age must comfortably exceed the longest legitimate job runtime
        (including queue retries) so an in-flight reservation is never released
        here: releasing a live hold would let a later settle() silently no-op
        and undercharge. Default 24h vs a worst-case job of minutes.
        """
        cutoff = self._clock.now() - timedelta(hours=max(0.0, older_than_hours))
        stale = await self._repository.get_stale_held_reservations(
            cutoff=cutoff
        )
        released = 0
        released_credits = 0
        for resv in stale[:limit]:
            try:
                await self.release(reservation_id=resv.id)
            except ValueError:
                # Reservation vanished concurrently; the next sweep re-checks.
                continue
            released += 1
            released_credits += resv.amount_reserved

        if released:
            logger.warning(
                "released stale held reservations: count=%s credits=%s older_than_hours=%s",
                released,
                released_credits,
                older_than_hours,
            )
        return {
            "examined": len(stale),
            "released": released,
            "released_credits": released_credits,
        }

    async def get_transaction_history(
        self,
        user_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Get user's credit transaction history."""
        entries = await self._repository.get_credit_ledger(
            user_id=user_id, limit=limit, offset=offset
        )

        return [
            {
                "id": entry.id,
                "transaction_type": entry.transaction_type,
                "amount": entry.amount,
                "balance_after": entry.balance_after,
                "source": entry.source.value,
                "reference_id": entry.reference_id,
                "metadata": entry.metadata,
                "created_at": entry.created_at,
            }
            for entry in entries
        ]

    async def get_usage_history(
        self,
        user_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Get user's usage history (placeholder - will be implemented with usage events)."""
        # This will be implemented when we create the usage event worker
        return []

    async def check_low_balance(self, user_id: str) -> dict[str, Any] | None:
        """
        Check if user has low balance and return warning details.

        Returns:
            dict with warning details if balance is low, None otherwise
        """
        balance = await self._repository.get_credit_balance(user_id)
        if balance is None:
            return None

        threshold = self._settings.billing_low_balance_threshold
        available = balance.available_credits

        if available <= threshold:
            cost_per_minute = self._settings.billing_transcription_cost_per_minute
            minutes_remaining = available / cost_per_minute if cost_per_minute > 0 else 0

            return {
                "user_id": user_id,
                "current_balance": available,
                "threshold": threshold,
                "minutes_remaining": round(minutes_remaining, 2),
                "is_low": True,
            }

        return None

    async def _check_low_balance_internal(
        self, user_id: str, balance: CreditBalance
    ) -> None:
        """Internal method to check and emit low balance event."""
        threshold = self._settings.billing_low_balance_threshold
        available = balance.available_credits

        if available <= threshold:
            cost_per_minute = self._settings.billing_transcription_cost_per_minute
            minutes_remaining = available / cost_per_minute if cost_per_minute > 0 else 0

            # Emit the event; the composition-root publisher turns a
            # LowBalanceDetected into an actual queued low-balance notification
            # (consumed by the notification worker and delivered via NotifierPort).
            await self._publish(
                LowBalanceDetected(
                    event_id=self._ids.new_id("evt"),
                    user_id=user_id,
                    current_balance=available,
                    threshold=threshold,
                    equivalent_minutes=minutes_remaining,
                )
            )
            logger.warning(
                f"Low balance detected: user_id={user_id}, balance={available}, "
                f"threshold={threshold}"
            )

    async def grant_welcome_credits(self, user_id: str) -> CreditBalance | None:
        """
        Grant welcome credits to a new user — exactly once per user.

        Uses a deterministic idempotency key (``welcome:{user_id}``) so duplicate
        or concurrent grants credit the user exactly once. Exactly-once is
        guaranteed by the DB-enforced unique ledger idempotency_key (atomic in
        :meth:`add_credits`), not by a check-then-set flag.

        Returns:
            Updated balance if credits were granted, ``None`` if already granted.
        """
        welcome_amount = self._settings.billing_welcome_credits
        expiration_days = self._settings.billing_welcome_credits_expire_days
        idempotency_key = f"welcome:{user_id}"

        # Short-circuit for callers that want to know whether this call granted
        # (e.g. to send a one-time welcome message). This is advisory only — the
        # money guarantee is the unique ledger key enforced atomically below, so
        # a lost race here never produces a double grant.
        if await self._repository.event_already_processed(idempotency_key):
            return None

        balance = await self.add_credits(
            user_id=user_id,
            amount=welcome_amount,
            source=CreditSource.WELCOME,
            transaction_id=None,
            expiration_days=expiration_days,
            metadata={"welcome_grant": True},
            idempotency_key=idempotency_key,
        )

        logger.info(f"Welcome credits granted: user_id={user_id}, amount={welcome_amount}")
        return balance

    async def calculate_transcription_cost(self, duration_seconds: float) -> int:
        """Calculate cost for transcription based on duration."""
        if duration_seconds <= 0:
            # Garbage/unknown duration must never be charged the minimum.
            return 0
        cost_per_minute = self._settings.billing_transcription_cost_per_minute
        duration_minutes = duration_seconds / 60.0
        return max(1, int(duration_minutes * cost_per_minute))

    async def calculate_ai_feature_cost(self, feature_type: str) -> int:
        """Calculate cost for AI feature."""
        costs = {
            "summary": self._settings.billing_ai_summary_cost,
            "translation": self._settings.billing_ai_translation_cost,
            "tasks": self._settings.billing_ai_tasks_cost,
            "chapters": self._settings.billing_ai_chapters_cost,
        }
        return costs.get(feature_type, 0)
