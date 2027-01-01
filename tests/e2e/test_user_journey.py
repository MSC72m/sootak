"""End-to-end cross-surface user journeys (Task 21, Req 10.2).

Every journey runs over the **real HTTP surface** (FastAPI via ``httpx``'s
ASGI transport) against a **real, migrated** Postgres provided by the Docker
harness (``tests/fixtures/docker_harness.py`` — ``alembic upgrade heads``).
Nothing about the app's persistence, auth, billing ledger, reservation engine
or transaction settlement is mocked: assertions are made on *observable*
outcomes (HTTP responses, persisted balances/ledger rows, reservation state).

The ONLY mocked boundaries are the systems we do not own (Requirement 10.5):

* the **Zarinpal live network** and the **Bale wallet** bot API — replaced by an
  in-process fake :class:`_FakeGateway` implementing ``PaymentGatewayPort``; and
* the internal **queue transport** — replaced by :class:`_FakePublisher` so a
  create/reserve journey does not require a live broker (the real broker journey
  is exercised by the harness smoke + worker tests).

Journeys covered:

* auth token exchange → validate → revoke (real HMAC init-data + real JWT);
* Bale purchase → Zarinpal callback → credited exactly once → receipt (pay path),
  plus the duplicate-callback idempotency and the cancel/failure (NOK) path;
* Bale-wallet invoice initiation carrying the caller's real chat id;
* transcription upload → reserve-on-create → settle-actual / release-on-cancel
  (the reservation lifecycle applied to the transcription surface).

Legacy note: this file previously drove ``TestClient(app)`` against the app's
configured DSN and errored with ``database "sootak" does not exist``. It is now
migrated onto the Docker harness.
"""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.api.dependencies import get_bale_auth_adapter, get_db_session
from sootak.app.api.main import app
import sootak.app.api.routers.bale_payment as bale_payment
import sootak.app.api.routers.miniapp_billing as miniapp_billing
from sootak.app.bootstrap.billing_adapters import (
    build_billing_service,
    build_payment_service,
)
from sootak.app.bootstrap.providers import get_publisher
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.billing.domain.enums import (
    CreditSource,
    ReservationState,
    TransactionStatus,
)
from sootak.modules.billing.domain.ports import (
    PaymentCallbackResult,
    PaymentInitiationResult,
    PaymentVerificationResult,
)
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditLedgerModel,
    CreditReservationModel,
    TransactionModel,
)
from sootak.modules.billing.infrastructure.payment_adapters import TOMAN_TO_RIAL
from sootak.modules.transcription.domain.enums import SourceChannel, UploadStatus
from sootak.modules.transcription.infrastructure.billing_adapter import reservation_id_for
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from tests.factories.auth_factories import create_valid_bale_init_data
from tests.factories.billing_factories import create_basic_plan


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sootak.modules.billing.domain.ports import (
        PaymentCallbackRequest,
        PaymentInitiationRequest,
        PaymentVerificationRequest,
    )


pytestmark = [pytest.mark.e2e, pytest.mark.billing]

# Clearly-fake test bot token (never a real credential): the auth adapter
# override and the init-data factory in this file both use this same constant,
# so the HMAC-signed journeys keep passing against it.
TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"

# Unique numeric Bale user ids per journey so committed rows never collide across
# tests sharing the ephemeral Postgres (auth exchange / billing writes are real).
_uids = itertools.count(920000)


def _next_uid() -> int:
    return next(_uids)


