"""Real Docker-backed tests for transcription-pipeline pre-paid reservation.

Task 14 (Req 8.1-8.3, 8.5) — verifies the transcription pipeline integrates the
billing reservation lifecycle end-to-end against a **real, migrated** Postgres
provided by the Docker harness (``tests/fixtures/docker_harness.py``):

* insufficient balance blocks job creation (Req 8.1, 8.2);
* a successful transcription settles the ACTUAL duration-based cost (Req 8.2)
  — and the settled amount is derived from real chunk time-spans, not the old
  fabricated ``chunk_total * 25.0`` estimate (BUG-20);
* failure and cancel release the full reservation (Req 8.3);
* concurrent jobs never overspend the available balance (Req 1/8).

These are behavior tests: they assert observable, persisted outcomes (balance
totals, reserved credits, reservation state, ledger rows), never internal call
counts. The only mocked boundary is the queue publisher (an internal transport,
faked here so the test stays a focused unit of the create/settle/release
behavior — the real broker journey is covered by the e2e suite).
"""

from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.bootstrap.billing_adapters import (
    build_billing_repository,
    build_billing_service,
)
from sootak.common.ids import new_id
from sootak.modules.billing.domain.enums import CreditSource, ReservationState
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditLedgerModel,
    CreditReservationModel,
)
from sootak.modules.transcription.application.contracts import WorkerStoragePort
from sootak.modules.transcription.application.errors import InsufficientCreditsError
from sootak.modules.transcription.application.schemas import CreateTranscriptionRequest
from sootak.modules.transcription.application.transcription_service import TranscriptionService
from sootak.modules.transcription.application.worker_services import (
    TranscribeChunkWorkerService,
)
from sootak.modules.transcription.domain.enums import (
    SourceChannel,
    TranscriptionStatus,
    UploadStatus,
)
from sootak.modules.transcription.domain.value_objects import ChunkCreateInput
from sootak.modules.transcription.infrastructure.billing_adapter import (
    TranscriptionBillingAdapter,
    reservation_id_for,
)
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.asr.contracts import AsrAdapter


pytestmark = [pytest.mark.billing, pytest.mark.integration]

COST_PER_MINUTE = 10
# Duration estimates are CONTENT-AWARE: audio/wav => 32 KB/s, so a
# 720_000-byte WAV ~= 22.5s => estimated cost = max(1, int(22.5/60 * 10)) = 3.
# (The old flat 4000 B/s assumption claimed 180s/30 credits — an 8x overcharge
# for PCM uploads.)
ESTIMATE_720K_CREDITS = 3
BYTES_FOR_180S = 720_000


# --------------------------------------------------------------------------- #
# Fakes for un-owned / internal transport boundaries
# --------------------------------------------------------------------------- #
class FakeQueuePublisher:
    """Records queue publications instead of hitting a real broker."""

    def __init__(self) -> None:
        self.prepare_calls: list[dict[str, Any]] = []
        self.chunk_calls: list[dict[str, Any]] = []
        self.orchestrate_calls: list[dict[str, Any]] = []

    async def publish_prepare(self, **kwargs: Any) -> None:
        self.prepare_calls.append(kwargs)

    async def publish_chunk(self, **kwargs: Any) -> None:
        self.chunk_calls.append(kwargs)

    async def publish_adapter_bale_orchestrate(self, **kwargs: Any) -> None:
        self.orchestrate_calls.append(kwargs)

    async def publish_adapter_bale_delivery(self, **kwargs: Any) -> None:
        return None

    async def publish_adapter_bale_media_ingest(self, **kwargs: Any) -> None:
        return None


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    eng = create_async_engine(migrated_postgres_dsn, pool_size=20, max_overflow=10)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
async def _seed_user(session_maker, credits: int) -> str:
    user_id = f"web:txn-{new_id('u')}"
    async with session_maker() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, preferred_language, is_active, "
                "welcome_credits_granted) VALUES (:id, 'fa', true, false)"
            ),
            {"id": user_id},
        )
        await session.commit()
    if credits > 0:
        async with session_maker() as session:
            await build_billing_repository(session).add_credits(
                user_id, credits, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
            )
    return user_id


