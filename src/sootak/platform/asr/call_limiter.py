from __future__ import annotations

import asyncio
from dataclasses import dataclass
import time

from aiopathlib import AsyncPath

from sootak.common.async_runtime import BaseLimiter
from sootak.common.config import get_settings
from sootak.platform.asr.limit_cache_repository import AsrLimitCacheRepository
from sootak.platform.asr.limit_repository import AsrLimitRepository
from sootak.platform.asr.rate_budget_repository import AsrRateBudgetRepository
from sootak.platform.metrics.store import get_metrics_store


@dataclass(slots=True)
class AsrProviderLimits:
    provider: str
    requests_per_minute: int
    tokens_per_minute: int
    burst_requests: int
    is_enabled: bool

    def to_cache_payload(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "requests_per_minute": self.requests_per_minute,
            "tokens_per_minute": self.tokens_per_minute,
            "burst_requests": self.burst_requests,
            "is_enabled": self.is_enabled,
        }

    @classmethod
    def from_cache_payload(cls, payload: dict[str, object]) -> AsrProviderLimits | None:
        try:
            provider_value = payload["provider"]
            rpm_value = payload["requests_per_minute"]
            tpm_value = payload["tokens_per_minute"]
            burst_value = payload["burst_requests"]
            enabled_value = payload["is_enabled"]
            if not isinstance(provider_value, str):
                return None
            if isinstance(rpm_value, bool) or not isinstance(rpm_value, (int, str)):
                return None
            if isinstance(tpm_value, bool) or not isinstance(tpm_value, (int, str)):
                return None
            if isinstance(burst_value, bool) or not isinstance(burst_value, (int, str)):
                return None
            provider = provider_value
            rpm = int(rpm_value)
            tpm = int(tpm_value)
            burst = int(burst_value)
            is_enabled = bool(enabled_value)
            return cls(
                provider=provider,
                requests_per_minute=rpm,
                tokens_per_minute=tpm,
                burst_requests=burst,
                is_enabled=is_enabled,
            )
        except (KeyError, TypeError, ValueError):
            return None


class AsrLimitConfigProvider:
    def __init__(
        self,
        *,
        repository: AsrLimitRepository | None = None,
        limit_cache: AsrLimitCacheRepository | None = None,
        rate_budget: AsrRateBudgetRepository | None = None,
    ) -> None:
        self._settings = get_settings()
        self._repository = repository or AsrLimitRepository()
        self._limit_cache = limit_cache or AsrLimitCacheRepository()
        self._rate_budget = rate_budget or AsrRateBudgetRepository()

        self._memory_cache: dict[str, AsrProviderLimits] = {}
        self._memory_expiry: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def get_limits(self, *, provider: str) -> AsrProviderLimits:
        now = time.monotonic()
        cached = self._memory_cache.get(provider)
        expires_at = self._memory_expiry.get(provider, 0.0)
        if cached is not None and now < expires_at:
            return cached

        async with self._lock:
            now = time.monotonic()
            cached = self._memory_cache.get(provider)
            expires_at = self._memory_expiry.get(provider, 0.0)
            if cached is not None and now < expires_at:
                return cached

            limits = await self._get_limits_two_level_cache(provider=provider)
            ttl = max(1, self._settings.asr_rate_limit_refresh_sec)
            self._memory_cache[provider] = limits
            self._memory_expiry[provider] = now + ttl
            return limits

    async def invalidate(self, *, provider: str) -> None:
        async with self._lock:
            self._memory_cache.pop(provider, None)
            self._memory_expiry.pop(provider, None)
        await self._limit_cache.delete_limits(provider=provider)

    async def upsert_limits(
        self,
        *,
        provider: str,
        requests_per_minute: int,
        tokens_per_minute: int,
        burst_requests: int,
        is_enabled: bool,
    ) -> None:
        await self._repository.upsert_limits(
            provider=provider,
            requests_per_minute=requests_per_minute,
            tokens_per_minute=tokens_per_minute,
            burst_requests=burst_requests,
            is_enabled=is_enabled,
        )
        await self.invalidate(provider=provider)

    async def delete_limits(self, *, provider: str) -> None:
        await self._repository.delete_limits(provider=provider)
        await self.invalidate(provider=provider)

    async def get_effective_limits(self, *, provider: str) -> AsrProviderLimits:
        return await self.get_limits(provider=provider)

    async def reserve_global_budget(
        self,
        *,
        request_key: str,
        token_key: str,
        request_cost: int,
        token_cost: int,
        request_limit: int,
        token_limit: int,
        ttl_sec: int,
    ) -> bool | None:
        return await self._rate_budget.reserve_budget(
            request_key=request_key,
            token_key=token_key,
            request_cost=request_cost,
            token_cost=token_cost,
            request_limit=request_limit,
            token_limit=token_limit,
            ttl_sec=ttl_sec,
        )

    async def _get_limits_two_level_cache(self, *, provider: str) -> AsrProviderLimits:
        redis_limits = await self._limit_cache.get_limits(provider=provider)
        if redis_limits is not None:
            limits = AsrProviderLimits.from_cache_payload(dict(redis_limits))
            if limits is not None:
                return limits

        row = await self._repository.get_limits(provider=provider)
        if row is None:
            limits = self._default_limits(provider=provider)
        else:
            limits = AsrProviderLimits(
                provider=row.provider,
                requests_per_minute=row.requests_per_minute,
                tokens_per_minute=row.tokens_per_minute,
                burst_requests=row.burst_requests,
                is_enabled=row.is_enabled,
            )

        await self._limit_cache.set_limits(
            provider=provider,
            requests_per_minute=limits.requests_per_minute,
            tokens_per_minute=limits.tokens_per_minute,
            burst_requests=limits.burst_requests,
            is_enabled=limits.is_enabled,
            ttl_sec=max(1, self._settings.asr_rate_limit_refresh_sec),
        )
        return limits

    def _default_limits(self, *, provider: str) -> AsrProviderLimits:
        return AsrProviderLimits(
            provider=provider,
            requests_per_minute=self._settings.asr_default_requests_per_minute,
            tokens_per_minute=self._settings.asr_default_tokens_per_minute,
            burst_requests=self._settings.asr_default_burst_requests,
            is_enabled=self._settings.asr_rate_limit_enabled,
        )


