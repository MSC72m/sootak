from sootak.platform.redis.client import RedisClient


class AsrLimitCacheRepository:
    """Redis-based cache for ASR provider limits."""

    def __init__(self) -> None:
        self._redis = RedisClient()

    async def get_limits(self, *, provider: str) -> dict[str, int] | None:
        """Get cached limits for provider."""
        key = f"asr:limits:{provider}"
        return await self._redis.get_json(key=key)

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
        """Cache limits for provider."""
        key = f"asr:limits:{provider}"
        payload = {
            "requests_per_minute": requests_per_minute,
            "tokens_per_minute": tokens_per_minute,
            "burst_requests": burst_requests,
            "is_enabled": is_enabled,
        }
        await self._redis.set_json(key=key, payload=payload, ex=ttl_sec)

    async def delete_limits(self, *, provider: str) -> None:
        """Invalidate cached limits for provider."""
        key = f"asr:limits:{provider}"
        await self._redis.delete(key=key)