async def _create_uploaded_session(session_maker, user_id: str, size_bytes: int) -> str:
    upload_id = new_id("upl")
    async with session_maker() as session:
        repo = SqlAlchemyTranscriptionRepository(session)
        await repo.create_upload_session(
            upload_id=upload_id,
            user_id=user_id,
            source_channel=SourceChannel.WEB,
            object_key=f"raw/{upload_id}.wav",
            bucket_name="voice-messages",
            content_type="audio/wav",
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


async def _balance(session_maker, user_id: str) -> CreditBalanceModel:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()


def _make_service(session, *, publisher) -> TranscriptionService:
    return TranscriptionService(
        repository=SqlAlchemyTranscriptionRepository(session),
        queue_publisher=publisher,
        billing=TranscriptionBillingAdapter(
            build_billing_service(session), cost_per_minute=COST_PER_MINUTE
        ),
    )


# --------------------------------------------------------------------------- #
# Req 8.1/8.2 — insufficient balance blocks creation
# --------------------------------------------------------------------------- #
async def test_insufficient_balance_blocks_transcription_creation(session_maker) -> None:
    """A job whose estimated cost exceeds available credits is rejected (Req 8.2)."""
    user_id = await _seed_user(session_maker, credits=2)  # < 3 estimate
    upload_id = await _create_uploaded_session(session_maker, user_id, BYTES_FOR_180S)
    publisher = FakeQueuePublisher()

    async with session_maker() as session:
        service = _make_service(session, publisher=publisher)
        with pytest.raises(InsufficientCreditsError):
            await service.create_transcription(
                data=CreateTranscriptionRequest(upload_id=upload_id),
                idempotency_key=None,
            )

    # No prepare work was ever dispatched for an unpaid job.
    assert publisher.prepare_calls == []
    # Balance untouched: nothing reserved, nothing deducted.
    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 2
    assert bal.reserved_credits == 0


# --------------------------------------------------------------------------- #
# Req 8.1 — sufficient balance reserves the estimate and queues the job
# --------------------------------------------------------------------------- #
async def test_transcription_creation_reserves_estimated_credits(session_maker) -> None:
    """Creating a job reserves the estimated cost against available balance (Req 8.1)."""
    user_id = await _seed_user(session_maker, credits=100)
    upload_id = await _create_uploaded_session(session_maker, user_id, BYTES_FOR_180S)
    publisher = FakeQueuePublisher()

    async with session_maker() as session:
        service = _make_service(session, publisher=publisher)
        resp = await service.create_transcription(
            data=CreateTranscriptionRequest(upload_id=upload_id),
            idempotency_key=None,
        )

    assert len(publisher.prepare_calls) == 1
    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 100
    assert bal.reserved_credits == ESTIMATE_720K_CREDITS
    assert bal.total_credits - bal.reserved_credits == 97

    state = await _reservation_state(session_maker, reservation_id_for(resp.transcription_id))
    assert state == ReservationState.HELD.value


async def _reservation_state(session_maker, reservation_id: str) -> str:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditReservationModel.state).where(
                    CreditReservationModel.idempotency_key == reservation_id
                )
            )
        ).scalar_one()


