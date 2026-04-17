from typing import Any

from sootak.platform.redis.client import RedisClient


class AsrRateBudgetRepository:
    """Redis-based atomic budget reservation for ASR rate limiting."""

    def __init__(self) -> None:
        self._redis = RedisClient()

    async def reserve_budget(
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
        """
        Atomically reserve budget for requests and tokens.

        Returns True if reservation succeeded, False if limits exceeded, None on error.
        """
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
        result = await self._redis.eval(
            script=script,
            keys=[request_key, token_key],
            args=[request_cost, token_cost, request_limit, token_limit, ttl_sec],
        )
        if result is None:
            return None
        try:
            return bool(int(result))
        except (ValueError, TypeError):
            return None