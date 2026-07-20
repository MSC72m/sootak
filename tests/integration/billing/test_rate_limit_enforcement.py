"""Real-Redis behavior tests for per-user rate limiting (Task 27 / BUG-17).

These exercise the actual Redis-backed :class:`RedisRateLimiter` and the
``EntitlementService.check_rate_limits`` enforcement path against the ephemeral
Redis container from ``tests/fixtures/docker_harness.py`` (spec Req 10.1) — no
mocking of the cache. The only mocked collaborator is the plan lookup
(``_get_user_plan``): plan/subscription resolution is owned and covered by its
own repository tests, and stubbing it here isolates the rate-limit behavior BUG-17
is about (the effective limit is still sourced from the plan, not hardcoded).

Covered behaviors:
* within the plan's ``requests_per_hour`` budget → allowed;
* exceeding the budget → :class:`RateLimitExceededError`;
* the window resets once the clock advances past ``window_sec`` (fixed-window
  bucket rollover), and the underlying key carries a real Redis TTL.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.application.entitlement_service import (
    EntitlementService,
    RateLimitExceededError,
)
from sootak.modules.billing.domain.ports import BillingConfig
from sootak.modules.billing.infrastructure.rate_limiter import RedisRateLimiter
from sootak.platform.container.billing_adapters import (
    billing_clock,
    billing_id_generator,
)
from sootak.platform.redis.client import RedisClient


pytestmark = [pytest.mark.billing, pytest.mark.integration]


class FakeClock:
    """Deterministic injectable clock (satisfies ClockPort)."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 1, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


def _redis_client(redis_endpoint) -> RedisClient:
    """Build a real :class:`RedisClient` bound to the ephemeral container.

    ``RedisClient.__init__`` reads the app settings (Redis disabled by default in
    tests), so we construct it then point its async client at the harness Redis.
    """
    from redis.asyncio import Redis

    client = RedisClient()
    client._client = Redis(  # type: ignore[attr-defined]
        host=redis_endpoint.host,
        port=redis_endpoint.port,
        db=0,
        decode_responses=True,
    )
    client._enabled = True  # type: ignore[attr-defined]
    return client


class _StubPlan:
    """Minimal plan double exposing only the limit-resolution contract."""

    def __init__(self, requests_per_hour: int) -> None:
        self._rph = requests_per_hour

    def get_requests_per_hour(self) -> int:
        return self._rph


def _make_service(
    *, rate_limiter: RedisRateLimiter, plan: _StubPlan | None
) -> EntitlementService:
    from unittest.mock import AsyncMock, patch

    service = EntitlementService(
        AsyncMock(spec=AsyncSession),
        config=BillingConfig(),
        clock=billing_clock(),
        id_generator=billing_id_generator(),
        rate_limiter=rate_limiter,
    )
    # Isolate rate-limit behavior from DB-backed plan resolution.
    patcher = patch.object(service, "_get_user_plan", AsyncMock(return_value=plan))
    patcher.start()
    return service


# --------------------------------------------------------------------------- #
# RedisRateLimiter (owned helper) — direct behavior against real Redis
# --------------------------------------------------------------------------- #
async def test_limiter_increments_and_reports_count(redis) -> None:
    """Each hit returns a monotonically increasing count within one window."""
    limiter = RedisRateLimiter(redis_client=_redis_client(redis), clock=FakeClock())
    identity = f"transcription:{uuid.uuid4().hex}"

    counts = [await limiter.hit(identity=identity, window_sec=3600) for _ in range(3)]

    assert counts == [1, 2, 3]


async def test_limiter_window_resets_when_clock_rolls_over(redis) -> None:
    """Advancing the clock past window_sec selects a fresh bucket (count resets)."""
    clock = FakeClock()
    limiter = RedisRateLimiter(redis_client=_redis_client(redis), clock=clock)
    identity = f"transcription:{uuid.uuid4().hex}"

    assert await limiter.hit(identity=identity, window_sec=60) == 1
    assert await limiter.hit(identity=identity, window_sec=60) == 2

    clock.advance(61)  # roll into the next fixed window
    assert await limiter.hit(identity=identity, window_sec=60) == 1


