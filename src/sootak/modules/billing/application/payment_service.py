"""Payment service for handling payment transactions."""

from datetime import datetime, timedelta
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.entities import Subscription, Transaction
from sootak.modules.billing.domain.enums import (
    CreditSource,
    PaymentMethod,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.domain.ports import (
    PaymentCallbackRequest,
    PaymentGatewayPort,
    PaymentInitiationRequest,
    PaymentVerificationRequest,
)
from sootak.modules.billing.infrastructure.payment_adapters import (
    BaleWalletAdapter,
    ZarinpalAdapter,
)
from sootak.modules.billing.infrastructure.repositories import (
    PlanRepository,
    SubscriptionRepository,
    TransactionRepository,
)


logger = logging.getLogger(__name__)


class PaymentService:
    """Service for payment operations."""

    def __init__(
        self,
        session: AsyncSession,
        payment_gateways: dict[str, PaymentGatewayPort] | None = None,
        zarinpal_adapter: ZarinpalAdapter | None = None,
        bale_wallet_adapter: BaleWalletAdapter | None = None,
    ):
        self._session = session
        self._transaction_repo = TransactionRepository(session)
        self._plan_repo = PlanRepository(session)
        self._subscription_repo = SubscriptionRepository(session)
        self._billing_service = BillingService(session)
        self._settings = get_settings()

        # Initialize gateway registry
        self._gateways: dict[str, PaymentGatewayPort] = {}

        # If payment_gateways provided, use them
        if payment_gateways:
            for gateway in payment_gateways.values():
                self._register_gateway(gateway)
        else:
            # Backward compatibility: use individual adapters if provided
            # or create default adapters
            zarinpal = zarinpal_adapter or ZarinpalAdapter()
            self._register_gateway(zarinpal)

            if bale_wallet_adapter:
                self._register_gateway(bale_wallet_adapter)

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

    async def initiate_zarinpal_payment(
        self, user_id: str, plan_id: str
    ) -> dict[str, Any]:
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

        # Create transaction
        transaction_id = new_id("txn")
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

        await self._transaction_repo.create_transaction(transaction)

        # Request payment from Zarinpal using abstract interface
        callback_url = f"{self._settings.zarinpal_callback_url}?transaction_id={transaction_id}"

        try:
            gateway = self._get_gateway("zarinpal")
            request = PaymentInitiationRequest(
                amount=plan.price.amount,
                description=f"خرید پلن {plan.name_fa} - {plan.credits} اعتبار",
                callback_url=callback_url,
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

    async def initiate_zarinpal_top_up(
        self, user_id: str, credits: int
    ) -> dict[str, Any]:
        """Initiate Zarinpal payment for a fixed top-up option."""
        top_up_prices = {
            100: 12000,
            500: 55000,
            1000: 100000,
        }
        amount_toman = top_up_prices.get(credits)
        if amount_toman is None:
            raise ValueError(f"Unsupported top-up credit amount: {credits}")

        transaction_id = new_id("txn")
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
        callback_url = f"{self._settings.zarinpal_callback_url}?transaction_id={transaction_id}"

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

    async def verify_zarinpal_callback(
        self, authority: str, status: str
    ) -> dict[str, Any]:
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
                # Payment successful - complete transaction
                await self._complete_transaction(transaction, result.gateway_response or {})

                return {
                    "transaction_id": transaction.id,
                    "status": "completed",
                    "verified": True,
                    "ref_id": result.ref_id,
                }
            # Verification failed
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
            logger.error(f"Zarinpal verification error: {exc}")
            await self._transaction_repo.update_transaction(
                transaction_id=transaction.id,
                updates={
                    "status": TransactionStatus.FAILED,
                    "error_message": str(exc),
                },
            )
            await self._session.commit()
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

        # Create transaction
        transaction_id = new_id("txn")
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

        await self._transaction_repo.create_transaction(transaction)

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

    async def handle_pre_checkout_query(self, query: dict[str, Any]) -> bool:
        """
        Handle Bale pre-checkout query.

        Args:
            query: Pre-checkout query data

        Returns:
            True if approved, False otherwise
        """
        # Check if Bale Wallet gateway is available
        try:
            gateway = self._get_gateway("bale_wallet")
        except ValueError:
            return False

        payload = query["invoice_payload"]

        # Get transaction
        transaction = await self._transaction_repo.get_transaction(payload)
        if transaction is None or transaction.status != TransactionStatus.PENDING:
            # Use abstract interface to handle callback
            callback_request = PaymentCallbackRequest(
                callback_data={"type": "pre_checkout_query", **query},
                transaction_id=payload,
            )
            await gateway.handle_callback(callback_request)
            return False

        # Approve using abstract interface
        callback_request = PaymentCallbackRequest(
            callback_data={"type": "pre_checkout_query", **query},
            transaction_id=transaction.id,
        )
        result = await gateway.handle_callback(callback_request)
        return result.success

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

            await self._complete_transaction(transaction, gateway_response)

            return {
                "transaction_id": transaction.id,
                "status": "completed",
            }
        return {
            "transaction_id": transaction.id,
            "status": "not_completed",
            "error": result.error_message,
        }

    async def _complete_transaction(
        self, transaction: Transaction, gateway_response: dict[str, Any]
    ) -> None:
        """Internal method to complete a transaction.

        Credits and subscription are added BEFORE marking the transaction as
        COMPLETED so that a failure leaves the transaction in PENDING state
        (retryable) instead of a paid-but-no-credits state.
        """
        from datetime import UTC

        if transaction.type == TransactionType.TOP_UP:
            await self._billing_service.add_credits(
                user_id=transaction.user_id,
                amount=transaction.credits_added,
                source=CreditSource.TOP_UP,
                transaction_id=transaction.id,
                expiration_days=self._settings.billing_topup_credits_expire_days,
                metadata={"type": TransactionType.TOP_UP.value},
            )
        elif transaction.plan_id:
            plan = await self._plan_repo.get_plan(transaction.plan_id)
            if plan is None:
                raise ValueError(f"Plan not found for transaction: {transaction.plan_id}")

            expiration_days = plan.validity_period_days

            await self._billing_service.add_credits(
                user_id=transaction.user_id,
                amount=transaction.credits_added,
                source=CreditSource.SUBSCRIPTION,
                transaction_id=transaction.id,
                expiration_days=expiration_days,
                metadata={
                    "plan_id": plan.id,
                    "plan_name": plan.name,
                },
            )

            # Create or update subscription
            await self._create_or_update_subscription(
                user_id=transaction.user_id,
                plan=plan,
                transaction_id=transaction.id,
            )

        # Mark transaction completed LAST — if credits/subscription failed,
        # the exception propagates and the transaction stays PENDING (retryable).
        await self._transaction_repo.update_transaction(
            transaction_id=transaction.id,
            updates={
                "status": TransactionStatus.COMPLETED,
                "completed_at": datetime.now(UTC),
                "payment_gateway_response": gateway_response,
            },
        )

        logger.info(
            f"Transaction completed: transaction_id={transaction.id}, "
            f"user_id={transaction.user_id}, credits={transaction.credits_added}"
        )

    async def _create_or_update_subscription(
        self, user_id: str, plan, transaction_id: str
    ) -> None:
        """Create or update user's subscription."""
        from datetime import UTC

        # Check for existing subscription
        existing = await self._subscription_repo.get_user_subscription(user_id)

        if existing and existing.status == SubscriptionStatus.ACTIVE:
            # Extend existing subscription
            new_expires_at = existing.expires_at or datetime.now(UTC)
            if plan.validity_period_days:
                new_expires_at = max(new_expires_at, datetime.now(UTC)) + timedelta(days=plan.validity_period_days)

            await self._subscription_repo.update_subscription(
                subscription_id=existing.id,
                updates={"expires_at": new_expires_at},
            )
        else:
            # Create new subscription
            subscription_id = new_id("sub")
            expires_at = None
            if plan.validity_period_days:
                expires_at = datetime.now(UTC) + timedelta(days=plan.validity_period_days)

            subscription = Subscription(
                id=subscription_id,
                user_id=user_id,
                plan_id=plan.id,
                status=SubscriptionStatus.ACTIVE,
                started_at=datetime.now(UTC),
                expires_at=expires_at,
            )

            await self._subscription_repo.create_subscription(subscription)
