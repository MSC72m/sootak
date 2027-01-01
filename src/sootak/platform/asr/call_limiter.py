from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from aiopathlib import AsyncPath

from sootak.common.async_runtime import BaseLimiter
from sootak.common.config import get_settings
from sootak.platform.asr.limits import AsrLimitConfigProvider
from sootak.platform.metrics.store import get_metrics_store


if TYPE_CHECKING:
    from sootak.platform.asr.limits import AsrProviderLimits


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

    async def _record_global_reserve(self, result: str) -> None:
        await self._metrics_store.record(
            metric_name="asr_global_reserve",
            value=1.0,
            tags={"provider": self._provider, "result": result},
        )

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
                await self._record_global_reserve("ok")
                return
            if reserved is False:
                await self._record_global_reserve("denied")
                await asyncio.sleep(self._seconds_to_next_minute())
                continue

            await self._record_global_reserve("fallback_local")

            wait_seconds = await self._consume_local_budget(
                limits=limits, estimated_tokens=estimated_tokens
            )
            if wait_seconds is None:
                return

            await asyncio.sleep(wait_seconds)

    async def _consume_local_budget(
        self, *, limits: AsrProviderLimits, estimated_tokens: int
    ) -> float | None:
        """Try to consume local budget under the state lock.

        Returns ``None`` when budget was consumed (caller returns), otherwise
        the seconds to wait before retrying (caller sleeps outside the lock).
        The ``asr_local_wait_s`` metric is recorded inside the lock, as before.
        """
        rpm = max(1, int(limits.requests_per_minute * self._settings.asr_rate_limit_safety_factor))
        tpm = max(1, int(limits.tokens_per_minute * self._settings.asr_rate_limit_safety_factor))
        burst_requests = max(1, limits.burst_requests)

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
                return None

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
            return wait_seconds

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