async def test_limiter_key_carries_real_ttl(redis) -> None:
    """The bucket key gets a real Redis TTL so it self-expires in production."""
    client = _redis_client(redis)
    clock = FakeClock()
    limiter = RedisRateLimiter(redis_client=client, clock=clock)
    identity = f"transcription:{uuid.uuid4().hex}"

    await limiter.hit(identity=identity, window_sec=120)
    key = limiter._bucket_key(identity, 120)  # type: ignore[attr-defined]
    ttl = await client._client.ttl(key)  # type: ignore[attr-defined]

    assert 0 < ttl <= 120


async def test_limiter_fails_open_when_redis_disabled() -> None:
    """With Redis disabled the limiter returns None so callers can allow traffic."""
    client = RedisClient()
    client._enabled = False  # type: ignore[attr-defined]
    limiter = RedisRateLimiter(redis_client=client, clock=FakeClock())
    assert await limiter.hit(identity="transcription:anon", window_sec=3600) is None


# --------------------------------------------------------------------------- #
# EntitlementService.check_rate_limits — enforcement through the real limiter
# --------------------------------------------------------------------------- #
async def test_within_plan_limit_is_allowed(redis) -> None:
    """Requests up to the plan's requests_per_hour are allowed."""
    limiter = RedisRateLimiter(redis_client=_redis_client(redis), clock=FakeClock())
    service = _make_service(rate_limiter=limiter, plan=_StubPlan(3))
    user_id = f"user_{uuid.uuid4().hex}"

    for _ in range(3):
        result = await service.check_rate_limits(user_id, "transcription")
        assert result["allowed"] is True
        assert result["requests_per_hour"] == 3


async def test_exceeding_plan_limit_raises(redis) -> None:
    """The (limit + 1)-th request raises RateLimitExceededError with the plan limit."""
    limiter = RedisRateLimiter(redis_client=_redis_client(redis), clock=FakeClock())
    service = _make_service(rate_limiter=limiter, plan=_StubPlan(3))
    user_id = f"user_{uuid.uuid4().hex}"

    for _ in range(3):
        await service.check_rate_limits(user_id, "transcription")

    with pytest.raises(RateLimitExceededError) as exc_info:
        await service.check_rate_limits(user_id, "transcription")

    assert exc_info.value.details["limit"] == 3
    assert exc_info.value.error_code == "rate_limit_exceeded"


async def test_no_plan_uses_default_limit_and_enforces(redis) -> None:
    """Users without a plan get the anonymous default (10/hour) and it is enforced."""
    limiter = RedisRateLimiter(redis_client=_redis_client(redis), clock=FakeClock())
    service = _make_service(rate_limiter=limiter, plan=None)
    user_id = f"user_{uuid.uuid4().hex}"

    for _ in range(10):
        result = await service.check_rate_limits(user_id, "transcription")
        assert result["requests_per_hour"] == 10

    with pytest.raises(RateLimitExceededError):
        await service.check_rate_limits(user_id, "transcription")


async def test_limit_resets_after_window(redis) -> None:
    """Once the clock advances past the window, the user can transact again."""
    clock = FakeClock()
    limiter = RedisRateLimiter(redis_client=_redis_client(redis), clock=clock)
    service = _make_service(rate_limiter=limiter, plan=_StubPlan(2))
    user_id = f"user_{uuid.uuid4().hex}"

    await service.check_rate_limits(user_id, "transcription")
    await service.check_rate_limits(user_id, "transcription")
    with pytest.raises(RateLimitExceededError):
        await service.check_rate_limits(user_id, "transcription")

    clock.advance(3601)  # next hourly window
    result = await service.check_rate_limits(user_id, "transcription")
    assert result["allowed"] is True


async def test_distinct_operations_have_independent_budgets(redis) -> None:
    """Rate windows are keyed per operation so one op cannot exhaust another."""
    limiter = RedisRateLimiter(redis_client=_redis_client(redis), clock=FakeClock())
    service = _make_service(rate_limiter=limiter, plan=_StubPlan(1))
    user_id = f"user_{uuid.uuid4().hex}"

    await service.check_rate_limits(user_id, "transcription")
    with pytest.raises(RateLimitExceededError):
        await service.check_rate_limits(user_id, "transcription")

    # A different operation for the same user still has its own budget.
    result = await service.check_rate_limits(user_id, "ai_feature")
    assert result["allowed"] is True
