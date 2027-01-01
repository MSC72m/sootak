from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.types import Update
from aiohttp import web
import httpx
import pytest

from sootak.common.config import get_settings
from sootak.modules.clients.bale.backend_api import BaleBackendApiClient
from sootak.modules.clients.bale.delivery import BaleDelivery
from sootak.modules.clients.bale.ingress import _dispatcher
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.bale.worker_services import (
    BaleCommandService,
    BaleMediaIngestWorkerService,
)
from sootak.modules.clients.base.state_store import BaseAdapterStateStore


if TYPE_CHECKING:
    from collections.abc import AsyncIterator


TOKEN = "2077700068:test-token"


class InMemoryAdapterStateStore(BaseAdapterStateStore):
    def __init__(self) -> None:
        super().__init__(namespace="test", ttl_sec=3600)
        self._values: dict[str, str] = {}

    async def _get_value(self, *, key: str) -> str | None:
        return self._values.get(key)

    async def _set_value(self, *, key: str, value: str, ttl_sec: int) -> None:
        del ttl_sec
        self._values[key] = value


class ScopedBackendApi:
    """Minimal backend fake for flows whose backend methods are monkeypatched."""

    @contextmanager
    def auth_scope(self, chat_id: str) -> Any:
        assert chat_id
        yield


class RecordingDelivery:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []
        self.edits: list[dict[str, str]] = []

    async def send_message(self, *, chat_id: str, text: str, markup: object | None = None) -> str:
        del markup
        message_id = str(len(self.sent) + 1)
        self.sent.append({"chat_id": chat_id, "text": text, "message_id": message_id})
        return message_id

    async def edit_message(
        self,
        *,
        chat_id: str,
        message_id: str,
        text: str,
        markup: object | None = None,
    ) -> None:
        del markup
        self.edits.append({"chat_id": chat_id, "text": text, "message_id": message_id})


@dataclass
class FakeBaleRuntime:
    base_url: str
    bot: Bot
    sent_messages: list[dict[str, str]]
    file_payload: bytes


@asynccontextmanager
async def run_fake_bale_runtime() -> AsyncIterator[FakeBaleRuntime]:
    sent_messages: list[dict[str, str]] = []
    file_payload = b"real-voice-bytes-for-integration-test"

    async def get_me(_: web.Request) -> web.Response:
        return web.json_response(
            {"ok": True, "result": {"id": 2077700068, "is_bot": True, "username": "sootakbot"}}
        )

    async def send_message(request: web.Request) -> web.Response:
        form = await request.post()
        sent_messages.append({"chat_id": str(form.get("chat_id", "")), "text": str(form.get("text", ""))})
        return web.json_response(
            {
                "ok": True,
                "result": {"message_id": len(sent_messages), "date": 0, "chat": {"id": 1, "type": "private"}},
            }
        )

    async def get_file(_: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "result": {
                    "file_id": "voice-file-1",
                    "file_unique_id": "voice-unique-1",
                    "file_size": len(file_payload),
                    "file_path": "voice/test.ogg",
                },
            }
        )

    async def download_file(_: web.Request) -> web.Response:
        return web.Response(status=200, body=file_payload, content_type="audio/ogg")

    app = web.Application()
    app.router.add_post("/bot{token}/getMe", get_me)
    app.router.add_post("/bot{token}/sendMessage", send_message)
    app.router.add_post("/bot{token}/getFile", get_file)
    app.router.add_get("/file/bot{token}/{path:.*}", download_file)
    app.router.add_post("/file/bot{token}/{path:.*}", download_file)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    base_url = f"http://127.0.0.1:{port}"
    server = TelegramAPIServer(
        base=f"{base_url}/bot{{token}}/{{method}}",
        file=f"{base_url}/file/bot{{token}}/{{path}}",
    )
    bot = Bot(token=TOKEN, session=AiohttpSession(api=server))
    try:
        yield FakeBaleRuntime(
            base_url=base_url,
            bot=bot,
            sent_messages=sent_messages,
            file_payload=file_payload,
        )
    finally:
        await bot.session.close()
        await runner.cleanup()


