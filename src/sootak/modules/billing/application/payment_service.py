"""Payment service for handling payment transactions."""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.application.credit_service import BillingService
from sootak.modules.billing.domain.entities import (
    DowngradeNotAllowedError,
    Subscription,
    SubscriptionRequiredError,
    Transaction,
)
from sootak.modules.billing.domain.enums import (
    CreditSource,
    PaymentMethod,
    PlanTier,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.domain.ports import (
    PaymentCallbackRequest,
    PaymentInitiationRequest,
    PaymentVerificationRequest,
)
from sootak.modules.billing.infrastructure.models import TransactionModel
from sootak.modules.billing.infrastructure.repositories import (
    PlanRepository,
    SubscriptionRepository,
    TransactionRepository,
)


if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from datetime import datetime

    from sootak.modules.billing.domain.ports import (
        ClockPort,
        EventPublisherPort,
        IdGeneratorPort,
        PaymentGatewayPort,
        SettingsPort,
    )


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PaymentCompletion:
    kind: str
    tier: str | None
    credits_added: int
    new_total_balance: int
    new_available_balance: int
    expires_at: datetime | None
    action: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "tier": self.tier,
            "credits_added": self.credits_added,
            "new_total_balance": self.new_total_balance,
            "new_available_balance": self.new_available_balance,
            "expires_at": self.expires_at,
            "action": self.action,
        }


