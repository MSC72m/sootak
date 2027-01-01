"""Telegram client tests mirroring the Bale fake-Bot-API harness.

Runs the real aiogram Dispatcher + delivery layer against an in-process
fake Telegram Bot API server and a fake backend HTTP API, asserting on
captured Bot API calls (sendMessage/getFile/download) and backend uploads.
No live Telegram network, no database.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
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
from tests.factories.auth_factories import create_valid_bale_init_data

from sootak.common.config import get_settings
from sootak.modules.clients.base.state_store import BaseAdapterStateStore
from sootak.modules.clients.telegram.backend_api import TelegramBackendApiClient
from sootak.modules.clients.telegram.delivery import TelegramDelivery
from sootak.modules.clients.telegram.ingress import _dispatcher
from sootak.modules.clients.telegram.service import TelegramAdapterService
from sootak.modules.clients.telegram.worker_services import TelegramCommandService


if TYPE_CHECKING:
    from collections.abc import AsyncIterator


TOKEN = "1234567890:test-token"
BOT_TOKEN = "1234567890:TESTTOKENforTelegramAuthTests"


class InMemoryAdapterStateStore(BaseAdapterStateStore):
    def __init__(self) -> None:
        super().__init__(namespace="test-telegram", ttl_sec=3600)
        self._values: dict[str, str] = {}

    async def _get_value(self, *, key: str) -> str | None:
        return self._values.get(key)

    async def _set_value(self, *, key: str, value: str, ttl_sec: int) -> None:
        del ttl_sec
        self._values[key] = value


class RecordingPublisher:
    def __init__(self) -> None:
        self.orchestrate_calls: list[dict[str, Any]] = []
        self.media_ingest_calls: list[dict[str, Any]] = []

    async def publish_adapter_telegram_orchestrate(self, **kwargs: Any) -> None:
        self.orchestrate_calls.append(kwargs)

    async def publish_adapter_telegram_media_ingest(self, **kwargs: Any) -> None:
        self.media_ingest_calls.append(kwargs)

    async def publish_adapter_telegram_delivery(self, **kwargs: Any) -> None:
        del kwargs


@dataclass
class FakeTelegramRuntime:
    base_url: str
    bot: Bot
    sent_messages: list[dict[str, str]]
    file_payload: bytes


@asynccontextmanager
async def run_fake_telegram_runtime() -> AsyncIterator[FakeTelegramRuntime]:
    sent_messages: list[dict[str, str]] = []
    file_payload = b"real-voice-bytes-for-telegram-test"

    async def get_me(_: web.Request) -> web.Response:
        return web.json_response(
            {"ok": True, "result": {"id": 1234567890, "is_bot": True, "username": "sootakbot"}}
        )

    async def send_message(request: web.Request) -> web.Response:
        form = await request.post()
        sent_messages.append(
            {"chat_id": str(form.get("chat_id", "")), "text": str(form.get("text", ""))}
        )
        return web.json_response(
            {
                "ok": True,
                "result": {
                    "message_id": len(sent_messages),
                    "date": 0,
                    "chat": {"id": 1, "type": "private"},
                },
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
        yield FakeTelegramRuntime(
            base_url=base_url, bot=bot, sent_messages=sent_messages, file_payload=file_payload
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
    bearer_token = "test-telegram-jwt-555111"

    def require_bearer_auth(request: web.Request) -> web.Response | None:
        if request.headers.get("Authorization") != f"Bearer {bearer_token}":
            return web.json_response({"detail": "invalid bearer token"}, status=401)
        return None

    async def issue_telegram_token(request: web.Request) -> web.Response:
        expected = get_settings().telegram_internal_secret or get_settings().telegram_bot_token
        if request.headers.get("X-Internal-Telegram-Token") != expected:
            return web.json_response({"detail": "invalid internal token"}, status=401)
        if (await request.json()).get("telegram_user_id") != "555111":
            return web.json_response({"detail": "invalid telegram user"}, status=403)
        return web.json_response({"user_id": "telegram:555111", "token": bearer_token})

    async def initiate_upload(request: web.Request) -> web.Response:
        if denied := require_bearer_auth(request):
            return denied
        return web.json_response({"upload_id": "upl_1", "total_parts": 1})

    async def sign_parts(request: web.Request) -> web.Response:
        if denied := require_bearer_auth(request):
            return denied
        return web.json_response(
            {"parts": [{"part_number": 1, "url": f"{base_url_box['value']}/uploads/upl_1/parts/1"}]}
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

    app = web.Application()
    app.router.add_post("/v1/internal/auth/telegram-token", issue_telegram_token)
    app.router.add_post("/v1/uploads/initiate", initiate_upload)
    app.router.add_post("/v1/uploads/{upload_id}/parts/sign", sign_parts)
    app.router.add_put("/uploads/{upload_id}/parts/{part_number}", upload_part)
    app.router.add_post("/v1/uploads/{upload_id}/progress", upload_progress)
    app.router.add_post("/v1/uploads/{upload_id}/complete", upload_complete)
    app.router.add_post("/v1/transcriptions", create_transcription)
    app.router.add_get("/v1/transcriptions/{transcription_id}", get_transcription)
    async def partial_no_content(_request: web.Request) -> web.Response:
        return web.Response(status=204)

    app.router.add_get("/v1/transcriptions/{transcription_id}/partial", partial_no_content)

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


def _message_update(update_id: int, text: str) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": 11,
                "date": int(datetime.now(tz=UTC).timestamp()),
                "chat": {"id": 555111, "type": "private"},
                "from": {"id": 555111, "is_bot": False, "first_name": "Test"},
                "text": text,
                "entities": [{"type": "bot_command", "offset": 0, "length": len(text)}],
            },
        }
    )


@pytest.mark.asyncio
async def test_start_command_dispatch_sends_real_message_to_telegram_api() -> None:
    async with run_fake_telegram_runtime() as telegram:
        adapter = TelegramAdapterService(
            state_store=InMemoryAdapterStateStore(),
            delivery=TelegramDelivery(bot=telegram.bot),
        )
        dp = _dispatcher(TelegramCommandService(adapter=adapter))
        await dp.feed_update(telegram.bot, _message_update(2001, "/start"))
        assert telegram.sent_messages, "no Telegram sendMessage call captured"
        assert "سلام" in telegram.sent_messages[-1]["text"]


@pytest.mark.asyncio
async def test_oversized_voice_is_rejected_with_miniapp_guidance() -> None:
    async with run_fake_telegram_runtime() as telegram:
        publisher = RecordingPublisher()
        adapter = TelegramAdapterService(
            state_store=InMemoryAdapterStateStore(),
            delivery=TelegramDelivery(bot=telegram.bot),
        )
        dp = _dispatcher(TelegramCommandService(adapter=adapter, publisher=publisher))
        update = Update.model_validate(
            {
                "update_id": 2002,
                "message": {
                    "message_id": 12,
                    "date": int(datetime.now(tz=UTC).timestamp()),
                    "chat": {"id": 555111, "type": "private"},
                    "from": {"id": 555111, "is_bot": False, "first_name": "Test"},
                    "voice": {
                        "file_id": "big-voice",
                        "file_unique_id": "big-1",
                        "duration": 3600,
                        "file_size": 25 * 1024 * 1024,
                    },
                },
            }
        )
        await dp.feed_update(telegram.bot, update)
        assert publisher.media_ingest_calls == []
        assert telegram.sent_messages, "oversized rejection message not sent"
        assert "مینی‌اپ" in telegram.sent_messages[-1]["text"]


@pytest.mark.asyncio
async def test_voice_ingest_runs_download_upload_create_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with run_fake_telegram_runtime() as telegram, run_fake_backend_runtime() as backend:
        monkeypatch.setenv("TELEGRAM_BACKEND_API_BASE_URL", backend.base_url)
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", BOT_TOKEN)
        get_settings.cache_clear()
        try:
            state_store = InMemoryAdapterStateStore()
            backend_api = TelegramBackendApiClient(http_client=httpx.AsyncClient(timeout=10.0))
            adapter = TelegramAdapterService(
                state_store=state_store,
                delivery=TelegramDelivery(bot=telegram.bot),
                backend_api=backend_api,
            )
            publisher = RecordingPublisher()
            service = TelegramCommandService(adapter=adapter, publisher=publisher)
            transcription_id = await service.ingest_voice(
                chat_id="555111",
                file_id="voice-file-1",
                filename="voice.ogg",
                file_size_bytes=123,
            )
            assert transcription_id == "trn_1"
            assert backend.uploaded_parts == [telegram.file_payload]
            assert publisher.orchestrate_calls, "orchestrate should publish after create"
            await backend_api.aclose()
        finally:
            get_settings.cache_clear()


@pytest.mark.asyncio
async def test_telegram_auth_adapter_accepts_valid_and_rejects_tampered() -> None:
    from sootak.modules.auth.domain.ports import CredentialValidationRequest
    from sootak.modules.auth.infrastructure.adapters.telegram_adapter import TelegramAuthAdapter

    adapter = TelegramAuthAdapter(bot_token=BOT_TOKEN, max_init_data_age=3600)
    assert adapter.get_provider_name() == "telegram"

    # Telegram and Bale share the WebAppData HMAC scheme; reuse the factory.
    valid = create_valid_bale_init_data(bot_token=BOT_TOKEN, user_id=555111)
    result = await adapter.validate_credentials(CredentialValidationRequest(credentials=valid))
    assert result.valid is True
    assert result.provider_user_id == "555111"

    tampered = valid.replace("555111", "999999", 1)
    bad = await adapter.validate_credentials(CredentialValidationRequest(credentials=tampered))
    assert bad.valid is False

    expired = create_valid_bale_init_data(
        bot_token=BOT_TOKEN, user_id=555111, auth_date_offset=-7200
    )
    old = await adapter.validate_credentials(CredentialValidationRequest(credentials=expired))
    assert old.valid is False