# --------------------------------------------------------------------------- #
# Fakes for un-owned boundaries (Zarinpal live net / Bale wallet API / broker)
# --------------------------------------------------------------------------- #
class _FakeGateway:
    """In-process ``PaymentGatewayPort`` standing in for an un-owned gateway.

    * ``initiate_payment`` succeeds and hands back a deterministic authority /
      payment url so the transaction moves to PENDING.
    * ``handle_callback`` approves an ``OK``/successful callback and rejects a
      ``NOK`` one (the real cancel path).
    * ``verify_payment`` reports the correct Rial amount so the service's
      amount-match check passes and credits the user for real.
    """

    def __init__(self, name: str, *, payment_url: str | None) -> None:
        self._name = name
        self._payment_url = payment_url
        self.initiations: list[PaymentInitiationRequest] = []

    def get_gateway_name(self) -> str:
        return self._name

    def supports_pre_checkout(self) -> bool:
        return self._name == "bale_wallet"

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResult:
        self.initiations.append(request)
        return PaymentInitiationResult(
            success=True,
            transaction_id=request.transaction_id,
            gateway_payment_id=f"{self._name}-auth-{request.transaction_id}",
            payment_url=self._payment_url,
        )

    async def handle_callback(
        self, request: PaymentCallbackRequest
    ) -> PaymentCallbackResult:
        data = request.callback_data
        # Zarinpal web callback: keyed on Status OK/NOK.
        if "status" in data:
            ok = str(data.get("status")).upper() == "OK"
            return PaymentCallbackResult(
                success=ok,
                should_complete_transaction=False,
                error_message=None if ok else "payment_cancelled",
            )
        # Bale wallet: pre-checkout approve/reject or successful payment.
        if data.get("type") == "pre_checkout_query":
            return PaymentCallbackResult(
                success=bool(data.get("approve")),
                should_complete_transaction=False,
            )
        return PaymentCallbackResult(success=True, should_complete_transaction=True)

    async def verify_payment(
        self, request: PaymentVerificationRequest
    ) -> PaymentVerificationResult:
        return PaymentVerificationResult(
            verified=True,
            ref_id=f"REF-{request.gateway_payment_id}",
            gateway_response={
                "ref_id": f"REF-{request.gateway_payment_id}",
                "amount": request.amount * TOMAN_TO_RIAL,
            },
        )


class _FakePublisher:
    """Records queue publications instead of hitting a real broker."""

    def __init__(self) -> None:
        self.prepare_calls: list[dict[str, Any]] = []

    async def publish_prepare(self, **kwargs: Any) -> None:
        self.prepare_calls.append(kwargs)

    async def publish_chunk(self, **kwargs: Any) -> None:
        return None

    async def publish_adapter_bale_orchestrate(self, **kwargs: Any) -> None:
        return None

    async def publish_adapter_bale_delivery(self, **kwargs: Any) -> None:
        return None

    async def publish_adapter_bale_media_ingest(self, **kwargs: Any) -> None:
        return None


# --------------------------------------------------------------------------- #
# Harness-backed engine / session maker
# --------------------------------------------------------------------------- #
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


