"""ASR limits Redis cache round-trip (regression: writer omitted ``provider``).

The cache writer previously stored no ``provider`` field, so
``AsrProviderLimits.from_cache_payload`` always failed with ``KeyError`` and
the Redis cache could never hit — every resolution fell through to the DB.
"""

from typing import Any, cast

from sootak.platform.asr.limits import AsrProviderLimits
from sootak.platform.asr.redis_store import AsrRedisStore
from sootak.platform.redis.client import RedisClient, RedisUnavailableError


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, dict[str, Any]] = {}
        self.fail = False

    async def get_json(self, *, key: str) -> dict[str, Any] | None:
        if self.fail:
            raise RedisUnavailableError("down")
        payload = self.store.get(key)
        return dict(payload) if payload is not None else None

    async def set_json(self, *, key: str, payload: dict[str, Any], ex: int) -> bool | None:
        if self.fail:
            raise RedisUnavailableError("down")
        self.store[key] = dict(payload)
        return True

    async def delete(self, *, key: str) -> int | None:
        self.store.pop(key, None)
        return 1


def _store(fake: _FakeRedis) -> AsrRedisStore:
    return AsrRedisStore(client=cast(RedisClient, fake))


async def test_set_limits_payload_round_trips_through_from_cache_payload() -> None:
    fake = _FakeRedis()
    store = _store(fake)

    await store.set_limits(
        provider="openai",
        requests_per_minute=60,
        tokens_per_minute=100_000,
        burst_requests=10,
        is_enabled=True,
    )

    payload = await store.get_limits(provider="openai")
    assert payload is not None
    limits = AsrProviderLimits.from_cache_payload(payload)
    assert limits == AsrProviderLimits(
        provider="openai",
        requests_per_minute=60,
        tokens_per_minute=100_000,
        burst_requests=10,
        is_enabled=True,
    )


async def test_get_limits_miss_and_outage_return_none() -> None:
    fake = _FakeRedis()
    store = _store(fake)
    assert await store.get_limits(provider="openai") is None

    fake.fail = True
    assert await store.get_limits(provider="openai") is None
    # Write during outage must be swallowed (best-effort cache).
    await store.set_limits(
        provider="openai",
        requests_per_minute=1,
        tokens_per_minute=1,
        burst_requests=1,
        is_enabled=False,
    )
