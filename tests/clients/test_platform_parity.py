"""Parametrized Bale/Telegram parity tests for the shared command service.

Every journey runs against BOTH platform adapters (real Bale/Telegram
adapter services + shared PlatformCommandService) with a recording delivery
and a fake backend API. This is the executable form of
``docs/test-matrix.md``: if a behavior exists on one platform, it must pass
here on both (platform-specific flows — Bale Wallet payments — are covered
by their dedicated suites instead).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import pytest

from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.base.contracts import AdapterDeliveryPort


if TYPE_CHECKING:
    from sootak.modules.clients.base.contracts import DeliveryMarkup
from sootak.modules.clients.bale.worker_services import BaleCommandService
from sootak.modules.clients.base.contracts import (
    RequestStage,
    RequestStatusView,
)
from sootak.modules.clients.base.state_store import BaseAdapterStateStore
from sootak.modules.clients.telegram.service import TelegramAdapterService
from sootak.modules.clients.telegram.worker_services import TelegramCommandService


class InMemoryAdapterStateStore(BaseAdapterStateStore):
    def __init__(self) -> None:
        super().__init__(namespace="parity-test", ttl_sec=3600)
        self._values: dict[str, str] = {}

    async def _get_value(self, *, key: str) -> str | None:
        return self._values.get(key)

    async def _set_value(self, *, key: str, value: str, ttl_sec: int) -> None:
        del ttl_sec
        self._values[key] = value


class RecordingDelivery:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.edits: list[dict[str, Any]] = []

    async def send_message(
        self, *, chat_id: str, text: str, markup: DeliveryMarkup | None = None
    ) -> str:
        message_id = str(len(self.sent) + 1)
        self.sent.append(
            {"chat_id": chat_id, "text": text, "markup": markup, "message_id": message_id}
        )
        return message_id

    async def send_message_with_reply_keyboard(self, **kwargs: Any) -> str:
        return await self.send_message(
            chat_id=kwargs["chat_id"], text=kwargs["text"], markup=kwargs.get("markup")
        )

    async def edit_message(
        self, *, chat_id: str, message_id: str, text: str, markup: DeliveryMarkup | None = None
    ) -> str:
        self.edits.append(
            {"chat_id": chat_id, "message_id": message_id, "text": text, "markup": markup}
        )
        return message_id


class FakeBackendApi:
    """Backend API fake implementing the surface the command service calls."""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.canceled: list[dict[str, Any]] = []
        self.stage = RequestStage.COMPLETED

    @contextmanager
    def auth_scope(self, chat_id: str):
        yield

    async def get_transcription_status(
        self, *, transcription_id: str, chat_id: str
    ) -> RequestStatusView:
        del chat_id
        return RequestStatusView(
            transcription_id=transcription_id,
            stage=self.stage,
            progress_percentage=100,
            chunk_total=2,
            chunk_done=2,
            chunk_failed=0,
            partial_preview="بخشی از متن",
            updated_at_iso=datetime.now(tz=UTC).isoformat(),
        )

    async def get_transcription_result_text(self, *, transcription_id: str, chat_id: str) -> str:
        del transcription_id, chat_id
        return "متن کامل رونویسی تست"

    async def cancel_transcription(self, *, transcription_id: str, chat_id: str) -> None:
        self.canceled.append({"transcription_id": transcription_id, "chat_id": chat_id})

    async def create_summary(self, **kwargs: Any) -> None:
        self.created.append({"feature": "summary", **kwargs})

    async def create_tasks(self, **kwargs: Any) -> None:
        self.created.append({"feature": "tasks", **kwargs})

    async def create_translation(self, **kwargs: Any) -> None:
        self.created.append({"feature": "translation", **kwargs})

    async def get_summary_text(self, **kwargs: Any) -> tuple[str, str, None, None]:
        del kwargs
        return "completed", "خلاصه تست", None, None

    async def get_tasks(self, **kwargs: Any) -> tuple[str, list[str], str, None, None]:
        del kwargs
        return "completed", ["کار یک"], "- کار یک", None, None

    async def get_translation_text(self, **kwargs: Any) -> tuple[str, str, None, None]:
        del kwargs
        return "completed", "hello world", None, None

    async def get_transcription_partial_delta(self, **kwargs: Any) -> tuple[int, int, str, str]:
        del kwargs
        return 0, 0, "", ""


class RecordingPublisher:
    async def publish_orchestrate(self, **kwargs: Any) -> None:
        del kwargs

    async def publish_delivery(self, **kwargs: Any) -> None:
        del kwargs

    async def publish_media_ingest(self, **kwargs: Any) -> None:
        del kwargs


def _make(platform: str):
    delivery = RecordingDelivery()
    backend = FakeBackendApi()
    store = InMemoryAdapterStateStore()
    if platform == "bale":
        adapter = BaleAdapterService(
            state_store=store,
            delivery=cast(AdapterDeliveryPort, delivery),
            backend_api=backend,  # type: ignore[arg-type]
        )
        service = BaleCommandService(adapter=adapter, publisher=RecordingPublisher())
    else:
        adapter = TelegramAdapterService(
            state_store=store,
            delivery=cast(AdapterDeliveryPort, delivery),
            backend_api=backend,  # type: ignore[arg-type]
        )
        service = TelegramCommandService(adapter=adapter, publisher=RecordingPublisher())
    return service, delivery, backend, store


PLATFORMS = ["bale", "telegram"]
CHAT = "555111"


@pytest.fixture(params=PLATFORMS)
def env(request: pytest.FixtureRequest):
    return _make(request.param)


def _all_texts(delivery: RecordingDelivery) -> str:
    return "\n".join(m["text"] for m in delivery.sent) + "\n".join(
        m["text"] for m in delivery.edits
    )


@pytest.mark.asyncio
async def test_static_commands(env) -> None:
    service, delivery, _backend, _store = env
    await service.new(chat_id=CHAT)
    await service.help(chat_id=CHAT)
    await service.privacy(chat_id=CHAT)
    await service.settings(chat_id=CHAT)
    assert len(delivery.sent) >= 4
    assert all(m["text"] for m in delivery.sent)


@pytest.mark.asyncio
async def test_status_cancel_result_history(env) -> None:
    service, delivery, backend, store = env
    platform = "bale" if isinstance(service, BaleCommandService) else "telegram"
    await store.set_active_transcription_id(
        platform=platform, chat_id=CHAT, transcription_id="trn_1"
    )
    await service.status(chat_id=CHAT)
    assert delivery.sent or delivery.edits

    backend.stage = RequestStage.PROCESSING
    await service.cancel(chat_id=CHAT)
    assert backend.canceled
    assert backend.canceled[0]["transcription_id"] == "trn_1"
    backend.stage = RequestStage.COMPLETED

    await service.show_result(chat_id=CHAT, transcription_id="trn_1")
    assert "متن کامل رونویسی تست" in _all_texts(delivery)

    await service.history(chat_id=CHAT)
    assert delivery.sent  # history card sent (contents asserted in platform suites)


@pytest.mark.asyncio
async def test_ai_summary_confirm_flow(env, monkeypatch: pytest.MonkeyPatch) -> None:
    service, delivery, backend, _store = env

    async def _fake_balance(**kwargs: Any) -> tuple[int, int, int]:
        del kwargs
        return 20, 100, 80

    monkeypatch.setattr(service, "_check_balance_impl", _fake_balance)
    await service.show_summary(chat_id=CHAT, transcription_id="trn_1")
    actions = [
        button.action
        for msg in delivery.sent
        for row in (msg["markup"].rows if msg["markup"] else [])
        for button in row
    ]
    confirm = [a for a in actions if a.startswith("ai_confirm:")]
    assert confirm, "AI confirmation button not sent"
    confirmation_id = confirm[0].split(":", 1)[1]

    await service.handle_ai_confirm(chat_id=CHAT, confirmation_id=confirmation_id)
    assert backend.created
    assert backend.created[0]["feature"] == "summary"
    assert "خلاصه تست" in _all_texts(delivery)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("feature", "show", "expected_text"),
    [
        ("tasks", "show_tasks", "کار یک"),
        ("translation", "show_translation_languages", "hello world"),
    ],
)
async def test_ai_tasks_and_translation_flows(
    env, monkeypatch: pytest.MonkeyPatch, feature, show, expected_text
) -> None:
    service, delivery, backend, _store = env

    async def _fake_balance(**kwargs: Any) -> tuple[int, int, int]:
        del kwargs
        return 20, 100, 80

    monkeypatch.setattr(service, "_check_balance_impl", _fake_balance)
    if feature == "translation":
        outcome = await service.check_ai_result(
            chat_id=CHAT, transcription_id="trn_1", feature_type="translation", target_language="en"
        )
        assert outcome == "delivered"
        assert expected_text in _all_texts(delivery)
        return

    await getattr(service, show)(chat_id=CHAT, transcription_id="trn_1")
    actions = [
        button.action
        for msg in delivery.sent
        for row in (msg["markup"].rows if msg["markup"] else [])
        for button in row
    ]
    confirm = [a for a in actions if a.startswith("ai_confirm:")]
    assert confirm
    await service.handle_ai_confirm(chat_id=CHAT, confirmation_id=confirm[0].split(":", 1)[1])
    assert backend.created
    assert backend.created[0]["feature"] == feature
    assert expected_text in _all_texts(delivery)
