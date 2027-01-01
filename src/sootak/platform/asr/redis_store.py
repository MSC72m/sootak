"""Redis-backed ASR state: provider-limit cache + atomic budget reservation.

One store, one injected Redis client. Failure policy is explicit here (the
only place that knows it): cache reads/writes and budget reservations
degrade gracefully on Redis outage (miss / no-op / ``None`` so the caller
falls back to its local limiter), instead of RedisClient's raise-on-outage
semantics leaking into limit resolution.
"""

import logging

from sootak.platform.redis.client import RedisClient, RedisUnavailableError


logger = logging.getLogger(__name__)


_RESERVE_BUDGET_SCRIPT = """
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


class AsrRedisStore:
    """Redis-backed cache for ASR provider limits and budget reservations."""

    def __init__(self, client: RedisClient | None = None) -> None:
        self._redis = client if client is not None else RedisClient()

    async def get_limits(self, *, provider: str) -> dict[str, object] | None:
        """Get cached limits for provider (``None`` on miss or Redis outage)."""
        try:
            return await self._redis.get_json(key=f"asr:limits:{provider}")
        except RedisUnavailableError:
            logger.warning("asr limits cache read failed; falling back to repository")
            return None

    async def set_limits(
        self,
        *,
        provider: str,
        requests_per_minute: int,
        tokens_per_minute: int,
        burst_requests: int,
        is_enabled: bool,
        ttl_sec: int = 300,  # 5 min default
    ) -> None:
        """Cache limits for provider (best-effort: outage is logged, not raised)."""
        payload = {
            "provider": provider,
            "requests_per_minute": requests_per_minute,
            "tokens_per_minute": tokens_per_minute,
            "burst_requests": burst_requests,
            "is_enabled": is_enabled,
        }
        try:
            await self._redis.set_json(key=f"asr:limits:{provider}", payload=payload, ex=ttl_sec)
        except RedisUnavailableError:
            logger.warning("asr limits cache write failed; continuing without cache")

    async def delete_limits(self, *, provider: str) -> None:
        """Invalidate cached limits for provider (best-effort on outage)."""
        try:
            await self._redis.delete(key=f"asr:limits:{provider}")
        except RedisUnavailableError:
            logger.warning("asr limits cache delete failed; continuing without cache")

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
        """Atomically reserve budget for requests and tokens.

        Returns True if reservation succeeded, False if limits exceeded,
        None on error (caller falls back to its local limiter).
        """
        try:
            result = await self._redis.eval(
                script=_RESERVE_BUDGET_SCRIPT,
                keys=[request_key, token_key],
                args=[request_cost, token_cost, request_limit, token_limit, ttl_sec],
            )
        except RedisUnavailableError:
            logger.warning("asr rate budget reservation failed; caller falls back locally")
            return None
        if result is None:
            return None
        try:
            return bool(int(result))
        except (ValueError, TypeError):
            return None
