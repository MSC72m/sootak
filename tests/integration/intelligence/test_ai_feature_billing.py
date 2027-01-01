"""Real Docker-backed behavior tests for AI-feature entitlement + reservation billing.

Task 15 (Req 8.4) — verifies that the intelligence AI features
(summary / translation / tasks / chapters) are:

* gated by plan entitlement (a plan without AI features is rejected with a clear
  reason), and
* run through the pre-paid ``reserve -> settle -> release`` lifecycle in the
  worker flow, with the per-feature cost read from config.

These are true behavior tests against a **real, migrated** Postgres provided by
the Docker harness (``tests/fixtures/docker_harness.py`` — ``alembic upgrade
heads``). They assert observable outcomes (persisted balance totals,
reservation state, run status/billing), never internal call counts.

The ONLY mocked boundary is the LLM (a system we do not own): the feature
generators are replaced with fakes. BillingService / EntitlementService and the
repositories run for real against Postgres.

Also covers the audit finding that the mini-app *chapters* feature previously
bypassed billing (``credits_estimated=0``, no entitlement check): chapters now
follows the same entitlement + reservation path as the other AI features.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.bootstrap.billing_adapters import (
    build_billing_service,
    build_entitlement_service,
)
from sootak.common.config import get_settings
from sootak.common.errors import ForbiddenError
from sootak.common.ids import new_id
from sootak.modules.billing.domain.enums import ReservationState
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditReservationModel,
    PlanModel,
    SubscriptionModel,
)
from sootak.modules.intelligence.application.generators import ChaptersGenerator, SummaryGenerator
from sootak.modules.intelligence.application.schemas import (
    ChapterItem,
    ChaptersModelOutput,
    SummaryModelOutput,
)
from sootak.modules.intelligence.application.services import (
    ChaptersService,
    SummaryService,
    TasksService,
    TranslationService,
)
from sootak.modules.intelligence.application.worker_services import IntelligenceRunWorkerService
from sootak.modules.intelligence.domain.enums import (
    IntelligenceOutputType,
    IntelligenceRunSource,
    IntelligenceRunStatus,
    SummaryMode,
)
from sootak.modules.intelligence.infrastructure.models import IntelligenceRunModel
from sootak.modules.intelligence.infrastructure.repositories import SqlAlchemyIntelligenceRepository
from sootak.modules.transcription.infrastructure.models import TranscriptionModel, UserModel
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.ai_client import AiAPIError
from sootak.platform.queue.contracts import IntelligenceRunPayload, build_intelligence_run_message


pytestmark = [pytest.mark.billing, pytest.mark.integration]


# --------------------------------------------------------------------------- #
# Engine / session bound to the migrated, Docker-backed Postgres
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    eng = create_async_engine(migrated_postgres_dsn, pool_size=10, max_overflow=10)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


# --------------------------------------------------------------------------- #
# Fakes for the LLM boundary (the only system we do not own)
# --------------------------------------------------------------------------- #
class _FakeChaptersGenerator:
    async def generate(self, *, transcript: str) -> ChaptersModelOutput:
        return ChaptersModelOutput(
            chapters=[
                ChapterItem(title="Intro", content="Opening remarks.", timestamp_sec=0),
                ChapterItem(title="Roadmap", content="Discussion of the roadmap."),
            ]
        )


class _FakeSummaryGenerator:
    async def generate(self, *, transcript: str, mode: SummaryMode) -> SummaryModelOutput:
        return SummaryModelOutput(text="A short summary.")


class _FailingGenerator:
    async def generate(self, **_: object) -> object:
        raise AiAPIError("provider exploded")


class _FakePublisher:
    async def publish_intelligence_run(self, **_: object) -> None:
        return None


# --------------------------------------------------------------------------- #
# Seeding helpers
# --------------------------------------------------------------------------- #
async def _seed(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    ai_features: bool,
    credits: int,
) -> tuple[str, str]:
    """Persist a user + plan + subscription + balance + completed transcription.

    Returns ``(user_id, transcription_id)``.
    """
    user_id = f"bale:ai-{new_id('u')}"
    plan_id = f"plan-{new_id('p')}"
    trn_id = f"trn-{new_id('t')}"
    now = datetime.now(UTC)
    async with session_maker() as session:
        session.add(UserModel(id=user_id, preferred_language="fa", is_active=True))
        await session.flush()
        session.add(
            PlanModel(
                id=plan_id,
                name="TestPlan",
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
        session.add(
            CreditBalanceModel(user_id=user_id, total_credits=credits, reserved_credits=0)
        )
        session.add(
            TranscriptionModel(
                id=trn_id,
                user_id=user_id,
                source_channel="bale",
                status="completed",
                audio_object_key="raw/test.wav",
                progress_percentage=100,
                chunk_total=1,
                chunk_done=1,
                chunk_failed=0,
                assembled_until_chunk=0,
                partial_revision=1,
                partial_text="hello world",
                raw_complete_text="Discuss roadmap. Alice sends the proposal by Friday.",
                created_at=now,
                updated_at=now,
                completed_at=now,
            )
        )
        await session.commit()
    return user_id, trn_id


async def _balance(session_maker, user_id: str) -> CreditBalanceModel:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()


async def _run(session_maker, run_id: str) -> IntelligenceRunModel:
    async with session_maker() as session:
        return await session.get(IntelligenceRunModel, run_id)


async def _reservation_state(session_maker, reservation_id: str) -> str:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditReservationModel.state).where(
                    CreditReservationModel.idempotency_key == reservation_id
                )
            )
        ).scalar_one()


def _service(kind: str, session: AsyncSession):

    common = {
        "intelligence_repository": SqlAlchemyIntelligenceRepository(session),
        "transcription_repository": SqlAlchemyTranscriptionRepository(session),
        "queue_publisher": _FakePublisher(),
        "entitlement_service": build_entitlement_service(session),
    }
    return {
        "summary": SummaryService,
        "tasks": TasksService,
        "translation": TranslationService,
        "chapters": ChaptersService,
    }[kind](**common)


async def _create_run(session_maker, kind: str, user_id: str, trn_id: str):
    async with session_maker() as session:
        svc = _service(kind, session)
        if kind == "summary":
            return await svc.create_summary(
                user_id=user_id, transcription_id=trn_id, style=SummaryMode.SHORT,
                source=IntelligenceRunSource.API, idempotency_key=None,
            )
        if kind == "tasks":
            return await svc.create_tasks(
                user_id=user_id, transcription_id=trn_id,
                source=IntelligenceRunSource.API, idempotency_key=None,
            )
        if kind == "translation":
            return await svc.create_translation(
                user_id=user_id, transcription_id=trn_id, target_language="en",
                source=IntelligenceRunSource.API, idempotency_key=None,
            )
        return await svc.create_chapters(
            user_id=user_id, transcription_id=trn_id,
            source=IntelligenceRunSource.MINIAPP, idempotency_key=None,
        )


def _worker(session: AsyncSession, *, generator_kind: str, failing: bool = False):
    summary = tasks = translation = chapters = None
    gen = _FailingGenerator() if failing else None
    if generator_kind == "summary":
        summary = gen or _FakeSummaryGenerator()
    elif generator_kind == "chapters":
        chapters = gen or _FakeChaptersGenerator()
    return IntelligenceRunWorkerService(
        intelligence_repository=SqlAlchemyIntelligenceRepository(session),
        transcription_repository=SqlAlchemyTranscriptionRepository(session),
        summary_generator=cast(SummaryGenerator, summary),
        tasks_generator=tasks,
        translation_generator=translation,
        chapters_generator=cast(ChaptersGenerator, chapters),
        billing_service=build_billing_service(session),
    )


async def _run_worker(session_maker, run, user_id, trn_id, output_type, mode, *, generator_kind, failing=False):
    payload = IntelligenceRunPayload(
        ai_run_id=run.ai_run_id,
        transcription_id=trn_id,
        user_id=user_id,
        output_type=output_type,
        mode=mode,
    )
    envelope = build_intelligence_run_message(
        ai_run_id=run.ai_run_id,
        transcription_id=trn_id,
        user_id=user_id,
        output_type=output_type,
        mode=mode,
        trace_id=new_id("trc"),
    )
    async with session_maker() as session:
        worker = _worker(session, generator_kind=generator_kind, failing=failing)
        await worker.handle(envelope, payload)


# --------------------------------------------------------------------------- #
# 1) Non-entitled plan is rejected with a clear reason (all AI features)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kind", ["summary", "translation", "tasks", "chapters"])
async def test_ai_feature_rejected_for_non_entitled_plan(session_maker, kind: str) -> None:
    user_id, trn_id = await _seed(session_maker, ai_features=False, credits=500)

    with pytest.raises(ForbiddenError) as exc_info:
        await _create_run(session_maker, kind, user_id, trn_id)

    # Clear, user-facing reason (Persian plan-upgrade message).
    assert str(exc_info.value).strip()
    assert "پلن" in str(exc_info.value)


# --------------------------------------------------------------------------- #
# 2) Per-feature cost read from config (chapters closes the bypass finding)
# --------------------------------------------------------------------------- #
async def test_chapters_cost_is_read_from_config_not_zero(session_maker) -> None:
    user_id, trn_id = await _seed(session_maker, ai_features=True, credits=500)

    created = await _create_run(session_maker, "chapters", user_id, trn_id)

    expected = get_settings().billing_ai_chapters_cost
    assert expected > 0
    run = await _run(session_maker, created.ai_run_id)
    # Previously chapters was created with credits_estimated=0 (billing bypass).
    assert run.credits_estimated == expected


# --------------------------------------------------------------------------- #
# 3) Entitled user with sufficient credits settles exactly the feature cost
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("kind", "output_type", "mode", "cost_attr"),
    [
        ("chapters", IntelligenceOutputType.CHAPTERS, "default", "billing_ai_chapters_cost"),
        ("summary", IntelligenceOutputType.SUMMARY, "short", "billing_ai_summary_cost"),
    ],
)
async def test_ai_feature_settles_configured_cost(
    session_maker, kind, output_type, mode, cost_attr
) -> None:
    starting = 500
    user_id, trn_id = await _seed(session_maker, ai_features=True, credits=starting)
    cost = getattr(get_settings(), cost_attr)

    created = await _create_run(session_maker, kind, user_id, trn_id)
    await _run_worker(
        session_maker, created, user_id, trn_id, output_type, mode, generator_kind=kind
    )

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == starting - cost  # actual feature cost deducted
    assert bal.reserved_credits == 0  # hold fully released

    run = await _run(session_maker, created.ai_run_id)
    assert run.status == IntelligenceRunStatus.COMPLETED.value
    assert run.billed_at is not None
    assert run.credits_charged == cost

    reservation_id = f"ai_feature:{output_type.value}:{created.ai_run_id}"
    assert await _reservation_state(session_maker, reservation_id) == ReservationState.SETTLED.value


# --------------------------------------------------------------------------- #
# 4) A feature (provider) failure releases the reservation — no charge
# --------------------------------------------------------------------------- #
async def test_ai_feature_failure_releases_reservation(session_maker) -> None:
    starting = 500
    user_id, trn_id = await _seed(session_maker, ai_features=True, credits=starting)

    created = await _create_run(session_maker, "chapters", user_id, trn_id)
    await _run_worker(
        session_maker, created, user_id, trn_id,
        IntelligenceOutputType.CHAPTERS, "default",
        generator_kind="chapters", failing=True,
    )

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == starting  # nothing deducted
    assert bal.reserved_credits == 0  # hold released

    run = await _run(session_maker, created.ai_run_id)
    assert run.status == IntelligenceRunStatus.FAILED.value
    assert run.error_code == "provider_error"
    assert run.billed_at is None

    reservation_id = f"ai_feature:chapters:{created.ai_run_id}"
    assert await _reservation_state(session_maker, reservation_id) == ReservationState.RELEASED.value