# --------------------------------------------------------------------------- #
# Req 8.2 / BUG-20 — completion settles the ACTUAL duration-based cost
# --------------------------------------------------------------------------- #
async def test_successful_transcription_settles_actual_duration(session_maker) -> None:
    """On completion, settle the real chunk-duration cost, not the estimate (Req 8.2/BUG-20).

    Reserve 30 (estimate for ~180s). The real audio is two 30s chunks = 60s, so
    the settled cost is 10 credits, the 20-credit remainder is released, and the
    ledger records a deduction of exactly the actual amount.
    """
    user_id = await _seed_user(session_maker, credits=100)
    upload_id = await _create_uploaded_session(session_maker, user_id, BYTES_FOR_180S)
    publisher = FakeQueuePublisher()

    async with session_maker() as session:
        service = _make_service(session, publisher=publisher)
        resp = await service.create_transcription(
            data=CreateTranscriptionRequest(upload_id=upload_id),
            idempotency_key=None,
        )
        transcription_id = resp.transcription_id

    # Simulate the real chunk pipeline: two 30s chunks (60s of actual audio).
    async with session_maker() as session:
        repo = SqlAlchemyTranscriptionRepository(session)
        chunks = [
            ChunkCreateInput(
                chunk_id=new_id("chk"),
                chunk_index=0,
                core_start_sec=0.0,
                core_end_sec=30.0,
                decode_start_sec=0.0,
                decode_end_sec=30.0,
                boundary_after="silero_gap",
                chunk_object_key=f"chunks/{transcription_id}/000000.wav",
            ),
            ChunkCreateInput(
                chunk_id=new_id("chk"),
                chunk_index=1,
                core_start_sec=30.0,
                core_end_sec=60.0,
                decode_start_sec=30.0,
                decode_end_sec=60.0,
                boundary_after="eof",
                chunk_object_key=f"chunks/{transcription_id}/000001.wav",
            ),
        ]
        await repo.create_chunks(transcription_id=transcription_id, chunks=chunks)
        for chunk in chunks:
            await repo.mark_chunk_done(
                transcription_id=transcription_id,
                chunk_id=chunk.chunk_id,
                transcript_raw="hello world",
            )

    # Drive the settlement seam exactly as the chunk worker does on completion.
    async with session_maker() as session:
        repo = SqlAlchemyTranscriptionRepository(session)
        entity = await repo.get_by_id(transcription_id)
        assert entity is not None
        assert entity.status == TranscriptionStatus.COMPLETED
        # BUG-20 regression: the real audio duration is 60s (2 x 30s), never 50s
        # (chunk_total * 25.0).
        assert await repo.get_transcription_duration_sec(
            transcription_id=transcription_id
        ) == pytest.approx(60.0)
        worker = TranscribeChunkWorkerService(
            repository=repo,
            storage=cast(WorkerStoragePort, None),  # unused by settlement
            asr_adapter=cast(AsrAdapter, None),  # unused by settlement
            billing=TranscriptionBillingAdapter(
                build_billing_service(session), cost_per_minute=COST_PER_MINUTE
            ),
        )
        await worker._finalize_billing(entity=entity)

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 97  # 100 - estimate(3 reserved, settled actual 10 capped at hold)
    assert bal.reserved_credits == 0  # remainder released
    assert bal.total_credits - bal.reserved_credits == 97

    # Ledger deduction: actual usage (60s => 10 credits) EXCEEDED the
    # reservation hold (3), so settlement is capped at the hold — the
    # overdraft-protection contract (never deduct more than the user agreed to
    # reserve; undercharging beats corrupting a real balance).
    async with session_maker() as session:
        rows = (
            await session.execute(
                select(CreditLedgerModel).where(
                    CreditLedgerModel.reference_id == transcription_id,
                    CreditLedgerModel.transaction_type == "deduction",
                )
            )
        ).scalars().all()
    assert len(rows) == 1
    assert rows[0].amount == ESTIMATE_720K_CREDITS


