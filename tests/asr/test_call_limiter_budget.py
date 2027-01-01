"""Unit characterization tests for AsrCallLimiter budget acquisition.

The limiter previously had no direct tests. These pin the observable
budget behavior (global reserve ok/denied/fallback-local, local token
bucket init/deduction/wait) that the local-budget extraction must preserve.
"""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from sootak.platform.asr.call_limiter import AsrCallLimiter
from sootak.platform.asr.limits import AsrLimitConfigProvider, AsrProviderLimits


class _FakeMetrics:
    def __init__(self) -> None:
        self.records: list[tuple[str, float, dict[str, str]]] = []

    async def record(self, *, metric_name: str, value: float, tags: dict[str, str]) -> None:
        self.records.append((metric_name, value, dict(tags)))

    def names(self) -> list[str]:
        return [name for name, _, _ in self.records]


class _FakeConfigProvider:
    def __init__(self, limits: AsrProviderLimits, reserve_results: list[bool | None]) -> None:
        self._limits = limits
        self._reserve_results = list(reserve_results)
        self.reserve_calls = 0
        self.get_limits_calls = 0

    async def get_limits(self, *, provider: str) -> AsrProviderLimits:
        self.get_limits_calls += 1
        return self._limits

    async def reserve_global_budget(self, **kwargs: Any) -> bool | None:
        self.reserve_calls += 1
        return self._reserve_results.pop(0)


def _limits(**overrides: object) -> AsrProviderLimits:
    kwargs: dict[str, object] = {
        "provider": "openai",
        "requests_per_minute": 60,
        "tokens_per_minute": 600,
        "burst_requests": 3,
        "is_enabled": True,
    }
    kwargs.update(overrides)
    return AsrProviderLimits(**kwargs)  # type: ignore[arg-type]


def _make_limiter(provider: _FakeConfigProvider) -> tuple[AsrCallLimiter, _FakeMetrics]:
    limiter = AsrCallLimiter(
        provider="openai",
        config_provider=cast(AsrLimitConfigProvider, provider),
    )
    limiter._settings = SimpleNamespace(  # type: ignore[assignment]
        asr_rate_limit_enabled=True,
        asr_global_rate_limit_enabled=True,
        asr_rate_limit_safety_factor=1.0,
        asr_max_concurrent_requests=4,
        asr_min_tokens_per_request=100,
        asr_estimated_tokens_per_mb=1000,
    )
    metrics = _FakeMetrics()
    limiter._metrics_store = cast(Any, metrics)
    return limiter, metrics


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_sleep(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr("sootak.platform.asr.call_limiter.asyncio.sleep", _fake_sleep)


@pytest.mark.asyncio
async def test_disabled_limits_return_immediately() -> None:
    provider = _FakeConfigProvider(_limits(is_enabled=False), reserve_results=[])
    limiter, metrics = _make_limiter(provider)

    await limiter._acquire_budget(estimated_tokens=10)

    assert provider.reserve_calls == 0
    assert metrics.records == []
    assert limiter._initialized is False


@pytest.mark.asyncio
async def test_global_reserve_ok_skips_local_bucket() -> None:
    provider = _FakeConfigProvider(_limits(), reserve_results=[True])
    limiter, metrics = _make_limiter(provider)

    await limiter._acquire_budget(estimated_tokens=10)

    assert provider.reserve_calls == 1
    assert ("asr_global_reserve", 1.0, {"provider": "openai", "result": "ok"}) in metrics.records
    assert limiter._initialized is False


@pytest.mark.asyncio
async def test_global_reserve_denied_then_ok_records_both() -> None:
    provider = _FakeConfigProvider(_limits(), reserve_results=[False, True])
    limiter, metrics = _make_limiter(provider)

    await limiter._acquire_budget(estimated_tokens=10)

    results = [tags["result"] for name, _, tags in metrics.records if name == "asr_global_reserve"]
    assert results == ["denied", "ok"]
    assert provider.reserve_calls == 2


@pytest.mark.asyncio
async def test_fallback_local_initializes_and_deducts_bucket() -> None:
    provider = _FakeConfigProvider(_limits(burst_requests=3, tokens_per_minute=600), reserve_results=[None])
    limiter, metrics = _make_limiter(provider)

    await limiter._acquire_budget(estimated_tokens=10)

    assert ("asr_global_reserve", 1.0, {"provider": "openai", "result": "fallback_local"}) in metrics.records
    assert limiter._initialized is True
    # Initialized to burst/tpm (safety factor 1.0), then one request + 10 tokens deducted.
    assert limiter._request_balance == pytest.approx(2.0)
    assert limiter._token_balance == pytest.approx(590.0)


@pytest.mark.asyncio
async def test_fallback_local_waits_when_bucket_exhausted_then_global_ok() -> None:
    provider = _FakeConfigProvider(
        _limits(burst_requests=1, tokens_per_minute=600),
        reserve_results=[None, None, True],
    )
    limiter, metrics = _make_limiter(provider)

    await limiter._acquire_budget(estimated_tokens=10)  # consumes the single burst slot
    await limiter._acquire_budget(estimated_tokens=10)  # waits locally once, then global ok

    assert "asr_local_wait_s" in metrics.names()
    assert provider.reserve_calls == 3
    results = [tags["result"] for name, _, tags in metrics.records if name == "asr_global_reserve"]
    assert results == ["fallback_local", "fallback_local", "ok"]
