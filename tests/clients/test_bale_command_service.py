import io
from datetime import UTC, datetime

import pytest

from sootak.modules.clients.base.contracts import RequestStage, RequestStatusView
from sootak.modules.clients.bale.backend_api import InitiateUploadResult, StartTranscriptionResult
from sootak.modules.clients.bale.worker_services import BaleCommandService


class _FakeBot:
    async def download(self, file_id: str, destination: io.BytesIO) -> None:
        del file_id
        destination.write(b"voice-bytes")


class _FakeDelivery:
    def __init__(self) -> None:
        self.bot = _FakeBot()

    async def send_message(self, **kwargs: object) -> str:
        del kwargs
        return "1"

    async def edit_message(self, **kwargs: object) -> None:
        del kwargs


class _FakeStateStore:
    def __init__(self) -> None:
        self.active: dict[str, str] = {}

    async def get_active_transcription_id(self, *, platform: str, chat_id: str) -> str | None:
        del platform
        return self.active.get(chat_id)

    async def set_active_transcription_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> None:
        del platform
        self.active[chat_id] = transcription_id

    async def set_transcription_chat_id(self, **kwargs: object) -> None:
        del kwargs


class _FakeBackendApi:
    async def initiate_upload(self, *, filename: str, size_bytes: int, user_id: str) -> InitiateUploadResult:
        del filename, user_id
        assert size_bytes > 0
        return InitiateUploadResult(upload_id="upl_1", total_parts=1)

    async def sign_upload_parts(self, *, upload_id: str, total_parts: int) -> list[dict[str, object]]:
        del upload_id, total_parts
        return [{"part_number": 1, "url": "http://127.0.0.1:9999/upload"}]

    async def report_upload_progress(self, *, upload_id: str, uploaded_parts: int) -> None:
        del upload_id, uploaded_parts

    async def complete_upload(self, *, upload_id: str, completed_parts: list[dict[str, object]]) -> None:
        del upload_id
        assert completed_parts

    async def create_transcription(self, *, upload_id: str) -> StartTranscriptionResult:
        del upload_id
        return StartTranscriptionResult(transcription_id="trn_1")

    async def get_transcription_status(self, *, transcription_id: str) -> RequestStatusView:
        del transcription_id
        return RequestStatusView(
            transcription_id="trn_1",
            stage=RequestStage.QUEUED,
            progress_percentage=10,
            chunk_total=0,
            chunk_done=0,
            chunk_failed=0,
            partial_preview=None,
            updated_at_iso=datetime.now(tz=UTC).isoformat(),
        )

    async def cancel_transcription(self, *, transcription_id: str) -> None:
        del transcription_id


class _FakePublisher:
    async def publish_adapter_bale_orchestrate(self, **kwargs: object) -> None:
        del kwargs


class _FakeAdapter:
    def __init__(self) -> None:
        self.delivery = _FakeDelivery()
        self.state_store = _FakeStateStore()
        self.backend_api = _FakeBackendApi()

    async def upsert_status_card(self, **kwargs: object) -> str:
        del kwargs
        return "m1"


@pytest.mark.asyncio
async def test_ingest_voice_creates_transcription_and_sets_active_state(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _FakeAdapter()
    monkeypatch.setattr(
        "sootak.modules.clients.bale.worker_services.get_publisher",
        lambda: _FakePublisher(),
    )
    service = BaleCommandService(adapter=adapter)

    async def _fake_upload_part(*, url: str, content: bytes) -> str:
        del url
        assert content == b"voice-bytes"
        return '"etag-1"'

    monkeypatch.setattr(service, "_upload_part", _fake_upload_part)

    transcription_id = await service.ingest_voice(
        chat_id="chat_1",
        file_id="file_1",
        filename="voice.ogg",
        file_size_bytes=100,
    )

    assert transcription_id == "trn_1"
    assert adapter.state_store.active["chat_1"] == "trn_1"
