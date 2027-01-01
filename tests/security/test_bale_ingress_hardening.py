"""Bale ingress hardening tests (audit B3 + C3).

Behavior-focused tests for the Bale long-polling ingress:

* **B3 — upload size ceiling.** ``_process_media`` must reject media larger than
  the configured ``BALE_MAX_UPLOAD_BYTES`` with a clear Persian message *before*
  it enqueues a job, so oversized/abusive uploads never reach the ASR/storage
  pipeline.
* **C3 — AI error taxonomy.** The AI callbacks must translate distinct failure
  categories (insufficient credits / not-entitled / rate limit / generic) into
  distinct, actionable Persian messages instead of one opaque error.

The only mocked boundary is the un-owned ``BaleCommandService`` (which fronts the
Bale bot API and the backend HTTP service); the taxonomy and size-guard logic
under test is exercised directly.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from aiogram.types import CallbackQuery, Message
import httpx
import pytest

from sootak.modules.clients.bale import ingress as bale_ingress
from sootak.modules.clients.bale.ingress import (
    AiErrorKind,
    _ai_error_message,
    _classify_ai_error,
    _handle_ai_callback_error,
    _oversized_media_message,
    _process_media,
)
from sootak.modules.clients.base.command_service import PlatformCommandService


pytestmark = pytest.mark.security


# --------------------------------------------------------------------------- #
# Fakes for the un-owned command service / callback surfaces
# --------------------------------------------------------------------------- #
class _FakeCommandService:
    def __init__(self) -> None:
        self.enqueued: list[dict] = []
        self.errors: list[str] = []

    async def enqueue_media_ingest(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
        update_key: str | None = None,
    ) -> None:
        self.enqueued.append(
            {
                "chat_id": chat_id,
                "file_id": file_id,
                "filename": filename,
                "file_size_bytes": file_size_bytes,
                "update_key": update_key,
            }
        )

    async def send_error_message(self, *, chat_id: str, text: str) -> None:
        self.errors.append(text)


def _voice_message(*, file_size: int, chat_id: int = 555, message_id: int = 7) -> SimpleNamespace:
    voice = SimpleNamespace(file_id="file-abc", file_unique_id="uq1", file_size=file_size)
    return SimpleNamespace(
        chat=SimpleNamespace(id=chat_id),
        message_id=message_id,
        voice=voice,
        audio=None,
        document=None,
    )


class _FakeCallback:
    def __init__(self, chat_id: int = 555) -> None:
        self.id = "cb-1"
        self.message = SimpleNamespace(chat=SimpleNamespace(id=chat_id), message_id=9)
        self.answers: list[str] = []

    async def answer(self, text: str) -> None:
        self.answers.append(text)


def _http_error(status_code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://backend/v1/transcriptions/x/summary")
    response = httpx.Response(status_code, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


class _EntitlementLikeError(Exception):
    """Duck-typed stand-in carrying an ``error_code`` like the entitlement layer."""

    def __init__(self, error_code: str) -> None:
        super().__init__(error_code)
        self.error_code = error_code


# --------------------------------------------------------------------------- #
# B3 — upload size ceiling at ingest
# --------------------------------------------------------------------------- #
class TestIngestUploadSizeCeiling:
    async def test_oversized_upload_is_rejected_before_ingest(self) -> None:
        svc = _FakeCommandService()
        max_bytes = 10 * 1024 * 1024
        message = _voice_message(file_size=max_bytes + 1)

        await _process_media(cast(PlatformCommandService, svc), cast(Message, message), max_upload_bytes=max_bytes)

        # Rejected before enqueue: no job queued, one Persian error delivered.
        assert svc.enqueued == []
        assert len(svc.errors) == 1
        assert "حجم فایل" in svc.errors[0]
        assert "مگابایت" in svc.errors[0]

    async def test_upload_within_size_limit_is_enqueued(self) -> None:
        svc = _FakeCommandService()
        max_bytes = 10 * 1024 * 1024
        message = _voice_message(file_size=max_bytes - 1)

        await _process_media(cast(PlatformCommandService, svc), cast(Message, message), max_upload_bytes=max_bytes)

        assert svc.errors == []
        assert len(svc.enqueued) == 1
        assert svc.enqueued[0]["file_size_bytes"] == max_bytes - 1

    async def test_upload_exactly_at_limit_is_allowed(self) -> None:
        svc = _FakeCommandService()
        max_bytes = 10 * 1024 * 1024
        message = _voice_message(file_size=max_bytes)

        await _process_media(cast(PlatformCommandService, svc), cast(Message, message), max_upload_bytes=max_bytes)

        assert svc.errors == []
        assert len(svc.enqueued) == 1

    async def test_zero_ceiling_disables_the_upload_size_guard(self) -> None:
        svc = _FakeCommandService()
        message = _voice_message(file_size=5 * 1024 * 1024 * 1024)  # 5 GiB

        await _process_media(cast(PlatformCommandService, svc), cast(Message, message), max_upload_bytes=0)

        assert svc.errors == []
        assert len(svc.enqueued) == 1

    def test_oversized_message_reports_the_limit_in_megabytes(self) -> None:
        msg = _oversized_media_message(25 * 1024 * 1024)
        assert "25 مگابایت" in msg


# --------------------------------------------------------------------------- #
# C3 — AI error taxonomy
# --------------------------------------------------------------------------- #
class TestAiErrorTaxonomy:
    @pytest.mark.parametrize(
        ("status_code", "expected"),
        [
            (402, AiErrorKind.INSUFFICIENT_CREDITS),
            (403, AiErrorKind.NOT_ENTITLED),
            (429, AiErrorKind.RATE_LIMIT),
            (500, AiErrorKind.GENERIC),
            (502, AiErrorKind.GENERIC),
        ],
    )
    def test_ai_error_classified_from_http_status(
        self, status_code: int, expected: AiErrorKind
    ) -> None:
        assert _classify_ai_error(_http_error(status_code)) is expected

    @pytest.mark.parametrize(
        ("error_code", "expected"),
        [
            ("feature_not_available", AiErrorKind.NOT_ENTITLED),
            ("insufficient_credits", AiErrorKind.INSUFFICIENT_CREDITS),
            ("rate_limit_exceeded", AiErrorKind.RATE_LIMIT),
            ("something_else", AiErrorKind.GENERIC),
        ],
    )
    def test_ai_error_classified_from_error_code(
        self, error_code: str, expected: AiErrorKind
    ) -> None:
        assert _classify_ai_error(_EntitlementLikeError(error_code)) is expected

    def test_plain_exception_is_generic_ai_error(self) -> None:
        assert _classify_ai_error(RuntimeError("network down")) is AiErrorKind.GENERIC

    def test_ai_error_messages_are_distinct_and_actionable(self) -> None:
        not_entitled = _ai_error_message(_http_error(403))
        insufficient = _ai_error_message(_http_error(402))
        rate_limited = _ai_error_message(_http_error(429))
        generic = _ai_error_message(RuntimeError("x"))

        messages = {not_entitled, insufficient, rate_limited, generic}
        assert len(messages) == 4  # every category is a distinct message

        # Each message points the user at the right next step.
        assert "/plans" in not_entitled
        assert "/balance" in insufficient
        assert "صبر" in rate_limited
        assert "دوباره تلاش" in generic

    def test_generic_error_keeps_feature_label(self) -> None:
        msg = _ai_error_message(RuntimeError("x"), feature_label="خلاصه")
        assert msg.startswith("خلاصه")

    def test_entitlement_message_ignores_feature_label(self) -> None:
        # A non-generic category always uses its specific, actionable message.
        msg = _ai_error_message(_http_error(403), feature_label="خلاصه")
        assert "/plans" in msg


class TestAiCallbackErrorDelivery:
    async def test_insufficient_credits_delivers_balance_prompt(self) -> None:
        svc = _FakeCommandService()
        callback = _FakeCallback()

        await _handle_ai_callback_error(
            cast(PlatformCommandService, svc),
            cast(CallbackQuery, callback),
            _http_error(402),
            feature_label="خلاصه",
            log_message="test",
            generic_toast="خطا در تولید خلاصه",
        )

        assert len(svc.errors) == 1
        assert "/balance" in svc.errors[0]
        assert callback.answers == ["اعتبار کافی ندارید"]

    async def test_not_entitled_delivers_upgrade_prompt(self) -> None:
        svc = _FakeCommandService()
        callback = _FakeCallback()

        await _handle_ai_callback_error(
            cast(PlatformCommandService, svc),
            cast(CallbackQuery, callback),
            _http_error(403),
            feature_label="استخراج وظایف",
            log_message="test",
        )

        assert "/plans" in svc.errors[0]

    async def test_rate_limit_delivers_wait_prompt(self) -> None:
        svc = _FakeCommandService()
        callback = _FakeCallback()

        await _handle_ai_callback_error(
            cast(PlatformCommandService, svc),
            cast(CallbackQuery, callback),
            _http_error(429),
            feature_label="ترجمه",
            log_message="test",
        )

        assert "صبر" in svc.errors[0]
        assert callback.answers == ["محدودیت تعداد درخواست"]

    async def test_generic_error_uses_feature_label_and_fallback_toast(self) -> None:
        svc = _FakeCommandService()
        callback = _FakeCallback()

        await _handle_ai_callback_error(
            cast(PlatformCommandService, svc),
            cast(CallbackQuery, callback),
            RuntimeError("provider timeout"),
            feature_label="خلاصه",
            log_message="test",
            generic_toast="خطا در تولید خلاصه",
        )

        assert svc.errors[0].startswith("خلاصه")
        assert callback.answers == ["خطا در تولید خلاصه"]


def test_ingress_exposes_taxonomy_symbols() -> None:
    # Guards against accidental removal of the public taxonomy surface.
    assert hasattr(bale_ingress, "_classify_ai_error")
    assert hasattr(bale_ingress, "_process_media")
    assert set(AiErrorKind) == {
        AiErrorKind.NOT_ENTITLED,
        AiErrorKind.INSUFFICIENT_CREDITS,
        AiErrorKind.RATE_LIMIT,
        AiErrorKind.GENERIC,
    }