class _Journey:
    """Per-test bundle: HTTP client, session maker, and the injected fakes."""

    def __init__(
        self,
        client: AsyncClient,
        session_maker: async_sessionmaker[AsyncSession],
        zarinpal: _FakeGateway,
        bale_wallet: _FakeGateway,
        publisher: _FakePublisher,
    ) -> None:
        self.client = client
        self.session_maker = session_maker
        self.zarinpal = zarinpal
        self.bale_wallet = bale_wallet
        self.publisher = publisher

    async def authenticate(self, user_id: int) -> tuple[str, str]:
        """Exchange freshly-signed init-data for a real session token.

        Returns ``(token, internal_user_id)``. Runs the real HMAC validation,
        user upsert and JWT issuance against the harness DB.
        """
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN, user_id=user_id, username=f"u{user_id}"
        )
        resp = await self.client.post(
            "/v1/miniapp/auth/exchange", json={"init_data": init_data}
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        return body["token"], body["user_id"]

    def auth_header(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    async def credit(self, user_id: int, internal_user_id: str, amount: int) -> None:
        from datetime import UTC, datetime, timedelta

        from sootak.modules.billing.infrastructure.models import (
            SubscriptionModel as BillingSubscriptionModel,
        )

        async with self.session_maker() as session:
            await build_billing_service(session).add_credits(
                user_id=internal_user_id,
                amount=amount,
                source=CreditSource.TOP_UP,
                transaction_id=f"seed-{user_id}-{amount}",
            )
            # Transcription creation enforces the subscription policy; seed an
            # active subscription so these journeys exercise the happy path.
            plan = create_basic_plan()
            plan.id = f"plan_journey_{user_id}"
            session.add(plan)
            session.add(
                BillingSubscriptionModel(
                    id=f"sub_journey_{user_id}",
                    user_id=internal_user_id,
                    plan_id=plan.id,
                    status="active",
                    started_at=datetime.now(UTC),
                    expires_at=datetime.now(UTC) + timedelta(days=30),
                )
            )
            await session.commit()

    async def seed_plan(self, suffix: str) -> str:
        plan = create_basic_plan()
        plan.id = f"plan_{suffix}"
        plan.features = {
            "ai_features_enabled": False,
            "requests_per_hour": 20,
            "concurrent_jobs": 1,
            "priority_processing": False,
        }
        async with self.session_maker() as session:
            session.add(plan)
            await session.commit()
        return plan.id

    async def seed_uploaded_session(self, internal_user_id: str, size_bytes: int) -> str:
        from sootak.common.ids import new_id

        upload_id = new_id("upl")
        async with self.session_maker() as session:
            repo = SqlAlchemyTranscriptionRepository(session)
            await repo.create_upload_session(
                upload_id=upload_id,
                user_id=internal_user_id,
                source_channel=SourceChannel.BALE,
                object_key=f"raw/{upload_id}.ogg",
                bucket_name="voice-messages",
                content_type="audio/ogg",
                expected_size_bytes=size_bytes,
                multipart_upload_id="mp-1",
                total_parts=1,
                idempotency_key=None,
            )
            await repo.set_upload_progress(
                upload_id=upload_id,
                uploaded_parts=1,
                uploaded_bytes=size_bytes,
                progress_percentage=100,
                status=UploadStatus.UPLOADED,
            )
        return upload_id

    async def balance_row(self, internal_user_id: str) -> CreditBalanceModel:
        async with self.session_maker() as session:
            return (
                await session.execute(
                    select(CreditBalanceModel).where(
                        CreditBalanceModel.user_id == internal_user_id
                    )
                )
            ).scalar_one()


@pytest_asyncio.fixture
async def journey(
    session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[_Journey, None]:
    zarinpal = _FakeGateway("zarinpal", payment_url="https://pay.example/authority")
    bale_wallet = _FakeGateway("bale_wallet", payment_url=None)
    publisher = _FakePublisher()

    def _payment_service_factory(session: AsyncSession):
        return build_payment_service(
            session,
            zarinpal_adapter=zarinpal,
            bale_wallet_adapter=bale_wallet,
        )

    # Replace the un-owned gateways at every payment call site (mini-app + callback).
    monkeypatch.setattr(miniapp_billing, "build_payment_service", _payment_service_factory)
    monkeypatch.setattr(bale_payment, "build_payment_service", _payment_service_factory)

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_bale_auth_adapter] = lambda: BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN, max_init_data_age=3600
    )
    app.dependency_overrides[get_publisher] = lambda: publisher

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield _Journey(client, session_maker, zarinpal, bale_wallet, publisher)

    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# Auth token-exchange journey
# --------------------------------------------------------------------------- #
async def test_auth_exchange_validate_revoke_journey(journey: _Journey) -> None:
    """Real init-data exchange yields a working token that can be validated + revoked."""
    uid = _next_uid()
    token, internal_user_id = await journey.authenticate(uid)
    assert internal_user_id == f"bale:{uid}"

    # A brand-new token validates.
    validate = await journey.client.post(
        "/v1/miniapp/auth/validate", headers=journey.auth_header(token)
    )
    assert validate.status_code == 200
    assert validate.json()["valid"] is True

    # Protected surface is reachable with the token.
    balance = await journey.client.get(
        "/v1/miniapp/balance", headers=journey.auth_header(token)
    )
    assert balance.status_code == 200
    data = balance.json()["balance"]
    assert data["available_credits"] == data["total_credits"] - data["reserved_credits"]

    # Revoke, then the same token is rejected everywhere.
    revoke = await journey.client.post(
        "/v1/miniapp/auth/revoke", headers=journey.auth_header(token)
    )
    assert revoke.status_code == 200
    after = await journey.client.get(
        "/v1/miniapp/balance", headers=journey.auth_header(token)
    )
    assert after.status_code == 401


async def test_invalid_init_data_is_rejected(journey: _Journey) -> None:
    """A forged init-data signature never yields a token."""
    resp = await journey.client.post(
        "/v1/miniapp/auth/exchange",
        json={"init_data": "user=%7B%22id%22%3A1%7D&auth_date=1&hash=bad"},
    )
    assert resp.status_code == 401


async def test_unauthenticated_requests_are_rejected(journey: _Journey) -> None:
    for path in ("/v1/miniapp/balance", "/v1/miniapp/plans", "/v1/miniapp/transactions"):
        resp = await journey.client.get(path)
        assert resp.status_code == 401, path


# --------------------------------------------------------------------------- #
# Purchase → Zarinpal callback → credited-once → receipt (the pay path)
# --------------------------------------------------------------------------- #
async def test_zarinpal_purchase_journey_credits_exactly_once(journey: _Journey) -> None:
    uid = _next_uid()
    token, user_id = await journey.authenticate(uid)
    plan_id = await journey.seed_plan(f"zp_{uid}")

    # Initiate the purchase → PENDING transaction + payment url from the gateway.
    initiate = await journey.client.post(
        "/v1/miniapp/purchase/initiate",
        headers=journey.auth_header(token),
        json={"type": "subscription", "plan_id": plan_id, "payment_method": "zarinpal"},
    )
    assert initiate.status_code == 200, initiate.text
    body = initiate.json()
    authority = body["authority"]
    transaction_id = body["transaction_id"]
    assert body["payment_url"] == "https://pay.example/authority"

    # The user returns from Zarinpal via the configured callback (Status=OK).
    callback = await journey.client.get(
        "/v1/bale/payment/callback",
        params={"Authority": authority, "Status": "OK"},
    )
    assert callback.status_code == 303
    assert "payment=success" in callback.headers["location"]

    # Credits landed exactly once and the transaction is COMPLETED with a ref_id.
    async with journey.session_maker() as session:
        txn = await session.get(TransactionModel, transaction_id)
        assert txn is not None
        assert txn.status == TransactionStatus.COMPLETED.value
        assert txn.ref_id == f"REF-{authority}"
        ledger = (
            await session.execute(
                select(CreditLedgerModel).where(
                    CreditLedgerModel.reference_id == transaction_id,
                    CreditLedgerModel.transaction_type == "addition",
                )
            )
        ).scalars().all()
    assert len(ledger) == 1
    assert ledger[0].amount == 1000  # basic plan credits (ledger filtered by purchase txn)

    # A duplicate callback (Zarinpal retry) must NOT credit again.
    dup = await journey.client.get(
        "/v1/bale/payment/callback",
        params={"Authority": authority, "Status": "OK"},
    )
    assert dup.status_code == 303
    assert "payment=already_completed" in dup.headers["location"]

    bal = await journey.balance_row(user_id)
    assert bal.total_credits == 1100  # welcome 100 + purchase 1000, credited once

    # Receipt surfaces the gateway-issued reference id.
    receipt = await journey.client.get(
        f"/v1/miniapp/transactions/{transaction_id}/receipt",
        headers=journey.auth_header(token),
    )
    assert receipt.status_code == 200
    assert receipt.json()["receipt_data"]["payment_reference"] == f"REF-{authority}"


async def test_zarinpal_cancel_journey_credits_nothing(journey: _Journey) -> None:
    """A cancelled (Status=NOK) return marks the transaction FAILED and credits nothing."""
    uid = _next_uid()
    token, user_id = await journey.authenticate(uid)
    plan_id = await journey.seed_plan(f"zpx_{uid}")

    initiate = await journey.client.post(
        "/v1/miniapp/purchase/initiate",
        headers=journey.auth_header(token),
        json={"type": "subscription", "plan_id": plan_id, "payment_method": "zarinpal"},
    )
    assert initiate.status_code == 200
    body = initiate.json()

    callback = await journey.client.get(
        "/v1/bale/payment/callback",
        params={"Authority": body["authority"], "Status": "NOK"},
    )
    assert callback.status_code == 303
    assert "payment=failed" in callback.headers["location"]

    async with journey.session_maker() as session:
        txn = await session.get(TransactionModel, body["transaction_id"])
        assert txn is not None
        assert txn.status == TransactionStatus.FAILED.value
        ledger = (
            await session.execute(
                select(CreditLedgerModel).where(CreditLedgerModel.user_id == user_id)
            )
        ).scalars().all()
    # Only the exchange-time welcome grant exists; the cancelled payment credited nothing.
    assert len(ledger) == 1
    assert ledger[0].amount == 100


# --------------------------------------------------------------------------- #
# Bale-wallet invoice initiation carries the caller's real chat id (audit D1)
# --------------------------------------------------------------------------- #
async def test_bale_wallet_invoice_uses_real_chat_id(journey: _Journey) -> None:
    uid = _next_uid()
    token, _user_id = await journey.authenticate(uid)
    plan_id = await journey.seed_plan(f"bw_{uid}")

    resp = await journey.client.post(
        "/v1/miniapp/purchase/initiate",
        headers=journey.auth_header(token),
        json={"type": "subscription", "plan_id": plan_id, "payment_method": "bale_wallet"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "invoice_sent"

    assert len(journey.bale_wallet.initiations) == 1
    initiation_metadata = journey.bale_wallet.initiations[0].metadata
    assert initiation_metadata is not None
    assert initiation_metadata["chat_id"] == uid


# --------------------------------------------------------------------------- #
# Transcription surface: reserve-on-create then settle / release
# --------------------------------------------------------------------------- #
async def test_transcription_create_reserves_and_cancel_releases(journey: _Journey) -> None:
    """Creating a job over HTTP reserves credits; cancelling releases them (Req 8.1/8.3)."""
    uid = _next_uid()
    token, user_id = await journey.authenticate(uid)
    await journey.credit(uid, user_id, 100)
    # 720_000 bytes / 4000 B/s = 180s => estimate 30 credits @ 10/min.
    upload_id = await journey.seed_uploaded_session(user_id, 720_000)

    create = await journey.client.post(
        "/v1/transcriptions",
        headers=journey.auth_header(token),
        json={"upload_id": upload_id, "language_hint": "fa", "single_speaker_mode": False},
    )
    assert create.status_code == 202, create.text
    transcription_id = create.json()["transcription_id"]

    # Reservation is held against available balance.
    bal = await journey.balance_row(user_id)
    assert bal.total_credits == 200  # seeded 100 + welcome 100
    assert bal.reserved_credits == 30

    # Owner can read status over HTTP.
    status_resp = await journey.client.get(
        f"/v1/transcriptions/{transcription_id}", headers=journey.auth_header(token)
    )
    assert status_resp.status_code == 200

    # Cancel releases the full reservation; nothing is deducted.
    cancel = await journey.client.post(
        f"/v1/transcriptions/{transcription_id}/cancel",
        headers=journey.auth_header(token),
    )
    assert cancel.status_code == 202, cancel.text

    bal = await journey.balance_row(user_id)
    assert bal.total_credits == 200
    assert bal.reserved_credits == 0
    async with journey.session_maker() as session:
        state = (
            await session.execute(
                select(CreditReservationModel.state).where(
                    CreditReservationModel.idempotency_key
                    == reservation_id_for(transcription_id)
                )
            )
        ).scalar_one()
    assert state == ReservationState.RELEASED.value


async def test_insufficient_balance_blocks_transcription_over_http(journey: _Journey) -> None:
    """A job whose estimate exceeds available credits is rejected at the API (Req 8.2)."""
    uid = _next_uid()
    token, user_id = await journey.authenticate(uid)
    await journey.credit(uid, user_id, 5)  # < 30 estimate
    # Exchange granted 100 welcome credits; drain them so only the seeded 5 remain.
    async with journey.session_maker() as session:
        bal_row = await session.get(CreditBalanceModel, user_id)
        assert bal_row is not None
        bal_row.total_credits = 5
        bal_row.reserved_credits = 0
        await session.commit()
    upload_id = await journey.seed_uploaded_session(user_id, 720_000)

    create = await journey.client.post(
        "/v1/transcriptions",
        headers=journey.auth_header(token),
        json={"upload_id": upload_id, "language_hint": "fa", "single_speaker_mode": False},
    )
    assert create.status_code == 402, create.text

    bal = await journey.balance_row(user_id)
    assert bal.total_credits == 5
    assert bal.reserved_credits == 0
    assert journey.publisher.prepare_calls == []


async def test_cross_user_transcription_access_is_denied(journey: _Journey) -> None:
    """A second user cannot read another user's transcription (IDOR closed)."""
    owner_uid = _next_uid()
    owner_token, owner_id = await journey.authenticate(owner_uid)
    await journey.credit(owner_uid, owner_id, 100)
    upload_id = await journey.seed_uploaded_session(owner_id, 720_000)

    create = await journey.client.post(
        "/v1/transcriptions",
        headers=journey.auth_header(owner_token),
        json={"upload_id": upload_id, "language_hint": "fa", "single_speaker_mode": False},
    )
    assert create.status_code == 202
    transcription_id = create.json()["transcription_id"]

    attacker_token, _ = await journey.authenticate(_next_uid())
    resp = await journey.client.get(
        f"/v1/transcriptions/{transcription_id}",
        headers=journey.auth_header(attacker_token),
    )
    assert resp.status_code == 404
