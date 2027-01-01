"""Test data factories for billing module.

Provides factory functions for creating test data for plans, subscriptions,
transactions, credit balances, and usage events.
"""

from datetime import UTC, datetime, timedelta
import secrets
from typing import Any

from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditExpirationModel,
    CreditLedgerModel,
    PlanModel,
    SubscriptionModel,
    TransactionModel,
    UsageEventModel,
)


def create_test_plan(
    plan_id: str | None = None,
    name: str = "Test Plan",
    name_fa: str = "پلن تست",
    tier: str = "basic",
    credits: int = 1000,
    price_toman: int = 50000,
    validity_period_days: int | None = 30,
    features: dict[str, Any] | None = None,
    is_active: bool = True,
) -> PlanModel:
    """Create a test plan.

    Args:
        plan_id: Plan ID (auto-generated if None)
        name: Plan name in English
        name_fa: Plan name in Persian
        tier: Plan tier (basic, pro, enterprise)
        credits: Number of credits in plan
        price_toman: Price in Toman
        validity_period_days: Validity period in days (None for unlimited)
        features: Plan features dict
        is_active: Whether plan is active

    Returns:
        PlanModel instance
    """
    if plan_id is None:
        plan_id = f"plan_{secrets.token_hex(8)}"

    if features is None:
        features = {
            "max_file_size_mb": 100,
            "priority_processing": False,
            "api_access": False,
        }

    return PlanModel(
        id=plan_id,
        name=name,
        name_fa=name_fa,
        tier=tier,
        credits=credits,
        price_toman=price_toman,
        validity_period_days=validity_period_days,
        features=features,
        is_active=is_active,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def create_test_subscription(
    subscription_id: str | None = None,
    user_id: str = "bale:123456",
    plan_id: str = "plan_basic",
    status: str = "active",
    started_at: datetime | None = None,
    expires_at: datetime | None = None,
    grace_period_until: datetime | None = None,
    canceled_at: datetime | None = None,
) -> SubscriptionModel:
    """Create a test subscription.

    Args:
        subscription_id: Subscription ID (auto-generated if None)
        user_id: User ID
        plan_id: Plan ID
        status: Subscription status (active, expired, grace_period, canceled)
        started_at: Start datetime (defaults to now)
        expires_at: Expiration datetime (defaults to 30 days from now)
        grace_period_until: Grace period end datetime
        canceled_at: Cancellation datetime

    Returns:
        SubscriptionModel instance
    """
    if subscription_id is None:
        subscription_id = f"sub_{secrets.token_hex(8)}"

    if started_at is None:
        started_at = datetime.now(UTC)

    if expires_at is None and status == "active":
        expires_at = started_at + timedelta(days=30)

    return SubscriptionModel(
        id=subscription_id,
        user_id=user_id,
        plan_id=plan_id,
        status=status,
        started_at=started_at,
        expires_at=expires_at,
        grace_period_until=grace_period_until,
        canceled_at=canceled_at,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def create_test_transaction(
    transaction_id: str | None = None,
    user_id: str = "bale:123456",
    transaction_type: str = "subscription",
    plan_id: str | None = "plan_basic",
    amount_toman: int = 50000,
    credits_added: int = 1000,
    payment_method: str = "zarinpal",
    status: str = "initiated",
    payment_gateway_id: str | None = None,
    payment_gateway_response: dict[str, Any] | None = None,
    error_message: str | None = None,
    completed_at: datetime | None = None,
) -> TransactionModel:
    """Create a test transaction.

    Args:
        transaction_id: Transaction ID (auto-generated if None)
        user_id: User ID
        transaction_type: Transaction type (subscription, top_up)
        plan_id: Plan ID (required for subscription type)
        amount_toman: Amount in Toman
        credits_added: Credits to be added
        payment_method: Payment method (zarinpal, bale_wallet)
        status: Transaction status (initiated, pending, completed, failed, refunded)
        payment_gateway_id: Payment gateway transaction ID
        payment_gateway_response: Payment gateway response data
        error_message: Error message if failed
        completed_at: Completion datetime

    Returns:
        TransactionModel instance
    """
    if transaction_id is None:
        transaction_id = f"txn_{secrets.token_hex(8)}"

    return TransactionModel(
        id=transaction_id,
        user_id=user_id,
        type=transaction_type,
        plan_id=plan_id,
        amount_toman=amount_toman,
        credits_added=credits_added,
        payment_method=payment_method,
        status=status,
        payment_gateway_id=payment_gateway_id,
        payment_gateway_response=payment_gateway_response,
        error_message=error_message,
        completed_at=completed_at,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def create_test_credit_balance(
    user_id: str = "bale:123456",
    total_credits: int = 1000,
    reserved_credits: int = 0,
    last_deduction_at: datetime | None = None,
    last_addition_at: datetime | None = None,
) -> CreditBalanceModel:
    """Create a test credit balance.

    Args:
        user_id: User ID
        total_credits: Total credits
        reserved_credits: Reserved credits
        last_deduction_at: Last deduction datetime
        last_addition_at: Last addition datetime

    Returns:
        CreditBalanceModel instance
    """
    return CreditBalanceModel(
        user_id=user_id,
        total_credits=total_credits,
        reserved_credits=reserved_credits,
        last_deduction_at=last_deduction_at,
        last_addition_at=last_addition_at,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def create_test_credit_ledger(
    ledger_id: str | None = None,
    user_id: str = "bale:123456",
    transaction_type: str = "addition",
    amount: int = 1000,
    balance_after: int = 1000,
    source: str = "subscription",
    reference_id: str | None = None,
    idempotency_key: str | None = None,
    extra_data: dict[str, Any] | None = None,
) -> CreditLedgerModel:
    """Create a test credit ledger entry.

    Args:
        ledger_id: Ledger entry ID (auto-generated if None)
        user_id: User ID
        transaction_type: Transaction type (addition, deduction)
        amount: Amount of credits
        balance_after: Balance after transaction
        source: Source of transaction (subscription, top_up, welcome, usage)
        reference_id: Reference ID (e.g., transaction ID, usage event ID)
        idempotency_key: Idempotency key (auto-generated if None)
        extra_data: Extra data dict

    Returns:
        CreditLedgerModel instance
    """
    if ledger_id is None:
        ledger_id = f"ledger_{secrets.token_hex(8)}"

    if idempotency_key is None:
        idempotency_key = f"idem_{secrets.token_hex(16)}"

    return CreditLedgerModel(
        id=ledger_id,
        user_id=user_id,
        transaction_type=transaction_type,
        amount=amount,
        balance_after=balance_after,
        source=source,
        reference_id=reference_id,
        idempotency_key=idempotency_key,
        extra_data=extra_data,
        created_at=datetime.now(UTC),
    )


def create_test_credit_expiration(
    expiration_id: str | None = None,
    user_id: str = "bale:123456",
    credits: int = 1000,
    expires_at: datetime | None = None,
    source: str = "subscription",
    source_id: str | None = None,
    is_expired: bool = False,
) -> CreditExpirationModel:
    """Create a test credit expiration entry.

    Args:
        expiration_id: Expiration entry ID (auto-generated if None)
        user_id: User ID
        credits: Number of credits
        expires_at: Expiration datetime (defaults to 30 days from now)
        source: Source of credits (subscription, top_up, welcome)
        source_id: Source ID (e.g., subscription ID, transaction ID)
        is_expired: Whether credits are expired

    Returns:
        CreditExpirationModel instance
    """
    if expiration_id is None:
        expiration_id = f"exp_{secrets.token_hex(8)}"

    if expires_at is None:
        expires_at = datetime.now(UTC) + timedelta(days=30)

    return CreditExpirationModel(
        id=expiration_id,
        user_id=user_id,
        credits=credits,
        expires_at=expires_at,
        source=source,
        source_id=source_id,
        is_expired=is_expired,
        created_at=datetime.now(UTC),
    )


def create_test_usage_event(
    event_id: str | None = None,
    user_id: str = "bale:123456",
    event_type: str = "transcription",
    transcription_id: str | None = None,
    duration_sec: float | None = 60.0,
    feature_type: str | None = None,
    credits_deducted: int = 10,
    processed: bool = False,
    error_message: str | None = None,
    processed_at: datetime | None = None,
) -> UsageEventModel:
    """Create a test usage event.

    Args:
        event_id: Event ID (auto-generated if None)
        user_id: User ID
        event_type: Event type (transcription, ai_feature)
        transcription_id: Transcription ID (for transcription events)
        duration_sec: Duration in seconds (for transcription events)
        feature_type: Feature type (for ai_feature events)
        credits_deducted: Credits deducted
        processed: Whether event is processed
        error_message: Error message if processing failed
        processed_at: Processing datetime

    Returns:
        UsageEventModel instance
    """
    if event_id is None:
        event_id = f"event_{secrets.token_hex(8)}"

    return UsageEventModel(
        id=event_id,
        user_id=user_id,
        event_type=event_type,
        transcription_id=transcription_id,
        duration_sec=duration_sec,
        feature_type=feature_type,
        credits_deducted=credits_deducted,
        processed=processed,
        error_message=error_message,
        created_at=datetime.now(UTC),
        processed_at=processed_at,
    )


# Convenience functions for common scenarios


def create_basic_plan() -> PlanModel:
    """Create a basic plan with default values."""
    return create_test_plan(
        plan_id="plan_basic",
        name="Basic Plan",
        name_fa="پلن پایه",
        tier="basic",
        credits=1000,
        price_toman=50000,
        validity_period_days=30,
    )


def create_pro_plan() -> PlanModel:
    """Create a pro plan with default values."""
    return create_test_plan(
        plan_id="plan_pro",
        name="Pro Plan",
        name_fa="پلن حرفه‌ای",
        tier="pro",
        credits=5000,
        price_toman=200000,
        validity_period_days=30,
        features={
            "max_file_size_mb": 500,
            "priority_processing": True,
            "api_access": True,
        },
    )


def create_enterprise_plan() -> PlanModel:
    """Create an enterprise plan with default values."""
    return create_test_plan(
        plan_id="plan_enterprise",
        name="Enterprise Plan",
        name_fa="پلن سازمانی",
        tier="enterprise",
        credits=20000,
        price_toman=750000,
        validity_period_days=30,
        features={
            "max_file_size_mb": 2000,
            "priority_processing": True,
            "api_access": True,
            "dedicated_support": True,
        },
    )


def create_active_subscription(
    user_id: str = "bale:123456", plan_id: str = "plan_basic"
) -> SubscriptionModel:
    """Create an active subscription."""
    return create_test_subscription(
        user_id=user_id,
        plan_id=plan_id,
        status="active",
        started_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )


def create_expired_subscription(
    user_id: str = "bale:123456", plan_id: str = "plan_basic"
) -> SubscriptionModel:
    """Create an expired subscription."""
    return create_test_subscription(
        user_id=user_id,
        plan_id=plan_id,
        status="expired",
        started_at=datetime.now(UTC) - timedelta(days=60),
        expires_at=datetime.now(UTC) - timedelta(days=30),
    )


def create_completed_transaction(
    user_id: str = "bale:123456",
    plan_id: str | None = "plan_basic",
    amount_toman: int = 50000,
    credits_added: int = 1000,
) -> TransactionModel:
    """Create a completed transaction."""
    return create_test_transaction(
        user_id=user_id,
        plan_id=plan_id,
        amount_toman=amount_toman,
        credits_added=credits_added,
        status="completed",
        payment_gateway_id=f"gw_{secrets.token_hex(8)}",
        completed_at=datetime.now(UTC),
    )


def create_failed_transaction(
    user_id: str = "bale:123456",
    plan_id: str = "plan_basic",
    error_message: str = "Payment failed",
) -> TransactionModel:
    """Create a failed transaction."""
    return create_test_transaction(
        user_id=user_id,
        plan_id=plan_id,
        status="failed",
        error_message=error_message,
    )