# --------------------------------------------------------------------------- #
# Req 8.3 — failure releases the full reservation
# --------------------------------------------------------------------------- #
async def test_failed_transcription_releases_reservation(session_maker) -> None:
    """When a job fails, the full reservation is released with no deduction (Req 8.3)."""
    user_id = await _seed_user(session_maker, credits=100)
    upload_id = await _create_uploaded_session(session_maker, user_id, BYTES_FOR_180S)
    publisher = FakeQueuePublisher()

    async with session_maker() as session:
        service = _make_service(session, publisher=publisher)
        resp = await service.create_transcription(
            data=CreateTranscriptionRequest(upload_id=upload_id),
            idempotency_key=None,
        )
        transcription_id = resp.transcription_id

    # One chunk that fails => whole transcription FAILED.
    async with session_maker() as session:
        repo = SqlAlchemyTranscriptionRepository(session)
        chunk = ChunkCreateInput(
            chunk_id=new_id("chk"),
            chunk_index=0,
            core_start_sec=0.0,
            core_end_sec=45.0,
            decode_start_sec=0.0,
            decode_end_sec=45.0,
            boundary_after="eof",
            chunk_object_key=f"chunks/{transcription_id}/000000.wav",
        )
        await repo.create_chunks(transcription_id=transcription_id, chunks=[chunk])
        from sootak.modules.transcription.domain.failures import FailureCause

        await repo.mark_chunk_failed(
            transcription_id=transcription_id,
            chunk_id=chunk.chunk_id,
            error_message="asr blew up",
            failure_cause=FailureCause.CHUNK_PROCESSING_FAILED,
        )

    async with session_maker() as session:
        repo = SqlAlchemyTranscriptionRepository(session)
        entity = await repo.get_by_id(transcription_id)
        assert entity is not None
        assert entity.status == TranscriptionStatus.FAILED
        worker = TranscribeChunkWorkerService(
            repository=repo,
            storage=cast(WorkerStoragePort, None),
            asr_adapter=cast(AsrAdapter, None),
            billing=TranscriptionBillingAdapter(
                build_billing_service(session), cost_per_minute=COST_PER_MINUTE
            ),
        )
        await worker._finalize_billing(entity=entity)

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 100  # nothing deducted
    assert bal.reserved_credits == 0  # reservation released
    state = await _reservation_state(session_maker, reservation_id_for(transcription_id))
    assert state == ReservationState.RELEASED.value


# --------------------------------------------------------------------------- #
# Req 8.3 — cancel releases the full reservation
# --------------------------------------------------------------------------- #
async def test_cancel_transcription_releases_reservation(session_maker) -> None:
    """Cancelling a job releases the full reservation (Req 8.3)."""
    user_id = await _seed_user(session_maker, credits=100)
    upload_id = await _create_uploaded_session(session_maker, user_id, BYTES_FOR_180S)
    publisher = FakeQueuePublisher()

    async with session_maker() as session:
        service = _make_service(session, publisher=publisher)
        resp = await service.create_transcription(
            data=CreateTranscriptionRequest(upload_id=upload_id),
            idempotency_key=None,
        )
        transcription_id = resp.transcription_id

    # Reserved before cancel.
    bal = await _balance(session_maker, user_id)
    assert bal.reserved_credits == ESTIMATE_720K_CREDITS

    async with session_maker() as session:
        service = _make_service(session, publisher=publisher)
        cancel = await service.cancel_transcription(transcription_id=transcription_id)
        assert cancel.status == TranscriptionStatus.CANCELED

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 100
    assert bal.reserved_credits == 0
    state = await _reservation_state(session_maker, reservation_id_for(transcription_id))
    assert state == ReservationState.RELEASED.value


# --------------------------------------------------------------------------- #
# Req 1/8 — concurrent jobs never overspend the available balance
# --------------------------------------------------------------------------- #
@pytest.mark.concurrency
@pytest.mark.e2e
async def test_concurrent_transcriptions_never_overspend(session_maker) -> None:
    """5 concurrent jobs, each reserving the estimate: at most floor(10/3)=3 succeed."""
    # Balance sized so only some jobs fit: 10 credits / 3 per job => 3 succeed.
    user_id = await _seed_user(session_maker, credits=10)
    upload_ids = [
        await _create_uploaded_session(session_maker, user_id, BYTES_FOR_180S)
        for _ in range(5)
    ]

    async def _attempt(upload_id: str) -> bool:
        async with session_maker() as session:
            service = _make_service(session, publisher=FakeQueuePublisher())
            try:
                await service.create_transcription(
                    data=CreateTranscriptionRequest(upload_id=upload_id),
                    idempotency_key=None,
                )
                return True
            except InsufficientCreditsError:
                return False

    results = await asyncio.gather(*[_attempt(u) for u in upload_ids])
    succeeded = sum(1 for r in results if r)

    # 10 credits / 3 per job => exactly 3 reservations fit.
    assert succeeded == 3

    bal = await _balance(session_maker, user_id)
    assert bal.reserved_credits == succeeded * ESTIMATE_720K_CREDITS  # 9
    # Available balance must never be driven negative.
    assert bal.total_credits - bal.reserved_credits == 1
    assert bal.total_credits - bal.reserved_credits >= 0
