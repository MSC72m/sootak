"""Billing API schemas."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


# Credit Balance Schemas


class CreditBalanceResponse(BaseModel):
    """Credit balance response."""
    
    user_id: str
    total_credits: int
    reserved_credits: int
    available_credits: int
    equivalent_minutes: float = Field(..., description="Equivalent transcription minutes")
    last_deduction_at: datetime | None
    last_addition_at: datetime | None


# Usage History Schemas


class UsageHistoryEntry(BaseModel):
    """Usage history entry."""
    
    id: str
    event_type: str  # "transcription" or "ai_feature"
    transcription_id: str | None
    duration_sec: float | None
    feature_type: str | None
    credits_deducted: int
    equivalent_minutes: float | None
    created_at: datetime
    metadata: dict[str, Any] | None


class UsageHistoryResponse(BaseModel):
    """Usage history response."""
    
    usage: list[UsageHistoryEntry]
    total: int
    limit: int
    offset: int


# Plan Schemas


class PlanFeatures(BaseModel):
    """Plan features."""
    
    ai_features_enabled: bool
    requests_per_hour: int
    concurrent_jobs: int
    priority_processing: bool = False


class PlanResponse(BaseModel):
    """Plan response."""
    
    id: str
    name: str
    name_fa: str
    tier: str
    credits: int
    price_toman: int
    price_per_credit_toman: float
    validity_period_days: int | None
    features: PlanFeatures
    is_active: bool


class PlansListResponse(BaseModel):
    """Plans list response."""
    
    plans: list[PlanResponse]


# Transaction Schemas


class TransactionResponse(BaseModel):
    """Transaction response."""
    
    id: str
    user_id: str
    type: str  # "subscription" or "top_up"
    plan_id: str | None
    amount_toman: int
    credits_added: int
    payment_method: str  # "zarinpal" or "bale_wallet"
    status: str  # "initiated", "pending", "completed", "failed", "refunded"
    payment_gateway_id: str | None
    error_message: str | None
    completed_at: datetime | None
    created_at: datetime


class TransactionsListResponse(BaseModel):
    """Transactions list response."""
    
    transactions: list[TransactionResponse]
    total: int
    limit: int
    offset: int


# Payment Initiation Schemas


class PaymentInitiationRequest(BaseModel):
    """Payment initiation request."""
    
    plan_id: str = Field(..., description="Plan ID to purchase")
    payment_method: str = Field(..., description="'zarinpal' or 'bale_wallet'")


class PaymentInitiationResponse(BaseModel):
    """Payment initiation response."""
    
    transaction_id: str
    payment_url: str | None = None
    authority: str | None = None


# Entitlement Error Schemas


class EntitlementErrorDetail(BaseModel):
    """Entitlement error detail."""
    
    required_credits: int | None = None
    available_credits: int | None = None
    minutes_required: float | None = None
    feature: str | None = None
    required_plan: str | None = None
    limit: int | None = None
    period: str | None = None


class EntitlementErrorResponse(BaseModel):
    """Entitlement error response."""
    
    error: str = Field(..., description="Error code")
    message: str = Field(..., description="Error message in English")
    message_fa: str = Field(..., description="Error message in Persian")
    details: EntitlementErrorDetail


# Subscription Schemas


class SubscriptionResponse(BaseModel):
    """Subscription response."""
    
    id: str
    user_id: str
    plan_id: str
    status: str  # "active", "expired", "grace_period", "canceled"
    started_at: datetime
    expires_at: datetime | None
    grace_period_until: datetime | None
    canceled_at: datetime | None


# Receipt Schemas


class ReceiptData(BaseModel):
    """Receipt data."""
    
    transaction_id: str
    user_id: str
    transaction_date: datetime
    amount_toman: int
    credits_added: int
    payment_method: str
    payment_reference: str | None


class ReceiptResponse(BaseModel):
    """Receipt response."""
    
    transaction_id: str
    receipt_url: str | None
    receipt_data: ReceiptData
