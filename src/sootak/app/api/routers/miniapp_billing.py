"""Mini app billing endpoints."""

from datetime import UTC, datetime
import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import (
    get_current_auth_payload,
    get_current_user_id,
    get_db_session,
)
from sootak.app.bootstrap.billing_adapters import (
    build_billing_service,
    build_entitlement_service,
    build_payment_service,
    build_plan_repository,
    build_transaction_repository,
)
from sootak.common.config import get_settings
from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.domain.entities import (
    DowngradeNotAllowedError,
    SubscriptionRequiredError,
)
from sootak.modules.billing.domain.enums import DeductionReason, TransactionStatus
from sootak.modules.billing.infrastructure.models import (
    CreditLedgerModel,
    TransactionModel,
)


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/miniapp", tags=["miniapp-billing"])


def _policy_error_response(
    *, status_code: int, code: str, message: str, details: dict[str, Any]
) -> JSONResponse:
    """Return the application's stable error envelope for purchase policy errors."""
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details}},
    )


async def get_current_bale_chat_id(
    payload: Annotated[dict[str, Any], Depends(get_current_auth_payload)],
) -> int:
    """Resolve the caller's real Bale chat id from the authenticated session.

    In a Bale (Telegram-compatible) private chat with the bot, the chat id equals
    the user's numeric Bale id. That id is carried as ``provider_user_id`` in the
    validated session token, so we can derive the delivery chat id server-side.

    This replaces the ``chat_id = 0  # Placeholder`` used in the wallet
    purchase/initiate path (audit finding D1), which meant the invoice could not
    be delivered to the real chat.
    """
    if payload.get("provider_name") != "bale":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bale Wallet payments require a Bale-authenticated session",
        )
    provider_user_id = payload.get("provider_user_id")
    try:
        return int(provider_user_id)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not resolve a Bale chat id from the session identity",
        ) from None


async def _current_period_start() -> datetime:
    """Start of the current billing period (current UTC calendar month)."""
    now = datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def _compute_usage_summary(
    session: AsyncSession, user_id: str, cost_per_minute: int
) -> "UsageSummary":
    """Summarize the current period's usage straight from the credit ledger.

    Sums the ``deduction`` ledger rows in the current period so the reported
    figure always reconciles with the append-only ledger (Req 8 / Req 10:
    "totals reconcile with ledger") — no separate, drift-prone counter.
    """
    period_start = await _current_period_start()
    total_used = await session.scalar(
        select(func.coalesce(func.sum(CreditLedgerModel.amount), 0)).where(
            CreditLedgerModel.user_id == user_id,
            CreditLedgerModel.transaction_type == "deduction",
            CreditLedgerModel.created_at >= period_start,
        )
    )
    credits_used = int(total_used or 0)
    minutes = round(credits_used / cost_per_minute, 2) if cost_per_minute > 0 else 0.0
    return UsageSummary(
        current_period_credits_used=credits_used,
        current_period_minutes=minutes,
        period_start=period_start,
    )


