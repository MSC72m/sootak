"""ASR provider-limit resolution: memory -> Redis cache -> DB -> defaults.

Split out of ``call_limiter``: limit *resolution* (this module) is a
different concern from call *admission* (``AsrCallLimiter`` token bucket and
concurrency semaphore), and the two change for different reasons.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import time

from sootak.common.config import get_settings
from sootak.platform.asr.limit_repository import AsrLimitRepository
from sootak.platform.asr.redis_store import AsrRedisStore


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
        redis_store: AsrRedisStore | None = None,
    ) -> None:
        self._settings = get_settings()
        self._repository = repository or AsrLimitRepository()
        self._redis_store = redis_store or AsrRedisStore()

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
        await self._redis_store.delete_limits(provider=provider)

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
        return await self._redis_store.reserve_budget(
            request_key=request_key,
            token_key=token_key,
            request_cost=request_cost,
            token_cost=token_cost,
            request_limit=request_limit,
            token_limit=token_limit,
            ttl_sec=ttl_sec,
        )

    async def _get_limits_two_level_cache(self, *, provider: str) -> AsrProviderLimits:
        redis_limits = await self._redis_store.get_limits(provider=provider)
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

        await self._redis_store.set_limits(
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