@dataclass
class FakeBackendRuntime:
    base_url: str
    uploaded_parts: list[bytes]


@asynccontextmanager
async def run_fake_backend_runtime() -> AsyncIterator[FakeBackendRuntime]:
    uploaded_parts: list[bytes] = []
    base_url_box: dict[str, str] = {"value": ""}
    expected_internal_token = get_settings().bale_bot_token
    bearer_token = "test-bale-jwt-555111"

    def require_bearer_auth(request: web.Request) -> web.Response | None:
        if request.headers.get("Authorization") != f"Bearer {bearer_token}":
            return web.json_response({"detail": "invalid bearer token"}, status=401)
        return None

    async def issue_bale_token(request: web.Request) -> web.Response:
        if request.headers.get("X-Internal-Bale-Token") != expected_internal_token:
            return web.json_response({"detail": "invalid internal token"}, status=401)
        if (await request.json()).get("bale_user_id") != "555111":
            return web.json_response({"detail": "invalid bale user"}, status=403)
        return web.json_response({"user_id": "bale:555111", "token": bearer_token})

    async def initiate_upload(request: web.Request) -> web.Response:
        if denied := require_bearer_auth(request):
            return denied
        return web.json_response({"upload_id": "upl_1", "total_parts": 1})

    async def sign_parts(request: web.Request) -> web.Response:
        if denied := require_bearer_auth(request):
            return denied
        app_base = base_url_box["value"]
        return web.json_response(
            {"parts": [{"part_number": 1, "url": f"{app_base}/uploads/upl_1/parts/1"}]}
        )

    async def upload_part(request: web.Request) -> web.Response:
        uploaded_parts.append(await request.read())
        return web.Response(status=200, headers={"ETag": '"etag-part-1"'})

    async def upload_progress(request: web.Request) -> web.Response:
        if denied := require_bearer_auth(request):
            return denied
        return web.json_response({"ok": True})

    async def upload_complete(request: web.Request) -> web.Response:
        if denied := require_bearer_auth(request):
            return denied
        return web.json_response({"ok": True})

    async def create_transcription(request: web.Request) -> web.Response:
        if denied := require_bearer_auth(request):
            return denied
        return web.json_response({"transcription_id": "trn_1"})

    async def get_transcription(request: web.Request) -> web.Response:
        if denied := require_bearer_auth(request):
            return denied
        return web.json_response(
            {
                "id": "trn_1",
                "status": "queued",
                "progress": {
                    "progress_percentage": 5,
                    "chunk_total": 0,
                    "chunk_done": 0,
                    "chunk_failed": 0,
                },
                "updated_at": datetime.now(tz=UTC).isoformat(),
            }
        )

    async def get_partial(request: web.Request) -> web.Response:
        if denied := require_bearer_auth(request):
            return denied
        return web.Response(status=204)

    app = web.Application()
    app.router.add_post("/v1/internal/auth/bale-token", issue_bale_token)
    app.router.add_post("/v1/uploads/initiate", initiate_upload)
    app.router.add_post("/v1/uploads/{upload_id}/parts/sign", sign_parts)
    app.router.add_put("/uploads/{upload_id}/parts/{part_number}", upload_part)
    app.router.add_post("/v1/uploads/{upload_id}/progress", upload_progress)
    app.router.add_post("/v1/uploads/{upload_id}/complete", upload_complete)
    app.router.add_post("/v1/transcriptions", create_transcription)
    app.router.add_get("/v1/transcriptions/{transcription_id}", get_transcription)
    app.router.add_get("/v1/transcriptions/{transcription_id}/partial", get_partial)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    base_url = f"http://127.0.0.1:{port}"
    base_url_box["value"] = base_url
    try:
        yield FakeBackendRuntime(base_url=base_url, uploaded_parts=uploaded_parts)
    finally:
        await runner.cleanup()


