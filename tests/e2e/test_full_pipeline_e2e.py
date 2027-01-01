"""Full-pipeline e2e journeys over real Docker infrastructure (Task: stricter e2e).

Covers the stages the journey/queue suites do not assert end-to-end:

* cleanup stage: completed transcription -> CleanupWorkerService (real
  repository, fake LLM boundary) -> cleaned text persisted;
* intelligence lifecycle over HTTP: create summary (real API + entitlement)
  -> worker run with a fake AIClient -> result poll returns the summary and
  the reservation settles exactly once (duplicate worker delivery is a no-op);
* billing notification delivery through a REAL Redis-backed cooldown
  (second notification suppressed, release re-enables);
* credit-expiry cron: run_expire_credits_job reconciles bucket + balance +
  ledger against a fixed clock.

Only the LLM/provider boundaries are faked (systems we do not own). Postgres
and Redis are the real Docker harness services; tests skip cleanly when
Docker is unavailable.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
import redis.asyncio as redis_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.api.dependencies import get_current_user_id, get_db_session
from sootak.app.api.main import app
from sootak.app.bootstrap.billing_adapters import (
    RedisNotificationCooldown,
    build_billing_service,
)
from sootak.app.bootstrap.providers import get_publisher
from sootak.common.clock import SystemClock
from sootak.common.ids import new_id
from sootak.modules.billing.domain.enums import CreditSource
from sootak.modules.billing.domain.ports import BillingConfig
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditExpirationModel,
    CreditLedgerModel,
    PlanModel,
    SubscriptionModel,
)
from sootak.modules.billing.workers.notification_worker import process_low_balance_notification
from sootak.modules.billing.workers.scheduled_jobs import expire_credits_job
from sootak.modules.intelligence.application.generators import SummaryGenerator
from sootak.modules.intelligence.application.worker_services import IntelligenceRunWorkerService
from sootak.modules.intelligence.infrastructure.repositories import SqlAlchemyIntelligenceRepository
from sootak.modules.transcription.application import cleanup_worker as cleanup_worker_module
from sootak.modules.transcription.application.cleanup_worker import CleanupWorkerService
from sootak.modules.transcription.infrastructure.models import TranscriptionModel, UserModel
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.ai_client import AIClient, AssistantTurn, StreamChunk
from sootak.platform.queue.contracts import (
    CleanupPayload,
    IntelligenceRunPayload,
    build_cleanup_message,
    build_intelligence_run_message,
)
from sootak.platform.redis.client import RedisClient
from sootak.platform.text import TranscriptSectioner
from sootak.platform.text.tokenization import HeuristicTokenCounter


if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from sootak.platform.ai_client import ChatMessage, ToolSpec


pytestmark = pytest.mark.e2e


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


class _FakeAIClient(AIClient):
    """Responder-driven AIClient fake (the LLM is an un-owned boundary)."""

    def __init__(self, responder) -> None:
        self._responder = responder

    async def run(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AssistantTurn:
        del tools, response_format, temperature, max_tokens
        return AssistantTurn(content=self._responder(messages))

    async def stream(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
    ) -> AsyncIterator[StreamChunk]:
        del messages, tools, response_format
        yield StreamChunk(finished=True)


class _CapturingPublisher:
    def __init__(self) -> None:
        self.intelligence_runs: list[dict[str, Any]] = []

    async def publish_intelligence_run(self, **kwargs: Any) -> None:
        self.intelligence_runs.append(kwargs)


async def _seed_completed(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    credits: int = 100,
    ai_features: bool = True,
) -> tuple[str, str]:
    """Persist user + AI plan + active subscription + balance + completed trn."""
    user_id = f"bale:full-{new_id('u')}"
    plan_id = f"plan-{new_id('p')}"
    trn_id = f"trn-{new_id('t')}"
    now = datetime.now(UTC)
    async with session_maker() as session:
        session.add(UserModel(id=user_id, preferred_language="fa", is_active=True))
        await session.flush()
        session.add(
            PlanModel(
                id=plan_id,
                name="FullPipelinePlan",
                name_fa="پلن آزمایشی",
                tier="pro" if ai_features else "basic",
                credits=1000,
                price_toman=100000,
                validity_period_days=30,
                features={
                    "ai_features_enabled": ai_features,
                    "requests_per_hour": 20,
                    "concurrent_jobs": 1,
                    "priority_processing": False,
                },
                is_active=True,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            SubscriptionModel(
                id=f"sub-{new_id('s')}",
                user_id=user_id,
                plan_id=plan_id,
                status="active",
                started_at=now,
                expires_at=now + timedelta(days=30),
                created_at=now,
                updated_at=now,
            )
        )
        session.add(CreditBalanceModel(user_id=user_id, total_credits=credits, reserved_credits=0))
        session.add(
            TranscriptionModel(
                id=trn_id,
                user_id=user_id,
                source_channel="bale",
                status="completed",
                audio_object_key=f"raw/{trn_id}.wav",
                progress_percentage=100,
                chunk_total=1,
                chunk_done=1,
                chunk_failed=0,
                assembled_until_chunk=0,
                partial_revision=1,
                partial_text="hello pipeline world",
                raw_complete_text="hello pipeline world",
                created_at=now,
                updated_at=now,
                completed_at=now,
            )
        )
        await session.commit()
    return user_id, trn_id


async def _balance(session_maker: async_sessionmaker[AsyncSession], user_id: str) -> CreditBalanceModel:
    async with session_maker() as session:
        row = (
            await session.execute(select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id))
        ).scalar_one()
        await session.refresh(row)
        return row


# --------------------------------------------------------------------------- #
# Cleanup stage
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_cleanup_stage_persists_cleaned_text(
    session_maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    _user_id, trn_id = await _seed_completed(session_maker)

    def _clean_responder(messages: Sequence[ChatMessage]) -> str:
        body = messages[-1].content or ""
        if "Text to clean:\n" in body:
            return body.rsplit("Text to clean:\n", 1)[-1].upper()
        return body.split("\n\n", 1)[-1].upper()

    fake_ai = _FakeAIClient(_clean_responder)
    monkeypatch.setattr(cleanup_worker_module, "build_ai_client", lambda **_kw: fake_ai)

    envelope = build_cleanup_message(
        transcription_id=trn_id, language_hint="en", trace_id=new_id("trc")
    )
    payload = CleanupPayload.model_validate(envelope.payload)
    async with session_maker() as session:
        service = CleanupWorkerService(repository=SqlAlchemyTranscriptionRepository(session))
        await service.handle(envelope, payload)

    async with session_maker() as session:
        row = await session.get(TranscriptionModel, trn_id)
        assert row is not None
        assert row.cleanup_status == "ok"
        assert row.cleaned_complete_text == "HELLO PIPELINE WORLD"


# --------------------------------------------------------------------------- #
# Intelligence lifecycle over HTTP + worker settle exactly-once
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_intelligence_summary_http_worker_settles_exactly_once(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    user_id, trn_id = await _seed_completed(session_maker, credits=100)
    publisher = _CapturingPublisher()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_current_user_id] = lambda: user_id
    app.dependency_overrides[get_publisher] = lambda: publisher
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                f"/v1/transcriptions/{trn_id}/summary",
                json={"style": "short", "source": "chatbot"},
                headers={"Idempotency-Key": f"full-pipe-{trn_id}"},
            )
            assert created.status_code == 202, created.text
            ai_run_id = created.json()["ai_run_id"]

            # No output yet: run is queued, not completed.
            pending = await client.get(f"/v1/transcriptions/{trn_id}/summary")
            assert pending.status_code == 200, pending.text
            assert pending.json()["status"] in {"queued", "processing"}
            assert len(publisher.intelligence_runs) == 1

            fake_ai = _FakeAIClient(lambda _msgs: '{"text": "SUMMARY-TEXT"}')
            envelope = build_intelligence_run_message(
                ai_run_id=ai_run_id,
                transcription_id=trn_id,
                user_id=user_id,
                output_type=publisher.intelligence_runs[0]["output_type"],
                mode=publisher.intelligence_runs[0]["mode"],
                trace_id=new_id("trc"),
            )
            payload = IntelligenceRunPayload.model_validate(envelope.payload)
            sectioner = TranscriptSectioner(
                token_counter=HeuristicTokenCounter(4.0), max_tokens=1000, overlap_tokens=0
            )
            async with session_maker() as session:
                worker = IntelligenceRunWorkerService(
                    intelligence_repository=SqlAlchemyIntelligenceRepository(session),
                    transcription_repository=SqlAlchemyTranscriptionRepository(session),
                    summary_generator=SummaryGenerator(ai_client=fake_ai, sectioner=sectioner),
                    billing_service=build_billing_service(session),
                )
                await worker.handle(envelope, payload)
                # Duplicate delivery: settled run must not double-charge.
                await worker.handle(envelope, payload)

            done = await client.get(f"/v1/transcriptions/{trn_id}/summary")
            assert done.status_code == 200, done.text
            assert done.json()["status"] == "completed"
            assert done.json()["text"] == "SUMMARY-TEXT"
    finally:
        app.dependency_overrides.clear()

    balance = await _balance(session_maker, user_id)
    assert balance.total_credits == 80  # 100 - billing_ai_summary_cost (20), exactly once
    assert balance.reserved_credits == 0


# --------------------------------------------------------------------------- #
# Billing notification through a real Redis cooldown
# --------------------------------------------------------------------------- #
class _FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_message(self, *, chat_id: str, text: str) -> None:
        self.sent.append({"chat_id": chat_id, "text": text})


class _FakeIdentity:
    async def resolve_delivery_target(self, user_id: str) -> str:
        return user_id.removeprefix("bale:")


@pytest.mark.asyncio
async def test_notification_cooldown_with_real_redis(redis) -> None:
    raw = redis_asyncio.Redis(host=redis.host, port=redis.port, decode_responses=True)
    try:
        cooldown = RedisNotificationCooldown(client=RedisClient(client=raw))
        key = f"e2e:{new_id('k')}"
        assert await cooldown.try_acquire(key, ttl_sec=60) is True
        assert await cooldown.try_acquire(key, ttl_sec=60) is False
        await cooldown.release(key)
        assert await cooldown.try_acquire(key, ttl_sec=60) is True

        notifier = _FakeNotifier()
        config = BillingConfig(billing_enabled=True)
        data = {"user_id": "bale:4242", "current_balance": 0, "minutes_remaining": 0.0}
        first = await process_low_balance_notification(
            data, notifier, config=config, identity=_FakeIdentity(), cooldown_port=cooldown
        )
        assert first["status"] == "success"
        second = await process_low_balance_notification(
            data, notifier, config=config, identity=_FakeIdentity(), cooldown_port=cooldown
        )
        assert second == {"status": "skipped", "reason": "cooldown"}
        assert len(notifier.sent) == 1
    finally:
        await cast(Any, raw).aclose()


# --------------------------------------------------------------------------- #
# Credit-expiry cron reconciliation
# --------------------------------------------------------------------------- #
class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@pytest.mark.asyncio
async def test_expire_credits_cron_reconciles_balance_and_ledger(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    user_id, _trn = await _seed_completed(session_maker, credits=0)
    started = SystemClock().now()
    async with session_maker() as session:
        await build_billing_service(session).add_credits(
            user_id,
            50,
            CreditSource.TOP_UP,
            expiration_days=1,
            idempotency_key=f"seed-expire-{user_id}",
        )
        await session.commit()

    before = await _balance(session_maker, user_id)
    assert before.total_credits == 50

    async with session_maker() as session:
        result = await expire_credits_job(session, clock=_FixedClock(started + timedelta(days=2)))
    assert result["status"] == "success"

    after = await _balance(session_maker, user_id)
    assert after.total_credits == 0
    async with session_maker() as session:
        # The job deletes reconciled buckets so sum(live buckets) == total_credits.
        buckets = (
            await session.execute(
                select(CreditExpirationModel).where(CreditExpirationModel.user_id == user_id)
            )
        ).scalars().all()
        assert buckets == []
        ledger_rows = (
            await session.execute(
                select(CreditLedgerModel).where(CreditLedgerModel.user_id == user_id)
            )
        ).scalars().all()
        assert len(ledger_rows) >= 2  # seed credit + compensating expiry deduction
        expiry_entries = [r for r in ledger_rows if r.source == CreditSource.EXPIRATION.value]
        assert len(expiry_entries) == 1
        assert expiry_entries[0].amount == 50
