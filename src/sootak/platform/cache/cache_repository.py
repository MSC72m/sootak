from typing import Any

from sootak.platform.redis.client import RedisClient


class CacheRepository:
    """Generic cache-aside repository using Redis."""

    def __init__(self, *, ttl_sec: int = 300) -> None:
        self._redis = RedisClient()
        self._default_ttl = ttl_sec

    async def get(self, *, key: str) -> Any:
        """Get cached value."""
        return await self._redis.get_json(key=key)

    async def set(self, *, key: str, value: Any, ttl_sec: int | None = None) -> None:
        """Set cached value."""
        ttl = ttl_sec or self._default_ttl
        await self._redis.set_json(key=key, payload=value, ex=ttl)

    async def delete(self, *, key: str) -> None:
        """Delete cached value."""
        await self._redis.delete(key=key)

    async def invalidate_pattern(self, *, pattern: str) -> None:
        """Invalidate keys matching pattern (use with caution)."""
        # Note: Redis SCAN + DELETE, expensive for large sets
        # For now, not implemented; use specific keys
        pass
