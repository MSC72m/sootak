"""Task 18 (Req 9.1-9.2) — billing runs with ONLY injected fakes.

This is the isolation proof for the decoupling work: ``BillingService`` and
``PaymentService`` are constructed with hand-built fakes for every extracted
port (``SettingsPort`` / ``ClockPort`` / ``IdGeneratorPort`` / ``EventPublisherPort``
/ ``PaymentGatewayPort``) and NO app global. To make "no app global" observable
we monkeypatch ``sootak.common.config.get_settings`` to blow up — if any service
fell back to the shared config (via ``default_billing_config``) the test would
fail hard.

Behavior over mocks: the only mocked boundaries are systems billing does not own
(the clock, id generation, the un-owned payment gateway). Persistence is the
**real, migrated** Docker-backed Postgres (the fake-UoW path is impractical here
because the repositories rely on real ``SELECT ... FOR UPDATE`` / upsert
semantics), and every assertion is on an observable outcome (persisted balances,
ledger rows, reservation state, published events).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.entities import SubscriptionRequiredError
from sootak.modules.billing.domain.enums import CreditSource, DeductionReason
from sootak.modules.billing.domain.events import CreditAdded, LowBalanceDetected
from sootak.modules.billing.domain.ports import (
    BillingConfig,
    PaymentCallbackResult,
    PaymentInitiationResult,
    PaymentVerificationResult,
)
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditLedgerModel,
    CreditReservationModel,
    PlanModel,
    SubscriptionModel,
)
from tests.factories.billing_factories import create_test_plan, create_test_subscription


pytestmark = [pytest.mark.billing, pytest.mark.integration]


# --------------------------------------------------------------------------- #
# Fakes — one per extracted port. None of these touch app globals.
# --------------------------------------------------------------------------- #
class FakeClock:
    """Deterministic :class:`ClockPort` fixed at a known instant."""

    def __init__(self, moment: datetime) -> None:
        self._moment = moment

    def now(self) -> datetime:
        return self._moment


class FakeIdGenerator:
    """Deterministic-ish :class:`IdGeneratorPort` with a recognizable prefix.

    Ids start with ``"fake-"`` so a test can prove the injected generator (not the
    default ``UuidIdGenerator``) was the one that reached the repository layer. A
    uuid suffix keeps ids unique enough to serve as primary keys.
    """

    def __init__(self) -> None:
        self.count = 0

    def new_id(self, prefix: str) -> str:
        self.count += 1
        return f"fake-{prefix}-{self.count}-{uuid4().hex[:12]}"


class FakePublisher:
    """:class:`EventPublisherPort` that records published domain events."""

    def __init__(self) -> None:
        self.events: list[object] = []

    async def publish(self, event: object) -> None:
        self.events.append(event)


class FakeZarinpalGateway:
    """:class:`PaymentGatewayPort` fake for the un-owned Zarinpal provider."""

    def __init__(self) -> None:
        self.initiated: list[str] = []

    def get_gateway_name(self) -> str:
        return "zarinpal"

    def supports_pre_checkout(self) -> bool:
        return False

    async def initiate_payment(self, request) -> PaymentInitiationResult:
        self.initiated.append(request.transaction_id)
        return PaymentInitiationResult(
            success=True,
            transaction_id=request.transaction_id,
            gateway_payment_id=f"AUTH-{uuid4().hex[:10]}",
            payment_url="https://sandbox.example/pay",
        )

    async def handle_callback(self, request) -> PaymentCallbackResult:
        return PaymentCallbackResult(success=True, should_complete_transaction=True)

    async def verify_payment(self, request) -> PaymentVerificationResult:
        # Omit ``amount`` from the response so the amount-match guard is skipped
        # (we are exercising isolation, not the amount-verification path here).
        return PaymentVerificationResult(
            verified=True,
            ref_id=f"REF-{uuid4().hex[:8]}",
            gateway_response={"ref_id": f"REF-{uuid4().hex[:8]}"},
        )


def _fake_config() -> BillingConfig:
    """A distinctive, hand-built config — never sourced from the app global."""
    return BillingConfig(
        billing_enabled=True,
        billing_welcome_credits=100,
        billing_welcome_credits_expire_days=30,
        billing_low_balance_threshold=5,
        billing_transcription_cost_per_minute=10,
        billing_topup_credits_expire_days=365,
        billing_top_up_options={100: 12000},
        zarinpal_callback_url="https://app.example/callback",
    )


# --------------------------------------------------------------------------- #
# Real Docker-backed Postgres fixtures (mirror the Task 7/9 billing tests).
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    eng = create_async_engine(migrated_postgres_dsn, pool_size=5, max_overflow=5)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def _seed_user(session_maker: async_sessionmaker[AsyncSession]) -> str:
    user_id = f"bale:inject-{uuid4().hex[:12]}"
    async with session_maker() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, preferred_language, is_active, "
                "welcome_credits_granted) VALUES (:id, 'fa', true, false)"
            ),
            {"id": user_id},
        )
        await session.commit()
    return user_id


async def _balance_row(session_maker, user_id: str) -> CreditBalanceModel:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()


@pytest.fixture(autouse=True)
def _forbid_app_globals(monkeypatch):
    """Fail hard if any billing service falls back to the app-wide settings.

    ``default_billing_config`` lazily imports ``get_settings`` inside the
    function, so patching the source is enough to detect any un-injected path.
    """

    def _boom() -> object:
        raise AssertionError(
            "billing reached for the app-global settings — injection is not complete"
        )

    monkeypatch.setattr("sootak.common.config.get_settings", _boom)


async def test_billing_add_reserve_settle_with_only_injected_fakes(session_maker) -> None:
    """add -> reserve -> settle runs entirely on injected fakes (no app globals)."""
    user_id = await _seed_user(session_maker)

    config = _fake_config()
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    ids = FakeIdGenerator()
    publisher = FakePublisher()

    # 1) add credits
    async with session_maker() as session:
        service = BillingService(
            session,
            event_publisher=publisher,
            config=config,
            clock=clock,
            id_generator=ids,
        )
        await service.add_credits(
            user_id=user_id,
            amount=100,
            source=CreditSource.TOP_UP,
            idempotency_key="inject-add-100",
        )

    row = await _balance_row(session_maker, user_id)
    assert row.total_credits == 100
    assert row.reserved_credits == 0

    # 2) reserve 40
    async with session_maker() as session:
        service = BillingService(
            session, event_publisher=publisher, config=config, clock=clock, id_generator=ids
        )
        snap = await service.reserve(
            user_id=user_id, reservation_id="inject-resv-1", amount=40
        )
    assert snap["reserved_credits"] == 40
    assert snap["available_credits"] == 60

    # 3) settle 25 of the 40 reserved -> deduct 25, release the remaining 15
    async with session_maker() as session:
        service = BillingService(
            session, event_publisher=publisher, config=config, clock=clock, id_generator=ids
        )
        snap = await service.settle(
            reservation_id="inject-resv-1",
            actual_amount=25,
            reason=DeductionReason.TRANSCRIPTION,
        )
    assert snap["total_credits"] == 75  # 100 - 25
    assert snap["reserved_credits"] == 0
    assert snap["available_credits"] == 75

    # Observable proof the INJECTED id generator reached the repository: every
    # persisted ledger id and the reservation id carry the fake prefix.
    async with session_maker() as session:
        ledger_ids = (
            (
                await session.execute(
                    select(CreditLedgerModel.id).where(
                        CreditLedgerModel.user_id == user_id
                    )
                )
            )
            .scalars()
            .all()
        )
        resv_id = (
            await session.execute(
                select(CreditReservationModel.id).where(
                    CreditReservationModel.user_id == user_id
                )
            )
        ).scalar_one()

    assert ledger_ids, "no ledger rows were written"
    assert all(lid.startswith("fake-cld-") for lid in ledger_ids), ledger_ids
    assert resv_id.startswith("fake-crv-"), resv_id

    # Injected publisher observed the domain events (add + settle-deduction).
    assert any(isinstance(e, CreditAdded) for e in publisher.events)
    # Settling below the low-balance threshold is NOT crossed here (75 > 5), so
    # no low-balance event; the deduction event carries the fake-generated id.
    assert not any(isinstance(e, LowBalanceDetected) for e in publisher.events)


async def test_payment_topup_pays_and_credits_with_only_injected_fakes(
    session_maker,
) -> None:
    """A full top-up 'pay' flow credits exactly once using only injected fakes."""
    user_id = await _seed_user(session_maker)

    config = _fake_config()
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    ids = FakeIdGenerator()
    publisher = FakePublisher()
    gateway = FakeZarinpalGateway()

    # Initiate a 100-credit top-up (priced from the INJECTED config, not globals).
    async with session_maker() as session:
        service = PaymentService(
            session,
            payment_gateways={"zarinpal": gateway},
            config=config,
            clock=clock,
            id_generator=ids,
            event_publisher=publisher,
        )
        with pytest.raises(SubscriptionRequiredError):
            await service.initiate_zarinpal_top_up(user_id=user_id, credits=100)

        plan = create_test_plan(plan_id=f"inject-plan-{uuid4().hex[:12]}")
        subscription = create_test_subscription(user_id=user_id, plan_id=plan.id)
        session.add_all([plan, subscription])
        await session.flush()
        initiated = await service.initiate_zarinpal_top_up(user_id=user_id, credits=100)

    authority = initiated["authority"]
    assert authority is not None
    assert gateway.initiated  # the fake gateway was actually driven

    # Complete via the callback -> credits are added exactly once.
    async with session_maker() as session:
        service = PaymentService(
            session,
            payment_gateways={"zarinpal": gateway},
            config=config,
            clock=clock,
            id_generator=ids,
            event_publisher=publisher,
        )
        result = await service.verify_zarinpal_callback(authority=authority, status="OK")

    assert result["status"] == "completed"
    assert result["verified"] is True

    row = await _balance_row(session_maker, user_id)
    assert row.total_credits == 100, f"top-up did not credit exactly 100: {row.total_credits}"

    # Idempotent: a duplicate callback must not double-credit.
    async with session_maker() as session:
        service = PaymentService(
            session,
            payment_gateways={"zarinpal": gateway},
            config=config,
            clock=clock,
            id_generator=ids,
            event_publisher=publisher,
        )
        again = await service.verify_zarinpal_callback(authority=authority, status="OK")

    assert again["status"] == "already_completed"
    row = await _balance_row(session_maker, user_id)
    assert row.total_credits == 100, "duplicate callback double-credited"

    # The transaction id was minted by the INJECTED id generator.
    assert any(tid.startswith("fake-txn-") for tid in gateway.initiated)
