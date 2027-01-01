"""Unit tests for billing worker entrypoints (payment/scheduled/notification).

These entrypoints previously had zero coverage: sessions and job functions
are substituted at the module boundary, so the tests assert delegation,
skip/error contracts, and cooldown semantics without a database.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from sootak.modules.billing.domain.ports import BillingConfig
from sootak.modules.billing.workers import payment_worker, scheduled_jobs
from sootak.modules.billing.workers.notification_worker import (
    _acquire_cooldown,
    _inprocess_cooldowns,
    handle_notification_message,
    process_low_balance_notification,
)


pytestmark = pytest.mark.billing


# --------------------------------------------------------------------------- #
# payment_worker
# --------------------------------------------------------------------------- #
class _FakeTxnRepo:
    def __init__(self, txn: object | None) -> None:
        self._txn = txn

    async def get_transaction(self, transaction_id: str) -> object | None:
        del transaction_id
        return self._txn


class _FakePaymentService:
    def __init__(self, txn: object | None) -> None:
        self._transaction_repo = _FakeTxnRepo(txn)
        self.completed: list[dict[str, object]] = []

    async def _complete_transaction(self, **kwargs: object) -> None:
        self.completed.append(kwargs)


@pytest.mark.asyncio
async def test_payment_worker_skips_when_billing_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        payment_worker, "get_settings", lambda: SimpleNamespace(billing_enabled=False)
    )
    result = await payment_worker.process_payment_completion(
        {"transaction_id": "t1", "gateway_response": {}, "payment_method": "zarinpal"},
        session=object(),  # type: ignore[arg-type]
    )
    assert result == {"status": "skipped", "reason": "billing_disabled"}


@pytest.mark.asyncio
async def test_payment_worker_missing_field(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        payment_worker, "get_settings", lambda: SimpleNamespace(billing_enabled=True)
    )
    result = await payment_worker.process_payment_completion(
        {"transaction_id": "t1"},
        session=object(),  # type: ignore[arg-type]
    )
    assert result["status"] == "error"
    assert result["reason"].startswith("missing_field_")


@pytest.mark.asyncio
async def test_payment_worker_transaction_not_found_and_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        payment_worker, "get_settings", lambda: SimpleNamespace(billing_enabled=True)
    )
    fake = _FakePaymentService(None)
    monkeypatch.setattr(
        "sootak.app.bootstrap.billing_adapters.build_payment_service",
        lambda session: fake,
    )
    payload = {
        "transaction_id": "t1",
        "gateway_response": {"ref_id": 1},
        "payment_method": "zarinpal",
    }
    result = await payment_worker.process_payment_completion(payload, session=object())  # type: ignore[arg-type]
    assert result["reason"] == "transaction_not_found"

    txn = SimpleNamespace(user_id="bale:1", credits_added=100)
    fake2 = _FakePaymentService(txn)
    monkeypatch.setattr(
        "sootak.app.bootstrap.billing_adapters.build_payment_service",
        lambda session: fake2,
    )
    result = await payment_worker.process_payment_completion(payload, session=object())  # type: ignore[arg-type]
    assert result == {
        "status": "success",
        "transaction_id": "t1",
        "user_id": "bale:1",
        "credits_added": 100,
    }
    assert len(fake2.completed) == 1


@pytest.mark.asyncio
async def test_handle_payment_message_delegates_and_empty_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []

    async def _fake_process(**kwargs: object) -> dict[str, str]:
        calls.append(kwargs["payment_data"])
        return {"status": "success"}

    async def _gen_with_session():
        yield object()

    async def _gen_empty():
        if False:
            yield object()

    monkeypatch.setattr(payment_worker, "process_payment_completion", _fake_process)
    monkeypatch.setattr(payment_worker, "get_async_session", _gen_with_session)
    assert await payment_worker.handle_payment_message({"transaction_id": "t"}) == {
        "status": "success"
    }
    monkeypatch.setattr(payment_worker, "get_async_session", _gen_empty)
    assert await payment_worker.handle_payment_message({"transaction_id": "t"}) == {}


# --------------------------------------------------------------------------- #
# scheduled_jobs entrypoints
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_scheduled_entrypoints_delegate_and_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _gen_with_session():
        yield object()

    async def _gen_empty():
        if False:
            yield object()

    async def _fake_job(session: object, **kwargs: object) -> dict[str, str]:
        del session, kwargs
        return {"status": "success"}

    monkeypatch.setattr(scheduled_jobs, "expire_credits_job", _fake_job)
    monkeypatch.setattr(scheduled_jobs, "expire_subscriptions_job", _fake_job)
    monkeypatch.setattr(scheduled_jobs, "send_expiration_warnings_job", _fake_job)
    monkeypatch.setattr(scheduled_jobs, "cleanup_expired_tokens_job", _fake_job)
    monkeypatch.setattr(scheduled_jobs, "reconcile_pending_payments_job", _fake_job)
    monkeypatch.setattr(scheduled_jobs, "get_async_session", _gen_with_session)

    clock = SimpleNamespace(now=lambda: None)
    assert await scheduled_jobs.run_expire_credits_job(clock) == {"status": "success"}  # type: ignore[arg-type]
    assert await scheduled_jobs.run_expire_subscriptions_job() == {"status": "success"}
    assert await scheduled_jobs.run_send_expiration_warnings_job() == {"status": "success"}
    assert await scheduled_jobs.run_cleanup_expired_tokens_job() == {"status": "success"}
    assert await scheduled_jobs.run_reconcile_pending_payments_job() == {"status": "success"}

    monkeypatch.setattr(scheduled_jobs, "get_async_session", _gen_empty)
    assert await scheduled_jobs.run_expire_subscriptions_job() == {}


# --------------------------------------------------------------------------- #
# notification_worker
# --------------------------------------------------------------------------- #
class _FakeNotifier:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[dict[str, str]] = []
        self._fail = fail

    async def send_message(self, *, chat_id: str, text: str) -> None:
        if self._fail:
            raise RuntimeError("delivery down")
        self.sent.append({"chat_id": chat_id, "text": text})


class _FakeIdentity:
    async def resolve_delivery_target(self, user_id: str) -> str:
        return user_id.removeprefix("bale:")


class _FakeCooldown:
    def __init__(self) -> None:
        self.acquired: list[str] = []
        self.released: list[str] = []

    async def try_acquire(self, key: str, *, ttl_sec: int) -> bool:
        del ttl_sec
        if key in self.acquired:
            return False
        self.acquired.append(key)
        return True

    async def release(self, key: str) -> None:
        self.released.append(key)
        if key in self.acquired:
            self.acquired.remove(key)


def _config(enabled: bool = True) -> BillingConfig:
    return BillingConfig(billing_enabled=enabled)


@pytest.mark.asyncio
async def test_low_balance_notification_success_and_cooldown() -> None:
    notifier = _FakeNotifier()
    cooldown = _FakeCooldown()
    data = {"user_id": "bale:42", "current_balance": 10, "minutes_remaining": 1.0}
    result = await process_low_balance_notification(
        data, notifier, config=_config(), identity=_FakeIdentity(), cooldown_port=cooldown
    )
    assert result["status"] == "success"
    assert notifier.sent
    assert notifier.sent[0]["chat_id"] == "42"

    again = await process_low_balance_notification(
        data, notifier, config=_config(), identity=_FakeIdentity(), cooldown_port=cooldown
    )
    assert again == {"status": "skipped", "reason": "cooldown"}


@pytest.mark.asyncio
async def test_low_balance_notification_disabled_and_missing_user() -> None:
    result = await process_low_balance_notification(
        {"user_id": "bale:1"},
        _FakeNotifier(),
        config=_config(enabled=False),
        identity=_FakeIdentity(),
    )
    assert result == {"status": "skipped", "reason": "billing_disabled"}
    result = await process_low_balance_notification(
        {}, _FakeNotifier(), config=_config(), identity=_FakeIdentity()
    )
    assert result == {"status": "error", "reason": "missing_user_id"}


@pytest.mark.asyncio
async def test_low_balance_failure_releases_cooldown_and_reraises() -> None:
    cooldown = _FakeCooldown()
    with pytest.raises(RuntimeError, match="delivery down"):
        await process_low_balance_notification(
            {"user_id": "bale:7", "current_balance": 0, "minutes_remaining": 0.0},
            _FakeNotifier(fail=True),
            config=_config(),
            identity=_FakeIdentity(),
            cooldown_port=cooldown,
        )
    assert cooldown.released == ["bale:7:low_balance"]


@pytest.mark.asyncio
async def test_handle_notification_message_unknown_type() -> None:
    result = await handle_notification_message(
        {"type": "bogus"}, _FakeNotifier(), config=_config(), identity=_FakeIdentity()
    )
    assert result["status"] == "error"
    assert result["reason"] == "unknown_notification_type"


@pytest.mark.asyncio
async def test_inprocess_cooldown_fallback() -> None:
    _inprocess_cooldowns.clear()
    assert await _acquire_cooldown("k1", cooldown_hours=24, cooldown_port=None) is True
    assert await _acquire_cooldown("k1", cooldown_hours=24, cooldown_port=None) is False
