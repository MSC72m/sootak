from types import SimpleNamespace
from typing import Any, cast

from aiogram.exceptions import TelegramNetworkError
from aiogram.types import Message
import pytest

from sootak.modules.clients.bale import ingress as bale_ingress
from sootak.modules.clients.bale.ingress import _dispatcher, _resolve_filename
from sootak.modules.clients.bale.worker_services import BaleCommandService


class _FakeCommandService:
    async def start(self, *, chat_id: str) -> None:
        del chat_id

    async def new(self, *, chat_id: str) -> None:
        del chat_id

    async def status(self, *, chat_id: str) -> None:
        del chat_id

    async def cancel(self, *, chat_id: str) -> None:
        del chat_id

    async def ingest_voice(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
    ) -> str:
        del chat_id, file_id, filename, file_size_bytes
        return "trn_1"


def test_dispatcher_registers_handlers() -> None:
    dp = _dispatcher(cast(BaleCommandService, _FakeCommandService()))
    assert len(dp.message.handlers) >= 5
    assert len(dp.callback_query.handlers) >= 2


def test_resolve_filename_prefers_voice_then_audio_document() -> None:
    voice_msg = SimpleNamespace(
        voice=SimpleNamespace(file_unique_id="v1"),
        audio=None,
        document=None,
    )
    audio_msg = SimpleNamespace(
        voice=None,
        audio=SimpleNamespace(file_name="a.ogg", file_unique_id="a1"),
        document=None,
    )
    doc_msg = SimpleNamespace(
        voice=None,
        audio=None,
        document=SimpleNamespace(file_name="d.bin", file_unique_id="d1"),
    )

    assert _resolve_filename(cast(Message, voice_msg)) == "voice_v1.ogg"
    assert _resolve_filename(cast(Message, audio_msg)) == "a.ogg"
    assert _resolve_filename(cast(Message, doc_msg)) == "d.bin"


@pytest.mark.asyncio
async def test_run_ingress_retries_after_transient_network_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class _FakeBotSession:
        async def close(self) -> None:
            events.append("session_close")

    class _FakeBot:
        def __init__(self) -> None:
            self.session = _FakeBotSession()

    class _FakeDispatcher:
        calls = 0

        async def start_polling(self, bot, **kwargs) -> None:
            del bot, kwargs
            self.__class__.calls += 1
            if self.__class__.calls == 1:
                raise TelegramNetworkError(method=cast(Any, "getMe"), message="boom")
            events.append("polling_success")

    class _FakeBroker:
        async def startup(self) -> None:
            events.append("broker_startup")

        async def shutdown(self) -> None:
            events.append("broker_shutdown")

    async def _fake_sleep(delay: float) -> None:
        events.append(f"sleep:{delay}")

    monkeypatch.setattr(bale_ingress, "_build_bot", lambda: _FakeBot())
    monkeypatch.setattr(bale_ingress, "_dispatcher", lambda command_service: _FakeDispatcher())
    monkeypatch.setattr(bale_ingress, "broker", _FakeBroker())
    # run_ingress now wires: BaleAdapterService(delivery=BaleDelivery(bot=bot)) ->
    # BaleCommandService(adapter=...). Fake the whole chain so no real Redis-backed
    # adapter state store is constructed (that path is exercised elsewhere).
    monkeypatch.setattr(bale_ingress, "BaleDelivery", lambda *, bot: object())
    monkeypatch.setattr(bale_ingress, "BaleAdapterService", lambda *, delivery: object())
    monkeypatch.setattr(bale_ingress, "BaleCommandService", lambda *, adapter: object())
    monkeypatch.setattr(bale_ingress.asyncio, "sleep", _fake_sleep)

    await bale_ingress.run_ingress()

    assert events == [
        "broker_startup",
        "sleep:1.0",
        "session_close",
        "polling_success",
        "session_close",
        "broker_shutdown",
    ]