class RecordingPublisher:
    def __init__(self) -> None:
        self.orchestrate_calls: list[dict[str, object]] = []

    async def publish_adapter_bale_orchestrate(self, **kwargs: object) -> None:
        self.orchestrate_calls.append(kwargs)

    async def publish_adapter_bale_media_ingest(self, **kwargs: object) -> None:
        del kwargs


@pytest.mark.asyncio
async def test_start_command_dispatch_sends_real_message_to_bale_api() -> None:
    async with run_fake_bale_runtime() as bale:
        state_store = InMemoryAdapterStateStore()
        adapter = BaleAdapterService(
            state_store=state_store,
            delivery=BaleDelivery(bot=bale.bot),
        )
        service = BaleCommandService(adapter=adapter)
        dp = _dispatcher(service)

        update = Update.model_validate(
            {
                "update_id": 1001,
                "message": {
                    "message_id": 11,
                    "date": int(datetime.now(tz=UTC).timestamp()),
                    "chat": {"id": 555111, "type": "private"},
                    "from": {"id": 555111, "is_bot": False, "first_name": "Test"},
                    "text": "/start",
                    "entities": [{"type": "bot_command", "offset": 0, "length": 6}],
                },
            }
        )

        await dp.feed_update(bale.bot, update)

        assert bale.sent_messages, "no Bale sendMessage call captured"
        assert "سلام" in bale.sent_messages[-1]["text"]


@pytest.mark.asyncio
async def test_media_ingest_worker_runs_download_upload_create_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    async with run_fake_bale_runtime() as bale, run_fake_backend_runtime() as backend:
        monkeypatch.setenv("BALE_BACKEND_API_BASE_URL", backend.base_url)
        get_settings.cache_clear()

        async def _fake_check_balance(**kwargs: object) -> tuple[int, int, int]:
            del kwargs
            return 10, 100, 90

        monkeypatch.setattr("sootak.modules.clients.bale.worker_services._check_balance", _fake_check_balance)

        state_store = InMemoryAdapterStateStore()
        backend_api = BaleBackendApiClient(http_client=httpx.AsyncClient(timeout=10.0))
        adapter = BaleAdapterService(
            state_store=state_store,
            delivery=BaleDelivery(bot=bale.bot),
            backend_api=backend_api,
        )

        publisher = RecordingPublisher()
        monkeypatch.setattr(
            "sootak.modules.clients.bale.worker_services.get_publisher",
            lambda: publisher,
        )

        worker_service = BaleMediaIngestWorkerService(adapter=adapter)
        pending_confirmation_id = await worker_service.handle(
            chat_id="555111",
            file_id="voice-file-1",
            filename="voice.ogg",
            file_size_bytes=123,
        )
        transcription_id = await worker_service._command_service.handle_confirmation_proceed(
            chat_id="555111",
            confirmation_id=pending_confirmation_id.removeprefix("pending:"),
        )

        active_id = await state_store.get_active_transcription_id(platform="bale", chat_id="555111")
        assert transcription_id == "trn_1"
        assert active_id == "trn_1"
        assert backend.uploaded_parts == [bale.file_payload]
        assert publisher.orchestrate_calls, "orchestrate publish should happen after create_transcription"

        await backend_api.aclose()
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_ingest_voice_migrates_pending_delivery_state(monkeypatch: pytest.MonkeyPatch) -> None:
    state_store = InMemoryAdapterStateStore()
    delivery = RecordingDelivery()
    adapter = BaleAdapterService(
        state_store=state_store,
        delivery=delivery,
        backend_api=ScopedBackendApi(),  # type: ignore[arg-type]
    )
    service = BaleCommandService(adapter=adapter)

    pending_id = "pending:ing_1"
    await state_store.set_active_transcription_id(platform="bale", chat_id="555111", transcription_id=pending_id)
    await state_store.set_status_message_id(
        platform="bale", chat_id="555111", transcription_id=pending_id, message_id="card-1"
    )
    await state_store.set_stream_message_id(
        platform="bale", chat_id="555111", transcription_id=pending_id, message_id="stream-1"
    )
    await state_store.set_stream_segment_count(
        platform="bale", chat_id="555111", transcription_id=pending_id, count=1
    )
    await state_store.set_stream_segment_message_id(
        platform="bale", chat_id="555111", transcription_id=pending_id, segment_index=0, message_id="stream-1"
    )
    await state_store.set_stream_segment_text(
        platform="bale", chat_id="555111", transcription_id=pending_id, segment_index=0, text="placeholder"
    )
    await state_store.set_stream_segment_chars(
        platform="bale", chat_id="555111", transcription_id=pending_id, segment_index=0, char_count=11
    )

    async def _fake_download(**kwargs: object) -> bytes:
        del kwargs
        return b"audio"

    async def _fake_create(**kwargs: object) -> str:
        del kwargs
        return "trn_1"

    async def _fake_publish(**kwargs: object) -> None:
        del kwargs

    monkeypatch.setattr(service, "_download_file_bytes", _fake_download)
    monkeypatch.setattr(service._ingest_service, "create_transcription_from_audio_bytes", _fake_create)
    monkeypatch.setattr(service, "_publish_current_status", _fake_publish)

    async def _fake_check_balance(**kwargs: object) -> tuple[int, int, int]:
        del kwargs
        return 10, 100, 90

    monkeypatch.setattr("sootak.modules.clients.bale.worker_services._check_balance", _fake_check_balance)

    pending_confirmation_id = await service.ingest_voice(
        chat_id="555111",
        file_id="voice-file-1",
        filename="voice.ogg",
        file_size_bytes=123,
    )
    transcription_id = await service.handle_confirmation_proceed(
        chat_id="555111",
        confirmation_id=pending_confirmation_id.removeprefix("pending:"),
    )

    assert transcription_id == "trn_1"
    assert await state_store.get_status_message_id(
        platform="bale", chat_id="555111", transcription_id="trn_1"
    ) == "card-1"
    assert await state_store.get_stream_message_id(
        platform="bale", chat_id="555111", transcription_id="trn_1"
    ) == "stream-1"
    assert await state_store.get_stream_segment_text(
        platform="bale", chat_id="555111", transcription_id="trn_1", segment_index=0
    ) == "placeholder"


