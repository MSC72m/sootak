"""RedisClient failure semantics: disabled -> None, outage -> raise."""

import pytest

from sootak.platform.redis.client import RedisClient, RedisUnavailableError


class _BoomClient:
    async def get(self, key):
        raise ConnectionError("redis down")

    async def set(self, key, value, ex=None, nx=False, xx=False):
        raise ConnectionError("redis down")


class _OkClient:
    async def get(self, key):
        return "v"

    async def set(self, key, value, ex=None, nx=False, xx=False):
        return True


async def test_disabled_returns_none_not_raise():
    client = RedisClient(enabled=False)
    assert await client.get(key="k") is None
    assert await client.set(key="k", value="v") is None


async def test_outage_raises_typed_error():
    client = RedisClient(client=_BoomClient())
    with pytest.raises(RedisUnavailableError):
        await client.get(key="k")
    with pytest.raises(RedisUnavailableError):
        await client.set(key="k", value="v")


async def test_injected_client_roundtrip():
    client = RedisClient(client=_OkClient())
    assert await client.get(key="k") == "v"
    assert await client.set(key="k", value="v") is True
