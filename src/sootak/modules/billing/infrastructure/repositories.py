"""Repositories for billing module."""

from datetime import datetime, timedelta
import logging
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.domain.entities import (
    CreditBalance,
    CreditExpiration,
    CreditLedgerEntry,
    CreditReservation,
    InsufficientCreditsError,
    Plan,
    Subscription,
    Transaction,
)
from sootak.modules.billing.domain.enums import (
    CreditSource,
    DeductionReason,
    PaymentMethod,
    PlanTier,
    ReservationState,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.domain.ports import ClockPort, IdGeneratorPort
from sootak.modules.billing.domain.value_objects import Price
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditExpirationModel,
    CreditLedgerModel,
    CreditReservationModel,
    FxRateModel,
    PlanModel,
    SubscriptionModel,
    TransactionModel,
    UsageCostRecordModel,
)


logger = logging.getLogger(__name__)


class BillingRepository:
    """Repository for credit balance and ledger operations."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        clock: ClockPort,
        id_generator: IdGeneratorPort,
    ):
        self._session = session
        self._clock: ClockPort = clock
        self._ids: IdGeneratorPort = id_generator

    @staticmethod
    def _is_idempotency_key_violation(exc: IntegrityError) -> bool:
        """True only when ``exc`` is a unique violation on an idempotency key.

        The broad ``except IntegrityError`` blocks previously swallowed EVERY
        integrity failure — including CHECK/FK violations that signal real
        accounting bugs — as if they were benign concurrent replays, silently
        returning a "successful" balance while nothing was written. Only the
        unique-violation on the ledger/reservation idempotency key (pgcode
        23505 with the column in the message) is an expected race; anything
        else must propagate.
        """
        orig = exc.orig
        pgcode = getattr(orig, "pgcode", None)
        if pgcode != "23505":
            return False
        return "idempotency_key" in str(orig)

    async def get_credit_balance(self, user_id: str) -> CreditBalance | None:
        """Get credit balance for a user."""
        row = await self._session.get(CreditBalanceModel, user_id)
        if row is None:
            return None
        return _credit_balance_to_entity(row)

    async def create_credit_balance(self, user_id: str) -> CreditBalance:
        """Create a new credit balance for a user."""
        row = CreditBalanceModel(
            user_id=user_id,
            total_credits=0,
            reserved_credits=0,
        )
        self._session.add(row)
        await self._session.flush()
        return _credit_balance_to_entity(row)

    async def get_or_create_credit_balance(self, user_id: str) -> CreditBalance:
        """Get or create credit balance for a user."""
        balance = await self.get_credit_balance(user_id)
        if balance is None:
            balance = await self.create_credit_balance(user_id)
        return balance

    async def _ensure_balance_row(self, user_id: str) -> None:
        """Idempotently ensure a balance row exists (concurrency-safe upsert).

        Uses ``INSERT ... ON CONFLICT DO NOTHING`` so two concurrent callers for
        a brand-new user cannot both create the row (avoids a PK race). The row
        is subsequently locked with ``SELECT ... FOR UPDATE``.
        """
        stmt = (
            pg_insert(CreditBalanceModel)
            .values(user_id=user_id, total_credits=0, reserved_credits=0, version=0)
            .on_conflict_do_nothing(index_elements=["user_id"])
        )
        await self._session.execute(stmt)

    async def _lock_balance_row(self, user_id: str) -> CreditBalanceModel | None:
        """Acquire a row-level lock (``FOR UPDATE``) on the balance row.

        Serializes concurrent mutations for the same user: a second transaction
        blocks here until the first commits, then reads the fresh totals.
        """
        stmt = (
            select(CreditBalanceModel)
            .where(CreditBalanceModel.user_id == user_id)
            .with_for_update()
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def add_credits(
        self,
        user_id: str,
        amount: int,
        source: CreditSource,
        transaction_id: str | None,
        expiration: datetime | None,
        idempotency_key: str | None = None,
    ) -> CreditBalance:
        """Add credits to user balance atomically (single transaction).

        Concurrency & idempotency guarantees:
        * The whole operation is one DB transaction with exactly one commit.
        * The balance row is locked ``FOR UPDATE`` so concurrent mutations on the
          same balance serialize (no lost updates).
        * A repeated ``idempotency_key`` applies the effect exactly once — the
          unique ``credit_ledger`` index is the ultimate backstop, and an
          ``IntegrityError`` on a racing duplicate is swallowed idempotently.
        """
        effective_idempotency_key = idempotency_key or transaction_id
        if effective_idempotency_key is None:
            # No random fallback (BUG-07): a missing key would defeat idempotency
            # and allow duplicate/welcome double-grants. Callers must supply a
            # deterministic key or a transaction id.
            raise ValueError(
                "add_credits requires a deterministic idempotency_key or transaction_id"
            )

        # Ensure the row exists, then lock it for the duration of the mutation.
        await self._ensure_balance_row(user_id)
        row = await self._lock_balance_row(user_id)
        if row is None:  # pragma: no cover - row was just ensured above
            raise ValueError(f"User {user_id} has no credit balance")

        # Idempotency: under the row lock, a duplicate key is a no-op.
        if await self.event_already_processed(effective_idempotency_key):
            await self._session.commit()
            return _credit_balance_to_entity(row)

        if amount <= 0:
            raise ValueError(f"Amount must be positive: {amount}")

        now = self._clock.now()
        row.total_credits += amount
        row.version += 1
        row.last_addition_at = now
        row.updated_at = now

        ledger = CreditLedgerModel(
            id=self._ids.new_id("cld"),
            user_id=user_id,
            transaction_type="addition",
            amount=amount,
            balance_after=row.total_credits,
            source=source.value,
            reference_id=transaction_id,
            idempotency_key=effective_idempotency_key,
            extra_data={"expiration": expiration.isoformat() if expiration else None},
        )
        self._session.add(ledger)

        # Create expiration tracking if applicable (FIFO bucket).
        if expiration:
            self._session.add(
                CreditExpirationModel(
                    id=self._ids.new_id("exp"),
                    user_id=user_id,
                    credits=amount,
                    expires_at=expiration,
                    source=source.value,
                    source_id=transaction_id,
                )
            )

        entity = _credit_balance_to_entity(row)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            if not self._is_idempotency_key_violation(exc):
                raise
            # A concurrent transaction inserted the same idempotency_key first;
            # treat as an idempotent no-op and return the persisted balance.
            await self._session.rollback()
            return await self._get_balance_or_raise(user_id)
        return entity

    async def deduct_credits(
        self,
        user_id: str,
        amount: int,
        reason: str,
        idempotency_key: str,
        metadata: dict[str, Any] | None = None,
    ) -> CreditBalance:
        """Deduct credits from user balance atomically (single transaction).

        Concurrency & invariant guarantees:
        * One DB transaction, exactly one commit.
        * The balance row is locked ``FOR UPDATE`` so concurrent deductions on the
          same balance serialize — no lost updates, balance never driven negative.
        * The available-credits invariant is enforced in the domain before write
          and by the DB ``CHECK`` constraint as a backstop.
        * FIFO expiration buckets are drawn down in the same transaction so the
          ledger/balance/bucket sums stay reconciled.
        * A repeated ``idempotency_key`` applies the deduction exactly once.
        """
        row = await self._lock_balance_row(user_id)
        if row is None:
            raise ValueError(f"User {user_id} has no credit balance")

        # Idempotency: under the row lock, a duplicate key is a no-op.
        if await self.event_already_processed(idempotency_key):
            logger.info("Event %s already processed, skipping deduction", idempotency_key)
            await self._session.commit()
            return _credit_balance_to_entity(row)

        if amount <= 0:
            raise ValueError(f"Deduction amount must be positive: {amount}")

        available = row.total_credits - row.reserved_credits
        if available < amount:
            await self._session.rollback()
            raise InsufficientCreditsError(
                f"Insufficient credits: available={available}, required={amount}",
                details={"available_credits": available, "required_credits": amount},
            )

        now = self._clock.now()
        row.total_credits -= amount
        row.version += 1
        row.last_deduction_at = now
        row.updated_at = now

        # Draw down FIFO expiration buckets in the same transaction.
        await self._deduct_from_expirations(user_id, amount)

        ledger = CreditLedgerModel(
            id=self._ids.new_id("cld"),
            user_id=user_id,
            transaction_type="deduction",
            amount=amount,
            balance_after=row.total_credits,
            source=reason,
            reference_id=metadata.get("transcription_id") if metadata else None,
            idempotency_key=idempotency_key,
            extra_data=metadata,
        )
        self._session.add(ledger)

        entity = _credit_balance_to_entity(row)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            if not self._is_idempotency_key_violation(exc):
                raise
            # A concurrent transaction applied the same idempotency_key first;
            # treat as an idempotent no-op and return the persisted balance.
            await self._session.rollback()
            return await self._get_balance_or_raise(user_id)
        return entity

    async def _get_balance_or_raise(self, user_id: str) -> CreditBalance:
        """Return the persisted balance or raise if it is missing."""
        balance = await self.get_credit_balance(user_id)
        if balance is None:
            raise ValueError(f"User {user_id} has no credit balance")
        return balance

    async def _deduct_from_expirations(self, user_id: str, amount: int) -> None:
        """Deduct credits from expiration buckets in FIFO order."""
        # Get unexpired credits ordered by expiration date (FIFO)
        stmt = (
            select(CreditExpirationModel)
            .where(
                and_(
                    CreditExpirationModel.user_id == user_id,
                    CreditExpirationModel.is_expired.is_(False),
                    CreditExpirationModel.credits > 0,
                )
            )
            .order_by(CreditExpirationModel.expires_at.asc())
        )
        result = await self._session.execute(stmt)
        expirations = result.scalars().all()

        remaining = amount
        for exp_row in expirations:
            if remaining <= 0:
                break

            deducted = min(remaining, exp_row.credits)
            exp_row.credits -= deducted
            remaining -= deducted

            if exp_row.credits == 0:
                # A fully-drained bucket must not linger at 0 (violates the
                # credits > 0 CHECK); drop it so sum(live buckets) == total.
                await self._session.delete(exp_row)

        await self._session.flush()

    async def get_credit_ledger(
        self,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[CreditLedgerEntry]:
        """Get credit ledger entries for a user."""
        stmt = (
            select(CreditLedgerModel)
            .where(CreditLedgerModel.user_id == user_id)
            .order_by(CreditLedgerModel.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_credit_ledger_to_entity(row) for row in rows]

    async def get_credit_expirations(self, user_id: str) -> list[CreditExpiration]:
        """Get unexpired credit expirations for a user."""
        stmt = (
            select(CreditExpirationModel)
            .where(
                and_(
                    CreditExpirationModel.user_id == user_id,
                    CreditExpirationModel.is_expired.is_(False),
                )
            )
            .order_by(CreditExpirationModel.expires_at.asc())
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_credit_expiration_to_entity(row) for row in rows]

    async def event_already_processed(self, idempotency_key: str) -> bool:
        """Check if an event has already been processed."""
        stmt = select(CreditLedgerModel).where(CreditLedgerModel.idempotency_key == idempotency_key)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none() is not None

    # ------------------------------------------------------------------ #
    # Pre-paid reservation lifecycle (reserve -> settle -> release).
    #
    # Reuses the Task 6 discipline: one DB transaction with a single commit,
    # the balance row locked ``FOR UPDATE`` for the whole mutation, and
    # idempotency backed by the unique ``credit_reservations.idempotency_key``
    # index (a racing duplicate key is swallowed as an exactly-once no-op).
    # ------------------------------------------------------------------ #
    async def _lock_reservation_row(self, reservation_id: str) -> CreditReservationModel | None:
        """Acquire a ``FOR UPDATE`` lock on a reservation row by its id (idempotency key).

        Serializes concurrent settle/release for the same reservation: a second
        transaction blocks here until the first commits, then sees the updated
        state and treats the transition as a no-op.
        """
        stmt = (
            select(CreditReservationModel)
            .where(CreditReservationModel.idempotency_key == reservation_id)
            .with_for_update()
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_reservation(self, reservation_id: str) -> CreditReservation | None:
        """Return a reservation by its id (idempotency key), or ``None``."""
        stmt = select(CreditReservationModel).where(
            CreditReservationModel.idempotency_key == reservation_id
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return _credit_reservation_to_entity(row)

    async def get_stale_held_reservations(self, *, cutoff: datetime) -> list[CreditReservation]:
        """List HELD reservations created before ``cutoff`` (stale-hold sweeper).

        A reservation is leaked when the job that would settle/release it dies
        permanently (retry exhaustion, worker crash mid-flight, missed cancel).
        Left alone the user's credits stay locked in ``reserved_credits``
        forever; this query feeds the scheduled sweeper that releases them.
        """
        stmt = (
            select(CreditReservationModel)
            .where(
                CreditReservationModel.state == ReservationState.HELD.value,
                CreditReservationModel.created_at <= cutoff,
            )
            .order_by(CreditReservationModel.created_at.asc())
            .limit(500)
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_credit_reservation_to_entity(row) for row in rows]

    async def reserve(
        self,
        user_id: str,
        reservation_id: str,
        amount: int,
        reference_id: str | None = None,
    ) -> CreditBalance:
        """Reserve ``amount`` credits against the user's available balance.

        Increments ``reserved_credits`` (guarded by available balance) and
        persists a ``held`` reservation row. Idempotent by ``reservation_id``:
        a repeated call is a no-op that returns the current balance.

        Raises:
            InsufficientCreditsError: if available < amount.
        """
        if amount <= 0:
            raise ValueError(f"Reservation amount must be positive: {amount}")

        # Lock order: reservation row FIRST, then balance row — the same order
        # settle()/release() use. The previous balance→reservation order could
        # deadlock against a concurrent settle/release of the same reservation
        # (each transaction holding one lock and waiting on the other's).
        existing = await self._lock_reservation_row(reservation_id)
        if existing is not None:
            # Idempotent replay: a reservation with this id already exists.
            await self._session.commit()
            return await self._get_balance_or_raise(user_id)

        await self._ensure_balance_row(user_id)
        row = await self._lock_balance_row(user_id)
        if row is None:  # pragma: no cover - row was just ensured above
            raise ValueError(f"User {user_id} has no credit balance")

        available = row.total_credits - row.reserved_credits
        if available < amount:
            await self._session.rollback()
            raise InsufficientCreditsError(
                f"Insufficient credits to reserve: available={available}, required={amount}",
                details={"available_credits": available, "required_credits": amount},
            )

        now = self._clock.now()
        row.reserved_credits += amount
        row.version += 1
        row.updated_at = now

        self._session.add(
            CreditReservationModel(
                id=self._ids.new_id("crv"),
                user_id=user_id,
                amount_reserved=amount,
                state=ReservationState.HELD.value,
                reference_id=reference_id,
                idempotency_key=reservation_id,
            )
        )

        entity = _credit_balance_to_entity(row)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            if not self._is_idempotency_key_violation(exc):
                raise
            # A concurrent transaction inserted the same reservation id first;
            # treat as an idempotent no-op and return the persisted balance.
            await self._session.rollback()
            return await self._get_balance_or_raise(user_id)
        return entity

    async def settle(
        self,
        reservation_id: str,
        actual_amount: int,
        reason: str = DeductionReason.TRANSCRIPTION.value,
    ) -> CreditBalance:
        """Settle a held reservation: deduct ``actual_amount``, release the hold.

        Deducts ``actual_amount`` from ``total_credits`` (Task 6 atomic path),
        releases the *entire* originally reserved amount from ``reserved_credits``
        (returning any unused remainder), draws down FIFO expiration buckets by
        ``actual_amount``, and writes a deduction ledger entry. Idempotent by
        ``reservation_id``: a second settle (or a settle after release) is a no-op.

        Raises:
            ValueError: if the reservation does not exist.
        """
        if actual_amount < 0:
            raise ValueError(f"Settle amount must be non-negative: {actual_amount}")

        # Lock the reservation first, then the balance (consistent lock order).
        resv = await self._lock_reservation_row(reservation_id)
        if resv is None:
            raise ValueError(f"Reservation {reservation_id} not found")

        row = await self._lock_balance_row(resv.user_id)
        if row is None:  # pragma: no cover - reservation implies a balance row
            raise ValueError(f"User {resv.user_id} has no credit balance")

        # Idempotency: only a held reservation transitions; otherwise no-op.
        if resv.state != ReservationState.HELD.value:
            await self._session.commit()
            return _credit_balance_to_entity(row)

        now = self._clock.now()
        reserved = resv.amount_reserved

        # Never deduct more than the user agreed to hold. Actual usage is
        # measured after the fact and can drift above the estimate (decode
        # spans include boundary context); letting it overrun could drive
        # total_credits negative (CHECK violation) and corrupt the balance.
        # Overruns are capped at the hold — undercharging slightly is always
        # safer than overdrafting a user's real money.
        if actual_amount > reserved:
            logger.warning(
                "settle: actual usage %s exceeds reservation %s for %s; capping at hold",
                actual_amount,
                reserved,
                reservation_id,
            )
            actual_amount = reserved

        # Release the full hold first so available is restored, then deduct the
        # actually-consumed amount from the total.
        row.reserved_credits -= reserved

        if actual_amount > 0:
            row.total_credits -= actual_amount
            row.last_deduction_at = now
            # Draw down FIFO expiration buckets in the same transaction so the
            # ledger/balance/bucket sums stay reconciled. Buckets are drained
            # oldest-expiry first; a partially-drawn bucket keeps its remainder
            # and fully-drained buckets are deleted (credits > 0 CHECK).
            await self._deduct_from_expirations(resv.user_id, actual_amount)

            self._session.add(
                CreditLedgerModel(
                    id=self._ids.new_id("cld"),
                    user_id=resv.user_id,
                    transaction_type="deduction",
                    amount=actual_amount,
                    balance_after=row.total_credits,
                    source=reason,
                    reference_id=resv.reference_id,
                    idempotency_key=f"settle:{reservation_id}",
                    extra_data={
                        "reservation_id": reservation_id,
                        "amount_reserved": reserved,
                        "actual_amount": actual_amount,
                    },
                )
            )

        row.version += 1
        row.updated_at = now

        resv.state = ReservationState.SETTLED.value
        resv.updated_at = now

        entity = _credit_balance_to_entity(row)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            if not self._is_idempotency_key_violation(exc):
                raise
            # A concurrent settle applied the same ledger key first; no-op.
            await self._session.rollback()
            return await self._get_balance_or_raise(resv.user_id)
        return entity

    async def release(self, reservation_id: str) -> CreditBalance:
        """Release a held reservation: return the reserved amount, no deduction.

        Idempotent by ``reservation_id``: a second release (or a release after
        settle) is a no-op.

        Raises:
            ValueError: if the reservation does not exist.
        """
        resv = await self._lock_reservation_row(reservation_id)
        if resv is None:
            raise ValueError(f"Reservation {reservation_id} not found")

        row = await self._lock_balance_row(resv.user_id)
        if row is None:  # pragma: no cover - reservation implies a balance row
            raise ValueError(f"User {resv.user_id} has no credit balance")

        # Idempotency: only a held reservation transitions; otherwise no-op.
        if resv.state != ReservationState.HELD.value:
            await self._session.commit()
            return _credit_balance_to_entity(row)

        now = self._clock.now()
        row.reserved_credits -= resv.amount_reserved
        row.version += 1
        row.updated_at = now

        resv.state = ReservationState.RELEASED.value
        resv.updated_at = now

        entity = _credit_balance_to_entity(row)
        await self._session.commit()
        return entity


class PlanRepository:
    """Repository for subscription plan operations."""

    def __init__(self, session: AsyncSession, *, clock: ClockPort):
        self._session = session
        self._clock: ClockPort = clock

    async def get_plan(self, plan_id: str) -> Plan | None:
        """Get a plan by ID."""
        row = await self._session.get(PlanModel, plan_id)
        if row is None:
            return None
        return _plan_to_entity(row)

    async def get_all_active_plans(self) -> list[Plan]:
        """Get all active plans."""
        stmt = select(PlanModel).where(PlanModel.is_active).order_by(PlanModel.credits)
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_plan_to_entity(row) for row in rows]

    async def create_plan(self, plan: Plan) -> Plan:
        """Create a new plan (admin only)."""
        row = PlanModel(
            id=plan.id,
            name=plan.name,
            name_fa=plan.name_fa,
            tier=plan.tier.value,
            credits=plan.credits,
            price_toman=plan.price.amount,
            validity_period_days=plan.validity_period_days,
            features=plan.features,
            is_active=plan.is_active,
        )
        self._session.add(row)
        await self._session.commit()
        await self._session.refresh(row)
        return _plan_to_entity(row)

    async def update_plan(self, plan_id: str, updates: dict[str, Any]) -> Plan | None:
        """Update a plan (admin only)."""
        row = await self._session.get(PlanModel, plan_id)
        if row is None:
            return None

        for key, value in updates.items():
            if hasattr(row, key):
                setattr(row, key, value)

        row.updated_at = self._clock.now()
        await self._session.commit()
        await self._session.refresh(row)
        return _plan_to_entity(row)


class SubscriptionRepository:
    """Repository for subscription operations."""

    def __init__(self, session: AsyncSession, *, clock: ClockPort):
        self._session = session
        self._clock: ClockPort = clock

    async def get_user_subscription(self, user_id: str) -> Subscription | None:
        """Get active subscription for a user."""
        stmt = (
            select(SubscriptionModel)
            .where(
                and_(
                    SubscriptionModel.user_id == user_id,
                    or_(
                        SubscriptionModel.status == SubscriptionStatus.ACTIVE.value,
                        SubscriptionModel.status == SubscriptionStatus.GRACE_PERIOD.value,
                    ),
                )
            )
            .order_by(SubscriptionModel.created_at.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return _subscription_to_entity(row)

    async def create_subscription(self, subscription: Subscription) -> Subscription:
        """Create a new subscription."""
        row = SubscriptionModel(
            id=subscription.id,
            user_id=subscription.user_id,
            plan_id=subscription.plan_id,
            status=subscription.status.value,
            started_at=subscription.started_at,
            expires_at=subscription.expires_at,
            grace_period_until=subscription.grace_period_until,
        )
        self._session.add(row)
        await self._session.commit()
        await self._session.refresh(row)
        return _subscription_to_entity(row)

    async def update_subscription(
        self, subscription_id: str, updates: dict[str, Any]
    ) -> Subscription | None:
        """Update a subscription."""
        row = await self._session.get(SubscriptionModel, subscription_id)
        if row is None:
            return None

        for key, value in updates.items():
            if hasattr(row, key):
                if key == "status" and isinstance(value, SubscriptionStatus):
                    setattr(row, key, value.value)
                else:
                    setattr(row, key, value)

        row.updated_at = self._clock.now()
        await self._session.commit()
        await self._session.refresh(row)
        return _subscription_to_entity(row)

    async def get_latest_user_subscription(self, user_id: str) -> Subscription | None:
        """Return the most recently created subscription in any status.

        Payment settlement uses this to reactivate an expired/cancelled row in
        place, while entitlement checks continue to use the active/grace-only
        lookup above.
        """
        stmt = (
            select(SubscriptionModel)
            .where(SubscriptionModel.user_id == user_id)
            .order_by(SubscriptionModel.created_at.desc())
            .limit(1)
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _subscription_to_entity(row) if row is not None else None

    async def get_expiring_subscriptions(self, days_until_expiry: int) -> list[Subscription]:
        """Get subscriptions expiring within specified days."""
        cutoff = self._clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
        target = cutoff + timedelta(days=days_until_expiry)

        stmt = (
            select(SubscriptionModel)
            .where(
                and_(
                    SubscriptionModel.status == SubscriptionStatus.ACTIVE.value,
                    SubscriptionModel.expires_at.isnot(None),
                    SubscriptionModel.expires_at <= target,
                    SubscriptionModel.expires_at >= cutoff,
                )
            )
            .order_by(SubscriptionModel.expires_at)
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_subscription_to_entity(row) for row in rows]

    async def get_grace_period_subscriptions(self) -> list[Subscription]:
        """Get subscriptions in grace period."""
        stmt = select(SubscriptionModel).where(
            SubscriptionModel.status == SubscriptionStatus.GRACE_PERIOD.value
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_subscription_to_entity(row) for row in rows]


class TransactionRepository:
    """Repository for payment transaction operations."""

    def __init__(self, session: AsyncSession, *, clock: ClockPort):
        self._session = session
        self._clock: ClockPort = clock

    async def create_transaction(self, transaction: Transaction) -> Transaction:
        """Create a new transaction."""
        row = TransactionModel(
            id=transaction.id,
            user_id=transaction.user_id,
            type=transaction.type.value,
            plan_id=transaction.plan_id,
            amount_toman=transaction.amount_toman,
            credits_added=transaction.credits_added,
            payment_method=transaction.payment_method.value,
            status=transaction.status.value,
            payment_gateway_id=transaction.payment_gateway_id,
        )
        self._session.add(row)
        await self._session.commit()
        await self._session.refresh(row)
        return _transaction_to_entity(row)

    async def get_pending_plan_purchase(self, user_id: str, plan_id: str) -> Transaction | None:
        """Return the latest uncompleted purchase for this user and plan."""
        stmt = (
            select(TransactionModel)
            .where(
                TransactionModel.user_id == user_id,
                TransactionModel.plan_id == plan_id,
                TransactionModel.type == TransactionType.SUBSCRIPTION.value,
                TransactionModel.status.in_(
                    (
                        TransactionStatus.INITIATED.value,
                        TransactionStatus.PENDING.value,
                    )
                ),
            )
            .order_by(TransactionModel.created_at.desc())
        )
        row = (await self._session.execute(stmt)).scalars().first()
        return _transaction_to_entity(row) if row is not None else None

    async def get_transaction(self, transaction_id: str) -> Transaction | None:
        """Get a transaction by ID."""
        row = await self._session.get(TransactionModel, transaction_id)
        if row is None:
            return None
        return _transaction_to_entity(row)

    async def get_transaction_by_gateway_id(self, gateway_id: str) -> Transaction | None:
        """Get a transaction by payment gateway ID."""
        stmt = select(TransactionModel).where(TransactionModel.payment_gateway_id == gateway_id)
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return _transaction_to_entity(row)

    async def update_transaction(
        self, transaction_id: str, updates: dict[str, Any]
    ) -> Transaction | None:
        """Update a transaction."""
        row = await self._session.get(TransactionModel, transaction_id)
        if row is None:
            return None

        for key, value in updates.items():
            if hasattr(row, key):
                if key == "status" and isinstance(value, TransactionStatus):
                    setattr(row, key, value.value)
                else:
                    setattr(row, key, value)

        row.updated_at = self._clock.now()
        await self._session.commit()
        await self._session.refresh(row)
        return _transaction_to_entity(row)

    async def get_user_transactions(
        self,
        user_id: str,
        status: TransactionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[Transaction]:
        """Get transactions for a user with optional filtering."""
        stmt = select(TransactionModel).where(TransactionModel.user_id == user_id)

        if status:
            stmt = stmt.where(TransactionModel.status == status.value)
        if start_date is not None:
            stmt = stmt.where(TransactionModel.created_at >= start_date)
        if end_date is not None:
            stmt = stmt.where(TransactionModel.created_at <= end_date)

        stmt = stmt.order_by(TransactionModel.created_at.desc()).limit(limit).offset(offset)

        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_transaction_to_entity(row) for row in rows]

    async def get_stale_pending_transactions(
        self,
        older_than: datetime,
        *,
        limit: int = 500,
    ) -> list[Transaction]:
        """Return transactions stuck in INITIATED/PENDING since before ``older_than``.

        These are payments left in limbo: the user abandoned the checkout, or the
        gateway callback that would have completed/failed the transaction was
        missed. The reconciliation job (see
        :meth:`PaymentService.reconcile_pending_payments`) resolves each one so
        money is never left hanging. Ordered oldest-first and bounded by ``limit``
        so a single run makes steady progress without unbounded work.
        """
        stmt = (
            select(TransactionModel)
            .where(
                TransactionModel.status.in_(
                    (
                        TransactionStatus.INITIATED.value,
                        TransactionStatus.PENDING.value,
                    )
                ),
                TransactionModel.created_at < older_than,
            )
            .order_by(TransactionModel.created_at.asc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_transaction_to_entity(row) for row in rows]


def _credit_balance_to_entity(row: CreditBalanceModel) -> CreditBalance:
    """Convert CreditBalanceModel to CreditBalance entity."""
    return CreditBalance(
        user_id=row.user_id,
        total_credits=row.total_credits,
        reserved_credits=row.reserved_credits,
        version=row.version,
        last_deduction_at=row.last_deduction_at,
        last_addition_at=row.last_addition_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _credit_ledger_to_entity(row: CreditLedgerModel) -> CreditLedgerEntry:
    """Convert CreditLedgerModel to CreditLedgerEntry entity."""
    return CreditLedgerEntry(
        id=row.id,
        user_id=row.user_id,
        transaction_type=row.transaction_type,
        amount=row.amount,
        balance_after=row.balance_after,
        source=CreditSource(row.source),
        reference_id=row.reference_id,
        idempotency_key=row.idempotency_key,
        metadata=row.extra_data,
        created_at=row.created_at,
    )


def _credit_reservation_to_entity(row: CreditReservationModel) -> CreditReservation:
    """Convert CreditReservationModel to CreditReservation entity."""
    return CreditReservation(
        id=row.id,
        user_id=row.user_id,
        amount_reserved=row.amount_reserved,
        state=ReservationState(row.state),
        reference_id=row.reference_id,
        idempotency_key=row.idempotency_key,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _credit_expiration_to_entity(row: CreditExpirationModel) -> CreditExpiration:
    """Convert CreditExpirationModel to CreditExpiration entity."""
    return CreditExpiration(
        id=row.id,
        user_id=row.user_id,
        credits=row.credits,
        expires_at=row.expires_at,
        source=CreditSource(row.source),
        source_id=row.source_id,
        is_expired=row.is_expired,
        created_at=row.created_at,
    )


def _plan_to_entity(row: PlanModel) -> Plan:
    """Convert PlanModel to Plan entity."""
    return Plan(
        id=row.id,
        name=row.name,
        name_fa=row.name_fa,
        tier=PlanTier(row.tier),
        credits=row.credits,
        price=Price(amount=row.price_toman, currency_code="IRT"),
        validity_period_days=row.validity_period_days,
        features=row.features,
        is_active=row.is_active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _subscription_to_entity(row: SubscriptionModel) -> Subscription:
    """Convert SubscriptionModel to Subscription entity."""
    return Subscription(
        id=row.id,
        user_id=row.user_id,
        plan_id=row.plan_id,
        status=SubscriptionStatus(row.status),
        started_at=row.started_at,
        expires_at=row.expires_at,
        grace_period_until=row.grace_period_until,
        canceled_at=row.canceled_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _transaction_to_entity(row: TransactionModel) -> Transaction:
    """Convert TransactionModel to Transaction entity."""
    return Transaction(
        id=row.id,
        user_id=row.user_id,
        type=TransactionType(row.type),
        amount_toman=row.amount_toman,
        credits_added=row.credits_added,
        payment_method=PaymentMethod(row.payment_method),
        status=TransactionStatus(row.status),
        plan_id=row.plan_id,
        payment_gateway_id=row.payment_gateway_id,
        ref_id=row.ref_id,
        payment_gateway_response=row.payment_gateway_response,
        error_message=row.error_message,
        completed_at=row.completed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class UsageCostRepository:
    """Repository for immutable usage-cost ledger operations."""

    def __init__(self, session: AsyncSession, *, id_generator: IdGeneratorPort):
        self._session = session
        self._ids: IdGeneratorPort = id_generator

    async def record(
        self,
        *,
        user_id: str,
        idempotency_key: str,
        feature_type: str,
        provider: str,
        model: str,
        reference_id: str | None = None,
        # Usage quantities
        audio_duration_sec: float | None = None,
        asr_request_count: int | None = None,
        asr_retry_count: int | None = None,
        asr_latency_ms: float | None = None,
        estimated_tokens: int | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        # Storage
        storage_bytes: int | None = None,
        storage_retention_days: float | None = None,
        egress_bytes: int | None = None,
        # Provider cost
        provider_cost: float | None = None,
        provider_currency: str | None = None,
        cost_toman: float | None = None,
        fx_rate: float | None = None,
        # Credits charged
        credits_charged: int | None = None,
        # Payment details
        payment_amount_toman: int | None = None,
        payment_gateway_fee_toman: int | None = None,
        credits_purchased: int | None = None,
        # Infrastructure
        worker_cpu_sec: float | None = None,
        queue_wait_sec: float | None = None,
        # Metadata
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Record an immutable usage-cost entry (idempotent)."""
        # Check idempotency first
        existing = await self._session.get(UsageCostRecordModel, idempotency_key)
        if existing is not None:
            return  # Already recorded

        row = UsageCostRecordModel(
            id=self._ids.new_id("ucr"),
            idempotency_key=idempotency_key,
            user_id=user_id,
            feature_type=feature_type,
            provider=provider,
            model=model,
            reference_id=reference_id,
            audio_duration_sec=audio_duration_sec,
            asr_request_count=asr_request_count,
            asr_retry_count=asr_retry_count,
            asr_latency_ms=asr_latency_ms,
            estimated_tokens=estimated_tokens,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            storage_bytes=storage_bytes,
            storage_retention_days=storage_retention_days,
            egress_bytes=egress_bytes,
            provider_cost=provider_cost,
            provider_currency=provider_currency,
            cost_toman=cost_toman,
            fx_rate=fx_rate,
            credits_charged=credits_charged,
            payment_amount_toman=payment_amount_toman,
            payment_gateway_fee_toman=payment_gateway_fee_toman,
            credits_purchased=credits_purchased,
            worker_cpu_sec=worker_cpu_sec,
            queue_wait_sec=queue_wait_sec,
            extra_data=metadata,
        )
        self._session.add(row)
        await self._session.commit()

    async def get_by_reference(
        self,
        reference_id: str,
        feature_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Get usage-cost records by reference_id (e.g., transcription_id)."""
        stmt = select(UsageCostRecordModel).where(
            UsageCostRecordModel.reference_id == reference_id
        )
        if feature_type:
            stmt = stmt.where(UsageCostRecordModel.feature_type == feature_type)
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_usage_cost_to_dict(row) for row in rows]

    async def get_by_user(
        self,
        user_id: str,
        feature_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Get usage-cost records for a user."""
        stmt = (
            select(UsageCostRecordModel)
            .where(UsageCostRecordModel.user_id == user_id)
            .order_by(UsageCostRecordModel.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if feature_type:
            stmt = stmt.where(UsageCostRecordModel.feature_type == feature_type)
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_usage_cost_to_dict(row) for row in rows]

    async def aggregate_cost_by_feature(
        self,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Aggregate total cost and credits by feature_type for reporting."""
        stmt = select(
            UsageCostRecordModel.feature_type,
            func.count(UsageCostRecordModel.id).label("record_count"),
            func.coalesce(func.sum(UsageCostRecordModel.cost_toman), 0).label("total_cost_toman"),
            func.coalesce(func.sum(UsageCostRecordModel.credits_charged), 0).label("total_credits_charged"),
            func.coalesce(func.sum(UsageCostRecordModel.audio_duration_sec), 0).label("total_audio_sec"),
            func.coalesce(func.sum(UsageCostRecordModel.input_tokens), 0).label("total_input_tokens"),
            func.coalesce(func.sum(UsageCostRecordModel.output_tokens), 0).label("total_output_tokens"),
        ).group_by(UsageCostRecordModel.feature_type)

        if start_date:
            stmt = stmt.where(UsageCostRecordModel.created_at >= start_date)
        if end_date:
            stmt = stmt.where(UsageCostRecordModel.created_at <= end_date)

        result = await self._session.execute(stmt)
        return [dict(row._mapping) for row in result]


class FxRateRepository:
    """Repository for FX rate operations."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_rate(self, currency_code: str) -> float | None:
        """Get FX rate for a currency (returns rate_to_irr)."""
        row = await self._session.get(FxRateModel, currency_code)
        return float(row.rate_to_irr) if row else None

    async def set_rate(
        self,
        currency_code: str,
        rate_to_irr: float,
        source: str = "manual",
    ) -> None:
        """Set or update an FX rate."""
        row = FxRateModel(
            currency_code=currency_code,
            rate_to_irr=rate_to_irr,
            source=source,
        )
        self._session.add(row)
        await self._session.commit()

    async def get_all_rates(self) -> dict[str, float]:
        """Get all FX rates."""
        stmt = select(FxRateModel)
        result = await self._session.execute(stmt)
        return {row.currency_code: float(row.rate_to_irr) for row in result.scalars()}


def _usage_cost_to_dict(row: UsageCostRecordModel) -> dict[str, Any]:
    """Convert UsageCostRecordModel to dict for API response."""
    return {
        "id": row.id,
        "idempotency_key": row.idempotency_key,
        "user_id": row.user_id,
        "feature_type": row.feature_type,
        "provider": row.provider,
        "model": row.model,
        "reference_id": row.reference_id,
        "audio_duration_sec": float(row.audio_duration_sec) if row.audio_duration_sec else None,
        "asr_request_count": row.asr_request_count,
        "asr_retry_count": row.asr_retry_count,
        "asr_latency_ms": float(row.asr_latency_ms) if row.asr_latency_ms else None,
        "estimated_tokens": row.estimated_tokens,
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "storage_bytes": row.storage_bytes,
        "storage_retention_days": float(row.storage_retention_days) if row.storage_retention_days else None,
        "egress_bytes": row.egress_bytes,
        "provider_cost": float(row.provider_cost) if row.provider_cost else None,
        "provider_currency": row.provider_currency,
        "cost_toman": float(row.cost_toman) if row.cost_toman else None,
        "fx_rate": float(row.fx_rate) if row.fx_rate else None,
        "credits_charged": row.credits_charged,
        "payment_amount_toman": row.payment_amount_toman,
        "payment_gateway_fee_toman": row.payment_gateway_fee_toman,
        "credits_purchased": row.credits_purchased,
        "worker_cpu_sec": float(row.worker_cpu_sec) if row.worker_cpu_sec else None,
        "queue_wait_sec": float(row.queue_wait_sec) if row.queue_wait_sec else None,
        "extra_data": row.extra_data,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