@pytest.mark.asyncio
async def test_media_ingest_failure_updates_existing_placeholder(monkeypatch: pytest.MonkeyPatch) -> None:
    state_store = InMemoryAdapterStateStore()
    delivery = RecordingDelivery()
    adapter = BaleAdapterService(
        state_store=state_store,
        delivery=delivery,
        backend_api=ScopedBackendApi(),  # type: ignore[arg-type]
    )
    worker = BaleMediaIngestWorkerService(adapter=adapter)

    pending_id = "pending:ing_2"
    await state_store.set_active_transcription_id(platform="bale", chat_id="555111", transcription_id=pending_id)
    await state_store.set_stream_message_id(
        platform="bale", chat_id="555111", transcription_id=pending_id, message_id="stream-2"
    )

    async def _boom(**kwargs: object) -> str:
        del kwargs
        raise RuntimeError("download failed")

    monkeypatch.setattr(worker._command_service, "ingest_voice", _boom)
    monkeypatch.setattr(worker._adapter, "upsert_status_card", _fake_publish_status)

    result = await worker.handle(
        chat_id="555111",
        file_id="voice-file-1",
        filename="voice.ogg",
        file_size_bytes=123,
    )

    assert result == pending_id
    assert await state_store.get_active_transcription_id(platform="bale", chat_id="555111") == ""
    assert await state_store.get_recent_last_transcription_id(platform="bale", chat_id="555111") == pending_id
    assert delivery.edits[-1]["text"] == "بارگذاری فایل ناموفق شد. لطفا دوباره تلاش کنید."


async def _fake_publish_status(**kwargs: object) -> str:
    del kwargs
    return "status-1"