async def _fetch_usage_page(
    session: AsyncSession,
    user_id: str,
    *,
    limit: int,
    offset: int,
    start_date: datetime | None,
    end_date: datetime | None,
    cost_per_minute: int,
) -> tuple[list["UsageEntry"], int]:
    """Return one page of usage entries plus the *real* total row count.

    Usage is derived from the credit ledger's ``deduction`` entries (the source
    of truth) rather than the removed placeholder ``get_usage_history`` (audit
    finding D2/c). The total is a real ``COUNT(*)`` over the same filter, not the
    page length, so pagination is correct.
    """
    conditions = [
        CreditLedgerModel.user_id == user_id,
        CreditLedgerModel.transaction_type == "deduction",
    ]
    if start_date is not None:
        conditions.append(CreditLedgerModel.created_at >= start_date)
    if end_date is not None:
        conditions.append(CreditLedgerModel.created_at <= end_date)

    total = await session.scalar(
        select(func.count()).select_from(CreditLedgerModel).where(*conditions)
    )

    result = await session.execute(
        select(CreditLedgerModel)
        .where(*conditions)
        .order_by(CreditLedgerModel.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = result.scalars().all()

    entries: list[UsageEntry] = []
    for row in rows:
        is_transcription = row.source == DeductionReason.TRANSCRIPTION.value
        extra = row.extra_data or {}
        duration = extra.get("duration_sec")
        try:
            parsed_duration = float(duration) if duration is not None else None
        except (TypeError, ValueError):
            # Ledger metadata is user/history-shaped; a malformed value must not
            # 500 the whole usage page.
            parsed_duration = None
        entries.append(
            UsageEntry(
                id=row.id,
                type="transcription" if is_transcription else "ai_feature",
                transcription_id=row.reference_id if is_transcription else None,
                duration_sec=parsed_duration,
                feature_type=None
                if is_transcription
                else (extra.get("feature_type") or row.source),
                credits_deducted=row.amount,
                equivalent_minutes=round(row.amount / cost_per_minute, 2)
                if cost_per_minute > 0
                else None,
                created_at=row.created_at,
            )
        )
    return entries, int(total or 0)


# Request/Response Schemas


class CreditBalanceInfo(BaseModel):
    """Credit balance information."""

    total_credits: int
    available_credits: int
    reserved_credits: int
    equivalent_minutes: float = Field(..., description="Equivalent transcription minutes")


class PlanFeatures(BaseModel):
    """Public, canonical plan features with safe legacy-row normalization.

    Canonical catalog rows are written by migration ``0021`` with all fields
    below. Older rows can contain presentation-only keys such as ``api_access``
    and ``max_duration_minutes``; retain their useful overlapping fields while
    supplying restrictive defaults for canonical fields they do not define.
    This keeps the API readable during migration without making legacy data a
    second catalog source of truth.
    """

    ai_features_enabled: bool = False
    requests_per_hour: int = 0
    concurrent_jobs: int = 1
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

    type: Literal["subscription", "top_up"] = Field(..., description="'subscription' or 'top_up'")
    plan_id: str | None = Field(None, description="Required for subscription")
    credits: int | None = Field(None, ge=1, description="Required for top_up")
    payment_method: Literal["zarinpal", "bale_wallet"] = Field(
        ..., description="'zarinpal' or 'bale_wallet'"
    )


class PurchaseInitiationResponse(BaseModel):
    """Purchase initiation response."""

    transaction_id: str
    payment_url: str | None = None
    authority: str | None = None
    invoice_message_id: int | None = None
    status: str | None = Field(
        None,
        description="Gateway-side status (e.g. 'invoice_sent' for Bale Wallet)",
    )


class PlanSummary(BaseModel):
    """Plan snapshot embedded in a transaction (wire shape unchanged)."""

    id: str
    name: str
    name_fa: str


class TransactionInfo(BaseModel):
    """Transaction information."""

    id: str
    type: str
    plan: PlanSummary | None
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


# Endpoints


@router.get("/balance", response_model=BalanceResponse)
async def get_balance(
    user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> BalanceResponse:
    """
    Get current credit balance and usage summary.

    Returns user's credit balance, current plan, and usage statistics.
    """
    billing_service = build_billing_service(session)
    entitlement_service = build_entitlement_service(session)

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

    # Usage summary for the current period, derived from the credit ledger so it
    # always reconciles with recorded deductions (audit D2).
    settings = get_settings()
    usage_summary = await _compute_usage_summary(
        session, user_id, settings.billing_transcription_cost_per_minute
    )

    return BalanceResponse(
        balance=balance_info,
        current_plan=current_plan,
        usage_summary=usage_summary,
    )


@router.get("/usage", response_model=UsageHistoryResponse)
async def get_usage_history(
    user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    start_date: datetime | None = Query(None, description="Start date filter"),
    end_date: datetime | None = Query(None, description="End date filter"),
    limit: int = Query(50, ge=1, le=200, description="Number of results"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
) -> UsageHistoryResponse:
    """
    Get usage history with filtering.

    Returns list of transcription and AI feature usage events, sourced from the
    credit ledger's deduction entries so the figures reconcile with the ledger.
    """
    settings = get_settings()
    usage_entries, total = await _fetch_usage_page(
        session,
        user_id,
        limit=limit,
        offset=offset,
        start_date=start_date,
        end_date=end_date,
        cost_per_minute=settings.billing_transcription_cost_per_minute,
    )

    return UsageHistoryResponse(
        usage=usage_entries,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/plans", response_model=PlansResponse)
async def get_plans(
    _user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PlansResponse:
    """
    Get available subscription plans.

    Returns all active plans with pricing and features.
    """
    plan_repo = build_plan_repository(session)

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

    # Build top-up options from the single pricing source of truth (config;
    # see BUG-16). No hardcoded prices here — display price == charged price.
    settings = get_settings()
    top_up_options = [
        TopUpOption(
            credits=credits,
            price_toman=price_toman,
            price_per_credit_toman=round(price_toman / credits, 2) if credits > 0 else 0,
        )
        for credits, price_toman in sorted(settings.billing_top_up_options.items())
    ]

    return PlansResponse(
        plans=plan_infos,
        top_up_options=top_up_options,
    )


def _validate_purchase_request(request: PurchaseInitiationRequest) -> None:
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


def _purchase_policy_response(exc: Exception) -> JSONResponse:
    """Map a billing policy rejection to its established HTTP response."""
    if isinstance(exc, DowngradeNotAllowedError):
        return _policy_error_response(
            status_code=status.HTTP_409_CONFLICT,
            code=exc.error_code,
            message="امکان خرید پلن پایین‌تر در زمان اشتراک فعال وجود ندارد.",
            details=exc.details,
        )
    assert isinstance(exc, SubscriptionRequiredError)
    return _policy_error_response(
        status_code=status.HTTP_403_FORBIDDEN,
        code=exc.error_code,
        message="برای خرید اعتبار، ابتدا اشتراک فعال یا در دورهٔ مهلت تهیه کنید.",
        details=exc.details,
    )


async def _initiate_zarinpal_purchase(
    payment_service: PaymentService, request: PurchaseInitiationRequest, user_id: str
) -> PurchaseInitiationResponse | JSONResponse:
    try:
        if request.type == "subscription":
            assert request.plan_id is not None  # validated above
            result = await payment_service.initiate_zarinpal_payment(
                user_id=user_id,
                plan_id=request.plan_id,
            )
        else:
            assert request.credits is not None  # validated above
            result = await payment_service.initiate_zarinpal_top_up(
                user_id=user_id,
                credits=request.credits,
            )
    except (DowngradeNotAllowedError, SubscriptionRequiredError) as exc:
        return _purchase_policy_response(exc)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return PurchaseInitiationResponse(
        transaction_id=result["transaction_id"],
        payment_url=result["payment_url"],
        authority=result["authority"],
        invoice_message_id=None,
        status=None,
    )


async def _initiate_bale_wallet_purchase(
    payment_service: PaymentService,
    request: PurchaseInitiationRequest,
    user_id: str,
    chat_id: int,
) -> PurchaseInitiationResponse | JSONResponse:
    if request.type != "subscription":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bale Wallet only supports subscription purchases",
        )
    # Use the caller's real Bale chat id (resolved from the session identity)
    # so the invoice is delivered to the right chat — replaces the previous
    # ``chat_id = 0`` placeholder (audit finding D1).
    assert request.plan_id is not None
    try:
        result = await payment_service.initiate_bale_wallet_payment(
            user_id=user_id,
            chat_id=chat_id,
            plan_id=request.plan_id,
        )
    except (DowngradeNotAllowedError, SubscriptionRequiredError) as exc:
        return _purchase_policy_response(exc)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return PurchaseInitiationResponse(
        transaction_id=result["transaction_id"],
        payment_url=None,
        authority=None,
        invoice_message_id=result.get("invoice_message_id"),
        status=result.get("status"),
    )


@router.post("/purchase/initiate", response_model=PurchaseInitiationResponse)
async def initiate_purchase(
    request: PurchaseInitiationRequest,
    user_id: Annotated[str, Depends(get_current_user_id)],
    chat_id: Annotated[int, Depends(get_current_bale_chat_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PurchaseInitiationResponse | JSONResponse:
    """
    Initiate a plan purchase or top-up.

    Creates a transaction and returns payment URL or invoice details.
    """
    _validate_purchase_request(request)
    payment_service = build_payment_service(session)
    if request.payment_method == "zarinpal":
        return await _initiate_zarinpal_purchase(payment_service, request, user_id)
    if request.payment_method == "bale_wallet":
        return await _initiate_bale_wallet_purchase(payment_service, request, user_id, chat_id)
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Unsupported payment method: {request.payment_method}",
    )


@router.get("/transactions", response_model=TransactionsResponse)
async def get_transactions(
    user_id: Annotated[str, Depends(get_current_user_id)],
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
    transaction_repo = build_transaction_repository(session)
    plan_repo = build_plan_repository(session)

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

    # Get transactions (date filters were previously accepted then silently
    # ignored — clients received unfiltered pages with a disagreeing total).
    transactions = await transaction_repo.get_user_transactions(
        user_id=user_id,
        status=status_enum,
        limit=limit,
        offset=offset,
        start_date=start_date,
        end_date=end_date,
    )

    # Real total row count for correct pagination (audit D2 — was len(page)).
    count_conditions = [TransactionModel.user_id == user_id]
    if status_enum is not None:
        count_conditions.append(TransactionModel.status == status_enum.value)
    if start_date is not None:
        count_conditions.append(TransactionModel.created_at >= start_date)
    if end_date is not None:
        count_conditions.append(TransactionModel.created_at <= end_date)
    total = await session.scalar(
        select(func.count()).select_from(TransactionModel).where(*count_conditions)
    )

    # Convert to response format
    transaction_infos = []
    for txn in transactions:
        plan_info = None
        if txn.plan_id:
            plan = await plan_repo.get_plan(txn.plan_id)
            if plan:
                plan_info = PlanSummary(id=plan.id, name=plan.name, name_fa=plan.name_fa)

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
        total=int(total or 0),
        limit=limit,
        offset=offset,
    )


@router.get("/transactions/{transaction_id}", response_model=TransactionInfo)
async def get_transaction(
    transaction_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TransactionInfo:
    """Fetch one transaction owned by the caller (purchase-status polling)."""
    transaction_repo = build_transaction_repository(session)
    plan_repo = build_plan_repository(session)
    txn = await transaction_repo.get_transaction(transaction_id)
    if txn is None or txn.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="transaction not found")
    plan_info = None
    if txn.plan_id:
        plan = await plan_repo.get_plan(txn.plan_id)
        if plan:
            plan_info = PlanSummary(id=plan.id, name=plan.name, name_fa=plan.name_fa)
    return TransactionInfo(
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


@router.get("/transactions/{transaction_id}/receipt", response_model=ReceiptResponse)
async def get_receipt(
    transaction_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReceiptResponse:
    """
    Get receipt for a completed transaction.

    Returns receipt data and download URL.
    """
    transaction_repo = build_transaction_repository(session)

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

    # Build receipt data. Prefer the gateway-issued receipt/reference id
    # (``ref_id`` — persisted per BUG-14) which is the value a user reconciles
    # against their bank/wallet statement; fall back to the raw gateway id.
    receipt_data = ReceiptData(
        user_id=transaction.user_id,
        transaction_date=transaction.completed_at or transaction.created_at,
        amount_toman=transaction.amount_toman,
        credits_added=transaction.credits_added,
        payment_method=transaction.payment_method.value,
        payment_reference=transaction.ref_id or transaction.payment_gateway_id,
    )

    # PDF rendering + storage upload is a presentation-only enhancement tracked
    # separately; the structured, ledger-accurate receipt_data above is the
    # authoritative record returned to the client.
    receipt_url = None

    return ReceiptResponse(
        transaction_id=transaction.id,
        receipt_url=receipt_url,
        receipt_data=receipt_data,
    )
