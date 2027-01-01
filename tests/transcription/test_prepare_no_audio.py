from __future__ import annotations

from datetime import UTC, datetime

import pytest

from sootak.modules.transcription.application.worker_services import (
    PrepareTranscriptionWorkerService,
)
from sootak.modules.transcription.domain.enums import SourceChannel
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.platform.queue.contracts import MessageEnvelope, MessageType, PreparePayload


class _Repository:
    def __init__(self) -> None:
        self.no_audio: tuple[FailureCause, str] | None = None
        self.created_chunks = False
        self.completed = False

    async def claim_internal_message(self, **_: object) -> bool:
        return True

    async def complete_internal_message(self, **_: object) -> None:
        self.completed = True

    async def find_internal_message_result(self, **_: object) -> str | None:
        return None

    async def reclaim_stale_internal_message(self, **_: object) -> bool:
        return False

    async def release_internal_message(self, **_: object) -> None:
        return None

    async def is_canceled(self, **_: object) -> bool:
        return False

    async def create_chunks(self, **_: object) -> None:
        self.created_chunks = True

    async def mark_no_audio(
        self,
        *,
        failure_cause: FailureCause,
        failure_message: str,
        **_: object,
    ) -> None:
        self.no_audio = (failure_cause, failure_message)


class _Storage:
    async def download_to_tempfile(self, **_: object) -> str:
        return "/tmp/raw.wav"

    async def upload_files(self, **_: object) -> list[str]:
        return []


class _Chunking:
    async def plan_and_export(self, **_: object) -> tuple[list[object], list[str], str, str, dict[str, float]]:
        return [], [], "/tmp/manifest.json", "/tmp/analysis.log", {}


class _Publisher:
    async def publish_chunk(self, **_: object) -> None:
        raise AssertionError("an empty plan must not publish chunks")

    async def publish_adapter_bale_orchestrate(self, **_: object) -> None:
        raise AssertionError("an empty plan must not publish Bale updates")


class _Billing:
    def __init__(self) -> None:
        self.released: list[str] = []

    async def release(self, *, transcription_id: str) -> None:
        self.released.append(transcription_id)


@pytest.mark.asyncio
async def test_empty_plan_is_terminal_no_audio_and_releases_reservation() -> None:
    repository = _Repository()
    billing = _Billing()
    service = PrepareTranscriptionWorkerService(
        repository=repository,  # type: ignore[arg-type]
        storage=_Storage(),  # type: ignore[arg-type]
        chunking=_Chunking(),  # type: ignore[arg-type]
        publisher=_Publisher(),  # type: ignore[arg-type]
        billing=billing,  # type: ignore[arg-type]
    )
    payload = PreparePayload(
        transcription_id="trn_empty",
        user_id="web:user",
        source_channel=SourceChannel.WEB,
        audio_object_key="raw/empty.wav",
        chunk_config={
            "min_sec": 10.0,
            "target_sec": 15.0,
            "max_sec": 40.0,
            "search_radius_sec": 7.0,
        },
    )
    envelope = MessageEnvelope(
        message_id="msg_empty",
        type=MessageType.TRANSCRIPTION_PREPARE_V1,
        occurred_at=datetime.now(tz=UTC),
        trace_id="trc_empty",
        idempotency_key="transcription.prepare:trn_empty",
        payload=payload.model_dump(mode="json"),
    )

    await service.handle(envelope, payload)

    assert repository.created_chunks is True
    assert repository.no_audio == (FailureCause.NO_AUDIO, "No usable speech detected in audio")
    assert billing.released == ["trn_empty"]
    assert repository.completed is True
