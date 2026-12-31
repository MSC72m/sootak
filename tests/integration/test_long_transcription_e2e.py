"""Long-transcription e2e over the real worker pipeline (Docker Postgres).

Generates a ~6-minute speech file by looping the Harvard fixture, runs the
REAL prepare + chunk worker services and the REAL repo/chunking (ffmpeg +
Silero VAD) against a migrated Postgres, with only the ASR provider and
storage/queue transports faked. Chunks are processed out of order (reverse)
with one transient ASR failure + redelivery; asserts merge ordering,
partial-revision progress, terminal completion, and exactly-once settle.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
import re
import shutil
import wave

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.modules.audio_chunking.service import AudioChunkingService
from sootak.modules.transcription.application.errors import RetryableWorkerError
from sootak.modules.transcription.application.worker_services import (
    PrepareTranscriptionWorkerService,
    TranscribeChunkWorkerService,
)
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus
from sootak.modules.transcription.infrastructure.models import TranscriptionModel, UserModel
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.asr.contracts import AsrTranscriptionResult
from sootak.platform.queue.contracts import (
    ChunkPayload,
    MessageEnvelope,
    MessageType,
    PreparePayload,
)


pytestmark = pytest.mark.integration

HARVARD = Path(__file__).resolve().parents[1] / "fixtures" / "harvard.wav"
USER_ID = "web:long-smoke"
TRN_ID = "trn_long_1"
RAW_KEY = f"raw/{TRN_ID}.wav"


def _make_long_wav(tmp_path: Path) -> Path:
    with wave.open(str(HARVARD), "rb") as src:
        params = src.getparams()
        frames = src.readframes(params.nframes)
    out = tmp_path / "long.wav"
    with wave.open(str(out), "wb") as dst:
        dst.setparams(params)
        for _ in range(20):  # ~18s x 20 ≈ 6 minutes of real speech
            dst.writeframes(frames)
    return out


class _FakeStorage:
    def __init__(self, tmp_path: Path, raw_path: Path) -> None:
        self._dir = tmp_path
        self._raw = raw_path
        self.objects: dict[str, Path] = {}

    async def download_to_tempfile(self, *, key: str) -> str:
        if key == RAW_KEY:
            return str(self._raw)
        return str(self.objects[key])

    async def upload_files(self, *, items, max_concurrency: int) -> list[str]:
        del max_concurrency
        keys = []
        for key, path, _meta in items:
            dest = self._dir / key.replace("/", "_")
            shutil.copyfile(path, dest)
            self.objects[key] = dest
            keys.append(key)
        return keys


class _FakeAsr:
    def __init__(self) -> None:
        self.fail_once_for: set[int] = set()
        self.always_fail_for: set[int] = set()
        self.calls: list[str] = []

    async def transcribe_file(
        self, *, file_path: str, language_hint: str | None, dictionary_terms: tuple[str, ...] = ()
    ) -> AsrTranscriptionResult:
        del language_hint, dictionary_terms
        self.calls.append(file_path)
        match = re.search(r"(\d{6})\.wav$", file_path)
        idx = int(match.group(1)) if match else -1
        if idx in self.always_fail_for:
            raise TimeoutError("transient ASR timeout (smoke)")
        if idx in self.fail_once_for:
            self.fail_once_for.discard(idx)
            raise TimeoutError("transient ASR timeout (smoke)")
        return AsrTranscriptionResult(
            text=f"chunk{idx}text",
            provider="fake",
            model="fake",
            latency_ms=1.0,
        )


class _FakePublisher:
    def __init__(self) -> None:
        self.chunks: list[dict[str, object]] = []
        self.cleanups: list[dict[str, object]] = []
        self.orchestrations: list[dict[str, object]] = []

    async def publish_chunk(self, **kwargs: object) -> None:
        self.chunks.append(kwargs)

    async def publish_cleanup(self, **kwargs: object) -> None:
        self.cleanups.append(kwargs)

    async def publish_adapter_bale_orchestrate(self, **kwargs: object) -> None:
        self.orchestrations.append(kwargs)

    async def publish_adapter_telegram_orchestrate(self, **kwargs: object) -> None:
        self.orchestrations.append(kwargs)

    async def publish_prepare(self, **kwargs: object) -> None:
        del kwargs


class _FakeBilling:
    def __init__(self) -> None:
        self.settled: list[dict[str, object]] = []
        self.released: list[str] = []

    async def settle(self, **kwargs: object) -> None:
        self.settled.append(kwargs)

    async def release(self, *, transcription_id: str) -> None:
        self.released.append(transcription_id)


def _envelope(message_type: MessageType, payload: object, key: str) -> MessageEnvelope:
    return MessageEnvelope(
        message_id=f"msg_{key}",
        type=message_type,
        occurred_at=datetime.now(tz=UTC),
        trace_id=f"trc_{key}",
        idempotency_key=key,
        payload=payload.model_dump(mode="json"),  # type: ignore[attr-defined]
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


@pytest.mark.asyncio
async def test_long_audio_prepare_chunks_merge_in_order(
    session_maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    long_wav = _make_long_wav(tmp_path)
    storage = _FakeStorage(tmp_path, long_wav)
    publisher = _FakePublisher()
    billing = _FakeBilling()
    asr = _FakeAsr()

    async with session_maker() as session:
        session.add(UserModel(id=USER_ID, preferred_language="fa"))
        await session.flush()
        session.add(
            TranscriptionModel(
                id=TRN_ID,
                user_id=USER_ID,
                source_channel=SourceChannel.WEB,
                status=TranscriptionStatus.QUEUED,
                audio_object_key=RAW_KEY,
                progress_percentage=0,
                chunk_total=0,
                chunk_done=0,
                chunk_failed=0,
                assembled_until_chunk=-1,
                partial_revision=0,
            )
        )
        await session.commit()

    async with session_maker() as session:
        repo = SqlAlchemyTranscriptionRepository(session)
        prepare = PrepareTranscriptionWorkerService(
            repository=repo,
            storage=storage,  # type: ignore[arg-type]
            chunking=AudioChunkingService(),
            publisher=publisher,  # type: ignore[arg-type]
            billing=billing,  # type: ignore[arg-type]
        )
        payload = PreparePayload(
            transcription_id=TRN_ID,
            user_id=USER_ID,
            source_channel=SourceChannel.WEB,
            audio_object_key=RAW_KEY,
            language_hint="fa",
            chunk_config={
                "min_sec": 12.0,
                "target_sec": 30.0,
                "max_sec": 60.0,
                "search_radius_sec": 6.0,
            },
        )
        await prepare.handle(
            _envelope(MessageType.TRANSCRIPTION_PREPARE_V1, payload, f"prepare:{TRN_ID}"),
            payload,
        )

        entity = await repo.get_by_id(TRN_ID)
        assert entity is not None
        assert entity.chunk_total >= 8, (
            f"expected many chunks for 6min audio, got {entity.chunk_total}"
        )
        assert len(publisher.chunks) == entity.chunk_total

        chunk_worker = TranscribeChunkWorkerService(
            repository=repo,
            storage=storage,  # type: ignore[arg-type]
            asr_adapter=asr,  # type: ignore[arg-type]
            publisher=publisher,  # type: ignore[arg-type]
            billing=billing,  # type: ignore[arg-type]
        )

        # Transient failure on chunk 3: retryable, not terminal.
        asr.always_fail_for = {3}
        payloads = [ChunkPayload(**c) for c in publisher.chunks]  # type: ignore[arg-type]
        by_index = {c.chunk_index: c for c in payloads}
        fail_env = _envelope(MessageType.TRANSCRIPTION_CHUNK_V2, by_index[3], "chunk:3:first")
        with pytest.raises(RetryableWorkerError):
            await chunk_worker.handle(fail_env, by_index[3])
        entity = await repo.get_by_id(TRN_ID)
        assert entity is not None
        assert entity.status != TranscriptionStatus.FAILED
        asr.always_fail_for.clear()

        # Process every chunk in reverse order (out-of-order completion),
        # redelivering chunk 3 with a fresh envelope.
        for chunk_payload in sorted(payloads, key=lambda c: c.chunk_index, reverse=True):
            env = _envelope(
                MessageType.TRANSCRIPTION_CHUNK_V2,
                chunk_payload,
                f"chunk:{chunk_payload.chunk_index}",
            )
            await chunk_worker.handle(env, chunk_payload)

        entity = await repo.get_by_id(TRN_ID)
        assert entity is not None
        assert entity.status == TranscriptionStatus.COMPLETED, entity.status
        assert entity.chunk_done == entity.chunk_total
        assert entity.chunk_failed == 0

        text = entity.raw_complete_text or ""
        positions = [text.index(f"chunk{i}text") for i in range(entity.chunk_total)]
        assert positions == sorted(positions), "merged text must be in chunk order"
        assert entity.partial_revision > 0

        # Exactly-once settle (one terminal finalize despite redelivery).
        assert len(billing.settled) == 1

        # Duplicate delivery of the final chunk is a no-op (idempotent claim).
        last = by_index[entity.chunk_total - 1]
        await chunk_worker.handle(
            _envelope(MessageType.TRANSCRIPTION_CHUNK_V2, last, f"chunk:{last.chunk_index}"), last
        )
        assert len(billing.settled) == 1