class AsrCallLimiter(BaseLimiter):
    def __init__(
        self,
        *,
        provider: str,
        config_provider: AsrLimitConfigProvider | None = None,
    ) -> None:
        self._settings = get_settings()
        self._provider = provider
        self._config_provider = config_provider or AsrLimitConfigProvider()

        self._state_lock = asyncio.Lock()
        self._last_refill_at = time.monotonic()
        self._request_balance = 0.0
        self._token_balance = 0.0
        self._initialized = False
        self._metrics_store = get_metrics_store()
        # Concurrency cap: the upstream gateway DEGRADES super-linearly under
        # parallel load (measured: 4 concurrent calls each 2.8-5x slower than
        # sequential, net throughput WORSE). Serializing ASR calls keeps
        # per-call latency near the sequential baseline and makes total wall
        # time predictable under multi-user load.
        max_concurrent = max(1, int(self._settings.asr_max_concurrent_requests))
        self._concurrency = asyncio.Semaphore(max_concurrent)
        # Slots currently held (successfully acquired, not yet released). Used
        # to make release() idempotent-safe across MANY concurrent callers that
        # share this single limiter instance — a boolean flag here would leak a
        # semaphore slot on every overlapping pair of calls and eventually
        # deadlock every worker.
        self._held_slots = 0

    async def acquire(self, **kwargs) -> None:
        # Concurrency slot FIRST (budget must not tick while queueing).
        await self._concurrency.acquire()
        self._held_slots += 1
        try:
            if not self._settings.asr_rate_limit_enabled:
                return
            file_path = str(kwargs.get("file_path", ""))
            started = time.monotonic()
            estimated_tokens = await self._estimate_tokens(file_path=file_path)
            await self._acquire_budget(estimated_tokens=estimated_tokens)
            waited_ms = max(0.0, (time.monotonic() - started) * 1000.0)
            await self._metrics_store.record(
                metric_name="asr_limiter_wait_ms",
                value=waited_ms,
                tags={"provider": self._provider},
            )
            await self._metrics_store.record(
                metric_name="asr_estimated_tokens",
                value=float(estimated_tokens),
                tags={"provider": self._provider},
            )
        except BaseException:
            self._release_slot()
            raise

    def _release_slot(self) -> None:
        if self._held_slots > 0:
            self._held_slots -= 1
            self._concurrency.release()

    async def release(self, **kwargs) -> None:
        del kwargs
        self._release_slot()

    async def _acquire_budget(self, *, estimated_tokens: int) -> None:
        while True:
            limits = await self._config_provider.get_limits(provider=self._provider)
            if not limits.is_enabled:
                return

            reserved = await self._reserve_global_budget(
                limits=limits,
                estimated_tokens=estimated_tokens,
            )
            if reserved is True:
                await self._metrics_store.record(
                    metric_name="asr_global_reserve",
                    value=1.0,
                    tags={"provider": self._provider, "result": "ok"},
                )
                return
            if reserved is False:
                await self._metrics_store.record(
                    metric_name="asr_global_reserve",
                    value=1.0,
                    tags={"provider": self._provider, "result": "denied"},
                )
                await asyncio.sleep(self._seconds_to_next_minute())
                continue

            await self._metrics_store.record(
                metric_name="asr_global_reserve",
                value=1.0,
                tags={"provider": self._provider, "result": "fallback_local"},
            )

            rpm = max(1, int(limits.requests_per_minute * self._settings.asr_rate_limit_safety_factor))
            tpm = max(1, int(limits.tokens_per_minute * self._settings.asr_rate_limit_safety_factor))
            burst_requests = max(1, limits.burst_requests)

            wait_seconds = 0.0
            async with self._state_lock:
                now = time.monotonic()
                elapsed = max(0.0, now - self._last_refill_at)

                request_refill_per_sec = rpm / 60.0
                token_refill_per_sec = tpm / 60.0

                if not self._initialized:
                    self._request_balance = float(burst_requests)
                    self._token_balance = float(tpm)
                    self._initialized = True

                self._request_balance = min(
                    float(burst_requests),
                    self._request_balance + elapsed * request_refill_per_sec,
                )
                self._token_balance = min(float(tpm), self._token_balance + elapsed * token_refill_per_sec)
                self._last_refill_at = now

                needed_tokens = float(max(1, min(estimated_tokens, tpm)))
                has_request = self._request_balance >= 1.0
                has_tokens = self._token_balance >= needed_tokens
                if has_request and has_tokens:
                    self._request_balance -= 1.0
                    self._token_balance -= needed_tokens
                    return

                wait_for_request = (
                    (1.0 - self._request_balance) / request_refill_per_sec
                    if not has_request
                    else 0.0
                )
                wait_for_tokens = (
                    (needed_tokens - self._token_balance) / token_refill_per_sec
                    if not has_tokens
                    else 0.0
                )
                wait_seconds = max(wait_for_request, wait_for_tokens, 0.05)
                await self._metrics_store.record(
                    metric_name="asr_local_wait_s",
                    value=wait_seconds,
                    tags={"provider": self._provider},
                )

            await asyncio.sleep(wait_seconds)

    async def _reserve_global_budget(
        self,
        *,
        limits: AsrProviderLimits,
        estimated_tokens: int,
    ) -> bool | None:
        if not self._settings.asr_global_rate_limit_enabled:
            return None
        safety = max(0.01, self._settings.asr_rate_limit_safety_factor)
        request_limit = max(1, int(limits.requests_per_minute * safety))
        token_limit = max(1, int(limits.tokens_per_minute * safety))
        token_cost = max(1, min(estimated_tokens, token_limit))

        minute_window = int(time.time() // 60)
        request_key = f"asr:budget:req:{self._provider}:{minute_window}"
        token_key = f"asr:budget:tok:{self._provider}:{minute_window}"
        ttl_sec = max(1, self._seconds_to_next_minute() + 2)
        return await self._config_provider.reserve_global_budget(
            request_key=request_key,
            token_key=token_key,
            request_cost=1,
            token_cost=token_cost,
            request_limit=request_limit,
            token_limit=token_limit,
            ttl_sec=ttl_sec,
        )

    def _seconds_to_next_minute(self) -> int:
        return max(1, 60 - (int(time.time()) % 60))

    async def _estimate_tokens(self, *, file_path: str) -> int:
        if not file_path:
            return self._settings.asr_min_tokens_per_request

        try:
            stat = await AsyncPath(file_path).stat()
            file_size = int(stat.st_size)
        except OSError:
            return self._settings.asr_min_tokens_per_request

        if file_size <= 0:
            return self._settings.asr_min_tokens_per_request

        estimated = int((file_size / (1024 * 1024)) * self._settings.asr_estimated_tokens_per_mb)
        return max(self._settings.asr_min_tokens_per_request, estimated)
