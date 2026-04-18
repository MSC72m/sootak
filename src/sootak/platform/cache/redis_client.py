import json
from typing import Any

from sootak.common.config import get_settings

try:
    from redis.asyncio import Redis
    from redis.exceptions import RedisError
except ImportError:  # pragma: no cover - optional dependency fallback
    Redis = None  # type: ignore[assignment]

    class RedisError(Exception):
        pass


class RedisCacheClient:
    def __init__(self) -> None:
        settings = get_settings()
        self._enabled = settings.redis_enabled
        self._client: Redis | None = None
        if self._enabled and Redis is not None:
            self._client = Redis(
                host=settings.redis_host,
                port=settings.redis_port,
                db=settings.redis_db,
                password=(settings.redis_password or None),
                decode_responses=True,
            )

    @property
    def enabled(self) -> bool:
        return self._enabled and self._client is not None

    async def get_json(self, *, key: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            raw = await self._client.get(key)
            if raw is None:
                return None
            decoded = json.loads(raw)
            if not isinstance(decoded, dict):
                return None
            return decoded
        except (RedisError, json.JSONDecodeError):
            return None

    async def set_json(self, *, key: str, payload: dict[str, Any], ttl_sec: int) -> None:
        if not self.enabled:
            return
        assert self._client is not None
        try:
            await self._client.set(key, json.dumps(payload, ensure_ascii=True), ex=max(1, ttl_sec))
        except RedisError:
            return

    async def delete(self, *, key: str) -> None:
        if not self.enabled:
            return
        assert self._client is not None
        try:
            await self._client.delete(key)
        except RedisError:
            return

    async def reserve_rate_budget(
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
        if not self.enabled:
            return None
        assert self._client is not None
        script = """
local req_key = KEYS[1]
local tok_key = KEYS[2]
local req_cost = tonumber(ARGV[1])
local tok_cost = tonumber(ARGV[2])
local req_limit = tonumber(ARGV[3])
local tok_limit = tonumber(ARGV[4])
local ttl_sec = tonumber(ARGV[5])

local req_current = tonumber(redis.call('GET', req_key) or '0')
local tok_current = tonumber(redis.call('GET', tok_key) or '0')

if (req_current + req_cost) > req_limit or (tok_current + tok_cost) > tok_limit then
  return 0
end

redis.call('INCRBY', req_key, req_cost)
redis.call('INCRBY', tok_key, tok_cost)
redis.call('EXPIRE', req_key, ttl_sec)
redis.call('EXPIRE', tok_key, ttl_sec)
return 1
"""
        try:
            result = await self._client.eval(
                script,
                2,
                request_key,
                token_key,
                request_cost,
                token_cost,
                request_limit,
                token_limit,
                max(1, ttl_sec),
            )
            return bool(int(result))
        except (RedisError, ValueError, TypeError):
            return None
