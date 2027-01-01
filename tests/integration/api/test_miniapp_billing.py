"""Behavior tests for the mini-app billing endpoints (Task 17, Req 8/10).

Every test runs against a **real, migrated** Postgres provided by the Docker
harness (``tests/fixtures/docker_harness.py`` — ``alembic upgrade heads``) and
asserts *observable* HTTP outcomes plus reconciliation with the credit ledger.

The only mocked boundary is the system we do not own: the payment gateways
(Zarinpal live network / Bale bot wallet API). Everything else — the balance
engine, ledger, transactions, pagination — is exercised for real.

Fixes verified here (audit ``docs/release/readiness-audit-v1.md`` D1/D2):
* Bale-wallet purchase uses the caller's **real** chat id, not ``chat_id = 0``.
* ``/usage`` and ``/transactions`` return the **real** total row count, not the
  page length; usage rows are sourced from the ledger and reconcile with it.
* ``/balance`` reports a real ``usage_summary`` reconciled with ledger deductions.
* Receipt ``payment_reference`` surfaces the gateway-issued ``ref_id``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import itertools
from typing import TYPE_CHECKING, Any, cast

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.api.dependencies import get_current_auth_payload, get_db_session
from sootak.app.api.main import app
import sootak.app.api.routers.miniapp_billing as miniapp_billing
from sootak.app.bootstrap.billing_adapters import (
    build_billing_service,
    build_payment_service,
)
from sootak.modules.billing.domain.enums import CreditSource, DeductionReason
from sootak.modules.billing.domain.ports import PaymentGatewayPort, PaymentInitiationResult
from sootak.modules.billing.infrastructure.models import SubscriptionModel, TransactionModel
from sootak.modules.transcription.infrastructure.models import UserModel
from tests.factories.billing_factories import (
    create_basic_plan,
    create_completed_transaction,
    create_test_transaction,
)


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sootak.modules.billing.domain.ports import PaymentInitiationRequest


pytestmark = [pytest.mark.integration, pytest.mark.billing]

# Unique numeric Bale user ids per test so committed rows never collide across
# tests sharing the ephemeral Postgres (BillingService commits are real).
_user_ids = itertools.count(830000)


def _next_bale_uid() -> str:
    return str(next(_user_ids))


class _RecordingGateway:
    """Fake payment gateway capturing initiation requests.

    Stands in for an un-owned boundary (Zarinpal live network / Bale wallet API).
    """

    def __init__(self, name: str, *, payment_url: str | None) -> None:
        self._name = name
        self._payment_url = payment_url
        self.requests: list[PaymentInitiationRequest] = []

    def get_gateway_name(self) -> str:
        return self._name

    def supports_pre_checkout(self) -> bool:
        return self._name == "bale_wallet"

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResult:
        self.requests.append(request)
        return PaymentInitiationResult(
            success=True,
            transaction_id=request.transaction_id,
            gateway_payment_id=f"{self._name}_gw_1",
            payment_url=self._payment_url,
        )


@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    eng = create_async_engine(migrated_postgres_dsn, pool_size=10, max_overflow=10)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


class _Ctx:
    """Bundle handed to each test: HTTP client, session maker, identity, fakes."""

    def __init__(
        self,
        client: AsyncClient,
        session_maker: async_sessionmaker[AsyncSession],
        user_id: str,
        bale_uid: str,
        zarinpal: _RecordingGateway,
        bale_wallet: _RecordingGateway,
    ) -> None:
        self.client = client
        self.session_maker = session_maker
        self.user_id = user_id
        self.bale_uid = bale_uid
        self.zarinpal = zarinpal
        self.bale_wallet = bale_wallet


@pytest_asyncio.fixture
async def ctx(
    session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[_Ctx, None]:
    bale_uid = _next_bale_uid()
    user_id = f"bale:{bale_uid}"

    # Seed the users row so ledger/transaction FKs resolve.
    async with session_maker() as seed:
        seed.add(UserModel(id=user_id, preferred_language="fa", is_active=True))
        await seed.commit()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    async def _override_payload() -> dict[str, Any]:
        return {
            "user_id": user_id,
            "provider_user_id": bale_uid,
            "provider_name": "bale",
        }

    # Inject fake gateways so no real Zarinpal/Bale network call is made.
    zarinpal = _RecordingGateway("zarinpal", payment_url="https://pay.example/authority")
    bale_wallet = _RecordingGateway("bale_wallet", payment_url=None)

    def _payment_service_factory(session: AsyncSession):
        return build_payment_service(
            session,
            zarinpal_adapter=cast(PaymentGatewayPort, zarinpal),
            bale_wallet_adapter=cast(PaymentGatewayPort, bale_wallet),
        )

    monkeypatch.setattr(miniapp_billing, "build_payment_service", _payment_service_factory)

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_current_auth_payload] = _override_payload

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield _Ctx(client, session_maker, user_id, bale_uid, zarinpal, bale_wallet)

    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
async def _add_credits(ctx: _Ctx, amount: int) -> None:
    async with ctx.session_maker() as session:
        await build_billing_service(session).add_credits(
            user_id=ctx.user_id,
            amount=amount,
            source=CreditSource.SUBSCRIPTION,
            transaction_id=f"seed_add_{amount}_{ctx.bale_uid}",
        )


async def _deduct(
    ctx: _Ctx,
    amount: int,
    reason: DeductionReason,
    *,
    key: str,
    transcription_id: str | None = None,
) -> None:
    metadata = {"transcription_id": transcription_id} if transcription_id else None
    async with ctx.session_maker() as session:
        await build_billing_service(session).deduct_credits(
            user_id=ctx.user_id,
            amount=amount,
            reason=reason,
            idempotency_key=key,
            metadata=metadata,
        )


async def _seed_plan(ctx: _Ctx, suffix: str, *, tier: str = "basic") -> str:
    """Seed an active plan with a schema-valid features dict; return its id.

    ``/plans`` maps every active plan's stored features into ``PlanFeatures``, and
    committed rows persist in the shared ephemeral DB, so seeded plans must always
    carry the expected feature keys.
    """
    plan = create_basic_plan()
    plan.id = f"plan_{suffix}_{ctx.bale_uid}"
    plan.tier = tier
    plan.features = {
        "ai_features_enabled": False,
        "requests_per_hour": 20,
        "concurrent_jobs": 1,
        "priority_processing": False,
    }
    async with ctx.session_maker() as session:
        session.add(plan)
        await session.commit()
    return plan.id


# --------------------------------------------------------------------------- #
# Balance
# --------------------------------------------------------------------------- #
async def test_balance_usage_summary_reconciles_with_ledger(ctx: _Ctx) -> None:
    await _add_credits(ctx, 1000)
    await _deduct(ctx, 30, DeductionReason.TRANSCRIPTION, key=f"d1_{ctx.bale_uid}")
    await _deduct(ctx, 20, DeductionReason.AI_FEATURE, key=f"d2_{ctx.bale_uid}")

    resp = await ctx.client.get("/v1/miniapp/balance")
    assert resp.status_code == 200
    data = resp.json()

    assert data["balance"]["total_credits"] == 950
    assert data["usage_summary"] is not None
    # 30 + 20 deducted this period — reconciles with the ledger.
    assert data["usage_summary"]["current_period_credits_used"] == 50


# --------------------------------------------------------------------------- #
# Usage history — real totals + ledger-sourced entries
# --------------------------------------------------------------------------- #
async def test_usage_total_is_real_count_not_page_size(ctx: _Ctx) -> None:
    await _add_credits(ctx, 1000)
    for i in range(5):
        await _deduct(
            ctx, 10, DeductionReason.TRANSCRIPTION, key=f"u{i}_{ctx.bale_uid}"
        )

    resp = await ctx.client.get("/v1/miniapp/usage?limit=2&offset=0")
    assert resp.status_code == 200
    data = resp.json()

    assert len(data["usage"]) == 2  # page size
    assert data["total"] == 5  # real count, not len(page)
    assert data["limit"] == 2

    # Full page reconciles with the ledger deduction total.
    full = (await ctx.client.get("/v1/miniapp/usage?limit=200&offset=0")).json()
    assert sum(e["credits_deducted"] for e in full["usage"]) == 50


async def test_usage_entries_typed_and_referenced_from_ledger(ctx: _Ctx) -> None:
    await _add_credits(ctx, 1000)
    await _deduct(
        ctx,
        15,
        DeductionReason.TRANSCRIPTION,
        key=f"t_{ctx.bale_uid}",
        transcription_id="trn_abc",
    )
    await _deduct(ctx, 20, DeductionReason.AI_FEATURE, key=f"a_{ctx.bale_uid}")

    data = (await ctx.client.get("/v1/miniapp/usage?limit=50")).json()
    by_type = {e["type"]: e for e in data["usage"]}

    assert by_type["transcription"]["transcription_id"] == "trn_abc"
    assert by_type["transcription"]["credits_deducted"] == 15
    assert by_type["ai_feature"]["feature_type"] == "ai_feature"


# --------------------------------------------------------------------------- #
# Plans
# --------------------------------------------------------------------------- #
async def test_plans_returns_seeded_plan(ctx: _Ctx) -> None:
    plan_id = await _seed_plan(ctx, "basic")

    data = (await ctx.client.get("/v1/miniapp/plans")).json()
    assert any(p["id"] == plan_id for p in data["plans"])


async def test_plans_requires_auth(ctx: _Ctx) -> None:
    """The auth-only dependency on /plans must still reject tokenless calls."""
    app.dependency_overrides.pop(get_current_auth_payload, None)

    response = await ctx.client.get("/v1/miniapp/plans")

    assert response.status_code == 401




async def test_plans_normalizes_legacy_feature_keys_to_safe_canonical_defaults(
    ctx: _Ctx,
) -> None:
    """Older active rows must not make the complete plans response invalid."""
    plan = create_basic_plan()
    plan.id = f"plan_legacy_features_{ctx.bale_uid}"
    legacy_plan_id = plan.id
    plan.features = {
        "max_file_size_mb": 100,
        "max_duration_minutes": 30,
        "api_access": False,
        "priority_processing": True,
    }
    async with ctx.session_maker() as session:
        session.add(plan)
        await session.commit()

    response = await ctx.client.get("/v1/miniapp/plans")

    assert response.status_code == 200
    legacy_plan = next(
        plan for plan in response.json()["plans"] if plan["id"] == legacy_plan_id
    )
    assert legacy_plan["features"] == {
        "ai_features_enabled": False,
        "requests_per_hour": 0,
        "concurrent_jobs": 1,
        "priority_processing": True,
    }
# --------------------------------------------------------------------------- #
# Transactions — real totals
# --------------------------------------------------------------------------- #
async def test_transactions_total_is_real_count_not_page_size(ctx: _Ctx) -> None:
    async with ctx.session_maker() as session:
        for _ in range(4):
            session.add(
                create_test_transaction(user_id=ctx.user_id, plan_id=None, status="pending")
            )
        await session.commit()

    resp = await ctx.client.get("/v1/miniapp/transactions?limit=2&offset=0")
    assert resp.status_code == 200
    data = resp.json()

    assert len(data["transactions"]) == 2
    assert data["total"] == 4  # real count, not the page length


# --------------------------------------------------------------------------- #
# Purchase initiation — real Bale chat id (audit D1)
# --------------------------------------------------------------------------- #
async def test_bale_wallet_initiate_uses_real_chat_id(ctx: _Ctx) -> None:
    plan_id = await _seed_plan(ctx, "bw")

    resp = await ctx.client.post(
        "/v1/miniapp/purchase/initiate",
        json={"type": "subscription", "plan_id": plan_id, "payment_method": "bale_wallet"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["transaction_id"]
    assert body["status"] == "invoice_sent"

    # The invoice request carried the caller's REAL chat id, not 0.
    assert len(ctx.bale_wallet.requests) == 1
    assert ctx.bale_wallet.requests[0].metadata is not None
    assert ctx.bale_wallet.requests[0].metadata["chat_id"] == int(ctx.bale_uid)


async def test_zarinpal_initiate_returns_payment_url(ctx: _Ctx) -> None:
    plan_id = await _seed_plan(ctx, "zp")

    resp = await ctx.client.post(
        "/v1/miniapp/purchase/initiate",
        json={"type": "subscription", "plan_id": plan_id, "payment_method": "zarinpal"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["payment_url"] == "https://pay.example/authority"
    assert body["authority"] == "zarinpal_gw_1"



async def _transaction_count(ctx: _Ctx) -> int:
    async with ctx.session_maker() as session:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(TransactionModel)
                .where(TransactionModel.user_id == ctx.user_id)
            )
            or 0
        )


async def test_active_pro_basic_purchase_returns_structured_downgrade_error(ctx: _Ctx) -> None:
    basic_plan_id = await _seed_plan(ctx, "downgrade-basic")
    pro_plan_id = await _seed_plan(ctx, "downgrade-pro", tier="pro")
    async with ctx.session_maker() as session:
        session.add(
            SubscriptionModel(
                id=f"sub_downgrade_{ctx.bale_uid}",
                user_id=ctx.user_id,
                plan_id=pro_plan_id,
                status="active",
                started_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=30),
            )
        )
        await session.commit()

    before = await _transaction_count(ctx)
    response = await ctx.client.post(
        "/v1/miniapp/purchase/initiate",
        json={
            "type": "subscription",
            "plan_id": basic_plan_id,
            "payment_method": "zarinpal",
        },
    )

    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "downgrade_not_allowed",
        "message": "امکان خرید پلن پایین‌تر در زمان اشتراک فعال وجود ندارد.",
        "details": {"current_tier": "pro", "requested_tier": "basic"},
    }
    assert await _transaction_count(ctx) == before


async def test_top_up_without_subscription_returns_structured_required_error(ctx: _Ctx) -> None:
    before = await _transaction_count(ctx)
    response = await ctx.client.post(
        "/v1/miniapp/purchase/initiate",
        json={"type": "top_up", "credits": 100, "payment_method": "zarinpal"},
    )

    assert response.status_code == 403
    assert response.json()["error"] == {
        "code": "subscription_required",
        "message": "برای خرید اعتبار، ابتدا اشتراک فعال یا در دورهٔ مهلت تهیه کنید.",
        "details": {"required_statuses": ["active", "grace_period"]},
    }
    assert await _transaction_count(ctx) == before


async def test_top_up_with_active_subscription_initiates_payment(ctx: _Ctx) -> None:
    plan_id = await _seed_plan(ctx, "topup-active")
    async with ctx.session_maker() as session:
        session.add(
            SubscriptionModel(
                id=f"sub_topup_{ctx.bale_uid}",
                user_id=ctx.user_id,
                plan_id=plan_id,
                status="active",
                started_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=30),
            )
        )
        await session.commit()

    response = await ctx.client.post(
        "/v1/miniapp/purchase/initiate",
        json={"type": "top_up", "credits": 100, "payment_method": "zarinpal"},
    )

    assert response.status_code == 200
    assert response.json()["transaction_id"]
    assert response.json()["payment_url"] == "https://pay.example/authority"

async def test_initiate_missing_plan_id_is_rejected(ctx: _Ctx) -> None:
    resp = await ctx.client.post(
        "/v1/miniapp/purchase/initiate",
        json={"type": "subscription", "payment_method": "zarinpal"},
    )
    assert resp.status_code == 400


# --------------------------------------------------------------------------- #
# Receipt — surfaces gateway ref_id
# --------------------------------------------------------------------------- #
async def test_receipt_payment_reference_uses_gateway_ref_id(ctx: _Ctx) -> None:
    txn = create_completed_transaction(user_id=ctx.user_id, plan_id=None)
    txn.ref_id = "REF-XYZ-123"
    async with ctx.session_maker() as session:
        session.add(txn)
        await session.commit()

    resp = await ctx.client.get(f"/v1/miniapp/transactions/{txn.id}/receipt")
    assert resp.status_code == 200
    data = resp.json()
    assert data["receipt_data"]["payment_reference"] == "REF-XYZ-123"