class PaymentService:
    """Service for payment operations."""

    def __init__(
        self,
        session: AsyncSession,
        payment_gateways: dict[str, PaymentGatewayPort],
        *,
        config: SettingsPort,
        clock: ClockPort,
        id_generator: IdGeneratorPort,
        event_publisher: EventPublisherPort | None = None,
        usage_cost_recorder: Any = None,
    ):
        self._session = session
        self._clock: ClockPort = clock
        self._ids: IdGeneratorPort = id_generator
        self._settings: SettingsPort = config
        self._transaction_repo = TransactionRepository(session, clock=self._clock)
        self._plan_repo = PlanRepository(session, clock=self._clock)
        self._subscription_repo = SubscriptionRepository(session, clock=self._clock)
        self._usage_cost_recorder = usage_cost_recorder
        self._billing_service = BillingService(
            session,
            event_publisher=event_publisher,
            usage_cost_recorder=usage_cost_recorder,
            config=self._settings,
            clock=self._clock,
            id_generator=self._ids,
        )

        # Register the explicitly injected payment gateways. There is no
        # implicit fallback: the composition root builds and wires the concrete
        # adapters (see ``sootak.app.bootstrap.billing_adapters``).
        self._gateways: dict[str, PaymentGatewayPort] = {}
        for gateway in payment_gateways.values():
            self._register_gateway(gateway)

    def _register_gateway(self, gateway: PaymentGatewayPort) -> None:
        """Register a payment gateway."""
        gateway_name = gateway.get_gateway_name()
        self._gateways[gateway_name] = gateway
        logger.debug(f"Registered payment gateway: {gateway_name}")

    def _get_gateway(self, gateway_name: str) -> PaymentGatewayPort:
        """Get a payment gateway by name."""
        gateway = self._gateways.get(gateway_name)
        if gateway is None:
            raise ValueError(f"Payment gateway not found: {gateway_name}")
        return gateway

    async def initiate_zarinpal_payment(self, user_id: str, plan_id: str) -> dict[str, Any]:
        """
        Initiate Zarinpal payment for a plan purchase.

        Args:
            user_id: User ID
            plan_id: Plan ID to purchase

        Returns:
            dict with transaction_id, authority, and payment_url
        """
        # Get plan
        plan = await self._plan_repo.get_plan(plan_id)
        if plan is None:
            raise ValueError(f"Plan not found: {plan_id}")

        existing = await self._pending_or_allowed_plan_purchase(user_id, plan)
        if existing is not None:
            return {
                "transaction_id": existing.id,
                "status": "reused",
                "reused": True,
                "authority": existing.payment_gateway_id,
                "payment_url": None,
            }

        # Create transaction (guarded against a concurrent initiate winning the
        # partial-unique index race — see 0025_active_plan_purchase_unique).
        transaction_id = self._ids.new_id("txn")
        transaction = Transaction(
            id=transaction_id,
            user_id=user_id,
            type=TransactionType.SUBSCRIPTION,
            plan_id=plan_id,
            amount_toman=plan.price.amount,
            credits_added=plan.credits,
            payment_method=PaymentMethod.ZARINPAL,
            status=TransactionStatus.INITIATED,
        )
        raced = await self._insert_transaction_or_fetch_winner(transaction)
        if raced is not None:
            return {
                "transaction_id": raced.id,
                "status": "reused",
                "reused": True,
                "authority": raced.payment_gateway_id,
                "payment_url": None,
            }

        # Request payment from Zarinpal using abstract interface.
        # Create callback URL (join safely whether or not the configured base
        # already carries a query string).
        separator = "?" if "?" not in self._settings.zarinpal_callback_url else "&"

        try:
            gateway = self._get_gateway("zarinpal")
            request = PaymentInitiationRequest(
                amount=plan.price.amount,
                description=f"خرید پلن {plan.name_fa} - {plan.credits} اعتبار",
                callback_url=f"{self._settings.zarinpal_callback_url}{separator}transaction_id={transaction_id}",
                transaction_id=transaction_id,
                metadata={
                    "user_id": user_id,
                    "plan_id": plan_id,
                },
            )
            result = await gateway.initiate_payment(request)

            if not result.success:
                raise Exception(result.error_message or "Payment initiation failed")

            # Update transaction with gateway ID
            await self._transaction_repo.update_transaction(
                transaction_id=transaction_id,
                updates={
                    "status": TransactionStatus.PENDING,
                    "payment_gateway_id": result.gateway_payment_id,
                },
            )

            await self._session.commit()

            logger.info(
                f"Zarinpal payment initiated: transaction_id={transaction_id}, "
                f"authority={result.gateway_payment_id}"
            )

            return {
                "transaction_id": transaction_id,
                "authority": result.gateway_payment_id,
                "payment_url": result.payment_url,
            }

        except Exception as exc:
            # Mark transaction as failed
            await self._transaction_repo.update_transaction(
                transaction_id=transaction_id,
                updates={
                    "status": TransactionStatus.FAILED,
                    "error_message": str(exc),
                },
            )
            await self._session.commit()
            raise

    async def initiate_zarinpal_top_up(self, user_id: str, credits: int) -> dict[str, Any]:
        """Initiate Zarinpal payment for a fixed top-up option."""
        # Frozen credits cannot be topped up without an active/grace subscription.
        await self._require_active_or_grace_subscription(user_id)
        # Single source of truth for top-up pricing (config; see BUG-16). No
        # hardcoded price table here or in the mini-app router.
        amount_toman = self._settings.billing_top_up_options.get(credits)
        if amount_toman is None:
            raise ValueError(f"Unsupported top-up credit amount: {credits}")

        transaction_id = self._ids.new_id("txn")
        transaction = Transaction(
            id=transaction_id,
            user_id=user_id,
            type=TransactionType.TOP_UP,
            amount_toman=amount_toman,
            credits_added=credits,
            payment_method=PaymentMethod.ZARINPAL,
            status=TransactionStatus.INITIATED,
        )

        await self._transaction_repo.create_transaction(transaction)
        separator = "?" if "?" not in self._settings.zarinpal_callback_url else "&"
        callback_url = (
            f"{self._settings.zarinpal_callback_url}{separator}transaction_id={transaction_id}"
        )

        try:
            gateway = self._get_gateway("zarinpal")
            request = PaymentInitiationRequest(
                amount=amount_toman,
                description=f"شارژ {credits} اعتبار سوتک",
                callback_url=callback_url,
                transaction_id=transaction_id,
                metadata={
                    "user_id": user_id,
                    "credits": credits,
                    "type": TransactionType.TOP_UP.value,
                },
            )
            result = await gateway.initiate_payment(request)

            if not result.success:
                raise Exception(result.error_message or "Payment initiation failed")

            await self._transaction_repo.update_transaction(
                transaction_id=transaction_id,
                updates={
                    "status": TransactionStatus.PENDING,
                    "payment_gateway_id": result.gateway_payment_id,
                },
            )
            await self._session.commit()

            return {
                "transaction_id": transaction_id,
                "authority": result.gateway_payment_id,
                "payment_url": result.payment_url,
            }
        except Exception as exc:
            await self._transaction_repo.update_transaction(
                transaction_id=transaction_id,
                updates={
                    "status": TransactionStatus.FAILED,
                    "error_message": str(exc),
                },
            )
            await self._session.commit()
            raise

    async def verify_zarinpal_callback(self, authority: str, status: str) -> dict[str, Any]:
        """
        Verify Zarinpal payment callback.

        Args:
            authority: Payment authority from callback
            status: Payment status from callback

        Returns:
            dict with verification result
        """
        # Get transaction by gateway ID
        transaction = await self._transaction_repo.get_transaction_by_gateway_id(authority)
        if transaction is None:
            raise ValueError(f"Transaction not found for authority: {authority}")

        # Check if already processed
        if transaction.status == TransactionStatus.COMPLETED:
            logger.info(f"Transaction already completed: {transaction.id}")
            return {
                "transaction_id": transaction.id,
                "status": "already_completed",
                "verified": True,
            }

        # Check callback status using abstract interface
        gateway = self._get_gateway("zarinpal")
        callback_request = PaymentCallbackRequest(
            callback_data={"authority": authority, "status": status},
            transaction_id=transaction.id,
        )
        callback_result = await gateway.handle_callback(callback_request)

        if not callback_result.success:
            # Payment cancelled or failed
            await self._transaction_repo.update_transaction(
                transaction_id=transaction.id,
                updates={
                    "status": TransactionStatus.FAILED,
                    "error_message": callback_result.error_message,
                },
            )
            await self._session.commit()

            return {
                "transaction_id": transaction.id,
                "status": "failed",
                "verified": False,
                "error": callback_result.error_message,
            }

        # Verify with Zarinpal using abstract interface
        try:
            verify_request = PaymentVerificationRequest(
                gateway_payment_id=authority,
                amount=transaction.amount_toman,
                transaction_id=transaction.id,
            )
            result = await gateway.verify_payment(verify_request)

            if result.verified:
                # BUG-13: verify the gateway-reported paid amount matches the
                # expected amount (in Rial) before crediting. Fail closed on any
                # mismatch so a tampered/mismatched callback cannot credit a plan
                # the user did not fully pay for (Req 6.4).
                from sootak.modules.billing.infrastructure.payment_adapters import (
                    TOMAN_TO_RIAL,
                )

                expected_rial = transaction.amount_toman * TOMAN_TO_RIAL
                reported_amount = (result.gateway_response or {}).get("amount")
                if reported_amount is not None and int(reported_amount) != expected_rial:
                    logger.error(
                        f"Zarinpal amount_mismatch: transaction={transaction.id}, "
                        f"reported={reported_amount} Rial, expected={expected_rial} Rial"
                    )
                    await self._transaction_repo.update_transaction(
                        transaction_id=transaction.id,
                        updates={
                            "status": TransactionStatus.FAILED,
                            "error_message": (
                                f"amount_mismatch: gateway reported {reported_amount} Rial, "
                                f"expected {expected_rial} Rial"
                            ),
                            "payment_gateway_response": result.gateway_response,
                        },
                    )
                    await self._session.commit()

                    return {
                        "transaction_id": transaction.id,
                        "status": "amount_mismatch",
                        "verified": False,
                        "error_code": "amount_mismatch",
                    }

                # Payment successful - complete transaction. The completion path
                # is row-locked and exactly-once: a concurrent/duplicate callback
                # that loses the race gets ``completed_now=False`` and no credit.
                completed_now = await self._complete_transaction(
                    transaction, result.gateway_response or {}
                )

                return {
                    "transaction_id": transaction.id,
                    "status": "completed" if completed_now else "already_completed",
                    "verified": True,
                    "ref_id": result.ref_id,
                    "completion": (
                        completed_now.as_dict() if completed_now is not None else None
                    ),
                }
            # Verification failed. A transient error (network/gateway hiccup) is
            # inconclusive — the user may well have paid — so leave the
            # transaction PENDING for the reconciliation sweep to retry instead
            # of terminally failing a possibly-paid payment.
            if result.error_code in self._TRANSIENT_VERIFY_ERROR_CODES:
                logger.warning(
                    "Zarinpal transient verify error for transaction %s (%s); leaving PENDING",
                    transaction.id,
                    result.error_code,
                )
                await self._session.rollback()
                return {
                    "transaction_id": transaction.id,
                    "status": "verification_pending",
                    "verified": False,
                    "error_code": result.error_code,
                }

            await self._transaction_repo.update_transaction(
                transaction_id=transaction.id,
                updates={
                    "status": TransactionStatus.FAILED,
                    "error_message": f"Verification failed: {result.error_code}",
                    "payment_gateway_response": result.gateway_response,
                },
            )
            await self._session.commit()

            return {
                "transaction_id": transaction.id,
                "status": "verification_failed",
                "verified": False,
                "error_code": result.error_code,
            }

        except Exception as exc:
            # Never mark FAILED on an unexpected error (DB hiccup, bug, ...):
            # the user may already have paid. Roll back any partial writes and
            # re-raise; the transaction stays PENDING so the reconciliation
            # sweep retries verification on its next run.
            logger.exception("Zarinpal verification error: %s", exc)
            await self._session.rollback()
            raise

    async def initiate_bale_wallet_payment(
        self, user_id: str, chat_id: int, plan_id: str
    ) -> dict[str, Any]:
        """
        Initiate Bale Wallet payment for a plan purchase.

        Args:
            user_id: User ID
            chat_id: Bale chat ID
            plan_id: Plan ID to purchase

        Returns:
            dict with transaction_id and invoice details
        """
        # Check if Bale Wallet gateway is available
        try:
            gateway = self._get_gateway("bale_wallet")
        except ValueError:
            raise ValueError("Bale Wallet adapter not configured")

        # Get plan
        plan = await self._plan_repo.get_plan(plan_id)
        if plan is None:
            raise ValueError(f"Plan not found: {plan_id}")

        existing = await self._pending_or_allowed_plan_purchase(user_id, plan)
        if existing is not None:
            return {
                "transaction_id": existing.id,
                "status": "reused",
                "reused": True,
                "authority": existing.payment_gateway_id,
                "payment_url": None,
            }

        # Create transaction (guarded against a concurrent initiate winning the
        # partial-unique index race — see 0025_active_plan_purchase_unique).
        transaction_id = self._ids.new_id("txn")
        transaction = Transaction(
            id=transaction_id,
            user_id=user_id,
            type=TransactionType.SUBSCRIPTION,
            plan_id=plan_id,
            amount_toman=plan.price.amount,
            credits_added=plan.credits,
            payment_method=PaymentMethod.BALE_WALLET,
            status=TransactionStatus.INITIATED,
        )
        raced = await self._insert_transaction_or_fetch_winner(transaction)
        if raced is not None:
            return {
                "transaction_id": raced.id,
                "status": "reused",
                "reused": True,
                "authority": raced.payment_gateway_id,
                "payment_url": None,
            }

        # Send invoice via Bale using abstract interface
        try:
            request = PaymentInitiationRequest(
                amount=plan.price.amount,
                description=f"پلن {plan.name_fa}",
                callback_url="",  # Not used for Bale Wallet
                transaction_id=transaction_id,
                metadata={
                    "chat_id": chat_id,
                    "plan_name": plan.name_fa,
                    "credits": plan.credits,
                    "validity_days": plan.validity_period_days,
                },
            )
            result = await gateway.initiate_payment(request)

            if not result.success:
                raise Exception(result.error_message or "Invoice sending failed")

            # Update transaction status
            await self._transaction_repo.update_transaction(
                transaction_id=transaction_id,
                updates={"status": TransactionStatus.PENDING},
            )

            await self._session.commit()

            logger.info(f"Bale invoice sent: transaction_id={transaction_id}")

            return {
                "transaction_id": transaction_id,
                "status": "invoice_sent",
            }

        except Exception as exc:
            # Mark transaction as failed
            await self._transaction_repo.update_transaction(
                transaction_id=transaction_id,
                updates={
                    "status": TransactionStatus.FAILED,
                    "error_message": str(exc),
                },
            )
            await self._session.commit()
            raise

    async def initiate_bale_wallet_top_up(self, user_id: str, chat_id: int, credits: int) -> dict[str, Any]:
        """Send a Bale Wallet invoice for a configured, eligible top-up."""
        gateway = self._get_gateway("bale_wallet")
        await self._require_active_or_grace_subscription(user_id)
        amount_toman = self._settings.billing_top_up_options.get(credits)
        if amount_toman is None:
            raise ValueError(f"Unsupported top-up credit amount: {credits}")

        transaction_id = self._ids.new_id("txn")
        transaction = Transaction(
            id=transaction_id, user_id=user_id, type=TransactionType.TOP_UP,
            amount_toman=amount_toman, credits_added=credits,
            payment_method=PaymentMethod.BALE_WALLET, status=TransactionStatus.INITIATED,
        )
        await self._transaction_repo.create_transaction(transaction)
        try:
            result = await gateway.initiate_payment(PaymentInitiationRequest(
                amount=amount_toman, description=f"شارژ {credits} اعتبار سوتک",
                callback_url="", transaction_id=transaction_id,
                metadata={"chat_id": chat_id, "credits": credits, "type": TransactionType.TOP_UP.value},
            ))
            if not result.success:
                raise Exception(result.error_message or "Invoice sending failed")
            await self._transaction_repo.update_transaction(
                transaction_id=transaction_id, updates={"status": TransactionStatus.PENDING}
            )
            await self._session.commit()
            return {"transaction_id": transaction_id, "status": "invoice_sent"}
        except Exception as exc:
            await self._transaction_repo.update_transaction(
                transaction_id=transaction_id,
                updates={"status": TransactionStatus.FAILED, "error_message": str(exc)},
            )
            await self._session.commit()
            raise

    async def handle_pre_checkout_query(self, query: dict[str, Any]) -> bool:
        """Validate a Bale pre-checkout query and RETURN the approve decision.

        SINGLE RESPONSIBILITY (P0 double-answer fix): this method ONLY validates
        the referenced transaction (it must exist and be PENDING) and returns the
        approve/reject decision as a bool. It does NOT answer the Bale
        pre-checkout query — the ingress/worker handler answers it EXACTLY ONCE
        based on this return value. A Bale pre-checkout can be answered only once
        within a ~10s window, so validation is a single fast DB lookup with no
        network call, keeping us well inside that window.

        Args:
            query: Pre-checkout query data (``id``, ``invoice_payload``).

        Returns:
            ``True`` to approve the charge, ``False`` to reject it (unknown,
            expired, or already-processed transaction — the user is never charged
            for a rejected query, Req 7.1).
        """
        # The Bale-wallet gateway must be wired (a live bot transport). Without
        # it we cannot honor the payment, so fail closed (reject).
        try:
            self._get_gateway("bale_wallet")
        except ValueError:
            return False

        payload = query.get("invoice_payload")

        # Validate the transaction: it must exist and be awaiting payment.
        transaction = await self._transaction_repo.get_transaction(payload) if payload else None
        return transaction is not None and transaction.status == TransactionStatus.PENDING

    async def handle_successful_payment(self, payment: dict[str, Any]) -> dict[str, Any]:
        """
        Handle successful Bale Wallet payment.

        Args:
            payment: Successful payment data

        Returns:
            dict with completion result
        """
        payload = payment["invoice_payload"]

        # Get transaction
        transaction = await self._transaction_repo.get_transaction(payload)
        if transaction is None:
            raise ValueError(f"Transaction not found: {payload}")

        # Check if already completed
        if transaction.status == TransactionStatus.COMPLETED:
            logger.info(f"Transaction already completed: {transaction.id}")
            return {
                "transaction_id": transaction.id,
                "status": "already_completed",
            }

        # Handle callback using abstract interface
        gateway = self._get_gateway("bale_wallet")
        callback_request = PaymentCallbackRequest(
            callback_data={"type": "successful_payment", **payment},
            transaction_id=transaction.id,
        )
        result = await gateway.handle_callback(callback_request)

        if result.should_complete_transaction:
            # Complete transaction
            gateway_response = {
                "telegram_payment_charge_id": payment.get("telegram_payment_charge_id"),
                "provider_payment_charge_id": payment.get("provider_payment_charge_id"),
            }

            completed_now = await self._complete_transaction(transaction, gateway_response)

            return {
                "transaction_id": transaction.id,
                "status": "completed" if completed_now else "already_completed",
                "completion": (
                    completed_now.as_dict() if completed_now is not None else None
                ),
            }
        return {
            "transaction_id": transaction.id,
            "status": "not_completed",
            "error": result.error_message,
        }

    async def _lock_transaction_row(self, transaction_id: str) -> TransactionModel | None:
        """Acquire a row-level lock (``SELECT ... FOR UPDATE``) on the transaction.

        This serializes concurrent payment callbacks for the same transaction
        (Zarinpal retries, user double-submits, the async completion worker): a
        second callback blocks here until the first commits, then observes the
        ``COMPLETED`` status and no-ops. It makes the "already completed?" check
        and the settlement write a single atomic, exactly-once unit — closing the
        double-credit window (BUG-15, Req 6.6, Req 4.3).
        """
        stmt = (
            select(TransactionModel).where(TransactionModel.id == transaction_id).with_for_update()
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def _insert_transaction_or_fetch_winner(
        self, transaction: Transaction
    ) -> Transaction | None:
        """Insert an INITIATED transaction, or return the concurrent winner.

        Backstop for the initiate TOCTOU: two simultaneous initiations can both
        pass the pending-purchase pre-check; the DB-level partial unique index
        (``uq_transactions_active_plan_purchase``) lets exactly one insert
        succeed. The loser rolls back and returns the winning transaction so the
        caller can serve its checkout instead of creating a second payable
        invoice. Returns ``None`` when this call's insert won.
        """
        from sqlalchemy.exc import IntegrityError

        try:
            await self._transaction_repo.create_transaction(transaction)
            return None
        except IntegrityError:
            await self._session.rollback()
            if transaction.plan_id is not None:
                winner = await self._transaction_repo.get_pending_plan_purchase(
                    transaction.user_id, transaction.plan_id
                )
                if winner is not None:
                    return winner
            raise

    @asynccontextmanager
    async def _atomic_settlement(self) -> AsyncIterator[None]:
        """Coalesce the multi-step settlement into a single commit.

        Credits (FIFO ledger + balance), subscription, and the transaction status
        must land as ONE atomic unit (Req 6.6). The reused billing/subscription
        helpers each issue their own ``commit()`` mid-flow; those intermediate
        commits would release the transaction-row ``FOR UPDATE`` lock early and
        split the settlement across several transactions (the original BUG-15
        defect). Within this scope we redirect ``commit`` to ``flush`` so every
        write stays pending in one transaction; the caller performs the single
        real commit on exit, keeping the row lock held throughout.
        """
        real_commit = self._session.commit

        async def _flush_instead() -> None:
            await self._session.flush()

        self._session.commit = _flush_instead  # type: ignore[method-assign]
        try:
            yield
        finally:
            self._session.commit = real_commit  # type: ignore[method-assign]

    async def _lock_and_check_transaction(self, transaction: Transaction) -> object | None:
        """Lock the row and re-check status under the lock (exactly-once gate).

        Returns the locked row, or ``None`` when already COMPLETED (duplicate
        callback — caller returns without crediting again).
        """
        locked = await self._lock_transaction_row(transaction.id)
        if locked is None:
            raise ValueError(f"Transaction not found: {transaction.id}")
        if locked.status == TransactionStatus.COMPLETED.value:
            logger.info(
                f"Transaction already completed (duplicate callback ignored): {transaction.id}"
            )
            return None
        if locked.status == TransactionStatus.REFUNDED.value:
            # Money was returned to the user (ops action); crediting again would
            # give away free credits.
            raise ValueError(f"Transaction {transaction.id} is REFUNDED; refusing to complete it")
        # INITIATED/PENDING are the normal completion states. FAILED is also
        # allowed through deliberately: the reconciliation sweep may have
        # failed a stale transaction before a late-but-genuine callback (or a
        # delayed successful_payment) arrived — the charge really happened, so
        # honoring it here is the money-safe outcome.
        return locked

    async def _settle_transaction(
        self, transaction: Transaction, locked: Any, gateway_response: dict[str, Any]
    ) -> tuple[Any, Any, str | None, datetime | None]:
        """Credits + subscription + status flip as one atomic (flush-only) unit."""
        completion_action: str | None = None
        expires_at: datetime | None = None
        balance = None
        plan = None
        async with self._atomic_settlement():
            if transaction.type == TransactionType.TOP_UP:
                balance = await self._billing_service.add_credits(
                    user_id=transaction.user_id,
                    amount=transaction.credits_added,
                    source=CreditSource.TOP_UP,
                    transaction_id=transaction.id,
                    expiration_days=self._settings.billing_topup_credits_expire_days,
                )
            elif transaction.plan_id:
                plan = await self._plan_repo.get_plan(transaction.plan_id)
                if plan is None:
                    raise ValueError(f"Plan not found for transaction: {transaction.plan_id}")
                balance = await self._billing_service.add_credits(
                    user_id=transaction.user_id,
                    amount=transaction.credits_added,
                    source=CreditSource.SUBSCRIPTION,
                    transaction_id=transaction.id,
                    expiration_days=plan.validity_period_days,
                )
                # Create or update subscription (same atomic unit).
                completion_action, expires_at = await self._create_or_update_subscription(
                    user_id=transaction.user_id, plan=plan, transaction_id=transaction.id
                )
            # Flip status LAST on successful settlements only.
            locked.status = TransactionStatus.COMPLETED.value
            locked.completed_at = self._clock.now()
            locked.payment_gateway_response = gateway_response
            ref_id = gateway_response.get("ref_id")
            if ref_id is not None:
                locked.ref_id = str(ref_id)
            locked.updated_at = self._clock.now()
        return balance, plan, completion_action, expires_at

    async def _record_payment_cost(self, transaction: Transaction) -> None:
        if not self._usage_cost_recorder:
            return
        try:
            payment_method = transaction.payment_method.value
            gateway_fee = int(transaction.amount_toman * self._settings.payment_gateway_fee_percent)
            await self._usage_cost_recorder.record(
                user_id=transaction.user_id,
                idempotency_key=f"cost:payment:{transaction.id}",
                feature_type="payment",
                provider=payment_method,
                model=payment_method,
                reference_id=transaction.id,
                payment_amount_toman=transaction.amount_toman,
                payment_gateway_fee_toman=gateway_fee,
                credits_purchased=transaction.credits_added,
                credits_charged=0,  # Payment adds credits, doesn't charge
                cost_toman=float(transaction.amount_toman),
            )
        except Exception:
            logger.exception("Failed to record payment cost for %s", transaction.id)

    async def _complete_transaction(
        self, transaction: Transaction, gateway_response: dict[str, Any]
    ) -> PaymentCompletion | None:
        """Complete a transaction atomically and exactly-once.

        Locks the transaction row ``FOR UPDATE`` and re-checks the status under
        the lock; if it is already ``COMPLETED`` this is a duplicate callback and
        returns ``None`` WITHOUT crediting again. Otherwise credits,
        subscription, and the ``COMPLETED`` status flip are applied as a single
        atomic unit (one commit, lock held throughout) and returns completion
        details.

        Returns:
            Completion details if this call performed the completion; ``None`` if
            the transaction was already completed by a concurrent/duplicate callback.
        """
        locked = await self._lock_and_check_transaction(transaction)
        if locked is None:
            return None
        try:
            # Credits + subscription + status as one atomic unit. Each reused
            # helper's mid-flow commit is redirected to flush so the row lock is
            # held until the single real commit below.
            balance, plan, completion_action, expires_at = await self._settle_transaction(
                transaction, locked, gateway_response
            )
            # Single atomic commit — persists credits + subscription + status
            # together and releases the FOR UPDATE lock.
            await self._session.commit()
            # Record payment cost for usage ledger (after commit succeeds)
            await self._record_payment_cost(transaction)
        except Exception:
            # Fail closed: roll back the whole settlement (releasing the lock) so
            # no partial credit is persisted; the transaction stays PENDING and
            # the callback caller marks/handles the failure.
            await self._session.rollback()
            raise

        logger.info(
            f"Transaction completed: transaction_id={transaction.id}, "
            f"user_id={transaction.user_id}, credits={transaction.credits_added}"
        )
        if balance is None:
            raise RuntimeError("Payment completion did not produce a balance")
        return PaymentCompletion(
            kind=transaction.type.value,
            tier=plan.tier.value if (plan is not None and transaction.type == TransactionType.SUBSCRIPTION) else None,
            credits_added=transaction.credits_added,
            new_total_balance=balance.total_credits,
            new_available_balance=balance.available_credits,
            expires_at=expires_at,
            action=completion_action,
        )

    # ------------------------------------------------------------------ #
    # Hanging-payment reconciliation.
    #
    # A payment can be stranded in INITIATED/PENDING when the user abandons the
    # checkout or the gateway callback that would have completed/failed it is
    # missed. Left alone, that is money in limbo. This periodic sweep resolves
    # every stale transaction so nothing hangs: a genuinely-paid Zarinpal
    # authority is completed and credited *exactly once* (via the row-locked,
    # idempotent completion path); anything else is marked FAILED — which is
    # effectively a cancel/refund because Zarinpal auto-refunds an unverified
    # authority within its window, and a Bale-wallet transaction left pending
    # without a successful-payment callback was never charged.
    # ------------------------------------------------------------------ #

    # Verify error codes that are transient (network/gateway hiccup) rather than a
    # definitive "not paid" answer. On these we leave the transaction PENDING so a
    # later run can retry, instead of wrongly failing a possibly-paid payment.
    _TRANSIENT_VERIFY_ERROR_CODES = frozenset(
        {"timeout", "http_error", "gateway_error", "exception"}
    )

    async def reconcile_pending_payments(self) -> dict[str, Any]:
        """Resolve every stale INITIATED/PENDING transaction.

        Idempotent and row-safe: it reuses the exactly-once
        :meth:`_complete_transaction` locking path so a payment is never
        double-credited, and re-running the sweep is a no-op once each stale
        transaction has been driven to COMPLETED or FAILED.

        Returns a summary dict with counts per outcome.
        """
        now = self._clock.now()
        cutoff = now - timedelta(minutes=self._settings.payment_pending_timeout_min)
        stale = await self._transaction_repo.get_stale_pending_transactions(cutoff)

        summary = {
            "examined": len(stale),
            "completed": 0,
            "failed": 0,
            "skipped": 0,
        }

        for transaction in stale:
            try:
                if transaction.payment_method == PaymentMethod.ZARINPAL:
                    outcome = await self._reconcile_zarinpal_transaction(transaction)
                elif transaction.payment_method == PaymentMethod.BALE_WALLET:
                    outcome = await self._reconcile_bale_wallet_transaction(transaction)
                else:  # pragma: no cover - defensive; only two methods exist
                    outcome = "skipped"
            except Exception:
                # Never let one problematic transaction abort the whole sweep;
                # roll back its partial work and move on (it stays PENDING and is
                # retried next run).
                logger.exception(
                    "reconcile_pending_payments: error resolving transaction %s",
                    transaction.id,
                )
                await self._session.rollback()
                outcome = "skipped"

            if outcome in ("completed", "already_completed"):
                summary["completed"] += 1
            elif outcome == "failed":
                summary["failed"] += 1
            else:
                summary["skipped"] += 1

        logger.info(
            "reconcile_pending_payments completed: examined=%s completed=%s failed=%s skipped=%s",
            summary["examined"],
            summary["completed"],
            summary["failed"],
            summary["skipped"],
        )
        return summary

    async def _reconcile_zarinpal_transaction(self, transaction: Transaction) -> str:
        """Reconcile a single stale Zarinpal transaction against the gateway."""
        authority = transaction.payment_gateway_id
        if not authority:
            # Abandoned before an authority was ever issued: it can never be paid,
            # so fail it (nothing was charged).
            await self._mark_reconciled_failed(
                transaction,
                "reconcile: abandoned before a Zarinpal authority was issued",
            )
            return "failed"

        gateway = self._get_gateway("zarinpal")
        result = await gateway.verify_payment(
            PaymentVerificationRequest(
                gateway_payment_id=authority,
                amount=transaction.amount_toman,
                transaction_id=transaction.id,
            )
        )

        if result.verified:
            # BUG-13 parity: never credit if the gateway-reported paid amount does
            # not match what we expect. Fail closed on mismatch.
            from sootak.modules.billing.infrastructure.payment_adapters import (
                TOMAN_TO_RIAL,
            )

            expected_rial = transaction.amount_toman * TOMAN_TO_RIAL
            reported_amount = (result.gateway_response or {}).get("amount")
            if reported_amount is not None and int(reported_amount) != expected_rial:
                logger.error(
                    "reconcile amount_mismatch: transaction=%s reported=%s Rial expected=%s Rial",
                    transaction.id,
                    reported_amount,
                    expected_rial,
                )
                await self._mark_reconciled_failed(
                    transaction,
                    (
                        f"reconcile amount_mismatch: gateway reported "
                        f"{reported_amount} Rial, expected {expected_rial} Rial"
                    ),
                )
                return "failed"

            completed_now = await self._complete_transaction(
                transaction, result.gateway_response or {}
            )
            return "completed" if completed_now else "already_completed"

        # A transient verify failure is inconclusive — leave it PENDING for a
        # later run rather than failing a payment that may actually have gone
        # through.
        if result.error_code in self._TRANSIENT_VERIFY_ERROR_CODES:
            logger.warning(
                "reconcile: transient verify error for transaction %s (%s); leaving PENDING",
                transaction.id,
                result.error_code,
            )
            return "skipped"

        # Definitive "not paid": fail it. Zarinpal auto-refunds the unverified
        # authority within its window, so the user is made whole.
        await self._mark_reconciled_failed(
            transaction,
            f"reconcile: Zarinpal reports not paid ({result.error_code})",
        )
        return "failed"

    async def _reconcile_bale_wallet_transaction(self, transaction: Transaction) -> str:
        """Reconcile a stale Bale-wallet transaction: leave it PENDING.

        Bale-wallet charges are driven exclusively by a ``successful_payment``
        callback; unlike Zarinpal there is no server-side verify endpoint we
        could consult here. If the ingress was down when the user approved the
        invoice, the charge DID happen but the callback was lost — marking the
        transaction FAILED would strand that money with no recovery path (and a
        late ``successful_payment`` would then hit a terminal row). Unpaid
        invoices simply expire harmlessly on Bale's side, so the safe policy is
        to skip: the row stays PENDING, and initiation reuses/caps it via the
        age-limited ``_pending_or_allowed_plan_purchase`` so the user is never
        blocked from retrying. Ops signal via metric + log.
        """
        logger.warning(
            "reconcile: skipping stale Bale-wallet transaction %s "
            "(cannot verify charge server-side; leaving PENDING)",
            transaction.id,
        )
        return "skipped"

    async def _mark_reconciled_failed(self, transaction: Transaction, reason: str) -> bool:
        """Mark a stale transaction FAILED, row-safely and idempotently.

        Locks the transaction row and re-checks its status under the lock so a
        concurrent completion (a late but genuine callback) always wins: if the
        row is already COMPLETED/FAILED/REFUNDED we leave it untouched and never
        credit or overwrite a settled outcome.

        Returns ``True`` if this call flipped the row to FAILED.
        """
        locked = await self._lock_transaction_row(transaction.id)
        if locked is None:  # pragma: no cover - row existed when listed
            return False

        terminal = {
            TransactionStatus.COMPLETED.value,
            TransactionStatus.FAILED.value,
            TransactionStatus.REFUNDED.value,
        }
        if locked.status in terminal:
            # Release the lock without changing anything.
            await self._session.commit()
            return False

        locked.status = TransactionStatus.FAILED.value
        locked.error_message = reason
        locked.updated_at = self._clock.now()
        await self._session.commit()
        logger.info("reconcile: transaction %s marked FAILED (%s)", transaction.id, reason)
        return True

    async def _require_active_or_grace_subscription(self, user_id: str) -> Subscription:
        subscription = await self._subscription_repo.get_user_subscription(user_id)
        if subscription is None or not (
            subscription.is_active() or subscription.is_in_grace_period()
        ):
            raise SubscriptionRequiredError("An active or grace subscription is required")
        return subscription

    async def _pending_or_allowed_plan_purchase(
        self, user_id: str, plan: Any
    ) -> Transaction | None:
        existing = await self._transaction_repo.get_pending_plan_purchase(user_id, plan.id)
        if existing is not None:
            # Only reuse a *recent* pending transaction. A stale one (older than
            # the reconciliation timeout) would otherwise pin the user to a dead
            # checkout forever ("reused" with no payment URL and nothing left to
            # pay) — let this initiation proceed fresh; the sweep resolves the
            # old row.
            age_limit = timedelta(minutes=self._settings.payment_pending_timeout_min)
            created_at = existing.created_at
            now = self._clock.now()
            if created_at is not None and (now - created_at) <= age_limit:
                return existing
            logger.info(
                "ignoring stale pending plan purchase for reuse: user=%s plan=%s txn=%s",
                user_id,
                plan.id,
                existing.id,
            )
        subscription = await self._subscription_repo.get_user_subscription(user_id)
        if subscription and (subscription.is_active() or subscription.is_in_grace_period()):
            current = await self._plan_repo.get_plan(subscription.plan_id)
            ranks = {PlanTier.BASIC: 0, PlanTier.PRO: 1, PlanTier.ENTERPRISE: 2}
            if current and ranks[plan.tier] < ranks[current.tier]:
                raise DowngradeNotAllowedError(current.tier, plan.tier)
        return None

    async def _create_or_update_subscription(
        self, user_id: str, plan: Any, transaction_id: str
    ) -> tuple[str, datetime | None]:
        now = self._clock.now()
        existing = await self._subscription_repo.get_latest_user_subscription(user_id)
        validity = timedelta(days=plan.validity_period_days or 0)
        if existing is None:
            expires_at = now + validity
            await self._subscription_repo.create_subscription(
                Subscription(
                    id=self._ids.new_id("sub"),
                    user_id=user_id,
                    plan_id=plan.id,
                    status=SubscriptionStatus.ACTIVE,
                    started_at=now,
                    expires_at=expires_at,
                )
            )
            return "activated", expires_at
        current = await self._plan_repo.get_plan(existing.plan_id)
        same_tier = current is not None and current.tier == plan.tier
        if same_tier and existing.is_active():
            expires_at = max(existing.expires_at or now, now) + validity
            action = "renewed"
        elif (
            current is not None
            and {PlanTier.BASIC: 0, PlanTier.PRO: 1, PlanTier.ENTERPRISE: 2}[plan.tier]
            > {PlanTier.BASIC: 0, PlanTier.PRO: 1, PlanTier.ENTERPRISE: 2}[current.tier]
        ):
            expires_at, action = now + validity, "upgraded"
        else:
            expires_at, action = now + validity, "activated"
        await self._subscription_repo.update_subscription(
            existing.id,
            {
                "plan_id": plan.id,
                "status": SubscriptionStatus.ACTIVE,
                "expires_at": expires_at,
                "grace_period_until": None,
            },
        )
        return action, expires_at
