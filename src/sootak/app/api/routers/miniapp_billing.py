"""Mini app billing endpoints."""

import logging
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import get_db_session
from sootak.modules.billing.application.entitlement_service import EntitlementService
from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.enums import PaymentMethod, TransactionStatus
from sootak.modules.billing.infrastructure.repositories import (
    PlanRepository,
    TransactionRepository,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/miniapp", tags=["miniapp-billing"])


# Request/Response Schemas


class CreditBalanceInfo(BaseModel):
    """Credit balance information."""
    
    total_credits: int
    available_credits: int
    reserved_credits: int
    equivalent_minutes: float = Field(..., description="Equivalent transcription minutes")


class PlanFeatures(BaseModel):
    """Plan features."""
    
    ai_features_enabled: bool
    requests_per_hour: int
    concurrent_jobs: int
    priority_processing: bool = False


class CurrentPlanInfo(BaseModel):
    """Current plan information."""
    
    id: str
    name: str
    name_fa: str
    tier: str
    expires_at: datetime | None
    features: PlanFeatures


class UsageSummary(BaseModel):
    """Usage summary for current period."""
    
    current_period_credits_used: int
    current_period_minutes: float
    period_start: datetime


class BalanceResponse(BaseModel):
    """Balance response."""
    
    balance: CreditBalanceInfo
    current_plan: CurrentPlanInfo | None
    usage_summary: UsageSummary | None


class UsageEntry(BaseModel):
    """Usage history entry."""
    
    id: str
    type: str  # "transcription" or "ai_feature"
    transcription_id: str | None
    duration_sec: float | None
    feature_type: str | None
    credits_deducted: int
    equivalent_minutes: float | None
    created_at: datetime


class UsageHistoryResponse(BaseModel):
    """Usage history response."""
    
    usage: list[UsageEntry]
    total: int
    limit: int
    offset: int


class PlanInfo(BaseModel):
    """Plan information."""
    
    id: str
    name: str
    name_fa: str
    tier: str
    credits: int
    price_toman: int
    price_per_credit_toman: float
    validity_period_days: int | None
    features: PlanFeatures


class TopUpOption(BaseModel):
    """Top-up option."""
    
    credits: int
    price_toman: int
    price_per_credit_toman: float


class PlansResponse(BaseModel):
    """Plans response."""
    
    plans: list[PlanInfo]
    top_up_options: list[TopUpOption]


class PurchaseInitiationRequest(BaseModel):
    """Purchase initiation request."""
    
    type: str = Field(..., description="'subscription' or 'top_up'")
    plan_id: str | None = Field(None, description="Required for subscription")
    credits: int | None = Field(None, description="Required for top_up")
    payment_method: str = Field(..., description="'zarinpal' or 'bale_wallet'")


class PurchaseInitiationResponse(BaseModel):
    """Purchase initiation response."""
    
    transaction_id: str
    payment_url: str | None = None
    authority: str | None = None
    invoice_message_id: int | None = None


class TransactionInfo(BaseModel):
    """Transaction information."""
    
    id: str
    type: str
    plan: dict[str, Any] | None
    amount_toman: int
    credits_added: int
    payment_method: str
    status: str
    completed_at: datetime | None
    created_at: datetime


class TransactionsResponse(BaseModel):
    """Transactions response."""
    
    transactions: list[TransactionInfo]
    total: int
    limit: int
    offset: int


class ReceiptData(BaseModel):
    """Receipt data."""
    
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


# Dependency for auth


async def get_current_user(
    # TODO: Extract from JWT token in Authorization header
) -> str:
    """Get current user from JWT token."""
    # Placeholder - will be implemented with auth middleware
    return "usr_test"


# Endpoints


@router.get("/balance", response_model=BalanceResponse)
async def get_balance(
    user_id: Annotated[str, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> BalanceResponse:
    """
    Get current credit balance and usage summary.
    
    Returns user's credit balance, current plan, and usage statistics.
    """
    billing_service = BillingService(session)
    entitlement_service = EntitlementService(session)
    
    # Get balance
    balance_data = await billing_service.get_credit_balance(user_id)
    
    # Get current plan
    plan_data = await entitlement_service.get_user_plan(user_id)
    
    # Build response
    balance_info = CreditBalanceInfo(
        total_credits=balance_data["total_credits"],
        available_credits=balance_data["available_credits"],
        reserved_credits=balance_data["reserved_credits"],
        equivalent_minutes=balance_data["equivalent_minutes"],
    )
    
    current_plan = None
    if plan_data:
        current_plan = CurrentPlanInfo(
            id=plan_data["plan_id"],
            name=plan_data["name"],
            name_fa=plan_data["name_fa"],
            tier=plan_data["tier"],
            expires_at=plan_data.get("expires_at"),
            features=PlanFeatures(**plan_data["features"]),
        )
    
    # TODO: Implement usage summary calculation
    usage_summary = None
    
    return BalanceResponse(
        balance=balance_info,
        current_plan=current_plan,
        usage_summary=usage_summary,
    )


@router.get("/usage", response_model=UsageHistoryResponse)
async def get_usage_history(
    user_id: Annotated[str, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    start_date: datetime | None = Query(None, description="Start date filter"),
    end_date: datetime | None = Query(None, description="End date filter"),
    limit: int = Query(50, ge=1, le=200, description="Number of results"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
) -> UsageHistoryResponse:
    """
    Get usage history with filtering.
    
    Returns list of transcription and AI feature usage events.
    """
    billing_service = BillingService(session)
    
    # Get usage history
    usage_data = await billing_service.get_usage_history(
        user_id=user_id,
        limit=limit,
        offset=offset,
    )
    
    # Convert to response format
    usage_entries = []
    for entry in usage_data:
        usage_entries.append(
            UsageEntry(
                id=entry["id"],
                type=entry["type"],
                transcription_id=entry.get("transcription_id"),
                duration_sec=entry.get("duration_sec"),
                feature_type=entry.get("feature_type"),
                credits_deducted=entry["credits_deducted"],
                equivalent_minutes=entry.get("equivalent_minutes"),
                created_at=entry["created_at"],
            )
        )
    
    return UsageHistoryResponse(
        usage=usage_entries,
        total=len(usage_entries),  # TODO: Get actual total count
        limit=limit,
        offset=offset,
    )


@router.get("/plans", response_model=PlansResponse)
async def get_plans(
    user_id: Annotated[str, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PlansResponse:
    """
    Get available subscription plans.
    
    Returns all active plans with pricing and features.
    """
    plan_repo = PlanRepository(session)
    
    # Get all active plans
    plans = await plan_repo.get_all_active_plans()
    
    # Convert to response format
    plan_infos = []
    for plan in plans:
        price_per_credit = plan.price.amount / plan.credits if plan.credits > 0 else 0
        plan_infos.append(
            PlanInfo(
                id=plan.id,
                name=plan.name,
                name_fa=plan.name_fa,
                tier=plan.tier.value,
                credits=plan.credits,
                price_toman=plan.price.amount,
                price_per_credit_toman=round(price_per_credit, 2),
                validity_period_days=plan.validity_period_days,
                features=PlanFeatures(**plan.features),
            )
        )
    
    # Define top-up options
    top_up_options = [
        TopUpOption(credits=100, price_toman=12000, price_per_credit_toman=120),
        TopUpOption(credits=500, price_toman=55000, price_per_credit_toman=110),
        TopUpOption(credits=1000, price_toman=100000, price_per_credit_toman=100),
    ]
    
    return PlansResponse(
        plans=plan_infos,
        top_up_options=top_up_options,
    )


@router.post("/purchase/initiate", response_model=PurchaseInitiationResponse)
async def initiate_purchase(
    request: PurchaseInitiationRequest,
    user_id: Annotated[str, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PurchaseInitiationResponse:
    """
    Initiate a plan purchase or top-up.
    
    Creates a transaction and returns payment URL or invoice details.
    """
    payment_service = PaymentService(session)
    
    # Validate request
    if request.type == "subscription" and not request.plan_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="plan_id is required for subscription purchases",
        )
    
    if request.type == "top_up" and not request.credits:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="credits is required for top-up purchases",
        )
    
    # Initiate payment based on method
    if request.payment_method == "zarinpal":
        if request.type != "subscription":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Zarinpal only supports subscription purchases",
            )
        
        result = await payment_service.initiate_zarinpal_payment(
            user_id=user_id,
            plan_id=request.plan_id,
        )
        
        return PurchaseInitiationResponse(
            transaction_id=result["transaction_id"],
            payment_url=result["payment_url"],
            authority=result["authority"],
        )
    
    elif request.payment_method == "bale_wallet":
        if request.type != "subscription":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bale Wallet only supports subscription purchases",
            )
        
        # TODO: Get chat_id from user context
        chat_id = 0  # Placeholder
        
        result = await payment_service.initiate_bale_wallet_payment(
            user_id=user_id,
            chat_id=chat_id,
            plan_id=request.plan_id,
        )
        
        return PurchaseInitiationResponse(
            transaction_id=result["transaction_id"],
            invoice_message_id=result.get("invoice_message_id"),
        )
    
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported payment method: {request.payment_method}",
        )


@router.get("/transactions", response_model=TransactionsResponse)
async def get_transactions(
    user_id: Annotated[str, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    status_filter: str | None = Query(None, description="Filter by status"),
    start_date: datetime | None = Query(None, description="Start date filter"),
    end_date: datetime | None = Query(None, description="End date filter"),
    limit: int = Query(50, ge=1, le=200, description="Number of results"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
) -> TransactionsResponse:
    """
    Get transaction history.
    
    Returns list of payment transactions with filtering options.
    """
    transaction_repo = TransactionRepository(session)
    plan_repo = PlanRepository(session)
    
    # Parse status filter
    status_enum = None
    if status_filter:
        try:
            status_enum = TransactionStatus(status_filter)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status: {status_filter}",
            )
    
    # Get transactions
    transactions = await transaction_repo.get_user_transactions(
        user_id=user_id,
        status=status_enum,
        limit=limit,
        offset=offset,
    )
    
    # Convert to response format
    transaction_infos = []
    for txn in transactions:
        plan_info = None
        if txn.plan_id:
            plan = await plan_repo.get_plan(txn.plan_id)
            if plan:
                plan_info = {
                    "id": plan.id,
                    "name": plan.name,
                    "name_fa": plan.name_fa,
                }
        
        transaction_infos.append(
            TransactionInfo(
                id=txn.id,
                type=txn.type.value,
                plan=plan_info,
                amount_toman=txn.amount_toman,
                credits_added=txn.credits_added,
                payment_method=txn.payment_method.value,
                status=txn.status.value,
                completed_at=txn.completed_at,
                created_at=txn.created_at,
            )
        )
    
    return TransactionsResponse(
        transactions=transaction_infos,
        total=len(transaction_infos),  # TODO: Get actual total count
        limit=limit,
        offset=offset,
    )


@router.get("/transactions/{transaction_id}/receipt", response_model=ReceiptResponse)
async def get_receipt(
    transaction_id: str,
    user_id: Annotated[str, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReceiptResponse:
    """
    Get receipt for a completed transaction.
    
    Returns receipt data and download URL.
    """
    transaction_repo = TransactionRepository(session)
    
    # Get transaction
    transaction = await transaction_repo.get_transaction(transaction_id)
    
    if transaction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaction not found",
        )
    
    # Verify ownership
    if transaction.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied",
        )
    
    # Check if completed
    if transaction.status != TransactionStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Receipt only available for completed transactions",
        )
    
    # Build receipt data
    receipt_data = ReceiptData(
        user_id=transaction.user_id,
        transaction_date=transaction.completed_at or transaction.created_at,
        amount_toman=transaction.amount_toman,
        credits_added=transaction.credits_added,
        payment_method=transaction.payment_method.value,
        payment_reference=transaction.payment_gateway_id,
    )
    
    # TODO: Generate PDF receipt and upload to storage
    receipt_url = None
    
    return ReceiptResponse(
        transaction_id=transaction.id,
        receipt_url=receipt_url,
        receipt_data=receipt_data,
    )
